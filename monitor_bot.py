"""Live monitor: streams heartbeat changes and new DB entries to stdout."""
import sys, sqlite3, os, time
sys.stdout.reconfigure(encoding="utf-8")
from datetime import date

HB = "bot_heartbeat.txt"
DB = "jobs.db"

prev_hb = None
prev_jobs = set()
prev_applied = -1

def get_state():
    hb = None
    if os.path.exists(HB):
        try:
            with open(HB) as f:
                hb = f.read().strip()
        except Exception:
            pass
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    today = date.today().isoformat()
    cur.execute("SELECT COUNT(*) FROM jobs WHERE source='indeed' AND status='applied' AND date(applied_at)=?", (today,))
    applied_today = cur.fetchone()[0]
    cur.execute("SELECT job_id, title, company, score, status FROM jobs WHERE source='indeed' ORDER BY id DESC LIMIT 30")
    rows = cur.fetchall()
    conn.close()
    return hb, applied_today, rows

prev_hb, prev_applied, prev_rows = get_state()
prev_jobs = {r[0] for r in prev_rows}
print(f"[start] indeed applied today={prev_applied}  hb={prev_hb}", flush=True)

while True:
    time.sleep(6)
    try:
        hb, applied_today, rows = get_state()
    except Exception as e:
        print(f"[err] {e}", flush=True)
        continue

    if hb != prev_hb:
        if hb:
            print(f"[hb] {hb.split('|')[-1]}", flush=True)
        else:
            print("[DONE] heartbeat gone — bot finished", flush=True)
        prev_hb = hb

    if applied_today != prev_applied:
        print(f"[applied] indeed today: {prev_applied} -> {applied_today}", flush=True)
        prev_applied = applied_today

    for r in rows:
        if r[0] not in prev_jobs:
            print(f"[new] {r[4]:8} {r[3]}/10  {(r[1] or '')[:45]}  @ {(r[2] or '')[:25]}", flush=True)
            prev_jobs.add(r[0])
