import sqlite3
import json
from datetime import datetime

DB_PATH = "jobs.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT UNIQUE,
            title TEXT,
            company TEXT,
            location TEXT,
            url TEXT,
            source TEXT,
            description TEXT,
            score INTEGER,
            score_reason TEXT,
            cover_letter TEXT,
            status TEXT DEFAULT 'pending',
            applied_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

def job_exists(job_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT 1 FROM jobs WHERE job_id = ?", (job_id,))
    result = c.fetchone()
    conn.close()
    return result is not None

def save_job(job):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    try:
        c.execute("""
            INSERT INTO jobs (job_id, title, company, location, url, source, description, score, score_reason, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            job["job_id"], job["title"], job["company"], job["location"],
            job["url"], job["source"], job["description"],
            job.get("score", 0), job.get("score_reason", ""), "scored"
        ))
        conn.commit()
    except sqlite3.IntegrityError:
        pass
    conn.close()

def update_cover_letter(job_id, cover_letter):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE jobs SET cover_letter = ?, status = 'ready' WHERE job_id = ?", (cover_letter, job_id))
    conn.commit()
    conn.close()

def mark_applied(job_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE jobs SET status = 'applied', applied_at = ? WHERE job_id = ?",
              (datetime.now().isoformat(), job_id))
    conn.commit()
    conn.close()

def mark_failed(job_id, reason=""):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE jobs SET status = 'failed', score_reason = score_reason || ? WHERE job_id = ?",
              (f" | FAIL: {reason}", job_id))
    conn.commit()
    conn.close()

def get_ready_jobs_by_source(source):
    """Return all ready jobs for a given source, ordered by score desc."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM jobs WHERE status = 'ready' AND lower(source) = lower(?) ORDER BY score DESC",
              (source,))
    jobs = [dict(row) for row in c.fetchall()]
    conn.close()
    return jobs

def get_ready_jobs(limit=10):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM jobs WHERE status = 'ready' AND score >= 6 ORDER BY score DESC LIMIT ?", (limit,))
    jobs = [dict(row) for row in c.fetchall()]
    conn.close()
    return jobs

def count_applied_today(source=None):
    """Count successful applications submitted today, optionally filtered by source."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    if source:
        c.execute("""SELECT COUNT(*) FROM jobs
                     WHERE status = 'applied' AND applied_at >= date('now','localtime')
                     AND lower(source) = lower(?)""", (source,))
    else:
        c.execute("SELECT COUNT(*) FROM jobs WHERE status = 'applied' AND applied_at >= date('now','localtime')")
    n = c.fetchone()[0]
    conn.close()
    return n

def get_stats():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")
    stats = dict(c.fetchall())
    c.execute("SELECT COUNT(*) FROM jobs WHERE applied_at >= date('now','localtime')")
    stats["applied_today"] = c.fetchone()[0]
    conn.close()
    return stats

def get_recent_jobs(limit=50):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
    jobs = [dict(row) for row in c.fetchall()]
    conn.close()
    return jobs
