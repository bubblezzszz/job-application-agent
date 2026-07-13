"""
Browser session via CDP — connects to the user's REAL Chrome instead of
launching an automation browser. This passes Cloudflare/LinkedIn bot checks
because it IS a genuine Chrome session the user logged into by hand.

Flow:
  1. Run start_chrome.bat  -> opens real Chrome with debugging port 9222
  2. Log into Indeed + LinkedIn by hand in that window (passes Cloudflare)
  3. Leave it open. The bot connects to it over CDP.
"""

CDP_URL = "http://localhost:9222"

_BOT_URL_PATTERNS = (
    "indeed.com/viewjob",
    "indeed.com/apply",
    "indeed.com/m/",
    "smartapply.indeed",
    "indeedapply.com",
    "linkedin.com/jobs/view/",
    "about:blank",
)

def close_bot_tabs(context):
    """Close any Indeed/LinkedIn automation tabs and about:blank orphans from prior runs."""
    for p in list(context.pages):
        try:
            url = p.url.lower()
            if any(pat in url for pat in _BOT_URL_PATTERNS):
                p.close()
        except Exception:
            pass

def connect(playwright):
    """Connect to the already-running Chrome. Returns (browser, context, page).
    Closes orphaned bot tabs from prior runs, then opens exactly ONE fresh tab."""
    browser = playwright.chromium.connect_over_cdp(CDP_URL)
    context = browser.contexts[0] if browser.contexts else browser.new_context()
    close_bot_tabs(context)
    page = context.new_page()
    return browser, context, page

def is_chrome_running():
    import urllib.request
    try:
        urllib.request.urlopen(CDP_URL + "/json/version", timeout=2)
        return True
    except Exception:
        return False
