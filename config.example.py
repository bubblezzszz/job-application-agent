# Copy this file to config.py and fill in your own details.
# config.py is gitignored — your personal data never enters the repo.

SEARCH_TERMS = [
    "software engineer",
    "software developer",
    "full stack developer",
    "junior software engineer",
    "backend developer",
    "frontend developer",
    ".NET developer",
    "C# developer",
    "JavaScript developer",
    "AI application developer",
    "LLM developer",
    # Add terms matching your own stack — the scraper runs one search per term.
]

LOCATION = "Remote"
RESULTS_PER_SEARCH = 30
MIN_SCORE = 7            # minimum LLM fit score (1-10) required to apply
DAILY_APPLY_TARGET = 80  # max applications per day across all sites
APPLY_START_HOUR = 8     # 8am
APPLY_END_HOUR = 17      # 5pm

# Your full resume as plain text. The scorer uses it to judge job fit and
# the generator uses it to write tailored cover letters.
RESUME = """
Your Name
Software Developer | Your Specialties
Your City, ST | you@example.com | (555) 555-5555

SUMMARY
Two or three sentences about who you are as a developer.

TECHNICAL SKILLS
Languages & Frameworks: ...
Platforms & Tools: ...

EXPERIENCE

Job Title — Company | Location | Dates
- What you built and what it achieved
- ...

EDUCATION
Degree — School | Year
"""

CANDIDATE_NAME = "Your Name"
CANDIDATE_EMAIL = "you@example.com"
CANDIDATE_PHONE = "(555) 555-5555"
CANDIDATE_LOCATION = "Your City, ST"

# Default answers for common screening questions. Set these truthfully
# for yourself — they are submitted on real applications.
ANSWER_DEFAULTS = {
    "salary": "100000",             # expected/desired compensation
    "hourly_rate": "50",            # desired hourly rate
    "years_experience_default": "1",  # fallback for years-of-experience questions
    "work_authorized": "Yes",       # legally authorized to work in your country
    "needs_sponsorship": "No",      # require visa sponsorship
    "notice_period": "2 weeks",     # when you can start
}
