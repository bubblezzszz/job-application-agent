"""
Apply all 'ready' jobs from the DB that haven't been applied yet.
Runs before the main scrape loop to drain the backlog.
Only applies Indeed jobs (SITE_MODE=indeed) unless --all flag passed.
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from playwright.sync_api import sync_playwright
from session import CDP_URL, close_bot_tabs
from heartbeat import beat, clear as clear_heartbeat
import sqlite3
from db import mark_applied, mark_failed, count_applied_today, DB_PATH
from applier import apply_to_job

SITE_MODE = "indeed"  # match run_daily.py

def main():
    apply_all = "--all" in sys.argv
    in_done = count_applied_today("indeed")
    li_done = count_applied_today("linkedin")
    print(f"Today so far — LinkedIn: {li_done}, Indeed: {in_done}. Draining ALL ready jobs (no cap).")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM jobs WHERE status = 'ready' ORDER BY score DESC LIMIT 50")
    jobs = [dict(r) for r in c.fetchall()]
    conn.close()
    if not jobs:
        print("No ready jobs in DB.")
        return

    # Filter by source unless --all
    if not apply_all:
        jobs = [j for j in jobs if j.get("source", "").lower() == "indeed"]

    print(f"Found {len(jobs)} ready jobs to apply to")

    def _safe_dismiss(d):
        try:
            d.dismiss()
        except Exception:
            pass

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP_URL)
        ctx = browser.contexts[0]
        close_bot_tabs(ctx)  # close orphan tabs from prior runs
        page = ctx.new_page()
        page.on("dialog", _safe_dismiss)

        applied = 0
        for job in jobs:
            src = job.get("source", "indeed").lower()
            # No cap — finish every job already marked 'ready'.
            print(f"\nApplying: {job['title']} @ {job['company']} [{src}] (score={job.get('score',0)})")
            beat(f"applying: {job['title']} @ {job['company']}")
            try:
                result = apply_to_job(page, job, review=False)
            except Exception as e:
                print(f"  Error: {e}")
                result = False

            if result == "TIMEOUT":
                print(f"  hung >1min — closing tab and retrying once...")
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
                    print(f"  retry error: {e}")
                    result = False
                if result != True:
                    print(f"  retry also failed — skipping")
                    mark_failed(job["job_id"], "hung twice, skipped")
                    try:
                        page.close()
                    except Exception:
                        pass
                    page = ctx.new_page()
                    page.on("dialog", _safe_dismiss)

            if result is True:
                print(f"  SUCCESS")
                applied += 1
            else:
                print(f"  failed")

        try:
            page.close()
        except Exception:
            pass

        clear_heartbeat()
        print(f"\nDone. Applied {applied} jobs from ready backlog.")
        in_done = count_applied_today("indeed")
        li_done = count_applied_today("linkedin")
        print(f"Totals — LinkedIn: {li_done}, Indeed: {in_done}")


if __name__ == "__main__":
    main()
