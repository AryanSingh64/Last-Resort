import httpx
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
     "Accept-Language": "en-US,en;q=0.9"}
for q in ["razorpay fake job scam", "infosys fake job scam", "tcs nextstep scam"]:
    u = "https://www.bing.com/search"
    try:
        r = httpx.get(u, params={"q": q, "format": "rss"}, headers=H, timeout=25, follow_redirects=True)
        print(f"\n== {q} -> {r.status_code} ct={r.headers.get('content-type','')[:30]} len={len(r.text)}")
        print(r.text[:600])
    except Exception as e:
        print("ERR", e)
