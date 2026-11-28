#!/usr/bin/env python3
"""
reconcile_india.py -- for India companies whose curated board is dead, find the
correct live board in the 43k global registry by company-name matching, verify
it live, and write data/verified_india.json.

This repairs the stale career-ops-india slug list using career-ops' ats-directory
rows (which carry the correct, current board ids).
"""
from __future__ import annotations

import asyncio
import json
import re
from collections import defaultdict
from pathlib import Path

import httpx

from test_sources import probe_one

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

SUFFIXES = {
    "private", "limited", "pvt", "ltd", "inc", "incorporated", "technologies",
    "technology", "tech", "solutions", "solution", "services", "service",
    "software", "systems", "system", "labs", "lab", "india", "ai", "group",
    "global", "corporation", "corp", "company", "co", "the", "pte", "llc",
    "financial", "finance", "health", "healthcare", "digital", "infotech",
    "consulting", "analytics", "media", "entertainment", "internet", "online",
}
PROBEABLE = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters",
             "recruitee", "breezy", "pinpoint"}

# Name-collision rejections: (curated company name lower, wrong board slug).
# These matched on a shared generic token but are a DIFFERENT company.
REJECT = {
    ("arya.ai", "aryahealth.ai"),        # Arya.ai  !=  Arya Health
    ("open financial", "open-252"),      # Open Financial != Open (open-252)
    ("fractal analytics", "fractalsoftware"),  # Fractal Analytics != FractalSoftware
    ("nucleus software", "nucleus"),     # Nucleus Software Exports != Nucleus Security
    ("navi technologies", "navi"),       # Navi (India fintech) identity unconfirmed
}


def tokens(name: str) -> set[str]:
    t = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split()
    return {w for w in t if w and w not in SUFFIXES}


def compatible(a: set[str], b: set[str]) -> bool:
    """Strict, high-confidence match only: identical distinctive-token sets.

    We deliberately do NOT do fuzzy/partial matching here -- across 43k boards it
    produces wrong pickups (e.g. 'Euler Motors' -> 'lucidmotors').  Only an exact
    match on the suffix-stripped token set is trusted.
    """
    return bool(a) and a == b


async def main() -> None:
    rows = [json.loads(l) for l in (DATA / "companies.ndjson").open(encoding="utf-8") if l.strip()]
    india = [r for r in rows if r.get("countries") and "IN" in r["countries"]]
    status = {r["id"]: r for r in json.load(open(DATA / "source_status_india.json", encoding="utf-8"))["results"]}

    # index probeable global rows by first token
    index: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("ats") in PROBEABLE and r.get("board"):
            for tk in tokens(r.get("name")):
                index[tk].append(r)

    # companies that are dead in the curated list
    dead = []
    for r in india:
        st = status.get(r["id"])
        if st and not (st.get("jobs") or 0) > 0 and r.get("category", "").startswith("india-curated"):
            dead.append(r)

    print(f"{len(dead)} dead India-curated companies to reconcile")

    candidates: dict[str, list[dict]] = {}
    for r in dead:
        ct = tokens(r["name"])
        seen: set[str] = set()
        cands: list[dict] = []
        for tk in ct:
            for g in index.get(tk, []):
                if g.get("ats") not in PROBEABLE:
                    continue
                if g["id"] in seen:
                    continue
                if compatible(ct, tokens(g.get("name"))):
                    seen.add(g["id"])
                    cands.append(g)
        # prefer same-ATS-ordered, cap 6
        cands.sort(key=lambda g: g.get("ats"))
        candidates[r["id"]] = cands[:6]
        if not cands:
            print(f"  no candidate: {r['name']}")

    # probe all candidates
    sem = asyncio.Semaphore(16)
    limits = httpx.Limits(max_connections=16, max_keepalive_connections=16)
    async with httpx.AsyncClient(headers={"User-Agent": "career-ops-unified/reconcile"},
                                 limits=limits) as client:
        tasks = {}
        for cid, cands in candidates.items():
            for c in cands:
                tasks[(cid, c["id"])] = probe_one(client, c, sem)
        results = {}
        for key, coro in tasks.items():
            results[key] = await coro

    verified = []
    for r in dead:
        cid = r["id"]
        good = []
        namekey = (r["name"] or "").strip().lower()
        for c in candidates.get(cid, []):
            if (namekey, c["board"]) in REJECT:
                continue
            st = results.get((cid, c["id"]))
            if st and st["ok"] and (st["jobs"] or 0) > 0:
                good.append({"board": c["board"], "ats": c["ats"],
                             "careers_url": c["careers_url"], "jobs": st["jobs"]})
        if good:
            good.sort(key=lambda x: -x["jobs"])
            verified.append({
                "name": r["name"], "old_careers_url": r.get("careers_url"),
                "hq": r.get("hq"), "domain": r.get("domain"),
                "verified_boards": good,
            })

    from datetime import datetime, timezone
    out = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "reconciled_count": len(verified), "companies": verified}
    (DATA / "verified_india.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreconciled {len(verified)} dead India companies to a live board:")
    for v in verified:
        b = v["verified_boards"][0]
        print(f"  {v['name'][:30]:30} -> {b['ats']:12} {b['board'][:32]:32} ({b['jobs']} jobs)")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    asyncio.run(main())
