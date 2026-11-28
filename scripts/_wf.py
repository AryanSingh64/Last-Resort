import httpx, json, re
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
     "Accept-Language": "en-IN,en;q=0.9"}

def get(url):
    r = httpx.get(url, headers=H, timeout=25, follow_redirects=True)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m: return None
    ap = json.loads(m.group(1))["props"]["pageProps"]["apolloState"]["data"]
    # map startup -> job refs
    comp = {}
    for k, v in ap.items():
        if k.startswith("StartupResult:"):
            for ref in v.get("highlightedJobListings", []):
                comp[ref["__ref"]] = v.get("name", "?")
    jobs = []
    for k, v in ap.items():
        if k.startswith("JobListingSearchResult:"):
            jobs.append((v.get("title"), comp.get(k, "?"), v.get("jobType"), v.get("slug")))
    return jobs

for slug in ["internship", "software-engineer", "data-analyst", "business-analyst"]:
    url = f"https://wellfound.com/role/l/{slug}/india"
    jobs = get(url)
    print(f"\n== {slug}: {0 if jobs is None else len(jobs)} jobs")
    if jobs:
        for t, c, jt, s in jobs[:8]:
            print(f"   [{jt}] {t} @ {c}")
