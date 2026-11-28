#!/usr/bin/env python3
"""
test_sources.py -- live-probe job-board endpoints and record which sources
actually work (return open postings) right now.

Usage
-----
  python scripts/test_sources.py --scope india          # India curated + mass recruiters
  python scripts/test_sources.py --scope sample --per-ats 25
  python scripts/test_sources.py --scope all            # every company (~43k, slow)

Writes
------
  data/source_status.json    machine-readable per-company result
  data/source_status.md      human-readable summary (per ATS + worst offenders)

A "working" source returns HTTP 200 from its public jobs feed.  Sources that
return 200 with zero postings are live but idle.  404/410 means the board is
gone.  Everything else (403/429/timeout/5xx) is an access/transient problem.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

UA = "career-ops-unified/1.0 (+https://github.com/) source-healthcheck"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def probe_spec(r: dict) -> dict:
    """Return {method, url, json_count(path)} describing how to probe this ATS."""
    ats = (r.get("ats") or "").lower()
    board = r.get("board") or ""
    url = r.get("careers_url") or ""
    if ats == "greenhouse":
        return {"m": "GET", "u": f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", "kind": "jobs"}
    if ats == "lever":
        return {"m": "GET", "u": f"https://api.lever.co/v0/postings/{board}?mode=json", "kind": "list"}
    if ats == "ashby":
        return {"m": "GET", "u": f"https://api.ashbyhq.com/posting-api/job-board/{board}", "kind": "jobs"}
    if ats == "smartrecruiters":
        return {"m": "GET", "u": f"https://api.smartrecruiters.com/v1/companies/{board}/postings", "kind": "content"}
    if ats == "workable":
        return {"m": "GET", "u": f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true", "kind": "jobs"}
    if ats == "recruitee":
        return {"m": "GET", "u": f"https://{board}.recruitee.com/api/offers/", "kind": "offers"}
    if ats == "breezy":
        return {"m": "GET", "u": f"https://{board}.breezy.hr/json", "kind": "list"}
    if ats == "teamtailor":
        return {"m": "GET", "u": url, "kind": "html"}
    if ats == "personio":
        region = r.get("region") or ""
        host = f"{board}.jobs.personio.com" if region == "com" else f"{board}.jobs.personio.de"
        return {"m": "GET", "u": f"https://{host}/xml?language=en", "kind": "xmlpos"}
    if ats == "rippling":
        return {"m": "GET", "u": f"https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs", "kind": "html"}
    if ats == "pinpoint":
        return {"m": "GET", "u": f"https://{board}.pinpointhq.com/postings.json", "kind": "json"}
    if ats == "jazzhr":
        return {"m": "GET", "u": url, "kind": "html"}
    if ats == "homerun":
        return {"m": "GET", "u": f"https://{board}.homerun.co/feed", "kind": "xmlpos"}
    if ats == "join":
        return {"m": "GET", "u": url, "kind": "html"}
    if ats == "workday":
        b = board.split("/")
        if len(b) == 3:
            tenant, wd, site = b
            return {"m": "POST", "u": f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs",
                    "kind": "wd", "body": {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}}
        return {"m": "GET", "u": url, "kind": "html"}
    # applicantpro / successfactors / oraclecloud / phenom / custom
    return {"m": "GET", "u": url, "kind": "html"}


def count_jobs(kind: str, resp: httpx.Response) -> int | None:
    try:
        if kind == "jobs":
            return len(resp.json().get("jobs", []))
        if kind == "list":
            j = resp.json()
            return len(j) if isinstance(j, list) else None
        if kind == "content":
            j = resp.json()
            return j.get("totalFound") or len(j.get("content", []))
        if kind == "offers":
            return len(resp.json().get("offers", []))
        if kind == "json":
            j = resp.json()
            for k in ("jobs", "postings", "data", "results"):
                if isinstance(j, dict) and isinstance(j.get(k), list):
                    return len(j[k])
            return len(j) if isinstance(j, list) else None
        if kind == "wd":
            return resp.json().get("total")
        if kind == "xmlpos":
            return resp.text.count("<position>")
    except Exception:
        return None
    return None


async def probe_one(client: httpx.AsyncClient, r: dict, sem: asyncio.Semaphore) -> dict:
    spec = probe_spec(r)
    out = {
        "id": r.get("id"), "name": r.get("name"), "ats": r.get("ats"),
        "category": r.get("category"), "careers_url": r.get("careers_url"),
        "probe_url": spec["u"], "checked_at": now(),
        "status_code": None, "ok": False, "jobs": None, "error": None,
    }
    if not spec["u"]:
        out["error"] = "no url"
        return out
    async with sem:
        for attempt in range(2):
            try:
                if spec["m"] == "POST":
                    resp = await client.post(spec["u"], json=spec.get("body"), timeout=18)
                else:
                    resp = await client.get(spec["u"], timeout=18, follow_redirects=True)
                out["status_code"] = resp.status_code
                out["ok"] = resp.status_code == 200
                out["jobs"] = count_jobs(spec["kind"], resp) if out["ok"] else None
                if resp.status_code == 429 and attempt == 0:
                    await asyncio.sleep(2)
                    continue
                break
            except Exception as e:  # noqa: BLE001
                out["error"] = type(e).__name__
                if attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
    return out


def select(rows: list[dict], scope: str, per_ats: int) -> list[dict]:
    if scope == "india":
        return [r for r in rows if (r.get("countries") and "IN" in r["countries"])]
    if scope == "all":
        return rows
    # sample: an even spread across the GLOBAL registry, up to per_ats per ATS
    by_ats: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if (r.get("countries") and "IN" in r["countries"]):
            continue  # keep the sample purely global so it measures platform health
        by_ats[r.get("ats", "")].append(r)
    picked: list[dict] = []
    for ats, lst in by_ats.items():
        lst.sort(key=lambda r: r.get("name", ""))
        if len(lst) <= per_ats:
            picked.extend(lst)
        else:
            step = len(lst) / per_ats
            picked.extend(lst[int(i * step)] for i in range(per_ats))
    return picked


async def run(rows: list[dict], concurrency: int) -> list[dict]:
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(headers={"User-Agent": UA, "Accept": "*/*"}, limits=limits) as client:
        tasks = [probe_one(client, r, sem) for r in rows]
        results = []
        done = 0
        for coro in asyncio.as_completed(tasks):
            results.append(await coro)
            done += 1
            if done % 50 == 0:
                print(f"  probed {done}/{len(tasks)}", flush=True)
        return results


def write_reports(results: list[dict], scope: str) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    results.sort(key=lambda r: (r.get("ats") or "", r.get("name") or ""))
    payload = {"generated_at": now(), "scope": scope, "count": len(results), "results": results}
    (DATA / f"source_status_{scope}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (DATA / "source_status.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    by_ats: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_ats[r.get("ats") or "?"].append(r)

    lines = [f"# Source health report ({scope})", "",
             f"Generated {payload['generated_at']} - {len(results)} sources probed.", "",
             "Legend: **live** = HTTP 200 with open postings, **idle** = 200 but 0 postings, "
             "**gone** = 404/410, **blocked** = 403/429, **error** = timeout/5xx/other.", "",
             "| ATS | probed | live (jobs>0) | idle (0 jobs) | gone | blocked | error | total jobs |",
             "|---|---|---|---|---|---|---|---|"]
    for ats in sorted(by_ats):
        lst = by_ats[ats]
        live = sum(1 for r in lst if r["ok"] and (r["jobs"] or 0) > 0)
        idle = sum(1 for r in lst if r["ok"] and (r["jobs"] or 0) == 0)
        gone = sum(1 for r in lst if r["status_code"] in (404, 410))
        blocked = sum(1 for r in lst if r["status_code"] in (403, 429))
        err = len(lst) - live - idle - gone - blocked
        jobs = sum((r["jobs"] or 0) for r in lst if r["ok"])
        lines.append(f"| {ats} | {len(lst)} | {live} | {idle} | {gone} | {blocked} | {err} | {jobs} |")
    md = "\n".join(lines) + "\n"
    (DATA / "source_status.md").write_text(md, encoding="utf-8")
    (DATA / f"source_status_{scope}.md").write_text(md, encoding="utf-8")

    print("\n== per-ATS ==")
    print("\n".join(lines[6:]))
    print(f"\nwrote data/source_status.json and data/source_status.md")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", choices=["india", "sample", "all"], default="india")
    ap.add_argument("--per-ats", type=int, default=25)
    ap.add_argument("--concurrency", type=int, default=20)
    args = ap.parse_args()

    path = DATA / "companies.ndjson"
    rows = [json.loads(l) for l in path.open("r", encoding="utf-8") if l.strip()]
    sel = select(rows, args.scope, args.per_ats)
    print(f"probing {len(sel)} sources (scope={args.scope}, concurrency={args.concurrency}) ...")
    t0 = time.time()
    results = asyncio.run(run(sel, args.concurrency))
    write_reports(results, args.scope)
    print(f"done in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
