import os
import json
import anthropic
from dotenv import load_dotenv
from config import RESUME, CANDIDATE_NAME

load_dotenv()
client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

SYSTEM_PROMPT = f"""You are a job-fit analyzer for a software developer named {CANDIDATE_NAME}.

CANDIDATE RESUME:
{RESUME}

Given a job title and description, return ONLY valid JSON (no markdown, no explanation):
{{
  "score": <1-10>,
  "reason": "<one sentence why>",
  "apply": <true if score >= 7 else false>,
  "hard_requirements_missing": ["<skill or cert explicitly required that candidate clearly lacks>"]
}}

Score based on:
- Skill match (.NET/C#/Blazor/JavaScript = high value)
- Experience level match (junior to mid-level, ~4 years)
- Remote work availability
- AI/OpenAI experience relevance
- Penalize if requiring 5+ years or very senior roles

For hard_requirements_missing: list ONLY things the job description EXPLICITLY requires (not just mentions)
that have zero evidence in the resume — e.g. "ServiceNow", "AIOps", "Salesforce", "SAP", "COBOL",
"10 years experience". Leave the list empty [] if nothing major is missing.
If hard_requirements_missing has 2+ items, set apply to false regardless of score."""

_TITLE_SKIP = ("senior", "lead", "principal", "staff", "director", "manager", "architect")

def score_job(job):
    title_lower = job.get("title", "").lower()
    if any(w in title_lower for w in _TITLE_SKIP):
        return 0, f"title contains seniority keyword: {job['title']}", False, []
    try:
        response = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=300,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": f"Title: {job['title']}\nCompany: {job['company']}\n\nDescription:\n{job['description'][:2500]}"
            }]
        )
        raw = response.content[0].text.strip()
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start >= 0 and end > start:
            raw = raw[start:end]
        result = json.loads(raw)
        missing = result.get("hard_requirements_missing", [])
        apply = result.get("apply", False)
        # Override apply if hard gaps found
        if len(missing) >= 2:
            apply = False
        return result.get("score", 0), result.get("reason", ""), apply, missing
    except Exception as e:
        print(f"    Score error for {job['title']}: {e}")
        return 0, "scoring failed", False, []

def score_jobs(jobs):
    scored = []
    for i, job in enumerate(jobs):
        score, reason, apply, missing = score_job(job)
        job["score"] = score
        job["score_reason"] = reason
        gap_note = f" | GAPS: {', '.join(missing)}" if missing else ""
        print(f"  [{i+1}/{len(jobs)}] {score}/10 — {job['title']} @ {job['company']}{gap_note}")
        if missing:
            print(f"    -> Skipping: explicitly requires {missing}")
        if apply:
            scored.append(job)
    return scored
