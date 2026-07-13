# Job Application Agent

An autonomous job-application pipeline: it scrapes postings, scores fit with an LLM,
writes tailored cover letters, fills and submits application forms by driving a real
browser, and classifies every failure so nothing dies silently. Built and operated as
a personal automation project; published as a reference implementation.

```
 scraper.py          scorer.py           generator.py        applier.py
┌────────────┐     ┌──────────────┐     ┌──────────────┐    ┌────────────────┐
│ search N   │ ──> │ LLM fit score │ ──> │ LLM tailored │ ─> │ Playwright     │
│ job boards │     │ 1-10 + gaps   │     │ cover letter │    │ form automation│
└────────────┘     └──────────────┘     └──────────────┘    └───────┬────────┘
                                                                    │
                       db.py (SQLite) <── failure classification <──┘
                            │
                       dashboard.py (Flask) — live run status, retry management
```

## How it works (operator view)

1. **Platform selection** — enable sites in `dashboard.py`'s `SITES` map (Indeed and
   Glassdoor wired; LinkedIn flows live in `applier.py`). The daily runner rotates
   between enabled sites so no single site absorbs the whole quota.
2. **Application volume** — `DAILY_APPLY_TARGET` in `config.py` caps applications per
   day; successes are counted per-date in SQLite, so re-running the bot resumes
   toward the cap instead of starting over.
3. **Resume setup** — your resume goes into `config.py` as plain text. It drives
   everything: the LLM fit score, the cover letters, and screening-question answers.
4. **Search terms** — `SEARCH_TERMS` in `config.py`; the scraper runs one search per
   term. Screening answers (salary, notice period, work authorization) are also
   config-driven via `ANSWER_DEFAULTS`.
5. **Auto-apply queue** — scraped jobs are scored 1–10; those clearing `MIN_SCORE`
   get a tailored cover letter and are marked `ready` in the queue. `run_daily.py`
   (or `apply_ready.py` to drain the backlog) then drives the browser through each
   application to submission, recording success or a classified failure per job.

## What's interesting about it

**It automates UIs it doesn't control.** The apply flows drive third-party sites
(LinkedIn Easy Apply, Indeed) that change without notice and render key surfaces
inside shadow DOM. `applier.py` handles shadow-root traversal (Playwright locators
pierce open shadow roots; raw `document.querySelector` cannot), scoped dialog
searches to avoid mis-clicks, and modal scroll handling to reach submit buttons.

**Failure states are first-class.** Every unsuccessful run is detected, classified
(selector drift, layout change, unexpected UI state, timeout), recorded in SQLite,
and surfaced on the dashboard. A 3-minute per-job wall-clock guardrail drops stuck
applications and moves on; a no-progress counter and step cap prevent infinite loops.
Silent failure is treated as a bug in itself.

**Two-model LLM economics.** Cheap fast model (Claude Haiku) for high-volume work —
scoring every scraped posting, answering screening questions. Premium model (Claude
Sonnet) only for the low-volume, quality-sensitive step: the cover letter. The scorer
also runs a skills-gap check: if a posting explicitly requires 2+ things absent from
the resume, it auto-rejects before any application effort is spent.

**Operator-pays key design.** The API key loads from the operator's environment
(`.env`), never ships with the code. Anyone running the bot runs it on their own
key — usage bills to the person applying, not the developer.

**Real browser over CDP.** The bot connects to the user's own logged-in Chrome via
the DevTools protocol rather than launching a bundled headless browser — the
automation acts inside the user's existing authenticated session, which is both
simpler (no credential handling at all) and more faithful to how a human applies.

## Stack

Python · Playwright (CDP) · Claude API (Haiku + Sonnet) · python-jobspy · SQLite · Flask

## Setup (reference)

```bash
pip install -r requirements.txt
cp config.example.py config.py   # fill in your resume + search terms
cp .env.example .env             # add your Anthropic API key
start_chrome.bat                 # opens Chrome with the automation port; log into the job sites
python run_daily.py 2            # test cap of 2 applications per site
```

`run_daily.py` is the production runner: it rotates between sites toward a daily
target, counts successes per-date so re-runs resume where they left off, and tries
the next same-site job on failure. `dashboard.py` serves the Flask ops dashboard.

## Honest limitations

- Selectors track sites as of mid-2026; third-party UIs drift and need maintenance.
- Built for personal use on Windows; not hardened for multi-user deployment.
- Use responsibly and review the terms of service of any site you automate.
