import httpx, json
H = {"User-Agent": "Mozilla/5.0"}
for name, u in [
    ("himalayas", "https://himalayas.app/jobs/api?limit=3"),
    ("remotive", "https://remotive.com/api/remote-jobs?limit=3"),
    ("arbeitnow", "https://www.arbeitnow.com/api/job-board-api"),
]:
    r = httpx.get(u, headers=H, timeout=25, follow_redirects=True)
    j = r.json()
    print("\n==", name, r.status_code, type(j).__name__)
    if isinstance(j, dict):
        print("keys:", list(j)[:10])
        arr = j.get("jobs") or j.get("data") or []
    else:
        arr = j
    if arr:
        print("item keys:", list(arr[0].keys())[:30])
        print({k: (str(arr[0][k])[:60] if not isinstance(arr[0][k], (list, dict)) else type(arr[0][k]).__name__) for k in list(arr[0])[:14]})
