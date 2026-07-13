import time
import random
from playwright.sync_api import sync_playwright
from session import connect, is_chrome_running
from answerer import answer_form
from db import mark_applied, mark_failed
from config import CANDIDATE_NAME, CANDIDATE_EMAIL, CANDIDATE_PHONE

# Per-job wall-clock budget (applies to both Indeed + LinkedIn). If a single
# application hangs past this, the guardrail drops it and moves to the next job.
JOB_TIMEOUT = 60  # seconds — if a job hangs past this, caller retries once

def human_delay(min_s=1.5, max_s=4.0):
    time.sleep(random.uniform(min_s, max_s))

def safe_goto(page, url):
    try:
        page.goto(url, timeout=12000, wait_until="domcontentloaded")
    except Exception:
        # Timed out or load error — page may be partial, continue anyway
        pass

def safe_shot(page, path):
    try:
        page.screenshot(path=path, timeout=8000, animations="disabled")
    except Exception:
        pass

def dismiss_popups(page):
    """Dismiss newsletter/cookie/modal overlays: Escape first, then common close buttons."""
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
    except Exception:
        pass
    for sel in [
        '[data-test="modal-close-btn"]',
        'button[aria-label="close"]',
        'button[aria-label="Close"]',
        'button[aria-label="dismiss"]',
        'button[aria-label="Dismiss"]',
        'button:has-text("No thanks")',
        'button:has-text("No, thanks")',
        'button:has-text("Not now")',
        'button:has-text("Maybe later")',
        'button:has-text("Close")',
        '[class*="modal"] [class*="close"]',
    ]:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=400):
                loc.click()
                page.wait_for_timeout(300)
                return
        except Exception:
            pass

CLICK_JS = r"""
(texts) => {
  const els = [...document.querySelectorAll('button, [role=button], a, input[type=submit]')]
    .filter(el => el.offsetParent !== null && !el.disabled);
  const getText = el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
  for (const t of texts) {
    const b = els.find(el => getText(el).toLowerCase() === t.toLowerCase());
    if (b) { b.scrollIntoView({block:'center'}); b.click(); return t; }
  }
  for (const t of texts) {
    const b = els.find(el => getText(el).toLowerCase().includes(t.toLowerCase()));
    if (b) { b.scrollIntoView({block:'center'}); b.click(); return t; }
  }
  return null;
}
"""

def click_primary(page):
    """Find and click the form's primary advance button via JS (reliable on smartapply)."""
    candidates = [
        "Continue", "Continue applying", "Next", "Review your application",
        "Review", "Continue to next step", "Save and continue",
        "Continue with this resume", "Use this resume", "Use resume",
        "Confirm and continue", "Proceed", "Review resume",
    ]
    try:
        clicked = page.evaluate(CLICK_JS, candidates)
        return clicked
    except Exception:
        return None

def find_submit(page):
    """Return the submit button text if present and clickable, else None (JS-based)."""
    try:
        return page.evaluate(CLICK_JS_FIND, [
            "Submit application", "Submit your application", "Submit",
            "Apply", "Submit and apply", "Send application",
        ])
    except Exception:
        return None

CLICK_JS_FIND = r"""
(texts) => {
  // Don't require offsetParent — submit button may be below modal scroll fold
  const els = [...document.querySelectorAll('button, a, [role=button], input[type=submit]')]
    .filter(el => !el.disabled && getComputedStyle(el).display !== 'none');
  const getText = el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
  for (const t of texts) {
    const b = els.find(el => getText(el).toLowerCase() === t.toLowerCase());
    if (b) return t;
  }
  for (const t of texts) {
    const b = els.find(el => getText(el).toLowerCase().includes(t.toLowerCase()));
    if (b) return t;
  }
  return null;
}
"""

def click_submit(page):
    try:
        return page.evaluate(CLICK_JS, ["Submit application", "Submit your application", "Submit"])
    except Exception:
        return None

def js_find(page, texts):
    try:
        return page.evaluate(CLICK_JS_FIND, texts)
    except Exception:
        return None

def js_click(page, texts):
    try:
        return page.evaluate(CLICK_JS, texts)
    except Exception:
        return None

LI_MODAL_CLICK_JS = r"""
(texts) => {
  // Search the whole document — scoping to modal misses buttons in some LinkedIn layouts
  const getText = el => (el.innerText || el.getAttribute('aria-label') || '').trim().toLowerCase();
  const els = [...document.querySelectorAll('button, [role=button]')]
    .filter(el => !el.disabled);

  for (const t of texts) {
    const tl = t.toLowerCase();
    let b = els.find(el => getText(el) === tl);
    if (!b) b = els.find(el => getText(el).includes(tl));
    if (b) {
      b.scrollIntoView({block:'nearest', behavior:'instant'});
      b.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true}));
      return t;
    }
  }
  return null;
}
"""

def playwright_click(page, names):
    """Real Playwright pointer click — needed to open LinkedIn's React modal (Easy Apply).
    Does NOT bypass interop-outlet, so only use this BEFORE the modal is open."""
    for name in names:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=name, exact=False).first
                if loc.count() == 0:
                    continue
                if loc.is_visible(timeout=2000):
                    loc.click(timeout=5000)
                    return name
            except Exception:
                pass
    return None

def native_click(page, names):
    """Click a button INSIDE the LinkedIn Easy Apply modal.
    Tries multiple strategies to handle interop-outlet shadow DOM overlay.
    """
    # Strategy 1: Playwright native click (fast, works without interop-outlet)
    for name in names:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=name, exact=False).first
                if loc.count() == 0:
                    continue
                if loc.is_visible(timeout=1500):
                    loc.click(timeout=4000)
                    return name
            except Exception:
                pass

    # Strategy 2: JS el.click() via element_handle (bypasses interop-outlet)
    for name in names:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=name, exact=False).first
                if loc.count() == 0:
                    continue
                el = loc.element_handle(timeout=2000)
                if el:
                    page.evaluate("el => { el.scrollIntoView({block:'nearest'}); el.click(); }", el)
                    return name
            except Exception:
                pass

    # Strategy 3: Full-document JS text search with el.click()
    try:
        result = page.evaluate(LI_MODAL_CLICK_JS, names)
        if result:
            return result
    except Exception:
        pass

    return None

def fill_common_fields(page, job):
    """Fill name/email/phone/cover-letter wherever they appear."""
    for field in page.locator('input[name*="name"], input[placeholder*="name"]').all():
        try:
            if field.is_visible() and field.input_value() == "":
                field.fill(CANDIDATE_NAME)
                human_delay(0.4, 1)
        except Exception:
            pass
    for field in page.locator('input[type="email"]').all():
        try:
            if field.is_visible() and field.input_value() == "":
                field.fill(CANDIDATE_EMAIL)
                human_delay(0.4, 1)
        except Exception:
            pass
    for field in page.locator('input[type="tel"], input[name*="phone"]').all():
        try:
            if field.is_visible() and field.input_value() == "":
                field.fill(CANDIDATE_PHONE)
                human_delay(0.4, 1)
        except Exception:
            pass
    for field in page.locator('textarea').all():
        try:
            if field.is_visible() and field.input_value() == "":
                field.fill(job.get("cover_letter", ""))
                human_delay(0.4, 1)
        except Exception:
            pass

# ---------------- INDEED ----------------

def _recover_cloudflare(page):
    """If Indeed is showing a Cloudflare verification page, click Return home and wait for it to land."""
    try:
        if "Additional Verification" not in page.title() and "cloudflare" not in page.url.lower():
            return
        print("    [Cloudflare] detected — clicking Return home...")
        js_click(page, ["Return home"])
        # Wait for the navigation triggered by Return home to actually complete
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:
            pass
        human_delay(3, 6)  # extra cooldown so Indeed doesn't immediately re-challenge
    except Exception:
        pass

_SELECT_RESUME_JS = r"""
() => {
  // On the "Add a resume" step, prefer the plain PDF/Indeed Resume over AI-tailored.
  // Look for a clickable option that is NOT the AI-tailored one and click it.
  const cards = [...document.querySelectorAll('[class*="resume"], [data-testid*="resume"], label, li')]
    .filter(el => el.offsetParent !== null);
  const isAI = el => /ai.tailored|ai tailored/i.test(el.innerText || '');
  const isPDF = el => /\.pdf|use your indeed resume/i.test(el.innerText || '');
  const target = cards.find(el => isPDF(el) && !isAI(el));
  if (target) { target.click(); return true; }
  return false;
}
"""

def _select_plain_resume(page):
    """On the 'Add a resume' step, select the uploaded PDF instead of AI-tailored."""
    try:
        if "Add a resume" in page.content() or "Review resume" in page.content():
            page.evaluate(_SELECT_RESUME_JS)
    except Exception:
        pass


def apply_indeed(page, job, review=False):
    _recover_cloudflare(page)
    safe_goto(page, job["url"])
    human_delay(2, 4)
    _recover_cloudflare(page)

    # If blank, close (about:blank) and reopen the URL; give up after 30s
    blank_deadline = time.time() + 30
    while True:
        try:
            body_len = page.evaluate("() => document.body ? document.body.innerText.trim().length : 0")
        except Exception:
            body_len = 0
        if body_len >= 50:
            break
        if time.time() >= blank_deadline:
            print(f"    blank page after 30s — skipping")
            mark_failed(job["job_id"], "blank page timeout")
            try:
                page.goto("https://www.indeed.com/", wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            return False
        print(f"    blank page — closing and reopening...")
        try:
            page.goto("about:blank", wait_until="domcontentloaded", timeout=5000)
        except Exception:
            pass
        time.sleep(2)
        safe_goto(page, job["url"])

    # Bail fast on expired listings — no apply button will ever appear
    try:
        if page.locator('div:has-text("This job has expired")').first.is_visible(timeout=2000):
            print(f"    job expired on Indeed — skipping")
            mark_failed(job["job_id"], "expired")
            try:
                page.goto("https://www.indeed.com/", wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            return False
    except Exception:
        pass

    apply_btn = None
    found_disabled = False
    for selector in [
        'button[id="indeedApplyButton"]',
        '#indeedApplyButton',
        'button:has-text("Apply with Indeed")',
        'button:has-text("Apply now")',
        'span:has-text("Apply now")',
    ]:
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=3000):
                try:
                    loc.wait_for(state="enabled", timeout=8000)
                    apply_btn = loc
                    break
                except Exception:
                    found_disabled = True  # visible but stayed disabled
        except Exception:
            pass

    if not apply_btn:
        # Check if already applied — positive "You applied" indicator OR disabled button
        already = False
        try:
            already = page.locator(
                'button:has-text("Applied"), '
                'span:has-text("You applied"), '
                'div:has-text("You applied on"), '
                '[data-testid="applied-indicator"]'
            ).first.is_visible(timeout=2000)
        except Exception:
            pass
        if already or found_disabled:
            reason = "already applied (Indeed indicator)" if already else "already applied (button disabled)"
            print(f"    {reason} — marking applied and skipping")
            mark_applied(job["job_id"])
            return True
        safe_shot(page, f"debug_indeed_{job['job_id'][:16]}.png")
        mark_failed(job["job_id"], "no easy apply button (indeed)")
        try:
            page.goto("https://www.indeed.com/", wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass
        return False

    apply_btn.click()
    human_delay(2, 4)

    # GUARDRAIL: drop the job if it hangs past the per-job budget
    deadline = time.time() + JOB_TIMEOUT
    for step in range(20):
        if time.time() > deadline:
            safe_shot(page, f"debug_indeed_{job['job_id'][:16]}.png")
            try:
                page.goto("https://www.indeed.com/", wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            return "TIMEOUT"

        human_delay(1.5, 3)
        _select_plain_resume(page)
        fill_common_fields(page, job)
        answer_form(page)

        # Final submit?
        if find_submit(page):
            if review:
                safe_shot(page, f"review_indeed_{job['job_id'][:16]}.png")
                return "REVIEW"
            click_submit(page)
            human_delay(2, 4)
            mark_applied(job["job_id"])
            try:
                page.goto("https://www.indeed.com/", wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            return True

        # Otherwise advance to next step
        if not click_primary(page):
            break
        human_delay(1.5, 3)

    safe_shot(page, f"debug_indeed_{job['job_id'][:16]}.png")
    mark_failed(job["job_id"], "could not complete indeed form")
    try:
        page.goto("https://www.indeed.com/", wait_until="domcontentloaded", timeout=15000)
    except Exception:
        pass
    return False

# ---------------- LINKEDIN ----------------
# CRITICAL: LinkedIn's Easy Apply modal renders inside a SHADOW DOM rooted at
# `#interop-outlet`. Plain JS `document.querySelector` CANNOT pierce it, so all
# modal interaction must either (a) reach through `#interop-outlet.shadowRoot` in JS,
# or (b) use Playwright locators, which DO pierce open shadow roots automatically.

def _li_dialog(page):
    """Playwright locator for the Easy Apply dialog (pierces shadow DOM)."""
    return page.get_by_role("dialog").first

def _scroll_modal_bottom(page):
    """Scroll the modal's INNER content box to the bottom — reaching through the
    #interop-outlet shadow root (plain document.querySelector can't see it)."""
    try:
        return page.evaluate(r"""() => {
          const host = document.querySelector('#interop-outlet');
          const root = (host && host.shadowRoot) ? host.shadowRoot : document;
          const dialog = root.querySelector('[role=dialog],[aria-modal=true]');
          if (!dialog) return 'no-dialog';
          const scrolled = [];
          const isScrollable = el => {
            const oy = getComputedStyle(el).overflowY;
            return (oy === 'auto' || oy === 'scroll') && (el.scrollHeight - el.clientHeight > 5);
          };
          for (const el of [dialog, ...dialog.querySelectorAll('*')]) {
            if (isScrollable(el)) {
              el.scrollTop = el.scrollHeight;
              scrolled.push((el.className || el.tagName).toString().split(' ')[0]);
            }
          }
          return scrolled.length ? ('scrolled:' + scrolled.join(',')) : 'no-scrollbox';
        }""")
    except Exception as e:
        return f"err:{e}"

def _li_find_button(page, names):
    """Find a button by name INSIDE the dialog (scoped — avoids the page's carousel arrows)."""
    dialog = _li_dialog(page)
    for name in names:
        try:
            loc = dialog.get_by_role("button", name=name, exact=False).first
            if loc.count() and loc.is_visible(timeout=1200):
                return name
        except Exception:
            pass
    return None

def _li_click_button(page, names):
    """Click a button by name INSIDE the dialog. Resolves via Playwright (pierces shadow),
    then fires JS .click() on the handle to bypass interop-outlet pointer interception."""
    dialog = _li_dialog(page)
    for name in names:
        try:
            loc = dialog.get_by_role("button", name=name, exact=False).first
            if loc.count() == 0:
                continue
            el = loc.element_handle(timeout=2000)
            if el:
                page.evaluate("el => { el.scrollIntoView({block:'nearest'}); el.click(); }", el)
                return name
        except Exception:
            pass
    return None

def _li_dismiss_confirmation(page):
    """After submit, LinkedIn shows a 'Your application was sent' modal. Click Done/Dismiss
    to close it. Searches page-wide (the confirmation modal may differ from the apply dialog)."""
    for name in ["Done", "Dismiss", "Got it", "Close"]:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=name, exact=False).first
                if loc.count() == 0:
                    continue
                el = loc.element_handle(timeout=1500)
                if el:
                    page.evaluate("el => el.click()", el)
                    return name
            except Exception:
                pass
    return None

def _li_close_modal(page):
    """Close an in-progress Easy Apply modal so the next job starts clean.
    Clicks the dialog's dismiss (X), then 'Discard' on the save-confirmation prompt."""
    # Click the dismiss/close (X) button in the dialog header
    try:
        dialog = _li_dialog(page)
        for name in ["Dismiss", "Close"]:
            loc = dialog.get_by_role("button", name=name, exact=False).first
            if loc.count():
                el = loc.element_handle(timeout=1500)
                if el:
                    page.evaluate("el => el.click()", el)
                    break
    except Exception:
        pass
    human_delay(0.6, 1.2)
    # A "Save this application?" prompt may appear — choose Discard
    for name in ["Discard", "Discard application"]:
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=name, exact=False).first
                if loc.count():
                    el = loc.element_handle(timeout=1500)
                    if el:
                        page.evaluate("el => el.click()", el)
                        return
            except Exception:
                pass


def apply_linkedin(page, job, review=False):
    safe_goto(page, job["url"])
    human_delay(2, 4)
    try:
        page.mouse.wheel(0, 300)
    except Exception:
        pass
    human_delay(1, 2)

    # Open Easy Apply via Playwright native click (triggers React; JS .click() does NOT)
    opened = False
    for role in ("button", "link"):
        try:
            loc = page.get_by_role(role, name="Easy Apply", exact=False).first
            if loc.is_visible(timeout=3000):
                loc.click(timeout=4000)
                opened = True
                break
        except Exception:
            pass
    if not opened:
        safe_shot(page, f"debug_li_{job['job_id'][:16]}.png")
        mark_failed(job["job_id"], "no Easy Apply button (external apply or not loaded)")
        return False

    # Verify the dialog appeared (Playwright pierces the shadow root)
    try:
        _li_dialog(page).wait_for(state="visible", timeout=6000)
    except Exception:
        safe_shot(page, f"debug_li_{job['job_id'][:16]}.png")
        mark_failed(job["job_id"], "Easy Apply clicked but modal did not open")
        return False
    human_delay(1.5, 3)

    # LinkedIn modals vary: 1-step, multi-step, phone/resume/screening pages.
    # GUARDRAIL: bail out if a single job takes too long or stalls on unknown questions.
    deadline = time.time() + JOB_TIMEOUT
    stuck = 0
    for step in range(18):
        # Guardrail: per-job wall-clock timeout — skip stuck/complex jobs, move on
        if time.time() > deadline:
            safe_shot(page, f"debug_li_{job['job_id'][:16]}.png")
            _li_close_modal(page)
            return "TIMEOUT"

        human_delay(1.0, 2.0)
        fill_common_fields(page, job)
        answer_form(page)

        # Scroll the modal's inner box so footer buttons render in view
        _scroll_modal_bottom(page)
        human_delay(0.4, 0.9)

        # Final submit? (scoped to dialog — won't match page carousel)
        if _li_find_button(page, ["Submit application", "Submit your application"]):
            if review:
                safe_shot(page, f"review_li_{job['job_id'][:16]}.png")
                return "REVIEW"
            _li_click_button(page, ["Submit application", "Submit your application"])
            human_delay(2, 4)
            mark_applied(job["job_id"])
            # Close the "Your application was sent" confirmation modal
            done = _li_dismiss_confirmation(page)
            print(f"    Submitted — closed confirmation via: {done}")
            human_delay(1, 2)
            return True

        # Advance: Continue/Next first, Review last — scoped to dialog (no carousel misfire)
        advanced = _li_click_button(page, ["Continue to next step", "Review", "Next"])
        if not advanced:
            stuck += 1
            if stuck >= 3:
                break
        else:
            stuck = 0
        human_delay(1.0, 2.0)

    safe_shot(page, f"debug_li_{job['job_id'][:16]}.png")
    mark_failed(job["job_id"], "could not complete linkedin form (extra/unknown questions)")
    _li_close_modal(page)
    return False

# ---------------- GLASSDOOR ----------------

def apply_glassdoor(page, job, review=False):
    safe_goto(page, job["url"])
    human_delay(2, 4)
    dismiss_popups(page)

    apply_btn = None
    for selector in [
        'button:has-text("Easy Apply")',
        'a:has-text("Easy Apply")',
        'button:has-text("Apply Now")',
        'button:has-text("Apply now")',
    ]:
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=3000):
                apply_btn = loc
                break
        except Exception:
            pass

    if not apply_btn:
        already = False
        try:
            already = page.locator(
                'span:has-text("Applied"), div:has-text("Applied on")'
            ).first.is_visible(timeout=2000)
        except Exception:
            pass
        if already:
            print(f"    already applied (Glassdoor) — marking applied")
            mark_applied(job["job_id"])
            return True
        safe_shot(page, f"debug_gd_{job['job_id'][:16]}.png")
        mark_failed(job["job_id"], "no easy apply button (glassdoor)")
        try:
            page.goto("https://www.glassdoor.com/", wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass
        return False

    apply_btn.click()
    human_delay(2, 4)

    deadline = time.time() + JOB_TIMEOUT
    for step in range(20):
        if time.time() > deadline:
            safe_shot(page, f"debug_gd_{job['job_id'][:16]}.png")
            try:
                page.goto("https://www.glassdoor.com/", wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            return "TIMEOUT"

        human_delay(1.5, 3)
        fill_common_fields(page, job)
        answer_form(page)

        if find_submit(page):
            if review:
                safe_shot(page, f"review_gd_{job['job_id'][:16]}.png")
                return "REVIEW"
            click_submit(page)
            human_delay(2, 4)
            mark_applied(job["job_id"])
            try:
                page.goto("https://www.glassdoor.com/", wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            return True

        if not click_primary(page):
            break
        human_delay(1.5, 3)

    safe_shot(page, f"debug_gd_{job['job_id'][:16]}.png")
    mark_failed(job["job_id"], "could not complete glassdoor form")
    try:
        page.goto("https://www.glassdoor.com/", wait_until="domcontentloaded", timeout=15000)
    except Exception:
        pass
    return False


# ---------------- DRIVER ----------------

def apply_to_job(page, job, review=False):
    src = job.get("source", "indeed").lower()
    url = job.get("url", "")
    try:
        if "linkedin" in src or "linkedin.com" in url:
            return apply_linkedin(page, job, review=review)
        if "glassdoor" in src or "glassdoor.com" in url:
            return apply_glassdoor(page, job, review=review)
        return apply_indeed(page, job, review=review)
    except Exception as e:
        safe_shot(page, f"debug_err_{job['job_id'][:16]}.png")
        mark_failed(job["job_id"], str(e)[:120])
        print(f"    Error: {e}")
        return False

def run_applications(jobs, delay_between=300, review_first=False):
    if not is_chrome_running():
        print("Chrome isn't running with the debug port.")
        print("Run start_chrome.bat first, log into Indeed + LinkedIn, leave it open.")
        return 0

    applied = 0
    with sync_playwright() as p:
        browser, context, page = connect(p)

        for i, job in enumerate(jobs):
            print(f"\n[{i+1}/{len(jobs)}] {job['title']} @ {job['company']} ({job.get('source')})")

            review = review_first and i == 0
            result = apply_to_job(page, job, review=review)

            if result == "REVIEW":
                print(f"    FORM FILLED — stopped before Submit for your review.")
                print(f"    Screenshot saved. Submit not clicked.")
                return "REVIEW"
            if result is True:
                applied += 1
                print(f"    SUBMITTED.")
            else:
                print(f"    Skipped/failed (see dashboard).")

            if i < len(jobs) - 1:
                wait = random.randint(delay_between - 60, delay_between + 120)
                print(f"    Waiting {wait//60}m {wait%60}s...")
                time.sleep(wait)

        # NOTE: do NOT close browser — it's the user's real Chrome.

    print(f"\nDone. Submitted {applied}/{len(jobs)}.")
    return applied
