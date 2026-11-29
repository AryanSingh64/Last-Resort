"""Scan orchestration: fetch -> fresher classify -> filters -> reputation -> ATS score.

One `run_scan` call powers both manual scans and the 15-minute background watch.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import ats_matcher, fetchers, reputation
from .fresher import classify, scam_signals

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

INDIA_PLACE_HINTS = (
    "india", "bangalore", "bengaluru", "mumbai", "hyderabad", "pune",
    "chennai", "delhi", "gurgaon", "gurugram", "noida", "kolkata",
    "ahmedabad", "kochi", "coimbatore", "trivandrum", "thiruvananthapuram",
    "jaipur", "indore", "chandigarh", "bhubaneswar", "vizag", "visakhapatnam",
    "mysore", "mysuru", "nagpur", "surat", "vadodara", "goa", "dehradun",
)

REMOTE_HINTS = (
    "remote", "anywhere", "worldwide", "global", "work from home", "wfh",
    "distributed", "apac",
)

REMOTE_ONLY_SOURCES = {
    "remotive", "himalayas", "remoteok", "jobicy", "weworkremotely", "workingnomads",
}

SOURCE_LABELS = {
    "ats_india": "1. India ATS Boards (Greenhouse/Lever/Ashby/Workable)",
    "offcampus_mass": "2. Off-Campus & Mass Hirings (OffCampusJobs4u, FreshersNow, FreshersVoice)",
    "wellfound": "3. Wellfound (Startups)",
    "simplify": "4. SimplifyJobs (Internships & New Grad)",
    "remotive": "5. Remotive",
    "arbeitnow": "6. Arbeitnow",
    "himalayas": "7. Himalayas",
    "remoteok": "8. RemoteOK",
    "jobicy": "9. Jobicy",
    "weworkremotely": "10. WeWorkRemotely",
    "workingnomads": "11. Working Nomads",
}

ALL_SOURCES = tuple(SOURCE_LABELS)

ROLE_TAG_KEYWORDS = {
    "software": ["software", "sde", "developer", "engineer", "programmer", "swe"],
    "web": ["web", "frontend", "front-end", "react", "next.js", "nextjs", "angular", "vue", "html", "css", "javascript", "typescript"],
    "backend": ["backend", "back-end", "node", "django", "fastapi", "flask", "spring", "java", "golang", "api"],
    "fullstack": ["full stack", "full-stack", "fullstack", "mern", "mean"],
    "genai": ["gen ai", "genai", "generative ai", "llm", "rag", "langchain", "openai", "prompt", "agentic"],
    "aiml": ["ai", "ml", "machine learning", "deep learning", "nlp", "computer vision", "pytorch", "tensorflow"],
    "data": ["data analyst", "data scientist", "data engineer", "analytics", "sql", "power bi", "tableau"],
    "devops": ["devops", "cloud", "aws", "azure", "gcp", "docker", "kubernetes", "ci/cd", "sre"],
    "mobile": ["android", "ios", "flutter", "react native", "kotlin", "swift", "mobile"],
    "design": ["ui/ux", "ui ux", "product designer", "figma", "ux designer"],
}

ALL_LOCATION_MODES = ("india_onsite", "india_remote", "outside_remote", "outside_onsite")


def _load_india_boards() -> list[dict]:
    try:
        d = json.load(open(DATA / "india_live_sources.json", encoding="utf-8"))
        return [{"company": e["company"], "ats": e["ats"], "board": e.get("board", "")}
                for e in d.get("live_ats_boards", []) if e.get("ats") and e.get("board")]
    except Exception:
        return []


def _norm_text(s: str) -> str:
    return " ".join((s or "").lower().split())


def classify_location_bucket(j: dict) -> str:
    loc = (j.get("location") or "").lower()
    title = (j.get("title") or "").lower()
    jt = (j.get("job_type") or "").lower()
    src = (j.get("source") or "").lower()
    ats = (j.get("ats") or "").lower()

    is_india = any(h in loc for h in INDIA_PLACE_HINTS) or (
        not loc and src in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "breezy")
    )
    is_remote = (
        any(h in loc for h in REMOTE_HINTS)
        or "remote" in title
        or "remote" in jt
        or (src in REMOTE_ONLY_SOURCES and "onsite" not in loc and "on-site" not in loc)
    )
    if is_india and is_remote:
        return "india_remote"
    if is_india and not is_remote:
        return "india_onsite"
    if not is_india and is_remote:
        return "outside_remote"
    return "outside_onsite"


def _location_ok(j: dict, location_modes: set[str], location_text: str | None) -> bool:
    bucket = classify_location_bucket(j)
    if location_modes and bucket not in location_modes:
        return False
    if location_text:
        loc = (j.get("location") or "").lower()
        tokens = [t.strip().lower() for t in re.split(r"[,;]+", location_text) if t.strip()]
        if tokens and not any(t in loc for t in tokens):
            return False
    return True


def _query_ok(j: dict, query: str, role_tags: list[str]) -> bool:
    terms: list[str] = []
    if query:
        terms.extend([t.strip().lower() for t in re.split(r"[,;]+", query) if t.strip()])
    for tag in role_tags:
        terms.extend(ROLE_TAG_KEYWORDS.get(tag, []))

    if not terms:
        return True

    haystack = (
        f"{j.get('title', '')} {j.get('company', '')} "
        f"{j.get('job_type', '')} {j.get('description', '')[:3000]}"
    ).lower()

    for term in terms:
        if len(term) <= 3:
            if re.search(rf"\b{re.escape(term)}\b", haystack):
                return True
        elif term in haystack:
            return True
        elif " " in term:
            words = [w for w in term.split() if w]
            if words and all(re.search(rf"\b{re.escape(w)}\b", haystack) for w in words):
                return True
    return False


async def _fetch_group(client: httpx.AsyncClient, group: str, sem: asyncio.Semaphore,
                       progress) -> list[dict]:
    out: list[dict] = []
    if group == "ats_india":
        boards = _load_india_boards()
        progress(f"Fetching {len(boards)} India ATS boards...", 5)

        async def one(e):
            async with sem:
                return await fetchers.fetch_ats(client, e)

        results = await asyncio.gather(*[one(e) for e in boards], return_exceptions=True)
        for r in results:
            if isinstance(r, list):
                out.extend(r)
    elif group == "offcampus_mass":
        progress("Fetching Off-Campus & Mass Hirings (OffCampusJobs4u, FreshersNow, FreshersVoice)...", 5)
        out.extend(await fetchers.fetch_offcampus_mass(client))
    elif group == "wellfound":
        progress("Fetching Wellfound role pages...", 5)
        out.extend(await fetchers.fetch_wellfound(client))
    elif group == "simplify":
        progress("Fetching SimplifyJobs (Internships & New Grad)...", 5)
        out.extend(await fetchers.fetch_simplify(client))
    elif group == "remotive":
        progress("Fetching Remotive...", 5)
        out.extend(await fetchers.fetch_remotive(client))
    elif group == "arbeitnow":
        progress("Fetching Arbeitnow...", 5)
        out.extend(await fetchers.fetch_arbeitnow(client))
    elif group == "himalayas":
        progress("Fetching Himalayas...", 5)
        out.extend(await fetchers.fetch_himalayas(client))
    elif group == "remoteok":
        progress("Fetching RemoteOK...", 5)
        out.extend(await fetchers.fetch_remoteok(client))
    elif group == "jobicy":
        progress("Fetching Jobicy...", 5)
        out.extend(await fetchers.fetch_jobicy(client))
    elif group == "weworkremotely":
        progress("Fetching WeWorkRemotely...", 5)
        out.extend(await fetchers.fetch_weworkremotely(client))
    elif group == "workingnomads":
        progress("Fetching Working Nomads...", 5)
        out.extend(await fetchers.fetch_workingnomads(client))

    progress(f"{SOURCE_LABELS.get(group, group)}: fetched {len(out)} postings.", 25)
    return out


async def run_scan(opts: dict, progress=None, is_cancelled=None) -> dict:
    """Run full scan across selected sources, filter, verify online, and ATS-score."""
    if progress is None:
        def progress(msg, pct=0):
            pass
    if is_cancelled is None:
        def is_cancelled():
            return False

    sources = [s for s in (opts.get("sources") or ALL_SOURCES) if s in SOURCE_LABELS] or list(ALL_SOURCES)
    query = (opts.get("query") or "").strip()
    role_tags = [t for t in (opts.get("role_tags") or []) if t in ROLE_TAG_KEYWORDS]
    levels = set(opts.get("levels") or ["internship", "fresher"])
    location_text = (opts.get("location") or "").strip() or None

    raw_modes = opts.get("location_modes")
    if isinstance(raw_modes, list) and raw_modes:
        location_modes = {m for m in raw_modes if m in ALL_LOCATION_MODES}
    elif opts.get("india_only", True):
        location_modes = {"india_onsite", "india_remote", "outside_remote"}
    else:
        location_modes = set(ALL_LOCATION_MODES)

    verify_online = bool(opts.get("verify_online", True))
    show_unverified = bool(opts.get("show_unverified", False))
    resume_text = (opts.get("resume_text") or "").strip()
    max_jobs = int(opts.get("max_jobs") or 0)
    max_online = int(opts.get("max_online_checks") or 120)

    limits = httpx.Limits(max_connections=16, max_keepalive_connections=16)
    headers = {"User-Agent": fetchers.UA}
    sem = asyncio.Semaphore(10)

    async with httpx.AsyncClient(headers=headers, limits=limits, follow_redirects=True) as client:
        progress(f"Contacting {len(sources)} sources...", 3)
        group_results = await asyncio.gather(
            *[_fetch_group(client, g, sem, progress) for g in sources],
            return_exceptions=True,
        )
        raw: list[dict] = []
        per_source: dict[str, int] = {}
        for g, r in zip(sources, group_results):
            n = len(r) if isinstance(r, list) else 0
            per_source[g] = n
            if isinstance(r, list):
                raw.extend(r)

        if is_cancelled():
            raise asyncio.CancelledError("Scan cancelled")

        progress(f"Fetched {len(raw)} postings. Classifying fresher/internship roles...", 35)

        # 1. fresher / internship classification
        fresher_jobs: list[dict] = []
        for j in raw:
            verdict = classify(j.get("title", ""), j.get("description", ""), j.get("job_type", ""))
            if not verdict:
                continue
            if levels and verdict["level"] not in levels:
                continue
            j = dict(j)
            j["level"] = verdict["level"]
            j["level_reason"] = verdict["reason"]
            j["loc_bucket"] = classify_location_bucket(j)
            fresher_jobs.append(j)

        # 2. role, keyword & 4-bucket location filters
        kept: list[dict] = []
        for j in fresher_jobs:
            if not _query_ok(j, query, role_tags):
                continue
            if not _location_ok(j, location_modes, location_text):
                continue
            kept.append(j)

        # 3. dedupe by url, then company+title
        seen: set[str] = set()
        uniq: list[dict] = []
        for j in kept:
            key = j.get("url") or (_norm_text(j.get("company")) + "|" + _norm_text(j.get("title")))
            if key in seen:
                continue
            seen.add(key)
            uniq.append(j)

        if len(uniq) == 0 and len(fresher_jobs) > 0:
            progress(
                f"0 of {len(fresher_jobs)} fresher/internship roles matched your role/location filters.",
                50,
            )
        else:
            progress(f"{len(uniq)} fresher/internship roles matched filters. Checking for spam/scams...", 50)
        deduped_count = len(uniq)

        # 4. scam heuristics on the posting itself
        flagged: list[dict] = []
        clean_jobs: list[dict] = []
        for j in uniq:
            flags = scam_signals(
                j.get("title", "") + " " + j.get("description", "")[:4000],
                j.get("title", ""),
            )
            if flags:
                flagged.append({"company": j.get("company", "") or "(unknown)",
                                "title": j.get("title", ""),
                                "reason": "pay-to-apply / junk listing: " + ", ".join(flags[:3])})
                continue
            j = dict(j)
            j["scam_flags"] = flags
            clean_jobs.append(j)
        uniq = clean_jobs

        # 5. reputation: best trust signal across a company's postings
        by_company: dict[str, list[dict]] = {}
        for j in uniq:
            c = j.get("company", "")
            if not c:
                flagged.append({"company": "(unknown)", "title": j.get("title", ""),
                                "reason": "posting has no company name"})
                continue
            by_company.setdefault(c, []).append(j)

        rank = {"verified": 0, "likely": 1, "unverified": 2}
        base: dict[str, dict] = {}
        for c, js in by_company.items():
            best = None
            for j in js:
                b = reputation.base_assess(c, "", j.get("ats"), j.get("source"))
                if best is None or rank.get(b["status"], 9) < rank.get(best["status"], 9):
                    best = b
            base[c] = best or {"status": "unverified", "reason": ""}

        need_online = [c for c in by_company
                       if base[c]["status"] == "unverified" and verify_online][:max_online]
        online: dict[str, str] = {}
        if need_online:
            progress(f"Verifying {len(need_online)} unknown companies online...", 55)
            osem = asyncio.Semaphore(6)
            done = 0

            async def check(c):
                nonlocal done
                if is_cancelled():
                    return c, "unknown"
                async with osem:
                    if is_cancelled():
                        return c, "unknown"
                    v = await asyncio.to_thread(reputation.online_check, c)
                done += 1
                progress(f"Online check ({done}/{len(need_online)}): {c} -> {v}",
                         55 + int(30 * done / max(1, len(need_online))))
                return c, v

            pairs = await asyncio.gather(*[check(c) for c in need_online], return_exceptions=True)
            if is_cancelled():
                raise asyncio.CancelledError("Scan cancelled")
            for p in pairs:
                if isinstance(p, tuple):
                    online[p[0]] = p[1]
            reputation.save()

        # 6. apply verdict, hide flagged, hide unverified unless requested
        final: list[dict] = []
        for c, js in by_company.items():
            b = base[c]
            status, reason = b["status"], b["reason"]
            if c in online:
                ov = online[c]
                if ov == "flagged":
                    for j in js:
                        flagged.append({"company": c, "title": j.get("title", ""),
                                        "reason": "online results mention scam/fraud"})
                    continue
                if ov == "clean":
                    status, reason = "clean", "online check: no scam reports"
                else:
                    status, reason = "unverified", "online check inconclusive"
            elif status == "unverified" and verify_online and c not in need_online:
                reason = b["reason"] + " (not checked this run)"

            if status == "unverified" and not show_unverified:
                continue

            dom = reputation.domain_for(c)
            for j in js:
                j = dict(j)
                j["check"] = status
                j["check_reason"] = reason
                if dom:
                    j["company_domain"] = dom
                desc = (j.get("description") or "").strip()
                j["snippet"] = (desc[:130] + "...") if len(desc) > 130 else desc
                final.append(j)

        # 7. ATS Resume Matching & Sorting (zero external AI/APIs)
        if resume_text and final:
            progress(f"Running local ATS matcher (TF-IDF + BM25) against {len(final)} roles...", 92)
            final = ats_matcher.score_jobs(resume_text, final)
        else:
            final.sort(key=lambda j: (j.get("company", "").lower(), j.get("title", "").lower()))

        if max_jobs:
            final = final[:max_jobs]

        progress("Done.", 100)

    stats = {
        "raw": len(raw),
        "fresher": len(fresher_jobs),
        "after_filters": deduped_count,
        "shown": len(final),
        "hidden_scam": len(flagged),
        "online_checked": len(need_online),
        "ats_sorted": bool(resume_text),
        "per_source": per_source,
    }
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "options": {k: opts.get(k) for k in
                    ("query", "role_tags", "levels", "location", "location_modes", "verify_online", "show_unverified")},
        "stats": stats,
        "hidden": flagged,
        "jobs": final,
    }
