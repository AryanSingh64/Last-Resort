"""Source fetchers. Every function returns normalised job dicts:

    {source, company, title, location, url, posted, description, ats, board, job_type}
"""
from __future__ import annotations

import asyncio
import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def strip_html(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(s)
    s = _TAG.sub(" ", s)
    return _WS.sub(" ", s).strip()


def _s(v) -> str:
    return v if isinstance(v, str) else ("" if v is None else str(v))


def _job(source, company, title, location="", url="", posted="", description="",
         ats=None, board="", job_type="") -> dict:
    return {
        "source": source, "company": _s(company).strip(), "title": _s(title).strip(),
        "location": _s(location).strip(), "url": _s(url), "posted": _s(posted),
        "description": _s(description)[:8000], "ats": ats, "board": board,
        "job_type": _s(job_type),
    }


# --------------------------------------------------------------------------- ATS
async def fetch_ats(client: httpx.AsyncClient, e: dict) -> list[dict]:
    ats = (e.get("ats") or "").lower()
    board = e.get("board") or ""
    company = e.get("company") or e.get("name") or ""
    out: list[dict] = []
    try:
        if ats == "greenhouse":
            r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true", timeout=12)
            if r.status_code == 200:
                for j in r.json().get("jobs", []):
                    out.append(_job("greenhouse", company, j.get("title"),
                                    (j.get("location") or {}).get("name"), j.get("absolute_url"),
                                    j.get("updated_at"), strip_html(j.get("content")), ats, board))
        elif ats == "lever":
            r = await client.get(f"https://api.lever.co/v0/postings/{board}?mode=json", timeout=30)
            if r.status_code == 200:
                for j in r.json():
                    out.append(_job("lever", company, j.get("text"),
                                    (j.get("categories") or {}).get("location"), j.get("hostedUrl"),
                                    j.get("createdAt"), j.get("descriptionPlain") or "", ats, board,
                                    (j.get("categories") or {}).get("commitment", "")))
        elif ats == "ashby":
            r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}", timeout=30)
            if r.status_code == 200:
                for j in r.json().get("jobs", []):
                    out.append(_job("ashby", company, j.get("title"), j.get("location"),
                                    j.get("jobUrl"), j.get("publishedAt"),
                                    j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")),
                                    ats, board, j.get("employmentType", "")))
        elif ats == "workable":
            r = await client.get(f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true", timeout=30)
            if r.status_code == 200:
                for j in r.json().get("jobs", []):
                    loc = ", ".join(x for x in [(j.get("city") or ""), (j.get("country") or "")] if x)
                    out.append(_job("workable", company, j.get("title"), loc,
                                    j.get("url") or j.get("shortlink"), j.get("published_on"),
                                    strip_html(j.get("description")), ats, board))
        elif ats == "smartrecruiters":
            r = await client.get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings?limit=100", timeout=30)
            if r.status_code == 200:
                for j in r.json().get("content", []):
                    loc = j.get("location") or {}
                    locs = ", ".join(x for x in [loc.get("city"), loc.get("country")] if x)
                    out.append(_job("smartrecruiters", company, j.get("name"), locs,
                                    f"https://jobs.smartrecruiters.com/{board}/{j.get('id')}",
                                    j.get("releasedDate"), "", ats, board, j.get("typeOfEmployment", "")))
        elif ats == "recruitee":
            r = await client.get(f"https://{board}.recruitee.com/api/offers/", timeout=30)
            if r.status_code == 200:
                for j in r.json().get("offers", []):
                    out.append(_job("recruitee", company, j.get("title"), j.get("city"),
                                    j.get("careers_url") or j.get("url"), j.get("published_at"),
                                    strip_html(j.get("description")), ats, board,
                                    j.get("employment_type_code", "")))
        elif ats == "breezy":
            r = await client.get(f"https://{board}.breezy.hr/json", timeout=30)
            if r.status_code == 200:
                for j in r.json():
                    out.append(_job("breezy", company, j.get("name"),
                                    (j.get("location") or {}).get("name"), j.get("url"),
                                    j.get("published_date"), strip_html(j.get("description")), ats, board,
                                    (j.get("type") or {}).get("name", "")))
    except Exception:
        pass
    return out


# ----------------------------------------------------------------------- Wellfound
WELLFOUND_ROLES = [
    "software-engineer", "data-analyst", "data-scientist", "business-analyst",
    "product-manager", "frontend-engineer", "backend-engineer", "full-stack-engineer",
    "machine-learning-engineer", "marketing", "operations", "designer",
]

_WF_NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _wellfound_parse(text: str) -> list[dict]:
    m = _WF_NEXT.search(text)
    if not m:
        return []
    try:
        ap = json.loads(m.group(1))["props"]["pageProps"]["apolloState"]["data"]
    except Exception:
        return []
    comp = {}
    for k, v in ap.items():
        if k.startswith("StartupResult:"):
            for ref in v.get("highlightedJobListings", []) or []:
                comp[ref.get("__ref")] = {
                    "name": v.get("name", ""),
                    "slug": v.get("slug", ""),
                    "concept": v.get("highConcept", ""),
                    "size": v.get("companySize", ""),
                }
    out = []
    for k, v in ap.items():
        if not k.startswith("JobListingSearchResult:"):
            continue
        title = v.get("title")
        cinfo = comp.get(k) or {}
        company = cinfo.get("name", "")
        if not title or not company:
            continue
        locs = v.get("locationNames") or []
        loc = ", ".join(dict.fromkeys(locs)) if locs else ("Remote" if v.get("remote") else "India")
        jid = v.get("id")
        slug = v.get("slug")
        if jid and slug:
            job_url = f"https://wellfound.com/jobs/{jid}-{slug}"
        elif cinfo.get("slug"):
            job_url = f"https://wellfound.com/company/{cinfo['slug']}/jobs"
        else:
            job_url = f"https://wellfound.com/jobs/{jid or slug}"
        desc = v.get("description") or ""
        meta_parts = [p for p in [cinfo.get("concept"), f"Size: {cinfo['size']}" if cinfo.get("size") else ""] if p]
        if meta_parts:
            prefix = " | ".join(meta_parts)
            desc = f"{prefix}\n\n{desc}" if desc else prefix
        out.append(_job("wellfound", company, title, loc,
                        job_url,
                        str(v.get("liveStartAt") or ""), desc,
                        "wellfound", "", v.get("jobType", "")))
    return out


async def fetch_wellfound(client: httpx.AsyncClient, roles: list[str] | None = None) -> list[dict]:
    async def one_role(slug: str) -> list[dict]:
        try:
            r = await client.get(
                f"https://wellfound.com/role/l/{slug}/india",
                headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9"},
                timeout=12,
            )
            if r.status_code == 200:
                return _wellfound_parse(r.text)
        except Exception:
            pass
        return []

    pages = await asyncio.gather(*[one_role(s) for s in (roles or WELLFOUND_ROLES)], return_exceptions=True)
    out: list[dict] = []
    for p in pages:
        if isinstance(p, list):
            out.extend(p)
    return out


# ------------------------------------------------------------------- aggregators
async def fetch_remotive(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://remotive.com/api/remote-jobs?limit=300", timeout=30)
        if r.status_code == 200:
            for j in r.json().get("jobs", []):
                out.append(_job("remotive", j.get("company_name"), j.get("title"),
                                j.get("candidate_required_location"), j.get("url"),
                                j.get("publication_date"), strip_html(j.get("description")),
                                "remotive", "", j.get("job_type", "")))
    except Exception:
        pass
    return out


async def fetch_arbeitnow(client: httpx.AsyncClient, pages: int = 2) -> list[dict]:
    out = []
    for p in range(1, pages + 1):
        try:
            r = await client.get(f"https://www.arbeitnow.com/api/job-board-api?page={p}", timeout=30)
            if r.status_code != 200:
                break
            data = r.json().get("data", [])
            if not data:
                break
            for j in data:
                out.append(_job("arbeitnow", j.get("company_name"), j.get("title"),
                                j.get("location"), j.get("url"), j.get("created_at"),
                                strip_html(j.get("description")), "arbeitnow", "",
                                ",".join(j.get("job_types") or [])))
        except Exception:
            break
    return out


async def fetch_himalayas(client: httpx.AsyncClient, pages: int = 2) -> list[dict]:
    out = []
    offset = 0
    for _ in range(pages):
        try:
            r = await client.get(f"https://himalayas.app/jobs/api?limit=100&offset={offset}", timeout=30)
            if r.status_code != 200:
                break
            js = r.json().get("jobs", [])
            if not js:
                break
            for j in js:
                locs = j.get("locationRestrictions") or []
                loc = ", ".join(locs) if isinstance(locs, list) and locs else "Remote"
                out.append(_job("himalayas", j.get("companyName"), j.get("title"), loc,
                                j.get("applicationLink") or j.get("guid"), j.get("pubDate"),
                                strip_html(j.get("description")), "himalayas", "",
                                j.get("employmentType", "")))
            offset += 100
        except Exception:
            break
    return out


# ------------------------------------------------------- Indian boards (best-effort)
async def fetch_instahyre(client: httpx.AsyncClient) -> list[dict]:
    try:
        r = await client.get("https://www.instahyre.com/api/v1/opportunity/",
                             params={"format": "json", "page": 1, "min_experience": 0,
                                     "max_experience": 3},
                             headers={"User-Agent": UA, "Referer": "https://www.instahyre.com/jobs/",
                                      "X-Requested-With": "XMLHttpRequest"}, timeout=30)
        if r.status_code != 200:
            return []
        objs = r.json().get("objects", r.json().get("results", []))
        out = []
        for o in objs:
            out.append(_job("instahyre", (o.get("company") or {}).get("name") or o.get("company_name"),
                            o.get("designation") or o.get("title"),
                            ", ".join(o.get("locations") or []) if isinstance(o.get("locations"), list) else o.get("location", ""),
                            f"https://www.instahyre.com/jobs/{o.get('id')}/", o.get("created_at", ""),
                            o.get("description", ""), "instahyre", ""))
        return out
    except Exception:
        return []


async def fetch_remoteok(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://remoteok.com/api", timeout=30)
        if r.status_code == 200:
            data = r.json()
            for j in data if isinstance(data, list) else []:
                if not isinstance(j, dict) or not j.get("position"):
                    continue
                tags = " ".join(j.get("tags") or [])
                desc = strip_html(j.get("description"))
                if tags:
                    desc = f"[{tags}] {desc}"
                out.append(_job("remoteok", j.get("company"), j.get("position"),
                                j.get("location") or "Remote",
                                j.get("apply_url") or j.get("url"),
                                j.get("date"), desc, "remoteok", ""))
    except Exception:
        pass
    return out


async def fetch_jobicy(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://jobicy.com/api/v2/remote-jobs?count=100", timeout=30)
        if r.status_code == 200:
            for j in r.json().get("jobs", []):
                jt = " ".join(j.get("jobType") or []) if isinstance(j.get("jobType"), list) else _s(j.get("jobType"))
                if j.get("jobLevel"):
                    jt = f"{jt} {j.get('jobLevel')}".strip()
                out.append(_job("jobicy", j.get("companyName"), j.get("jobTitle"),
                                j.get("jobGeo") or "Remote", j.get("url"),
                                j.get("pubDate"),
                                strip_html(j.get("jobDescription") or j.get("jobExcerpt")),
                                "jobicy", "", jt))
    except Exception:
        pass
    return out


async def fetch_weworkremotely(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://weworkremotely.com/remote-jobs.rss", timeout=30)
        if r.status_code == 200 and "<rss" in r.text:
            root = ET.fromstring(r.text)
            for item in root.iter("item"):
                raw_title = (item.findtext("title") or "").strip()
                if ": " in raw_title:
                    company, title = raw_title.split(": ", 1)
                else:
                    company, title = "", raw_title
                region = (item.findtext("region") or "").strip()
                country = (item.findtext("country") or "").strip()
                loc = ", ".join(x for x in [region, country] if x) or "Remote"
                skills = (item.findtext("skills") or "").strip()
                desc = strip_html(item.findtext("description"))
                if skills:
                    desc = f"[{skills}] {desc}"
                out.append(_job("weworkremotely", company, title, loc,
                                item.findtext("link") or "",
                                item.findtext("pubDate") or "",
                                desc, "weworkremotely", "",
                                item.findtext("type") or ""))
    except Exception:
        pass
    return out


async def fetch_workingnomads(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://www.workingnomads.com/api/exposed_jobs/", timeout=30)
        if r.status_code == 200:
            for j in r.json()[:250]:
                tags = _s(j.get("tags"))
                desc = strip_html(j.get("description"))
                if tags:
                    desc = f"[{tags}] {desc}"
                out.append(_job("workingnomads", j.get("company_name"), j.get("title"),
                                j.get("location") or "Remote", j.get("url"),
                                j.get("pub_date"), desc, "workingnomads", "",
                                j.get("category_name") or ""))
    except Exception:
        pass
    return out


async def fetch_simplify(client: httpx.AsyncClient) -> list[dict]:
    """Fetch active tech internships & new-grad roles from SimplifyJobs in parallel."""
    urls = [
        ("internship", "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json"),
        ("newgrad", "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"),
    ]

    async def one_feed(kind: str, url: str) -> list[dict]:
        res: list[dict] = []
        try:
            r = await client.get(url, timeout=15)
            if r.status_code != 200:
                return res
            rows = r.json()
            if not isinstance(rows, list):
                return res
            active = [x for x in rows if x.get("active") and x.get("is_visible", True)]
            active.sort(key=lambda x: x.get("date_posted") or 0, reverse=True)
            for x in active[:200]:
                locs = x.get("locations") or []
                loc = ", ".join(locs[:3]) if isinstance(locs, list) and locs else "Remote"
                ts = x.get("date_posted")
                posted = ""
                if isinstance(ts, (int, float)) and ts > 0:
                    posted = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                cat = _s(x.get("category"))
                spon = _s(x.get("sponsorship"))
                desc = f"Category: {cat}. Sponsorship: {spon}.".strip()
                jt = "Internship" if kind == "internship" else "New Grad"
                res.append(_job("simplify", x.get("company_name"), x.get("title"),
                                loc, x.get("url"), posted, desc, "simplify", "", jt))
        except Exception:
            pass
        return res

    batches = await asyncio.gather(*[one_feed(k, u) for k, u in urls], return_exceptions=True)
    out: list[dict] = []
    seen_ids = set()
    for batch in batches:
        if not isinstance(batch, list):
            continue
        for j in batch:
            key = j.get("url") or (j.get("company", "") + "|" + j.get("title", ""))
            if key in seen_ids:
                continue
            seen_ids.add(key)
            out.append(j)
    return out


_OFFCAMPUS_SKIP_RE = re.compile(
    r"\b(recruitment|off[\s-]?campus|walk[\s-]?in|hiring|careers?|internship|apprentice|"
    r"turbo|nqt|drive|jobs?|202[4-8])\b", re.I,
)
_OFFCAMPUS_CO_SPLIT = re.compile(
    r"\s+(?:turbo|nqt|recruitment|off[\s-]?campus|walk[\s-]?in|hiring|careers?|drive|internship|jobs?|for\s+freshers)\b",
    re.I,
)
_INDIA_CITY_RE = re.compile(
    r"\b(bengaluru|bangalore|hyderabad|pune|chennai|mumbai|delhi|noida|gurgaon|gurugram|kolkata|ahmedabad|kochi|india)\b",
    re.I,
)


def _parse_wp_offcampus(source_name: str, posts: list[dict]) -> list[dict]:
    out: list[dict] = []
    for p in posts:
        raw_title = strip_html((p.get("title") or {}).get("rendered") or "")
        if not raw_title or not _OFFCAMPUS_SKIP_RE.search(raw_title):
            continue
        m_co = _OFFCAMPUS_CO_SPLIT.search(raw_title)
        company = raw_title[:m_co.start()].strip(" -–:|") if m_co else ""
        if not company or len(company) > 55 or len(company.split()) > 6:
            continue
        desc = strip_html((p.get("content") or {}).get("rendered") or (p.get("excerpt") or {}).get("rendered") or "")
        m_city = _INDIA_CITY_RE.search(raw_title) or _INDIA_CITY_RE.search(desc[:600])
        loc = f"{m_city.group(1).title()}, India" if m_city else "India"
        out.append(_job(
            source_name, company, raw_title, loc,
            p.get("link") or "", p.get("date") or "", desc,
            source_name, "", "Fresher / Off-Campus",
        ))
    return out


async def fetch_offcampus_mass(client: httpx.AsyncClient) -> list[dict]:
    """Fetch Indian off-campus & mass-hiring drives in parallel."""
    feeds = [
        ("offcampusjobs4u", "https://offcampusjobs4u.com/wp-json/wp/v2/posts?per_page=35"),
        ("freshersnow", "https://www.freshersnow.com/wp-json/wp/v2/posts?per_page=35"),
        ("freshersvoice", "https://www.freshersvoice.com/wp-json/wp/v2/posts?per_page=35"),
    ]

    async def one(src: str, url: str) -> list[dict]:
        try:
            r = await client.get(url, timeout=12)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    return _parse_wp_offcampus(src, data)
        except Exception:
            pass
        return []

    batches = await asyncio.gather(*[one(s, u) for s, u in feeds], return_exceptions=True)
    out: list[dict] = []
    for b in batches:
        if isinstance(b, list):
            out.extend(b)
    return out


async def fetch_cutshort(client: httpx.AsyncClient) -> list[dict]:
    try:
        r = await client.post("https://cutshort.io/api/web/jobs/search",
                              json={"data": {"title": "software engineer", "skills": [],
                                             "locations": ["Bangalore", "Hyderabad", "Mumbai", "Delhi", "Pune", "Chennai", "Remote"],
                                             "experience": {"min": 0, "max": 3}, "equity": False},
                                    "page": 1, "limit": 40},
                              headers={"User-Agent": UA, "Referer": "https://cutshort.io/jobs",
                                       "Origin": "https://cutshort.io", "Accept": "application/json"},
                              timeout=30)
        if r.status_code != 200:
            return []
        js = r.json()
        jobs = js.get("data", js.get("jobs", [])) if isinstance(js, dict) else js
        out = []
        for j in jobs if isinstance(jobs, list) else []:
            out.append(_job("cutshort", j.get("company", {}).get("name") if isinstance(j.get("company"), dict) else j.get("company_name"),
                            j.get("title"), j.get("location"), j.get("url"), j.get("created_at", ""),
                            j.get("description", ""), "cutshort", ""))
        return out
    except Exception:
        return []


async def fetch_remoteok(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://remoteok.com/api", timeout=30)
        if r.status_code == 200:
            data = r.json()
            for j in data if isinstance(data, list) else []:
                if not isinstance(j, dict) or not j.get("position"):
                    continue
                tags = " ".join(j.get("tags") or [])
                desc = strip_html(j.get("description"))
                if tags:
                    desc = f"[{tags}] {desc}"
                out.append(_job("remoteok", j.get("company"), j.get("position"),
                                j.get("location") or "Remote",
                                j.get("apply_url") or j.get("url"),
                                j.get("date"), desc, "remoteok", ""))
    except Exception:
        pass
    return out


async def fetch_jobicy(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://jobicy.com/api/v2/remote-jobs?count=100", timeout=30)
        if r.status_code == 200:
            for j in r.json().get("jobs", []):
                jt = " ".join(j.get("jobType") or []) if isinstance(j.get("jobType"), list) else _s(j.get("jobType"))
                if j.get("jobLevel"):
                    jt = f"{jt} {j.get('jobLevel')}".strip()
                out.append(_job("jobicy", j.get("companyName"), j.get("jobTitle"),
                                j.get("jobGeo") or "Remote", j.get("url"),
                                j.get("pubDate"),
                                strip_html(j.get("jobDescription") or j.get("jobExcerpt")),
                                "jobicy", "", jt))
    except Exception:
        pass
    return out


async def fetch_weworkremotely(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://weworkremotely.com/remote-jobs.rss", timeout=30)
        if r.status_code == 200 and "<rss" in r.text:
            root = ET.fromstring(r.text)
            for item in root.iter("item"):
                raw_title = (item.findtext("title") or "").strip()
                if ": " in raw_title:
                    company, title = raw_title.split(": ", 1)
                else:
                    company, title = "", raw_title
                region = (item.findtext("region") or "").strip()
                country = (item.findtext("country") or "").strip()
                loc = ", ".join(x for x in [region, country] if x) or "Remote"
                skills = (item.findtext("skills") or "").strip()
                desc = strip_html(item.findtext("description"))
                if skills:
                    desc = f"[{skills}] {desc}"
                out.append(_job("weworkremotely", company, title, loc,
                                item.findtext("link") or "",
                                item.findtext("pubDate") or "",
                                desc, "weworkremotely", "",
                                item.findtext("type") or ""))
    except Exception:
        pass
    return out


async def fetch_workingnomads(client: httpx.AsyncClient) -> list[dict]:
    out = []
    try:
        r = await client.get("https://www.workingnomads.com/api/exposed_jobs/", timeout=30)
        if r.status_code == 200:
            for j in r.json()[:250]:
                tags = _s(j.get("tags"))
                desc = strip_html(j.get("description"))
                if tags:
                    desc = f"[{tags}] {desc}"
                out.append(_job("workingnomads", j.get("company_name"), j.get("title"),
                                j.get("location") or "Remote", j.get("url"),
                                j.get("pub_date"), desc, "workingnomads", "",
                                j.get("category_name") or ""))
    except Exception:
        pass
    return out


async def fetch_simplify(client: httpx.AsyncClient) -> list[dict]:
    """Fetch active tech internships & new-grad roles from SimplifyJobs in parallel."""
    urls = [
        ("internship", "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json"),
        ("newgrad", "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"),
    ]

    async def one_feed(kind: str, url: str) -> list[dict]:
        res: list[dict] = []
        try:
            r = await client.get(url, timeout=15)
            if r.status_code != 200:
                return res
            rows = r.json()
            if not isinstance(rows, list):
                return res
            active = [x for x in rows if x.get("active") and x.get("is_visible", True)]
            active.sort(key=lambda x: x.get("date_posted") or 0, reverse=True)
            for x in active[:200]:
                locs = x.get("locations") or []
                loc = ", ".join(locs[:3]) if isinstance(locs, list) and locs else "Remote"
                ts = x.get("date_posted")
                posted = ""
                if isinstance(ts, (int, float)) and ts > 0:
                    posted = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                cat = _s(x.get("category"))
                spon = _s(x.get("sponsorship"))
                desc = f"Category: {cat}. Sponsorship: {spon}.".strip()
                jt = "Internship" if kind == "internship" else "New Grad"
                res.append(_job("simplify", x.get("company_name"), x.get("title"),
                                loc, x.get("url"), posted, desc, "simplify", "", jt))
        except Exception:
            pass
        return res

    batches = await asyncio.gather(*[one_feed(k, u) for k, u in urls], return_exceptions=True)
    out: list[dict] = []
    seen_ids = set()
    for batch in batches:
        if not isinstance(batch, list):
            continue
        for j in batch:
            key = j.get("url") or (j.get("company", "") + "|" + j.get("title", ""))
            if key in seen_ids:
                continue
            seen_ids.add(key)
            out.append(j)
    return out


_OFFCAMPUS_SKIP_RE = re.compile(
    r"\b(recruitment|off[\s-]?campus|walk[\s-]?in|hiring|careers?|internship|apprentice|"
    r"turbo|nqt|drive|jobs?|202[4-8])\b", re.I,
)
_OFFCAMPUS_CO_SPLIT = re.compile(
    r"\s+(?:turbo|nqt|recruitment|off[\s-]?campus|walk[\s-]?in|hiring|careers?|drive|internship|jobs?|for\s+freshers)\b",
    re.I,
)
_INDIA_CITY_RE = re.compile(
    r"\b(bengaluru|bangalore|hyderabad|pune|chennai|mumbai|delhi|noida|gurgaon|gurugram|kolkata|ahmedabad|kochi|india)\b",
    re.I,
)


def _parse_wp_offcampus(source_name: str, posts: list[dict]) -> list[dict]:
    out: list[dict] = []
    for p in posts:
        raw_title = strip_html((p.get("title") or {}).get("rendered") or "")
        if not raw_title or not _OFFCAMPUS_SKIP_RE.search(raw_title):
            continue
        m_co = _OFFCAMPUS_CO_SPLIT.search(raw_title)
        company = raw_title[:m_co.start()].strip(" -–:|") if m_co else ""
        if not company or len(company) > 55 or len(company.split()) > 6:
            continue
        desc = strip_html((p.get("content") or {}).get("rendered") or (p.get("excerpt") or {}).get("rendered") or "")
        m_city = _INDIA_CITY_RE.search(raw_title) or _INDIA_CITY_RE.search(desc[:600])
        loc = f"{m_city.group(1).title()}, India" if m_city else "India"
        out.append(_job(
            source_name, company, raw_title, loc,
            p.get("link") or "", p.get("date") or "", desc,
            source_name, "", "Fresher / Off-Campus",
        ))
    return out


async def fetch_offcampus_mass(client: httpx.AsyncClient) -> list[dict]:
    """Fetch Indian off-campus & mass-hiring drives in parallel."""
    feeds = [
        ("offcampusjobs4u", "https://offcampusjobs4u.com/wp-json/wp/v2/posts?per_page=35"),
        ("freshersnow", "https://www.freshersnow.com/wp-json/wp/v2/posts?per_page=35"),
        ("freshersvoice", "https://www.freshersvoice.com/wp-json/wp/v2/posts?per_page=35"),
    ]

    async def one(src: str, url: str) -> list[dict]:
        try:
            r = await client.get(url, timeout=12)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    return _parse_wp_offcampus(src, data)
        except Exception:
            pass
        return []

    batches = await asyncio.gather(*[one(s, u) for s, u in feeds], return_exceptions=True)
    out: list[dict] = []
    for b in batches:
        if isinstance(b, list):
            out.extend(b)
    return out
