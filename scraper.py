import hashlib
from jobspy import scrape_jobs  # python-jobspy package
from config import SEARCH_TERMS, LOCATION, RESULTS_PER_SEARCH
from db import job_exists, save_job

def make_job_id(title, company, url):
    raw = f"{title}-{company}-{url}"
    return hashlib.md5(raw.encode()).hexdigest()

def scrape_all():
    all_jobs = []
    seen_ids = set()

    for term in SEARCH_TERMS:
        print(f"  Scraping: {term}")
        try:
            df = scrape_jobs(
                site_name=["linkedin", "indeed"],
                search_term=term,
                location=LOCATION,
                results_wanted=RESULTS_PER_SEARCH,
                hours_old=24,
                is_remote=True,
            )

            for _, row in df.iterrows():
                title = str(row.get("title", "")).strip()
                company = str(row.get("company", "")).strip()
                url = str(row.get("job_url", "")).strip()
                description = str(row.get("description", "")).strip()
                location = str(row.get("location", "Remote")).strip()
                source = str(row.get("site", "unknown")).strip()
                job_url_direct = str(row.get("job_url_direct", "")).strip()

                if not title or not company or not description:
                    continue

                # Skip jobs that redirect to external sites (not Indeed Easy Apply)
                if source == "indeed" and job_url_direct and job_url_direct != "nan" and "indeed.com" not in job_url_direct:
                    continue

                job_id = make_job_id(title, company, url)

                if job_id in seen_ids or job_exists(job_id):
                    continue

                seen_ids.add(job_id)
                all_jobs.append({
                    "job_id": job_id,
                    "title": title,
                    "company": company,
                    "location": location,
                    "url": url,
                    "source": source,
                    "description": description[:4000],
                })

        except Exception as e:
            print(f"  Error scraping '{term}': {e}")

    print(f"  Found {len(all_jobs)} new jobs")
    return all_jobs
