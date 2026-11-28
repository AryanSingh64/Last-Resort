import httpx, re, html
c = httpx.Client(follow_redirects=True)
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
     "Accept-Language": "en-US,en;q=0.9"}
for q in ['"Sutherland" job scam', 'fake job offer registration fee company India', '"Innovative Tech Solutions" job scam']:
    r = c.get("https://www.bing.com/search", params={"q": q, "setlang": "en"}, headers=H, timeout=20)
    blocks = re.findall(r'<li class="b_algo".*?</li>', r.text, re.S)
    print(f"\n== {q}  status={r.status_code} blocks={len(blocks)}")
    for b in blocks[:6]:
        mt = re.search(r'<h2[^>]*>(.*?)</h2>', b, re.S)
        title = re.sub(r'<[^>]+>', '', mt.group(1)) if mt else ''
        title = html.unescape(title).strip()
        snippet = re.sub(r'<[^>]+>', ' ', b)
        snippet = html.unescape(re.sub(r'\s+', ' ', snippet))[:160]
        print("  -", title[:80])
        print("    ", snippet)
