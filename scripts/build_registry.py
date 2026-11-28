#!/usr/bin/env python3
"""
build_registry.py -- merge every company source from the three repositories into
one unified, de-duplicated company / job-board registry.

Sources merged
--------------
1. career-ops/employers/boards/<ats>/*.ndjson   (~43k global ATS boards, 19 platforms)
2. career-ops-india/portals/india.yml           (~150 hand-curated Indian companies)
3. data/mass_recruiters.json                    (India mass recruiters / off-campus)

Output
------
data/companies.ndjson      one JSON object per line, the full unified registry
data/india_companies.json  the India-flagged subset (curated + detected)
data/registry_summary.json counts by source / ATS / category
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CAREER_OPS = ROOT.parent / "career-ops"
CAREER_OPS_INDIA = ROOT.parent / "career-ops-india"

# ---- Curated list of unambiguous Indian company names (for tagging rows that
# ---- live in career-ops' global registry).  Lower-cased for matching.
INDIA_NAMES = {
    "razorpay", "meesho", "phonepe", "paytm", "swiggy", "flipkart", "zomato",
    "groww", "zepto", "inmobi", "druva", "innovaccer", "lenskart", "cred",
    "bharatpe", "juspay", "pine labs", "dream11", "nykaa", "urban company",
    "moglix", "ofbusiness", "udaan", "delhivery", "cars24", "licious",
    "mamaearth", "boat", "policybazaar", "unacademy", "vedantu", "upgrad",
    "physics wallah", "browserstack", "postman", "freshworks", "clevertap",
    "moengage", "whatfix", "chargebee", "capillary", "practo", "pharmeasy",
    "sharechat", "ola", "makemytrip", "oyo", "nobroker", "spinny", "porter",
    "zetwerk", "bizongo", "mindtickle", "icertis", "zenoti", "darwinbox",
    "keka", "leadsquared", "exotel", "haptik", "yellow.ai", "observe.ai",
    "sarvam", "krutrim", "slice", "smallcase", "indmoney", "jar", "fampay",
    "navi", "zetwerk", "healthplix", "niramai", "portea", "signzy", "mintifi",
    "progcap", "khatabook", "okcredit", "apna", "globalbees", "mensabrands",
    "dealshare", "turtlemint", "acko", "digit", "renewbuy", "coverfox",
    "angel one", "5paisa", "samco", "edelweiss", "iifl", "upstox", "mobikwik",
    "cloudsek", "airmeet", "tatadigital", "upgrad", "scalar", "classplus",
    "teachmint", "ineuron", "great learning", "simplilearn", "eruditus",
    "cuemath", "pepper content", "graphy", "atherenergy", "ather energy",
    "dehaat", "waycool", "bijak", "recykal", "pixxel", "agnikul", "skyroot",
    "zeta", "sprinto", "facilio", "toplyne", "suprsend", "leegality",
    "paperflite", "zeta suite", "quantiphi", "crayon data", "gramener",
    "evalueserve", "zs associates", "exl service", "wns", "bridgei2i",
    "manthan", "mathco", "subex", "nucleus software", "intellect design",
    "finarkein", "sahamati", "artivatic", "lendingkart", "yubi", "mswipe",
    "cashfree", "niyo", "setu", "perfios", "happay", "open financial",
    "credavenue", "fibе", "fibe", "kreditbee", "moneytap", "kissht",
    "zestmoney", "earlysalary", "zenoti", "vymo", "icertis", "eka",
    "urbanclap", "ninjacart", "blackbuck", "shiprocket", "blowhorn",
    "pharmeasy", "pristyncare", "curefit", "aster dm", "countrydelight",
    "eatclub", "squareyards", "housing", "ixigo", "easemytrip", "rategain",
    "springworks", "sumhr", "yash technologies", "niswey", "styli",
    "fashinza", "zilingo", "tata 1mg", "apollo 24/7", "medikabazaar",
    "eulermotors", "log9materials", "climes", "phillipcapital", "renewbuy",
    "gojek", "dunzo", "vedantu", "sarvam ai", "krutrim", "niramai",
    "happiest minds", "sigmoid", "dataweave", "flutura", "absolutdata",
    "axtria", "classplus", "teachmint", "konversai", "ineuron",
}

ATS_ORDER = [
    "greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee",
    "breezy", "teamtailor", "personio", "rippling", "pinpoint", "jazzhr",
    "homerun", "join", "applicantpro", "workday", "successfactors",
    "oraclecloud", "phenom",
]


def build_india_url(ats: str, slug: str) -> str:
    ats = ats.lower()
    if ats == "greenhouse":
        return f"https://job-boards.greenhouse.io/{slug}"
    if ats == "lever":
        return f"https://jobs.lever.co/{slug}"
    if ats == "ashby":
        return f"https://jobs.ashbyhq.com/{slug}"
    if ats == "workable":
        return f"https://apply.workable.com/{slug}"
    if ats == "smartrecruiters":
        return f"https://careers.smartrecruiters.com/{slug}"
    return f"https://{slug}"


def norm_key(r: dict) -> str:
    """Stable de-dup key for a company row."""
    ats = (r.get("ats") or "").lower()
    board = (r.get("board") or "").lower()
    region = (r.get("region") or "").lower()
    wh = (r.get("workday_host") or "").lower()
    if not board:  # custom / curated employer with no ATS board id
        return f"{ats}|{((r.get('name') or '').strip().lower())}"
    return f"{ats}|{board}|{region}|{wh}"


def load_career_ops() -> list[dict]:
    rows: list[dict] = []
    boards_dir = CAREER_OPS / "employers" / "boards"
    if not boards_dir.exists():
        print(f"[warn] career-ops boards not found at {boards_dir}")
        return rows
    for f in boards_dir.rglob("*.ndjson"):
        with f.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("retired"):
                    continue
                name = obj.get("name", "")
                rows.append({
                    "name": name,
                    "ats": obj.get("ats", ""),
                    "board": obj.get("board", ""),
                    "region": obj.get("region"),
                    "workday_host": obj.get("workday_host"),
                    "careers_url": obj.get("careers_url", ""),
                    "website": obj.get("website"),
                    "countries": obj.get("countries"),
                    "source_repos": ["career-ops"],
                    "category": "global",
                })
    return rows


def load_india() -> list[dict]:
    rows: list[dict] = []
    path = CAREER_OPS_INDIA / "portals" / "india.yml"
    if not path.exists():
        print(f"[warn] india.yml not found at {path}")
        return rows
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    for ats, entries in data.items():
        if not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, dict) or not e.get("name"):
                continue
            slug = e.get("slug", "")
            rows.append({
                "name": e["name"],
                "ats": ats.lower(),
                "board": slug,
                "region": None,
                "workday_host": None,
                "careers_url": build_india_url(ats, slug) if slug else "",
                "website": None,
                "countries": ["IN"],
                "tier": e.get("tier"),
                "domain": e.get("domain"),
                "hq": e.get("hq"),
                "note": e.get("note"),
                "source_repos": ["career-ops-india"],
                "category": "india-curated",
            })
    return rows


def load_mass_recruiters() -> list[dict]:
    path = DATA / "mass_recruiters.json"
    if not path.exists():
        print(f"[warn] mass_recruiters.json not found at {path}")
        return []
    obj = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for c in obj.get("companies", []):
        rows.append({
            "name": c["name"],
            "ats": c.get("ats", "custom"),
            "board": "",
            "region": None,
            "workday_host": None,
            "careers_url": c.get("careers_url", ""),
            "website": None,
            "countries": ["IN"],
            "hq": c.get("hq"),
            "full_name": c.get("full_name"),
            "portal": c.get("portal"),
            "hiring": c.get("hiring"),
            "aliases": c.get("aliases", []),
            "source_repos": ["mass-recruiters"],
            "category": "india-mass-recruiter",
        })
    return rows


def merge(all_rows: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    order: list[str] = []

    def combine(dst: dict, src: dict) -> None:
        # prefer non-empty richer fields
        for f in ("careers_url", "website", "region", "workday_host", "hq",
                  "tier", "domain", "full_name", "portal", "hiring", "note"):
            if not dst.get(f) and src.get(f):
                dst[f] = src[f]
        if src.get("countries"):
            cset = set(dst.get("countries") or [])
            cset.update(src["countries"])
            dst["countries"] = sorted(cset)
        if src.get("aliases"):
            aset = set(dst.get("aliases") or [])
            aset.update(src["aliases"])
            dst["aliases"] = sorted(aset)
        for r in src.get("source_repos", []):
            if r not in dst["source_repos"]:
                dst["source_repos"].append(r)
        # category precedence: india-* beats global
        if dst.get("category") == "global" and src.get("category", "").startswith("india"):
            dst["category"] = src["category"]

    for r in all_rows:
        k = norm_key(r)
        if k in merged:
            combine(merged[k], r)
        else:
            merged[k] = dict(r)
            order.append(k)

    # second pass: attach India flag by curated name match
    for k in order:
        r = merged[k]
        nm = (r.get("name") or "").strip().lower()
        if nm in INDIA_NAMES and r.get("category") == "global":
            r["category"] = "india-global-registry"
            r["countries"] = sorted(set(r.get("countries") or []) | {"IN"})

    return [merged[k] for k in order]


def assign_ids(rows: list[dict]) -> None:
    for r in rows:
        slug = re.sub(r"[^a-z0-9]+", "-", (r.get("name") or "").lower()).strip("-")
        ats = r.get("ats") or "custom"
        r["id"] = f"{ats}:{slug}"


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    co = load_career_ops()
    inr = load_india()
    mr = load_mass_recruiters()
    print(f"career-ops rows:       {len(co):>6}")
    print(f"india-curated rows:    {len(inr):>6}")
    print(f"mass-recruiter rows:   {len(mr):>6}")

    rows = merge(co + inr + mr)
    assign_ids(rows)

    # stable sort: category, then name
    rows.sort(key=lambda r: (r.get("category", ""), (r.get("name") or "").lower()))

    out = DATA / "companies.ndjson"
    with out.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\nwrote {len(rows)} merged companies -> {out}")

    india = [r for r in rows if (r.get("countries") and "IN" in r["countries"])]
    (DATA / "india_companies.json").write_text(
        json.dumps({"count": len(india), "companies": india},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {len(india)} India-flagged companies -> data/india_companies.json")

    summary = {
        "total_companies": len(rows),
        "india_companies": len(india),
        "by_source": dict(Counter(s for r in rows for s in r["source_repos"])),
        "by_ats": dict(Counter(r.get("ats", "") for r in rows).most_common()),
        "by_category": dict(Counter(r.get("category", "") for r in rows).most_common()),
    }
    (DATA / "registry_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n== summary ==")
    print(json.dumps(summary, indent=2)[:1500])


if __name__ == "__main__":
    main()
