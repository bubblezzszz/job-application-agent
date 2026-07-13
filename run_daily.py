"""
PRODUCTION daily runner.

Rotates between LinkedIn and Indeed, aiming for TARGET_PER_SITE successful
applications EACH per day (default 25 + 25 = 50). Behavior:

  - Alternates sites: secure one LinkedIn success, then one Indeed success, repeat.
  - On a FAILURE, moves on to the next job of the SAME site to secure a success
    first (handles Easy Apply caps / niche forms that the guardrail drops).
  - Successful applications are counted PER DATE in the DB (count_applied_today),
    so re-running the same day resumes toward the cap instead of restarting.

This quota/rotation logic is PRODUCTION-only. The test_*.py scripts bypass it
(use those for one-off testing without touching the daily quota).

Usage:
    python run_daily.py            # full run, 25 per site
    python run_daily.py 2          # cap each site at 2 today (testing)
"""
import sys
import hashlib
import pandas as pd
from urllib.parse import quote_plus
from concurrent.futures import ProcessPoolExecutor, TimeoutError as FuturesTimeout
sys.stdout.reconfigure(encoding="utf-8")

from playwright.sync_api import sync_playwright
from jobspy import scrape_jobs

from session import CDP_URL, is_chrome_running, close_bot_tabs
from config import SEARCH_TERMS
from db import init_db, save_job, update_cover_letter, count_applied_today, job_exists, mark_failed, get_ready_jobs_by_source
from scorer import score_job
from generator import generate_cover_letter
from applier import apply_to_job, dismiss_popups
from heartbeat import beat, clear as clear_heartbeat

TARGET_PER_SITE = 25
SITE_MODE = "indeed"  # "linkedin", "indeed", "glassdoor", or "both" (both = LinkedIn + Indeed)

def _li_search_url(term):
    return (f"https://www.linkedin.com/jobs/search/"
            f"?keywords={quote_plus(term)}&f_AL=true&f_WT=2&sortBy=DD")

EXTRACT_CARDS = r"""
() => {
  const out = []; const seen = new Set();
  document.querySelectorAll('a[href*="/jobs/view/"]').forEach(a => {
    const m = a.href.match(/\/jobs\/view\/(\d+)/); if (!m) return;
    const id = m[1]; if (seen.has(id)) return; seen.add(id);
    out.push({id, url: 'https://www.linkedin.com/jobs/view/' + id});
  });
  return out.slice(0, 40);
}
"""

DETAIL = r"""
() => {
  const pick = sels => { for (const s of sels){ const e=document.querySelector(s); if(e && e.innerText.trim()) return e.innerText.trim(); } return ''; };
  let company = pick(['.job-details-jobs-unified-top-card__company-name a','.job-details-jobs-unified-top-card__company-name','.jobs-unified-top-card__company-name','a[href*="/company/"]']);
  company = (company || '').split('\n')[0].trim();
  let title = pick(['.job-details-jobs-unified-top-card__job-title','.jobs-unified-top-card__job-title','.t-24','h1']);
  if (!title) { const m = document.title.match(/hiring (.+?) in /); if (m) title = m[1].trim(); }
  let description = pick(['.jobs-description-content__text','.jobs-description__container','#job-details','.jobs-box__html-content']);
  if (description.length < 200) {
    const panel = document.querySelector('.jobs-details, .jobs-search__job-details, main');
    if (panel) description = panel.innerText.trim();
  }
  return {company, title, description};
}
"""


def _prepare(job, min_score=6):
    """Score + (if good) generate cover letter + persist. Returns ready job or None."""
    score, reason, ok, missing = score_job(job)
    gap = f" | gaps: {missing}" if missing else ""
    print(f"    {score}/10 - {job['title']} @ {job['company']}{gap}")
    if score < min_score:
        return None
    job["score"] = score
    job["score_reason"] = reason
    letter = generate_cover_letter(job)
    job["cover_letter"] = letter
    save_job(job)
    update_cover_letter(job["job_id"], letter)
    return job


def build_linkedin_candidates(page, need):
    """Scrape LinkedIn via logged-in Chrome; return up to `need` ready jobs.

    Rotates through all SEARCH_TERMS to surface enough Easy Apply cards.
    Deduplicates across searches and skips jobs already in the DB.
    """
    print(f"\n[LinkedIn] scraping (need {need} ready)...")
    seen_ids = set()
    ready = []

    for term in SEARCH_TERMS:  # scan all terms; stricter filter needs a wider pool
        if len(ready) >= need:
            break
        print(f"  searching: {term}")
        try:
            page.goto(_li_search_url(term), wait_until="domcontentloaded")
            page.wait_for_timeout(5000)
        except Exception:
            continue
        for _ in range(8):
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(800)
        cards = page.evaluate(EXTRACT_CARDS)
        new_cards = [c for c in cards if c["id"] not in seen_ids]
        seen_ids.update(c["id"] for c in new_cards)
        print(f"    {len(new_cards)} new cards (of {len(cards)} total)")

        for c in new_cards:
            if len(ready) >= need:
                break
            job_id = hashlib.md5(c["url"].encode()).hexdigest()
            if job_exists(job_id):
                continue
            try:
                page.goto(c["url"], wait_until="domcontentloaded")
                page.wait_for_timeout(3500)
                d = page.evaluate(DETAIL)
            except Exception:
                continue
            title = (d.get("title") or "Software Developer").strip()
            company = (d.get("company") or "Company").strip().split("\n")[0]
            desc = (d.get("description") or "").strip()
            if len(desc) < 200:
                continue
            job = {
                "job_id": job_id,
                "title": title, "company": company, "location": "Remote",
                "url": c["url"], "source": "linkedin", "description": desc[:4000],
            }
            prepared = _prepare(job)
            if prepared:
                ready.append(prepared)

        if len(ready) < need:
            page.wait_for_timeout(3000)  # pace between LinkedIn search queries

    print(f"  -> {len(ready)} LinkedIn candidates ready")
    return ready


# Three phases: each phase loosens the score threshold as the pool widens.
# All terms require .NET or C# — remote is the position requirement.
INDEED_PHASES = [
    {
        "label": "Phase 1 – exact .NET/C#/Blazor matches",
        "min_score": 6,
        "terms": [
            "C# developer remote",
            ".NET developer remote",
            "C# .NET developer remote",
            "ASP.NET developer remote",
            ".NET Core developer remote",
            "Blazor developer remote",
            "junior C# developer remote",
            "junior .NET developer remote",
            "C# Blazor developer remote",
            ".NET Web API developer remote",
            "MAUI developer remote",
            "C# SQL developer remote",
            "junior software engineer .NET remote",
            "ASP.NET Core developer remote",
            "C# API developer remote",
            ".NET MVC developer remote",
            "junior C# .NET developer remote",
        ],
    },
    {
        "label": "Phase 2 – broader .NET stack on-resume",
        "min_score": 5,
        "terms": [
            "C# developer remote",
            ".NET developer remote",
            "full stack .NET developer remote",
            "C# backend developer remote",
            "ASP.NET MVC developer remote",
            "Azure .NET developer remote",
            "full stack developer C# SQL remote",
            "Angular .NET developer remote",
            "OpenAI .NET developer remote",
            "AI developer .NET remote",
            "software developer C# remote",
            ".NET full stack engineer remote",
            "C# web developer remote",
            "backend developer .NET Core remote",
            "C# software engineer remote",
            ".NET application developer remote",
            "software engineer .NET Core remote",
            "Azure developer C# remote",
            "C# full stack developer remote",
            ".NET microservices developer remote",
            "C# TypeScript developer remote",
            "C# Angular developer remote",
        ],
    },
    {
        "label": "Phase 3 – junior/entry-level .NET, score filters fit",
        "min_score": 3,
        "terms": [
            "C# developer remote",
            ".NET developer remote",
            "junior .NET software developer remote",
            "entry level C# developer remote",
            "junior software developer C# remote",
            "junior C# software developer remote",
            "developer .NET Core remote",
            ".NET web application developer remote",
            "C# web application developer remote",
            "junior developer C# remote",
            "junior backend developer C# remote",
            "junior software engineer C# remote",
            "junior full stack .NET developer remote",
            "C# developer",
            ".NET developer",
            "junior .NET developer",
            "junior C# developer",
            "software developer .NET",
            "junior software developer .NET remote",
            "junior web developer .NET remote",
            "software engineer C# remote",
            "developer C# SQL remote",
            "entry level .NET developer",
            "junior developer .NET remote",
            ".NET web developer remote",
            "C# junior developer remote",
            "junior .NET engineer remote",
            # AI pipeline / integration roles
            "OpenAI developer C# remote",
            "AI integration developer .NET remote",
            "generative AI developer .NET remote",
            "AI application developer C# remote",
            "LLM integration developer remote",
            # Web development — JavaScript, TypeScript, Angular, Svelte, Node.js on resume
            "TypeScript developer .NET remote",
            "JavaScript developer C# remote",
            "Angular developer C# remote",
            "full stack web developer .NET remote",
            "Svelte developer remote",
            "Node.js C# developer remote",
            "web developer JavaScript .NET remote",
            "frontend developer C# remote",
        ],
    },
]


def _scrape_indeed_worker(term):
    """Top-level so ProcessPoolExecutor can pickle it on Windows."""
    from jobspy import scrape_jobs
    df = scrape_jobs(site_name=["indeed"], search_term=term,
                     location="Remote", results_wanted=100, hours_old=1440, is_remote=True,
                     easy_apply=True)
    return df.to_dict("records")


def _gd_search_url(term):
    return (f"https://www.glassdoor.com/Job/jobs.htm"
            f"?sc.keyword={quote_plus(term)}&remoteWorkType=1&applicationType=1&sortBy=date_desc")

GD_EXTRACT_CARDS = r"""
() => {
  const out = []; const seen = new Set();
  document.querySelectorAll('a[href*="jl="], a[href*="/job-listing/"]').forEach(a => {
    const href = a.href || '';
    if (!href.includes('glassdoor.com')) return;
    const m = href.match(/[?&]jl=(\d+)/);
    if (!m) return;
    const id = m[1];
    if (seen.has(id)) return; seen.add(id);
    out.push({id, url: href});
  });
  return out.slice(0, 30);
}
"""

GD_DETAIL = r"""
() => {
  const pick = sels => {
    for (const s of sels) {
      const e = document.querySelector(s);
      if (e && e.innerText && e.innerText.trim()) return e.innerText.trim();
    }
    return '';
  };
  // h1 is the main job title; [data-test="job-title"] matches sidebar cards (wrong job)
  const title = pick(['h1', 'h1[class*="title"]', '[data-test="job-title"]']);
  const company = pick(['[data-test="employer-name"]', '[class*="EmployerProfile_name"]', '[class*="EmployerName"]', 'h4']);
  const desc = pick([
    '[data-test="jobDescriptionContent"]',
    '[class*="JobDetails_jobDescriptionContent"]',
    '[class*="jobDescription"]',
    '[class*="jobDesc"]',
    '[class*="desc__container"]',
    'section[class*="description"]',
    'div[class*="description"]',
  ]);
  return {title, company, description: desc};
}
"""

GD_SEARCH_TERMS = [
    "C# developer remote",
    ".NET developer remote",
    "C# .NET developer remote",
    "ASP.NET developer remote",
    ".NET Core developer remote",
    "Blazor developer remote",
    "C# software engineer remote",
    ".NET software engineer remote",
    "junior C# developer",
    "junior .NET developer",
    "full stack C# developer remote",
    "C# backend developer remote",
    ".NET backend developer remote",
    "C# web developer remote",
    ".NET web developer remote",
]


def _scrape_indeed(term):
    """Run scrape in a child process so a Node.js/Playwright crash can't kill us."""
    with ProcessPoolExecutor(max_workers=1) as ex:
        future = ex.submit(_scrape_indeed_worker, term)
        try:
            records = future.result(timeout=120)
            return pd.DataFrame(records)
        except FuturesTimeout:
            raise Exception(f"scrape timeout for '{term}'")
        except Exception as e:
            raise Exception(f"scrape crashed: {e}")




def build_indeed_candidates(need):
    """Scrape Indeed in 3 phases, progressively loosening score threshold.

    Phase 1 (score>=7): exact .NET/C#/Blazor terms
    Phase 2 (score>=6): broader on-resume stack
    Phase 3 (score>=5): general junior/remote — scorer keeps only relevant jobs
    Stops as soon as `need` candidates are ready.
    """
    print(f"\n[Indeed] phased scraping (need {need} ready)...")
    ready = []

    for phase in INDEED_PHASES:
        if len(ready) >= need:
            break
        min_score = phase["min_score"]
        # Reset per-phase: jobs below the previous phase's threshold weren't saved
        # to DB, so they must be re-evaluable at a lower threshold here.
        phase_seen = set()
        print(f"\n  {phase['label']} (min_score={min_score}, have {len(ready)}/{need})")

        for term in phase["terms"]:
            if len(ready) >= need:
                break
            print(f"  searching: {term}")
            beat(f"scraping: {term}")
            try:
                df = _scrape_indeed(term)
            except Exception as e:
                print(f"    scrape error: {e}")
                continue

            new_count = 0
            for _, row in df.iterrows():
                if len(ready) >= need:
                    break
                title = str(row.get("title", "")).strip()
                company = str(row.get("company", "")).strip()
                desc = str(row.get("description", "")).strip()
                url = str(row.get("job_url", "")).strip()
                direct = str(row.get("job_url_direct", "")).strip()
                if not title or not company or company.lower() == "nan" or len(desc) < 200:
                    continue
                if direct and direct != "nan" and "indeed.com" not in direct:
                    continue  # external redirect, not Easy Apply
                job_id = f"indeed_{company}_{title}".replace(" ", "_")[:60]
                if job_id in phase_seen or job_exists(job_id):
                    continue
                phase_seen.add(job_id)
                new_count += 1
                job = {
                    "job_id": job_id,
                    "title": title, "company": company,
                    "location": str(row.get("location", "Remote")),
                    "url": url, "source": "indeed", "description": desc[:4000],
                }
                prepared = _prepare(job, min_score=min_score)
                if prepared:
                    ready.append(prepared)
            print(f"    {new_count} new unseen jobs from this term")

    print(f"\n  -> {len(ready)} Indeed candidates ready across all phases")
    return ready


def build_glassdoor_candidates(page, need):
    """Scrape Glassdoor Easy Apply jobs via logged-in Chrome (same approach as LinkedIn).
    jobspy's Glassdoor API is blocked; Playwright + CDP is the reliable path."""
    print(f"\n[Glassdoor] scraping via browser (need {need} ready)...")
    seen_ids = set()
    ready = []

    for term in GD_SEARCH_TERMS:
        if len(ready) >= need:
            break
        print(f"  searching: {term}")
        beat(f"scraping glassdoor: {term}")
        try:
            # Navigate directly — do NOT call dismiss_popups here; Escape strips URL keyword param
            page.goto(_gd_search_url(term), wait_until="domcontentloaded")
            page.wait_for_timeout(5000)
        except Exception:
            continue
        for _ in range(6):
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(700)
        cards = page.evaluate(GD_EXTRACT_CARDS)
        new_cards = [c for c in cards if c["id"] not in seen_ids]
        seen_ids.update(c["id"] for c in new_cards)
        print(f"    {len(new_cards)} new cards (of {len(cards)} total)")

        for c in new_cards:
            if len(ready) >= need:
                break
            job_id = f"glassdoor_{c['id']}"
            if job_exists(job_id):
                continue
            try:
                page.goto(c["url"], wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                dismiss_popups(page)
                # Skip cards without Easy Apply — they'll just fail during application
                try:
                    ea_btn = page.locator('button:has-text("Easy Apply")').first
                    if not ea_btn.is_visible(timeout=2000):
                        continue
                except Exception:
                    continue
                d = page.evaluate(GD_DETAIL)
            except Exception:
                continue
            title = (d.get("title") or "").strip()
            company = (d.get("company") or "").strip().split("\n")[0]
            desc = (d.get("description") or "").strip()
            if not title or not company or len(desc) < 200:
                continue
            title_lower = title.lower()
            if any(w in title_lower for w in ("ai trainer", "therapist", "counselor", "clinician",
                                               "board member", "account executive", "sales rep",
                                               "psychiatrist", "maintenance tech")):
                continue
            job = {
                "job_id": job_id,
                "title": title, "company": company, "location": "Remote",
                "url": c["url"], "source": "glassdoor", "description": desc[:4000],
            }
            prepared = _prepare(job, min_score=5)
            if prepared:
                ready.append(prepared)

        if len(ready) < need:
            page.wait_for_timeout(3000)

    print(f"  -> {len(ready)} Glassdoor candidates ready")
    return ready


def _safe_dismiss(d):
    try:
        d.dismiss()
    except Exception:
        pass


def secure_one_success(page, ctx, site, queue):
    """Try jobs from `queue` until ONE submits successfully (failover). Returns (success, page)."""
    while queue:
        job = queue.pop(0)
        print(f"\n  [{site}] applying: {job['title']} @ {job['company']}")
        beat(f"applying: {job['title']} @ {job['company']}")
        try:
            result = apply_to_job(page, job, review=False)
        except Exception as e:
            print(f"    error: {e}")
            result = False
        if result == "TIMEOUT":
            print(f"    hung >1min — closing tab and retrying once...")
            try:
                page.close()
            except Exception:
                pass
            page = ctx.new_page()
            page.on("dialog", _safe_dismiss)
            page.wait_for_timeout(2000)
            try:
                result = apply_to_job(page, job, review=False)
            except Exception as e:
                print(f"    retry error: {e}")
                result = False
            if result != True:
                print(f"    retry also failed — skipping")
                mark_failed(job["job_id"], "hung twice, skipped")
                try:
                    page.close()
                except Exception:
                    pass
                page = ctx.new_page()
                page.on("dialog", _safe_dismiss)
                continue
        if result is True:
            print(f"    ✓ SUCCESS")
            return True, page
        print(f"    ✗ failed — trying next {site} job")
    print(f"  [{site}] queue exhausted without a success")
    return False, page


def main(target_per_site=TARGET_PER_SITE, site_mode=SITE_MODE):
    beat("startup")
    init_db()
    if not is_chrome_running():
        print("Chrome debug port not running. Start start_chrome.bat and log into the site.")
        return

    li_done = count_applied_today("linkedin")
    in_done = count_applied_today("indeed")
    print(f"Today so far — LinkedIn: {li_done}, Indeed: {in_done}.  Applying to {target_per_site} more this run.")

    li_need = target_per_site if site_mode in ("linkedin", "both") else 0
    in_need = target_per_site if site_mode in ("indeed", "both") else 0
    gd_need = target_per_site if site_mode in ("glassdoor",) else 0

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP_URL)
        ctx = browser.contexts[0]
        close_bot_tabs(ctx)
        page = ctx.new_page()
        page.on("dialog", _safe_dismiss)

        # Pre-load any jobs already sitting in 'ready' status so they're never abandoned
        li_queue = get_ready_jobs_by_source("linkedin") if li_need else []
        in_queue = get_ready_jobs_by_source("indeed") if in_need else []
        gd_queue = get_ready_jobs_by_source("glassdoor") if gd_need else []
        if li_need:
            still_needed = max(0, li_need - len(li_queue))
            if still_needed:
                li_queue += build_linkedin_candidates(page, still_needed)
        if in_need:
            still_needed = max(0, in_need - len(in_queue))
            if still_needed:
                in_queue += build_indeed_candidates(still_needed)
        if gd_need:
            still_needed = max(0, gd_need - len(gd_queue))
            if still_needed:
                gd_queue += build_glassdoor_candidates(page, still_needed)
        print(f"  Queued — LinkedIn: {len(li_queue)}, Indeed: {len(in_queue)}, Glassdoor: {len(gd_queue)}")

        li_applied = 0
        in_applied = 0
        gd_applied = 0
        li_target = li_need
        in_target = in_need
        gd_target = gd_need

        while True:
            print(f"\n=== This run — LinkedIn: {li_applied}/{li_target}, Indeed: {in_applied}/{in_target} ===")
            if li_applied >= li_target and in_applied >= in_target and gd_applied >= gd_target:
                print("\n*** Reached target for this run! ***")
                break

            progressed = False
            if li_applied < li_target and li_queue:
                ok, page = secure_one_success(page, ctx, "linkedin", li_queue)
                if ok:
                    li_applied += 1
                    progressed = True
            if in_applied < in_target and in_queue:
                ok, page = secure_one_success(page, ctx, "indeed", in_queue)
                if ok:
                    in_applied += 1
                    progressed = True
            if gd_applied < gd_target and gd_queue:
                ok, page = secure_one_success(page, ctx, "glassdoor", gd_queue)
                if ok:
                    gd_applied += 1
                    progressed = True

            if not progressed:
                print("\nNo more candidates available. Stopping.")
                break

        try:
            page.close()
        except Exception:
            pass

    li_done = count_applied_today("linkedin")
    in_done = count_applied_today("indeed")
    print(f"\nFINAL today — LinkedIn: {li_done}, Indeed: {in_done}, total: {li_done + in_done}")
    clear_heartbeat()


if __name__ == "__main__":
    target = int(sys.argv[1]) if len(sys.argv) > 1 else TARGET_PER_SITE
    site = sys.argv[2] if len(sys.argv) > 2 else SITE_MODE
    main(target, site)
