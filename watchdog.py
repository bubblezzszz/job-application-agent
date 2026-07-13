"""
Watchdog: checks every 2 minutes that the bot is making progress.
If heartbeat is stale, monitors for 1 more minute then kills the bot PID.

Run alongside the bot:
    python watchdog.py
"""
import sys
import time
import subprocess

sys.stdout.reconfigure(encoding="utf-8")

from heartbeat import age_seconds, read, clear

CHECK_EVERY = 120   # 2 minutes between checks
MONITOR_FOR = 60    # 1 minute of monitoring before killing


def kill_pid(pid):
    try:
        result = subprocess.run(
            ["taskkill", "/F", "/PID", str(pid)],
            capture_output=True, text=True
        )
        if result.returncode == 0:
            print(f"  [KILL] killed pid {pid}")
        else:
            print(f"  [KILL] taskkill returned {result.returncode}: {result.stderr.strip()}")
    except Exception as e:
        print(f"  [KILL] error: {e}")


def fmt(age):
    return f"{age:.0f}s"


print("Watchdog started — checking every 2 min, 1 min monitoring before kill.")
print("Stop with Ctrl-C.\n")

while True:
    time.sleep(CHECK_EVERY)

    age = age_seconds()
    ts, pid, note = read()

    if age < CHECK_EVERY:
        print(f"[OK]   bot alive  pid={pid}  age={fmt(age)}  {note}")
        continue

    if pid == 0:
        print(f"[IDLE] no heartbeat file — bot not running")
        continue

    # Stale — monitor 1 more minute before acting
    print(f"[WARN] heartbeat stale {fmt(age)}  pid={pid}  note={note}")
    print(f"       monitoring for {MONITOR_FOR}s before killing...")
    time.sleep(MONITOR_FOR)

    age = age_seconds()
    if age < CHECK_EVERY:
        print(f"[OK]   bot recovered  age={fmt(age)}")
        continue

    print(f"[KILL] still stale {fmt(age)} — killing pid {pid}...")
    kill_pid(pid)
    clear()
