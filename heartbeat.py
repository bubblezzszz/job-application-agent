"""Lightweight heartbeat used by bot scripts so the watchdog can detect hangs."""
import time
import os

_FILE = os.path.join(os.path.dirname(__file__), "bot_heartbeat.txt")


def beat(note=""):
    """Write current timestamp + PID to the heartbeat file."""
    with open(_FILE, "w") as f:
        f.write(f"{time.time():.0f}|{os.getpid()}|{note}")


def read():
    """Return (timestamp, pid, note) or (0, 0, '') if missing."""
    try:
        parts = open(_FILE).read().strip().split("|")
        return float(parts[0]), int(parts[1]), parts[2] if len(parts) > 2 else ""
    except Exception:
        return 0.0, 0, ""


def age_seconds():
    ts, _, _ = read()
    return time.time() - ts if ts else float("inf")


def clear():
    try:
        os.remove(_FILE)
    except Exception:
        pass
