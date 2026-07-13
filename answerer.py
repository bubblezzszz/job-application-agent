"""
AI-powered screening-question answerer.
Tags every form field with a clean data-attribute (avoids LinkedIn's
colon/URN ids that break CSS selectors), asks Claude to answer each from the
resume, then fills via Playwright (real input events so React validation clears).
"""
import os
import json
import anthropic
from dotenv import load_dotenv
from config import RESUME, CANDIDATE_NAME, ANSWER_DEFAULTS

load_dotenv()
client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

# Tags fields with data-bot-field / data-bot-opt and returns structured questions
EXTRACT_JS = r"""
() => {
  const out = []; let bid = 0; const seen = new Set();

  // Radio groups
  document.querySelectorAll('input[type=radio]').forEach(inp => {
    const name = inp.name; if (!name || seen.has(name)) return; seen.add(name);
    const group = document.querySelectorAll('input[type=radio][name="' + CSS.escape(name) + '"]');
    const id = bid++; const options = [];
    group.forEach((g, i) => {
      let lbl = '';
      if (g.id) { const l = document.querySelector('label[for="' + CSS.escape(g.id) + '"]'); if (l) lbl = l.innerText.trim(); }
      if (!lbl && g.closest('label')) lbl = g.closest('label').innerText.trim();
      g.setAttribute('data-bot-opt', id + ':' + i);
      options.push(lbl || g.value);
    });
    let q = ''; const fs = inp.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg) q = lg.innerText.trim(); }
    if (!q) {
      let c = inp.closest('div');
      for (let i=0;i<5 && c;i++){ c = c.parentElement; if (c && c.querySelectorAll('input[type=radio]').length === group.length) break; }
      if (c) { let full=c.innerText.trim(); options.forEach(o=>{full=full.split(o).join('');}); q=(full.split('\n').map(s=>s.trim()).filter(Boolean)[0]||'').trim(); }
    }
    out.push({kind:'radio', botid:id, question:q, options});
  });

  // Text / number / tel / textarea
  // Helper: walk up DOM tree to find question label text for LinkedIn-style forms
  function nearestLabel(el) {
    let q='';
    if (el.id){const l=document.querySelector('label[for="'+CSS.escape(el.id)+'"]'); if(l) q=l.innerText.trim();}
    if(!q && el.getAttribute('aria-label')) q=el.getAttribute('aria-label');
    if(!q && el.getAttribute('aria-labelledby')) {
      const lb=document.getElementById(el.getAttribute('aria-labelledby')); if(lb) q=lb.innerText.trim();
    }
    if(!q && el.placeholder) q=el.placeholder;
    // Walk up to 5 levels for a label/legend or element whose text contains the question
    if(!q) {
      let c=el.parentElement;
      for(let i=0;i<5&&c;i++){
        const lbl=c.querySelector('label,legend,span[class*="label"],div[class*="label"],p');
        if(lbl && lbl.innerText.trim() && !lbl.contains(el)) { q=lbl.innerText.trim(); break; }
        c=c.parentElement;
      }
    }
    return q.split('\n')[0].replace(/\*$/,'').trim();
  }
  document.querySelectorAll('input[type=text],input[type=number],input[type=tel],input:not([type]),textarea').forEach(inp => {
    if (inp.type === 'radio' || inp.type === 'checkbox') return;
    if (inp.value && inp.value.trim()) return;
    const id = bid++; inp.setAttribute('data-bot-field', id);
    out.push({kind: inp.tagName.toLowerCase()==='textarea'?'textarea':'text', botid:id, question:nearestLabel(inp), options:[]});
  });

  // Selects (skip ones already meaningfully selected)
  document.querySelectorAll('select').forEach(sel => {
    if (sel.value && sel.selectedIndex > 0) return;
    const id = bid++; sel.setAttribute('data-bot-field', id);
    const options = Array.from(sel.options).map(o=>o.innerText.trim()).filter(Boolean);
    out.push({kind:'select', botid:id, question:nearestLabel(sel), options});
  });

  return out;
}
"""

SYSTEM = f"""You fill out job application screening questions for {CANDIDATE_NAME}.

RESUME:
{RESUME}

You will get a JSON list of questions, each with a "botid". Return ONLY a JSON
object mapping each botid (as a string) to the best answer. No markdown.

Rules:
- For radio/select questions, the answer MUST be EXACTLY one of the provided option strings.
- "Do you have experience with [tech/skill]?" -> answer from the resume; "Yes" where it shows related experience.
- "How many years of experience with [technology]?" or any years-of-experience question
  about a specific technology/skill/tool -> "{ANSWER_DEFAULTS['years_experience_default']}" (never blank, whole number).
- Work authorization / legally authorized to work in the US -> "{ANSWER_DEFAULTS['work_authorized']}".
- Require visa sponsorship -> "{ANSWER_DEFAULTS['needs_sponsorship']}".
- Willing to work remote / relocate / commute -> "Yes".
- Salary expectation / desired compensation / minimum salary / expected pay / current salary / current compensation -> "{ANSWER_DEFAULTS['salary']}".
- Hourly rate / hourly pay / desired hourly -> "{ANSWER_DEFAULTS['hourly_rate']}".
- Any other money or financial question -> "{ANSWER_DEFAULTS['salary']}". Never leave it blank.
- Notice period / when can you start -> "{ANSWER_DEFAULTS['notice_period']}".
- Free-text -> a short professional answer.
- NEVER leave a required answer blank."""

def _best_option(ans, options):
    ans_l = str(ans).strip().lower()
    for o in options:
        if o.strip().lower() == ans_l:
            return o
    for o in options:
        if ans_l and ans_l in o.strip().lower():
            return o
    return options[0] if options else None

def answer_form(page):
    """Detect, answer, and fill all questions on the current page. Returns count filled."""
    try:
        questions = page.evaluate(EXTRACT_JS)
    except Exception as e:
        print(f"    extract error: {e}")
        return 0
    if not questions:
        return 0

    try:
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=700,
            system=SYSTEM,
            messages=[{"role": "user", "content": json.dumps(questions)}],
        )
        raw = resp.content[0].text.strip()
        if "```" in raw:
            raw = raw.split("```")[1].lstrip("json").strip()
        start, end = raw.find("{"), raw.rfind("}") + 1
        answers = json.loads(raw[start:end])
    except Exception as e:
        print(f"    answer error: {e}")
        return 0

    filled = 0
    for q in questions:
        bid = q["botid"]
        ans = answers.get(str(bid), answers.get(bid))
        if ans is None:
            continue
        try:
            if q["kind"] == "radio":
                opts = q["options"]
                chosen = _best_option(ans, opts)
                idx = opts.index(chosen) if chosen in opts else 0
                el = page.locator(f'[data-bot-opt="{bid}:{idx}"]')
                if el.count():
                    try:
                        el.check(force=True)
                    except Exception:
                        rid = el.get_attribute("id")
                        if rid:
                            page.locator(f'label[for="{rid}"]').click()
                    filled += 1
            elif q["kind"] == "select":
                sel = page.locator(f'[data-bot-field="{bid}"]')
                if sel.count():
                    chosen = _best_option(ans, q["options"])
                    sel.select_option(label=chosen)
                    filled += 1
            else:  # text / textarea / number
                fld = page.locator(f'[data-bot-field="{bid}"]')
                if fld.count():
                    fld.fill(str(ans))
                    filled += 1
        except Exception:
            pass

    if filled:
        print(f"    Filled {filled} field(s) via Claude")
    return filled
