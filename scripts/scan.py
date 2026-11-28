#!/usr/bin/env python3
"""
scan.py -- unified job scanner over the merged, verified source registry.

Pulls live postings from every ATS board that the health check confirmed is
open, normalises them to one schema, filters by location / keyword, and writes
data/jobs.json + a readable table.

Examples
--------
  python scripts/scan.py --india                       # all verified India boards
  python scripts/scan.py --india --query "data analyst"
  python scripts/scan.py --india --location bangalore
  python scripts/scan.py --all --limit 500             # every board in registry (slow)
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA = "career-ops-unified/1.0 scanner"

INDIA_HINTS = ("india", "bangalore", "bengaluru", "mumbai", "hyderabad", "pune",
               "chennai", "delhi", "gurgaon", "gurugram", "noida", "kolkata",
               "ahmedabad", "remote", "anywhere", "kochi", "coimbatore",
               "trivandrum", "thiruvananthapuram", "jaipur", "indore")


def norm(company, ats, board, title, location, url, posted) -> dict:
    return {"company": company, "ats": ats, "board": board, "title": title,
            "location": location or "", "url": url or "", "posted": posted or ""}


async def fetch_board(client: httpx.AsyncClient, e: dict, sem: asyncio.Semaphore,
                      cap: int = 400) -> list[dict]:
    ats, board, company = e["ats"], e.get("board", ""), e["company"]
    jobs: list[dict] = []
    async with sem:
        try:
            if ats == "greenhouse":
                r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=false", timeout=25)
                if r.status_code == 200:
                    for j in r.json().get("jobs", [])[:cap]:
                        jobs.append(norm(company, ats, board, j.get("title"),
                                         (j.get("location") or {}).get("name"),
                                         j.get("absolute_url"), j.get("updated_at")))
            elif ats == "lever":
                r = await client.get(f"https://api.lever.co/v0/postings/{board}?mode=json", timeout=25)
                if r.status_code == 200:
                    for j in r.json()[:cap]:
                        jobs.append(norm(company, ats, board, j.get("text"),
                                         (j.get("categories") or {}).get("location"),
                                         j.get("hostedUrl"), j.get("createdAt")))
            elif ats == "ashby":
                r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}", timeout=25)
                if r.status_code == 200:
                    for j in r.json().get("jobs", [])[:cap]:
                        jobs.append(norm(company, ats, board, j.get("title"),
                                         j.get("location"), j.get("jobUrl"), j.get("publishedAt")))
            elif ats == "workable":
                r = await client.get(f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true", timeout=25)
                if r.status_code == 200:
                    for j in r.json().get("jobs", [])[:cap]:
                        loc = ", ".join(x for x in [(j.get("city") or ""), (j.get("country") or "")] if x)
                        jobs.append(norm(company, ats, board, j.get("title"), loc,
                                         j.get("url") or j.get("shortlink"), j.get("published_on")))
            elif ats == "smartrecruiters":
                r = await client.get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings?limit=100", timeout=25)
                if r.status_code == 200:
                    for j in r.json().get("content", [])[:cap]:
                        loc = j.get("location") or {}
                        locs = ", ".join(x for x in [loc.get("city"), loc.get("country")] if x)
                        jobs.append(norm(company, ats, board, j.get("name"), locs,
                                         f"https://jobs.smartrecruiters.com/{board}/{j.get('id')}", j.get("releasedDate")))
            elif ats == "recruitee":
                r = await client.get(f"https://{board}.recruitee.com/api/offers/", timeout=25)
                if r.status_code == 200:
                    for j in r.json().get("offers", [])[:cap]:
                        jobs.append(norm(company, ats, board, j.get("title"), j.get("city"),
                                         j.get("careers_url") or j.get("url"), j.get("published_at")))
            elif ats == "breezy":
                r = await client.get(f"https://{board}.breezy.hr/json", timeout=25)
                if r.status_code == 200:
                    for j in r.json()[:cap]:
                        jobs.append(norm(company, ats, board, j.get("name"),
                                         (j.get("location") or {}).get("name"),
                                         j.get("url"), j.get("published_date")))
        except Exception as ex:  # noqa: BLE001
            print(f"  ! {company} ({ats}): {type(ex).__name__}")
    return jobs


def load_sources(scope: str) -> list[dict]:
    if scope == "india":
        d = json.load(open(DATA / "india_live_sources.json", encoding="utf-8"))
        return [{"company": e["company"], "ats": e["ats"], "board": e["board"],
                 "careers_url": e["careers_url"]} for e in d["live_ats_boards"]]
    rows = [json.loads(l) for l in (DATA / "companies.ndjson").open(encoding="utf-8") if l.strip()]
    return [r for r in rows if r.get("ats") in
            {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "breezy"}]


def keep(j: dict, location: str | None, query: str | None, india_only: bool) -> bool:
    if query and query.lower() not in j["title"].lower():
        return False
    if india_only:
        loc = j["location"].lower()
        if loc and not any(h in loc for h in INDIA_HINTS):
            return False
    if location:
        return location.lower() in j["location"].lower()
    return True


async def main_async(args) -> None:
    src = load_sources(args.scope)
    sem = asyncio.Semaphore(args.concurrency)
    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    print(f"scanning {len(src)} boards (scope={args.scope}) ...")
    async with httpx.AsyncClient(headers={"User-Agent": UA}, limits=limits, follow_redirects=True) as client:
        results = await asyncio.gather(*[fetch_board(client, e, sem) for e in src])

    jobs = [j for lst in results for j in lst]
    jobs = [j for j in jobs if keep(j, args.location, args.query, args.india_only)]
    # de-dup by url
    seen, uniq = set(), []
    for j in jobs:
        k = j["url"] or (j["company"] + j["title"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(j)
    uniq.sort(key=lambda j: (j["company"], j["title"]))
    if args.limit:
        uniq = uniq[: args.limit]

    out = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "scope": args.scope, "count": len(uniq), "jobs": uniq}
    (DATA / "jobs.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n{len(uniq)} matching jobs -> data/jobs.json\n")
    print(f"{'COMPANY':28} {'TITLE':46} {'LOCATION':22} URL")
    for j in uniq[:args.show]:
        print(f"{j['company'][:28]:28} {j['title'][:46]:46} {j['location'][:22]:22} {j['url']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", choices=["india", "all"], default="india")
    ap.add_argument("--india", dest="scope", action="store_const", const="india",
                    help="scan the verified India boards (default)")
    ap.add_argument("--all", dest="scope", action="store_const", const="all",
                    help="scan every machine-readable board in the registry (slow)")
    ap.add_argument("--query", default=None, help="filter title contains")
    ap.add_argument("--location", default=None, help="filter location contains")
    ap.add_argument("--india-only", action="store_true",
                    help="keep only India/remote locations (use with --scope india)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--show", type=int, default=60)
    ap.add_argument("--concurrency", type=int, default=10)
    ap.set_defaults(scope="india")
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
