#!/usr/bin/env python3
"""
finalize_india.py -- consolidate the live-probe results into the practical
"what actually works" India dataset.

Inputs : data/source_status_india.json, data/verified_india.json, data/mass_recruiters.json
Outputs: data/india_live_sources.json, data/INDIA_SOURCES.md
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def main() -> None:
    status = json.load(open(DATA / "source_status_india.json", encoding="utf-8"))["results"]
    verified = json.load(open(DATA / "verified_india.json", encoding="utf-8"))["companies"]
    mr = json.load(open(DATA / "mass_recruiters.json", encoding="utf-8"))["companies"]

    # --- live ATS boards (dedupe by careers_url) ---
    live: dict[str, dict] = {}
    for r in status:
        if r["ok"] and (r.get("jobs") or 0) > 0:
            key = (r["careers_url"] or "").lower()
            entry = live.get(key)
            if not entry or (r["jobs"] or 0) > entry["open_jobs"]:
                live[key] = {
                    "company": r["name"], "ats": r["ats"], "board": "",
                    "careers_url": r["careers_url"], "open_jobs": r["jobs"],
                    "source": "curated-live",
                }
    # fill board ids from the registry
    board_of = {}
    for line in (DATA / "companies.ndjson").open(encoding="utf-8"):
        row = json.loads(line)
        board_of[(row.get("careers_url") or "").lower()] = row.get("board", "")
    for e in live.values():
        e["board"] = board_of.get((e["careers_url"] or "").lower(), "")

    # --- reconciled replacements for dead curated slugs ---
    for v in verified:
        for b in v["verified_boards"][:1]:
            key = (b["careers_url"] or "").lower()
            if key in live:
                continue
            live[key] = {
                "company": v["name"], "ats": b["ats"], "board": b["board"],
                "careers_url": b["careers_url"], "open_jobs": b["jobs"],
                "source": "reconciled-live",
                "note": "curated slug was dead; corrected from global registry",
            }

    # --- mass recruiters: reachability only (custom portals) ---
    status_by_name = {r["name"]: r for r in status if r["ats"] == "custom"}
    recruiters = []
    for c in mr:
        st = status_by_name.get(c["name"], {})
        recruiters.append({
            "company": c["name"], "full_name": c.get("full_name"),
            "careers_url": c.get("careers_url"), "portal": c.get("portal"),
            "hq": c.get("hq"), "hiring": c.get("hiring"),
            "http_status": st.get("status_code"),
            "reachable": st.get("status_code") == 200,
            "machine_readable": False,
        })

    live_list = sorted(live.values(), key=lambda e: -e["open_jobs"])
    out = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": {
            "live_ats_boards": len(live_list),
            "total_open_jobs": sum(e["open_jobs"] for e in live_list),
            "mass_recruiters": len(recruiters),
            "mass_recruiters_reachable": sum(1 for r in recruiters if r["reachable"]),
        },
        "live_ats_boards": live_list,
        "mass_recruiters": recruiters,
    }
    (DATA / "india_live_sources.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- markdown ---
    lines = ["# India job sources that are actually working", "",
             f"Probed {datetime.now(timezone.utc).strftime('%Y-%m-%d')}. "
             f"**{len(live_list)} live ATS boards**, **{out['summary']['total_open_jobs']} open jobs** total.", "",
             "## Live ATS boards (machine-readable, real open postings)", "",
             "| Company | ATS | Open jobs | Board URL |", "|---|---|---|---|"]
    for e in live_list:
        lines.append(f"| {e['company']} | {e['ats']} | {e['open_jobs']} | {e['careers_url']} |")
    lines += ["", "## India mass recruiters / off-campus (custom portals, manual apply)", "",
              "These are the bulk-fresher / service-company employers. Most run bespoke "
              "portals (TCS NextStep, Infosys careers, etc.) that are not machine-readable, "
              "so they are listed for manual use. 'Reachable' = the careers URL answered HTTP 200 "
              "when probed.", "",
              "| Company | Portal | Hiring | Reachable |", "|---|---|---|---|"]
    for r in sorted(recruiters, key=lambda x: x["company"]):
        lines.append(f"| {r['company']} | {r.get('portal') or ''} | {r.get('hiring') or ''} | {'yes' if r['reachable'] else 'no'} |")
    (DATA / "INDIA_SOURCES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps(out["summary"], indent=2))
    print(f"wrote data/india_live_sources.json and data/INDIA_SOURCES.md ({len(live_list)} live boards)")


if __name__ == "__main__":
    main()
