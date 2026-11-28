import httpx
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
     "Accept-Language": "en-US,en;q=0.9"}
tests = [
    ("ddg-lite", "https://lite.duckduckgo.com/lite/?q=razorpay+scam+fraud"),
    ("bing", "https://www.bing.com/search?q=razorpay+scam+fraud&setlang=en"),
    ("marginalia", "https://search.marginalia.nu/search?query=razorpay+scam"),
    ("mojeek", "https://www.mojeek.com/search?q=razorpay+scam+fraud"),
    ("startpage", "https://www.startpage.com/sp/search?query=razorpay+scam"),
    ("searx", "https://searx.be/search?q=razorpay+scam+fraud&format=json"),
]
with httpx.Client(headers=H, timeout=25, follow_redirects=True) as c:
    for name, u in tests:
        try:
            r = c.get(u)
            t = r.text.lower()
            print(f"{name:12} {r.status_code} len={len(r.text):7} scam={t.count('scam'):3} fraud={t.count('fraud'):3} razorpay={t.count('razorpay'):3} ct={r.headers.get('content-type','')[:24]}")
        except Exception as e:
            print(f"{name:12} ERR {type(e).__name__}: {str(e)[:60]}")
