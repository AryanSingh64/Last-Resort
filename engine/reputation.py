"""Company legitimacy: curated allow-list + ATS signal + optional online check.

The online check asks Bing once per company ("<company>" fake job OR scam OR
fraud) via its public RSS output, caches the verdict for 30 days, and flags a
company only when two or more results pair the company with a strong scam
phrase.  Known-good companies are never queried.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _resolve_cache_path() -> Path:
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return Path(tempfile.gettempdir()) / "reputation_cache.json"
    return DATA / "reputation_cache.json"


CACHE_PATH = _resolve_cache_path()

REPUTABLE_ATS = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters",
                 "recruitee", "breezy", "personio", "teamtailor", "pinpoint", "jazzhr"}

BIG_TECH = {
    "google", "alphabet", "microsoft", "amazon", "aws", "meta", "facebook", "apple",
    "netflix", "adobe", "salesforce", "oracle", "ibm", "intel", "nvidia", "cisco",
    "samsung", "qualcomm", "uber", "linkedin", "twitter", "x", "paypal", "stripe",
    "atlassian", "servicenow", "sap", "vmware", "dell", "hp", "accenture", "deloitte",
    "pwc", "kpmg", "ey", "mckinsey", "bcg", "bain", "goldman sachs", "jpmorgan",
    "morgan stanley", "visa", "mastercard", "flipkart", "swiggy", "zomato", "paytm",
    "phonepe", "razorpay", "cred", "meesho", "zepto", "groww", "nykaa", "ola",
    "infosys", "tcs", "wipro", "hcl", "hcltech", "tech mahindra", "cognizant",
    "capgemini", "ltimindtree", "mphasis", "persistent", "coforge", "zensar",
    "freshworks", "zoho", "postman", "browserstack", "inmobi", "sarvam", "krutrim",
}

STRONG_NEG = ["fake job", "job scam", "job fraud", "never paid", "asked for money",
              "asked me to pay", "cheated", "not a real company", "fake recruiter",
              "fake company", "scam company", "fraud company"]
SOFT_NEG = ["scam", "fraud", "beware"]

_loaded = False
_known: set[str] = set()
_domains: dict[str, str] = {}
_cache: dict[str, dict] = {}


def _norm(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"\b(private|pvt|limited|ltd|inc|llc|technologies|technology|solutions|"
               r"services|software|systems|labs|india|corp|corporation|company|co)\b", "", s)
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def _load() -> None:
    global _loaded, _known, _domains, _cache
    if _loaded:
        return
    _loaded = True
    try:
        d = json.load(open(DATA / "india_live_sources.json", encoding="utf-8"))
        for e in d.get("live_ats_boards", []):
            _known.add(_norm(e["company"]))
        for e in d.get("mass_recruiters", []):
            _known.add(_norm(e["company"]))
    except Exception:
        pass
    _known |= {_norm(x) for x in BIG_TECH}
    # name -> website from the merged registry
    try:
        for line in (DATA / "companies.ndjson").open(encoding="utf-8"):
            r = json.loads(line)
            nm, w = _norm(r.get("name")), r.get("website")
            if nm and w and nm not in _domains:
                _domains[nm] = w
    except Exception:
        pass
    if CACHE_PATH.exists():
        try:
            _cache = json.load(open(CACHE_PATH, encoding="utf-8"))
        except Exception:
            _cache = {}


def _save_cache() -> None:
    try:
        CACHE_PATH.write_text(json.dumps(_cache, indent=0), encoding="utf-8")
    except Exception:
        pass


def base_assess(company: str, text: str = "", ats: str | None = None,
                source: str | None = None) -> dict:
    _load()
    n = _norm(company)
    if not n:
        return {"status": "unverified", "reason": "no company name"}
    if n in _known:
        return {"status": "verified", "reason": "curated / known employer"}
    if ats in REPUTABLE_ATS:
        return {"status": "likely", "reason": f"listed on {ats}"}
    if source == "wellfound":
        return {"status": "likely", "reason": "listed on Wellfound (vetted startups)"}
    if n in _domains:
        return {"status": "likely", "reason": f"official site {_domains[n]}"}
    return {"status": "unverified", "reason": "no known domain"}


def domain_for(company: str) -> str | None:
    _load()
    return _domains.get(_norm(company))


def online_check(company: str, client: httpx.Client | None = None, ttl_days: int = 30) -> str:
    """Return 'clean' | 'flagged' | 'unknown' (cached).

    Only definitive verdicts are cached for the full TTL; transient failures are
    stored with ts=0 so the next scan retries them.
    """
    _load()
    key = _norm(company)
    if not key:
        return "unknown"
    rec = _cache.get(key)
    if rec and (time.time() - rec.get("ts", 0)) < ttl_days * 86400:
        return rec.get("verdict", "unknown")

    verdict = "unknown"
    own = client is None
    try:
        c = client or httpx.Client(follow_redirects=True)
        try:
            q = f'"{company}" fake job OR scam OR fraud'
            r = c.get("https://www.bing.com/search",
                      params={"q": q, "format": "rss", "count": "20"},
                      headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"},
                      timeout=5)
            if r.status_code == 200 and "<rss" in r.text:
                root = ET.fromstring(r.text)
                strong = 0
                for item in root.iter("item"):
                    blob = ((item.findtext("title") or "") + " "
                            + (item.findtext("description") or "")).lower()
                    if key.split()[0] not in blob:
                        continue
                    if any(p in blob for p in STRONG_NEG):
                        strong += 1
                if strong >= 2:
                    verdict = "flagged"
                elif strong == 0:
                    verdict = "clean"
                else:
                    verdict = "unknown"
        finally:
            if own:
                c.close()
    except Exception:
        verdict = "unknown"

    ts = time.time() if verdict in ("clean", "flagged") else 0
    _cache[key] = {"verdict": verdict, "ts": ts, "company": company}
    return verdict


def save() -> None:
    _save_cache()
