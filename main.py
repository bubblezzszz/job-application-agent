import sys
from db import init_db, save_job, update_cover_letter, get_ready_jobs, get_stats
from scraper import scrape_all
from scorer import score_jobs
from generator import generate_all
from applier import run_applications
from config import DAILY_APPLY_TARGET

def pipeline():
    print("\n=== Job Bot Starting ===\n")
    init_db()

    # Step 1 — Scrape
    print("[1/4] Scraping jobs...")
    raw_jobs = scrape_all()
    if not raw_jobs:
        print("  No new jobs found.")
    else:
        print(f"  {len(raw_jobs)} new jobs scraped")

    # Step 2 — Score
    if raw_jobs:
        print(f"\n[2/4] Scoring {len(raw_jobs)} jobs with Claude...")
        qualified = score_jobs(raw_jobs)
        print(f"  {len(qualified)} jobs scored 7+")

        # Step 3 — Generate cover letters
        if qualified:
            print(f"\n[3/4] Generating cover letters for {len(qualified)} jobs...")
            ready = generate_all(qualified)
            for job in ready:
                save_job(job)
                update_cover_letter(job["job_id"], job["cover_letter"])
            print(f"  {len(ready)} jobs ready to apply")

    # Step 4 — Apply
    print(f"\n[4/4] Applying to jobs...")
    stats = get_stats()
    applied_today = stats.get("applied_today", 0)
    remaining = DAILY_APPLY_TARGET - applied_today

    if remaining <= 0:
        print(f"  Daily target of {DAILY_APPLY_TARGET} already reached.")
        return

    jobs_to_apply = get_ready_jobs(limit=remaining)
    if not jobs_to_apply:
        print("  No jobs ready to apply. Run again after more jobs are scraped.")
        return

    print(f"  Applying to {len(jobs_to_apply)} jobs ({applied_today} already applied today, target: {DAILY_APPLY_TARGET})")
    applied = run_applications(jobs_to_apply)

    # Summary
    stats = get_stats()
    print(f"\n=== Done ===")
    print(f"Applied today: {stats.get('applied_today', 0)}")
    print(f"Total applied: {stats.get('applied', 0)}")
    print(f"Ready queue:   {stats.get('ready', 0)}")
    print(f"\nDashboard: http://localhost:5000")

def scrape_only():
    """Scrape and score without applying — useful for reviewing first."""
    print("\n=== Scrape & Score Only ===\n")
    init_db()

    print("[1/2] Scraping jobs...")
    raw_jobs = scrape_all()

    if not raw_jobs:
        print("No new jobs found.")
        return

    print(f"\n[2/2] Scoring {len(raw_jobs)} jobs...")
    qualified = score_jobs(raw_jobs)

    if qualified:
        print(f"\n[Generating cover letters for {len(qualified)} jobs...]")
        ready = generate_all(qualified)
        for job in ready:
            save_job(job)
            update_cover_letter(job["job_id"], job["cover_letter"])
        print(f"\n{len(ready)} jobs ready. Review at http://localhost:5000 then run: python main.py apply")
    else:
        print("No jobs scored 7+.")

def apply_only():
    """Apply to already-queued jobs without scraping."""
    init_db()
    stats = get_stats()
    applied_today = stats.get("applied_today", 0)
    remaining = DAILY_APPLY_TARGET - applied_today

    if remaining <= 0:
        print(f"Daily target of {DAILY_APPLY_TARGET} already reached.")
        return

    jobs = get_ready_jobs(limit=remaining)
    if not jobs:
        print("No jobs in the ready queue.")
        return

    print(f"Applying to {len(jobs)} jobs...")
    run_applications(jobs)

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "full"

    if cmd == "scrape":
        scrape_only()
    elif cmd == "apply":
        apply_only()
    else:
        pipeline()
