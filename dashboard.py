import os
import re
import subprocess
import threading
import urllib.request
from flask import Flask, render_template_string, jsonify, request
from db import get_stats, get_recent_jobs

app = Flask(__name__)

@app.after_request
def _no_cache(resp):
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp

_bot_lock = threading.Lock()
_bot_status = {"running": False, "started": None}

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
CHROME_PROFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chrome_debug_profile")
CDP_URL = "http://localhost:9222"

# Per-site config. Adding a site = one entry here. Indeed is the working template;
# set "ready": True once a site's apply logic exists in the bot.
SITES = {
    "indeed": {"label": "Indeed", "url": "https://www.indeed.com", "ready": True},
    "glassdoor": {"label": "Glassdoor", "url": "https://www.glassdoor.com/Job/index.htm", "ready": True},
}

def _chrome_running():
    try:
        urllib.request.urlopen(CDP_URL + "/json/version", timeout=2)
        return True
    except Exception:
        return False

def _open_chrome(url):
    subprocess.Popen([
        CHROME_EXE,
        "--remote-debugging-port=9222",
        "--user-data-dir=" + CHROME_PROFILE,
        url,
    ])

# Auth-check URLs: navigating here while logged out redirects to the login page
_SITE_AUTH_CHECK = {
    "indeed": "https://secure.indeed.com/settings/",
    "glassdoor": "https://www.glassdoor.com/",
}

# Selectors whose presence means NOT logged in (sign-in button visible in nav)
# Only used for non-Glassdoor sites; Glassdoor uses JS text-scan instead.
_SITE_SIGNOUT_SELECTORS = {
    "indeed": 'a[href*="/account/login"], button:has-text("Sign in")',
}

def _is_logged_in(site, open_tab_url=None):
    """Returns True if Chrome has an active session for the site.
    If not logged in and open_tab_url given, leaves a tab open there for the user."""
    check_url = _SITE_AUTH_CHECK.get(site)
    if not check_url:
        return True
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(CDP_URL)
            ctx = browser.contexts[0]
            page = ctx.new_page()
            try:
                page.goto(check_url, wait_until="domcontentloaded", timeout=12000)
                page.wait_for_timeout(2000)  # let dynamic nav render
                final = page.url.lower()
                url_logged_in = ("login" not in final and "signin" not in final
                                 and "/auth" not in final and "sign-in" not in final)

                if site == "glassdoor":
                    # Glassdoor's nav is React-rendered; CSS selectors miss it.
                    # JS text-scan of header/nav elements is reliable regardless of class names.
                    sign_in_visible = page.evaluate("""() => {
                        var targets = ['sign in', 'log in', 'signin', 'login'];
                        var scope = document.querySelectorAll(
                            'nav a, nav button, header a, header button, ' +
                            '[class*="header"] a, [class*="header"] button, ' +
                            '[role="banner"] a, [role="banner"] button'
                        );
                        return Array.from(scope).some(function(el) {
                            var t = el.textContent.trim().toLowerCase();
                            if (targets.indexOf(t) === -1) return false;
                            var r = el.getBoundingClientRect();
                            return r.width > 0 && r.height > 0;
                        });
                    }""")
                    logged_in = url_logged_in and not sign_in_visible
                else:
                    dom_logged_in = True
                    sel = _SITE_SIGNOUT_SELECTORS.get(site)
                    if sel:
                        try:
                            dom_logged_in = not page.locator(sel).first.is_visible(timeout=3000)
                        except Exception:
                            pass
                    logged_in = url_logged_in and dom_logged_in

                if not logged_in and open_tab_url:
                    try:
                        page.goto(open_tab_url, wait_until="domcontentloaded", timeout=10000)
                    except Exception:
                        pass
                    # leave tab open for user to log in
                else:
                    try:
                        page.close()
                    except Exception:
                        pass
                return logged_in
            except Exception:
                try:
                    page.close()
                except Exception:
                    pass
                return True  # can't verify — let the bot attempt
    except Exception:
        return True

def _run_apply_sequence(site, count):
    python = "python"
    # Two phases:
    #  1) apply_ready  — finishes EVERY job already marked 'ready' (no cap).
    #  2) run_daily N  — scrapes up to `count` NEW jobs and applies all it collects.
    # So `count` governs only how many new jobs to pull this run; the ready backlog
    # is always fully drained regardless of `count`.
    scripts = [
        ["_reset_today_failed.py"],
        ["apply_ready.py", "--all"],
        ["run_daily.py", str(count), site],
    ]
    try:
        for args in scripts:
            subprocess.run([python, "-u"] + args, cwd=os.path.dirname(os.path.abspath(__file__)))
    finally:
        with _bot_lock:
            _bot_status["running"] = False

HTML = """
<!DOCTYPE html>
<html>
<head>
    <title>Job Bot Dashboard</title>
    <style>
        body { font-family: monospace; background: #0d1117; color: #c9d1d9; padding: 24px; max-width: 1280px; margin: 0 auto; }
        h1 { color: #58a6ff; }
        .stats { display: flex; gap: 20px; margin-bottom: 32px; flex-wrap: wrap; }
        .stat { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px 24px; }
        .stat .num { font-size: 2em; color: #58a6ff; font-weight: bold; }
        .stat .label { color: #8b949e; font-size: 0.85em; }
        table { width: 100%; border-collapse: collapse; }
        th { text-align: left; color: #8b949e; border-bottom: 1px solid #30363d; padding: 8px; }
        td { padding: 8px; border-bottom: 1px solid #21262d; font-size: 0.9em; }
        .applied { color: #3fb950; }
        .ready { color: #58a6ff; }
        .failed { color: #f85149; }
        .scored { color: #d29922; }
        .pending { color: #8b949e; }
        a { color: #58a6ff; text-decoration: none; }
        a:hover { text-decoration: underline; }
        .control-row { display: flex; gap: 20px; align-items: stretch; margin-bottom: 32px; flex-wrap: wrap; }
        .panel { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 18px 22px; box-sizing: border-box; }
        .panel h2 { color: #8b949e; font-size: 1em; text-transform: uppercase; letter-spacing: 0.1em; margin: 0 0 14px; }
        .panel-automate { flex: 0 0 300px; }
        .panel-resume { flex: 1 1 460px; min-width: 360px; }
        .site-row { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
        .site-chip { background: transparent; border: 1px solid #30363d; border-radius: 6px; color: #484f58; font-family: monospace; font-size: 0.95em; padding: 8px 18px; cursor: pointer; transition: all 0.15s; }
        .site-chip:hover { color: #8b949e; border-color: #484f58; }
        .site-chip.active { border-color: #58a6ff; color: #c9d1d9; background: #0d1117; }
        .count-input { background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; font-family: monospace; font-size: 1em; padding: 8px 10px; width: 65px; margin-left: 4px; }
        .run-btn { background: #238636; color: #fff; border: none; border-radius: 6px; padding: 10px 28px; font-family: monospace; font-size: 1em; cursor: pointer; margin-top: 4px; }
        .run-btn:disabled { background: #21262d; color: #484f58; cursor: not-allowed; }
        .bot-status { display: inline-block; margin-left: 14px; color: #3fb950; font-size: 0.9em; vertical-align: middle; }
        .resume-row { display: flex; gap: 20px; align-items: flex-start; }
        .resume-left { flex: 0 0 auto; }
        .file-label { display: inline-flex; align-items: center; gap: 10px; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; padding: 10px 16px; cursor: pointer; color: #8b949e; font-size: 0.9em; }
        .file-label:hover { border-color: #58a6ff; color: #c9d1d9; }
        .file-label input[type=file] { display: none; }
        .gen-status { display: block; margin-top: 8px; color: #8b949e; font-size: 0.85em; min-height: 1.2em; }
        .terms-right { flex: 1; min-width: 0; display: none; }
        .terms-right-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
        .terms-label { color: #8b949e; font-size: 0.85em; }
        .expand-btn { background: none; border: none; color: #58a6ff; font-family: monospace; font-size: 0.8em; cursor: pointer; padding: 0; }
        .terms-edit { width: 100%; background: #0d1117; border: 1px solid #30363d; border-radius: 6px; color: #c9d1d9; font-family: monospace; font-size: 0.82em; padding: 10px 12px; resize: none; box-sizing: border-box; height: 120px; transition: height 0.2s; overflow-y: auto; }
    </style>
</head>
<body>
    <h1>Job Bot Dashboard</h1>
    <div class="control-row">
        <div class="panel panel-automate">
            <h2>Automate Applications</h2>
            <div class="site-row">
                <button class="site-chip active" id="chipIndeed" onclick="selectSite('indeed')">Indeed</button>
                <button class="site-chip" id="chipGlassdoor" onclick="selectSite('glassdoor')">Glassdoor</button>
                <input class="count-input" id="jobCount" type="number" value="1" min="1" max="100" title="Number of jobs to apply to">
            </div>
            <button class="run-btn" id="startBtn" onclick="startApplying()">Start Applying</button>
            <span class="bot-status" id="botStatus" style="display:none"></span>
        </div>
        <div class="panel panel-resume">
            <h2>Resume Setup</h2>
            <div class="resume-row">
                <div class="resume-left">
                    <label class="file-label">
                        📄 <span id="fileName">Attach resume (.pdf, .docx, .txt)</span>
                        <input type="file" id="resumeFile" accept=".pdf,.docx,.txt" onchange="onFileSelected(this)">
                    </label>
                    <div id="genStatus" style="margin-top:10px; font-size:0.9em; color:#8b949e;"></div>
                </div>
                <div class="terms-right" id="termsRight">
                    <div class="terms-right-header">
                        <span class="terms-label">Search Terms (<span id="termCount">0</span>)</span>
                        <button class="expand-btn" id="expandBtn" onclick="toggleExpand()">expand ↕</button>
                    </div>
                    <textarea class="terms-edit" id="termsEdit"></textarea>
                </div>
            </div>
        </div>
    </div>
    <div class="stats">
        <div class="stat"><div class="num" id="stat-applied_today">{{ stats.get('applied_today', 0) }}</div><div class="label">Applied Today</div></div>
        <div class="stat"><div class="num" id="stat-applied">{{ stats.get('applied', 0) }}</div><div class="label">Total Applied</div></div>
        <div class="stat"><div class="num" id="stat-ready">{{ stats.get('ready', 0) }}</div><div class="label">Ready to Apply</div></div>
        <div class="stat"><div class="num" id="stat-scored">{{ stats.get('scored', 0) }}</div><div class="label">Scored</div></div>
        <div class="stat"><div class="num" id="stat-failed">{{ stats.get('failed', 0) }}</div><div class="label">Failed</div></div>
    </div>
    <table>
        <thead><tr><th>Title</th><th>Company</th><th>Score</th><th>Status</th><th>Source</th><th>Applied</th></tr></thead>
        <tbody id="jobsBody">
        {% for job in jobs %}
        <tr>
            <td><a href="{{ job.url }}" target="_blank">{{ job.title }}</a></td>
            <td>{{ job.company }}</td>
            <td>{{ job.score }}/10</td>
            <td class="{{ job.status }}">{{ job.status }}</td>
            <td>{{ job.source }}</td>
            <td>{{ job.applied_at[:10] if job.applied_at else '-' }}</td>
        </tr>
        {% endfor %}
        </tbody>
    </table>
    <script>
        var termsExpanded = false;
        function toggleExpand() {
            termsExpanded = !termsExpanded;
            document.getElementById('termsEdit').style.height = termsExpanded ? '320px' : '120px';
            document.getElementById('expandBtn').textContent = termsExpanded ? 'collapse ↕' : 'expand ↕';
        }
        function onFileSelected(input) {
            if (!input.files[0]) return;
            var fname = input.files[0].name;
            document.getElementById('fileName').textContent = fname;
            var gs = document.getElementById('genStatus');
            gs.style.color = '#3fb950';
            gs.textContent = '✓ Got "' + fname + '" — generating search terms…';
            var form = new FormData();
            form.append('resume', input.files[0]);
            input.value = '';  // reset so re-selecting same file triggers onchange
            fetch('/generate-terms', {method: 'POST', body: form})
                .then(r => r.json()).then(d => {
                    if (!d.ok) {
                        gs.style.color = '#f85149';
                        gs.textContent = d.reason || 'error';
                        return;
                    }
                    document.getElementById('termsEdit').value = d.terms.join('\\n');
                    document.getElementById('termCount').textContent = d.terms.length;
                    document.getElementById('termsRight').style.display = 'block';
                    gs.textContent = 'Saving…';
                    fetch('/save-terms', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({terms: d.terms})})
                        .then(r => r.json()).then(s => {
                            gs.textContent = s.ok ? 'Saved.' : (s.reason || 'save failed');
                        }).catch(function() { gs.style.color = '#f85149'; gs.textContent = 'Save failed — check server'; });
                }).catch(function() { gs.style.color = '#f85149'; gs.textContent = 'Upload failed — check server'; });
        }
        var selectedSite = 'indeed';
        function selectSite(site) {
            selectedSite = site;
            document.getElementById('chipIndeed').classList.toggle('active', site === 'indeed');
            document.getElementById('chipGlassdoor').classList.toggle('active', site === 'glassdoor');
        }
        var jobCountEl = document.getElementById('jobCount');
        var savedCount = localStorage.getItem('jobCount');
        if (savedCount !== null && savedCount !== '') jobCountEl.value = savedCount;
        jobCountEl.addEventListener('input', function() {
            if (parseInt(this.value) > 100) this.value = 100;
            localStorage.setItem('jobCount', this.value);
        });
        function esc(s) {
            return String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
        }
        function refreshStats() {
            fetch('/api/stats').then(r => r.json()).then(s => {
                ['applied_today','applied','ready','scored','failed'].forEach(function(k) {
                    var el = document.getElementById('stat-' + k);
                    if (el) el.textContent = (s[k] != null ? s[k] : 0);
                });
            }).catch(function() {});
        }
        function refreshJobs() {
            fetch('/api/jobs').then(r => r.json()).then(jobs => {
                var tbody = document.getElementById('jobsBody');
                if (!tbody) return;
                tbody.innerHTML = jobs.map(function(j) {
                    var date = j.applied_at ? esc(j.applied_at.substring(0, 10)) : '-';
                    return '<tr>' +
                        '<td><a href="' + esc(j.url) + '" target="_blank">' + esc(j.title) + '</a></td>' +
                        '<td>' + esc(j.company) + '</td>' +
                        '<td>' + esc(j.score) + '/10</td>' +
                        '<td class="' + esc(j.status) + '">' + esc(j.status) + '</td>' +
                        '<td>' + esc(j.source) + '</td>' +
                        '<td>' + date + '</td>' +
                        '</tr>';
                }).join('');
            }).catch(function() {});
        }
        function updateStatus() {
            fetch('/api/bot-status').then(r => r.json()).then(d => {
                var btn = document.getElementById('startBtn');
                var status = document.getElementById('botStatus');
                if (d.running) {
                    btn.disabled = true;
                    status.style.display = 'inline-block';
                    status.style.color = '#3fb950';
                    var n = d.count != null ? d.count + ' ' + (d.site || '') + ' ' : '';
                    status.textContent = 'Running ' + n + '(started ' + d.started + ')';
                } else {
                    btn.disabled = false;
                    status.style.display = d.started ? 'inline-block' : 'none';
                    status.style.color = '#8b949e';
                    status.textContent = d.started ? 'Last run: ' + d.started : '';
                }
            }).catch(function() {});
        }
        function startApplying() {
            var count = Math.min(parseInt(jobCountEl.value) || 1, 100);
            document.getElementById('startBtn').disabled = true;
            var s0 = document.getElementById('botStatus');
            s0.style.display = 'inline-block';
            s0.style.color = '#3fb950';
            s0.textContent = 'Starting ' + count + ' ' + selectedSite + ' application' + (count === 1 ? '' : 's') + '…';
            fetch('/run/apply', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({site: selectedSite, count: count})})
                .then(r => r.json()).then(d => {
                    if (!d.ok) {
                        s0.textContent = d.reason || 'error';
                        s0.style.color = d.opened ? '#d29922' : '#f85149';
                        document.getElementById('startBtn').disabled = false;
                    }
                    // polling loop picks up running/done state automatically
                }).catch(function() {
                    s0.textContent = 'Connection error — try again';
                    s0.style.color = '#f85149';
                    document.getElementById('startBtn').disabled = false;
                });
        }
        updateStatus();
        refreshStats();
        refreshJobs();
        setInterval(updateStatus, 4000);
        setInterval(refreshStats, 8000);
        setInterval(refreshJobs, 8000);
    </script>
</body>
</html>
"""

@app.route("/")
def index():
    stats = get_stats()
    jobs = get_recent_jobs(100)
    return render_template_string(HTML, stats=stats, jobs=jobs)

@app.route("/api/stats")
def api_stats():
    return jsonify(get_stats())

@app.route("/api/jobs")
def api_jobs():
    jobs = get_recent_jobs(100)
    return jsonify([dict(j) for j in jobs])

@app.route("/api/bot-status")
def api_bot_status():
    with _bot_lock:
        return jsonify(_bot_status)

@app.route("/api/chrome-status")
def api_chrome_status():
    return jsonify({"running": _chrome_running()})

@app.route("/run/apply", methods=["POST"])
def run_apply():
    data = request.get_json(silent=True) or {}
    site = data.get("site", "indeed")
    count = min(int(data.get("count", 1)), 100)
    cfg = SITES.get(site)
    if not cfg or not cfg.get("ready"):
        return jsonify({"ok": False, "reason": f"{site} not yet implemented"})
    # Selected site needs a logged-in Chrome on the debug port. If it isn't up,
    # open Chrome at that site and tell the user to log in, then click again.
    if not _chrome_running():
        _open_chrome(cfg["url"])
        return jsonify({"ok": False, "opened": True,
                        "reason": "Chrome opened at " + cfg["label"] + " — log in, then click Start Applying again."})
    if not _is_logged_in(site, open_tab_url=cfg["url"]):
        return jsonify({"ok": False, "opened": True,
                        "reason": "Not logged in to " + cfg["label"] + " — sign in in the Chrome tab that just opened, then click Start Applying again."})
    with _bot_lock:
        if _bot_status["running"]:
            return jsonify({"ok": False, "reason": "already running"})
        _bot_status["running"] = True
        from datetime import datetime
        _bot_status["started"] = datetime.now().strftime("%H:%M:%S")
        _bot_status["count"] = count
        _bot_status["site"] = site
    t = threading.Thread(target=_run_apply_sequence, args=(site, count), daemon=True)
    t.start()
    return jsonify({"ok": True})

def _extract_resume_text(file_storage):
    import io
    name = file_storage.filename.lower()
    data = file_storage.read()
    if name.endswith(".txt"):
        return data.decode("utf-8", errors="ignore")
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if name.endswith(".docx"):
        import docx
        doc = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs)
    raise ValueError(f"Unsupported file type: {file_storage.filename}")

def _generate_terms_from_text(text):
    tl = text.lower()

    techs = [
        ("python", ["Python developer", "Python engineer", "Python software engineer", "Python backend developer"]),
        ("javascript", ["JavaScript developer", "JavaScript engineer", "frontend JavaScript developer"]),
        ("typescript", ["TypeScript developer", "TypeScript engineer"]),
        ("c#", ["C# developer", "C# software engineer", "C# .NET developer", "C# backend developer"]),
        (".net", [".NET developer", ".NET software engineer", ".NET Core developer", "ASP.NET developer"]),
        ("blazor", ["Blazor developer", "Blazor .NET developer"]),
        ("maui", [".NET MAUI developer", "MAUI mobile developer"]),
        ("react", ["React developer", "React.js developer", "React frontend developer"]),
        ("angular", ["Angular developer", "Angular frontend developer"]),
        ("vue", ["Vue.js developer", "Vue developer"]),
        ("svelte", ["Svelte developer", "Svelte frontend developer"]),
        ("node", ["Node.js developer", "Node.js backend developer"]),
        ("java", ["Java developer", "Java software engineer", "Java backend developer"]),
        ("sql", ["SQL developer", "database developer", "SQL server developer"]),
        ("azure", ["Azure developer", "Azure cloud developer", "Azure .NET developer"]),
        ("aws", ["AWS developer", "AWS cloud developer", "AWS software engineer"]),
        ("openai", ["AI developer", "AI software engineer", "OpenAI developer", "LLM developer"]),
        ("langchain", ["AI developer", "LangChain developer", "AI application developer"]),
        ("api", ["API developer", "REST API developer", "backend API developer"]),
        ("html", ["HTML CSS developer", "frontend web developer", "web developer"]),
        ("golang", ["Go developer", "Golang developer"]),
        ("rust", ["Rust developer", "Rust software engineer"]),
        ("kotlin", ["Kotlin developer", "Android developer"]),
        ("swift", ["iOS developer", "Swift developer"]),
        ("flutter", ["Flutter developer", "Flutter mobile developer"]),
        ("docker", ["DevOps engineer", "Docker developer", "containerization engineer"]),
        ("kubernetes", ["Kubernetes engineer", "DevOps engineer", "cloud engineer"]),
        ("machine learning", ["machine learning engineer", "ML engineer", "AI/ML developer"]),
        ("data", ["data engineer", "data developer", "data pipeline engineer"]),
    ]

    base_titles = [
        "software engineer", "software developer", "full stack developer",
        "full stack engineer", "junior software engineer", "junior software developer",
        "junior developer", "junior engineer", "entry level software engineer",
        "entry level developer", "mid level software engineer",
        "web developer", "web application developer", "application developer",
        "backend developer", "backend engineer", "frontend developer",
    ]

    terms = list(base_titles)
    for keyword, additions in techs:
        if keyword in tl:
            terms.extend(additions)

    # deduplicate preserving order
    seen = set()
    result = []
    for t in terms:
        tl2 = t.lower()
        if tl2 not in seen:
            seen.add(tl2)
            result.append(t)
    return result

@app.route("/generate-terms", methods=["POST"])
def generate_terms():
    if "resume" not in request.files:
        return jsonify({"ok": False, "reason": "no file uploaded"})
    try:
        resume_text = _extract_resume_text(request.files["resume"])
    except Exception as e:
        return jsonify({"ok": False, "reason": str(e)})
    if not resume_text.strip():
        return jsonify({"ok": False, "reason": "could not extract text from file"})
    terms = _generate_terms_from_text(resume_text)
    return jsonify({"ok": True, "terms": terms})

@app.route("/save-terms", methods=["POST"])
def save_terms():
    data = request.get_json(silent=True) or {}
    terms = data.get("terms", [])
    if not terms:
        return jsonify({"ok": False, "reason": "no terms provided"})
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.py")
    try:
        with open(config_path, encoding="utf-8") as f:
            content = f.read()
        terms_lines = "".join(f'    "{t.replace(chr(34), chr(92)+chr(34))}",\n' for t in terms)
        new_terms = f"SEARCH_TERMS = [\n{terms_lines}]"
        content = re.sub(r"SEARCH_TERMS = \[.*?\]", new_terms, content, flags=re.DOTALL)
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(content)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "reason": str(e)})

if __name__ == "__main__":
    app.run(port=5000, debug=False)
