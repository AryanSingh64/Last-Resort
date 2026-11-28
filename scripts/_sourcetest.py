import httpx
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
tests = [
    ("wellfound", "GET", "https://wellfound.com/role/l/software-engineer/india", None),
    ("instahyre", "GET", "https://www.instahyre.com/api/v1/opportunity/?format=json&page=1&min_experience=0&max_experience=3", None),
    ("cutshort", "POST", "https://cutshort.io/api/web/jobs/search", {"data": {"title": "software engineer", "skills": [], "locations": ["Bangalore", "Remote"], "experience": {"min": 0, "max": 3}, "equity": False}, "page": 1, "limit": 20}),
    ("ddg", "GET", "https://html.duckduckgo.com/html/?q=razorpay+scam+fraud", None),
    ("remotive", "GET", "https://remotive.com/api/remote-jobs?search=intern&limit=5", None),
    ("arbeitnow", "GET", "https://www.arbeitnow.com/api/job-board-api", None),
    ("himalayas", "GET", "https://himalayas.app/jobs/api?limit=5", None),
]
with httpx.Client(headers=H, timeout=25, follow_redirects=True) as c:
    for name, m, u, body in tests:
        try:
            r = c.post(u, json=body) if m == "POST" else c.get(u)
            ct = r.headers.get("content-type", "")[:30]
            extra = ""
            if name == "wellfound": extra = "NEXT_DATA" if "__NEXT_DATA__" in r.text else "no-nextdata"
            elif name in ("remotive", "arbeitnow", "himalayas"):
                try:
                    j = r.json()
                    if isinstance(j, dict): extra = f"keys={list(j)[:4]}"
                    elif isinstance(j, list): extra = f"list={len(j)}"
                except Exception: extra = "nonjson"
            elif name == "instahyre":
                try: extra = f"count={len(r.json().get('objects', r.json().get('results', [])))}"
                except Exception: extra = "nonjson"
            elif name == "cutshort":
                try: extra = f"keys={list(r.json())[:4]}"
                except Exception: extra = "nonjson"
            elif name == "ddg": extra = f"len={len(r.text)} scam_hits={r.text.lower().count('scam')}"
            print(f"{name:12} {r.status_code} {ct:30} {extra}")
        except Exception as e:
            print(f"{name:12} ERR {type(e).__name__}: {str(e)[:60]}")
