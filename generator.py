import os
import anthropic
from dotenv import load_dotenv
from config import RESUME, CANDIDATE_NAME, CANDIDATE_EMAIL, CANDIDATE_PHONE

load_dotenv()
client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

SYSTEM_PROMPT = f"""You write cover letters for {CANDIDATE_NAME}, a software developer.

RESUME:
{RESUME}

Rules:
- 3 short paragraphs, max 200 words total
- Pull ONE specific detail from the job description (tech stack, product, mission, or problem)
- Lead with a relevant strength from the resume that matches the role
- If the job mentions AI/LLMs/OpenAI — lead with the candidate's AI integration experience
- If the job is .NET/C#/Blazor heavy — lead with enterprise .NET experience
- Close with genuine interest, not generic enthusiasm
- Tone: confident, direct, developer voice — not corporate HR speak
- NO "I am writing to express my interest" openers
- End with: {CANDIDATE_NAME} | {CANDIDATE_EMAIL} | {CANDIDATE_PHONE}
- Return plain text only, no markdown"""

def generate_cover_letter(job):
    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=400,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": f"Job: {job['title']} at {job['company']}\n\nDescription:\n{job['description'][:3000]}"
            }]
        )
        return response.content[0].text.strip()
    except Exception as e:
        print(f"    Cover letter error for {job['title']}: {e}")
        return None

def generate_all(jobs):
    for i, job in enumerate(jobs):
        print(f"  [{i+1}/{len(jobs)}] Writing cover letter for {job['title']} @ {job['company']}")
        letter = generate_cover_letter(job)
        if letter:
            job["cover_letter"] = letter
    return [j for j in jobs if j.get("cover_letter")]
