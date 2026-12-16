"""Flask GUI for career-ops-unified.

Serves a minimal black/white page, runs scans in background threads with live
logs, and runs a persistent 15-minute background watcher that tracks all
discovered companies and highlights new roles.

    python app.py            -> http://127.0.0.1:5000
    python app.py --port 8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import smtplib
import ssl
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory

from engine import db, eligibility, profile_store, resume_gen, tailor
from engine.scanner import ALL_LOCATION_MODES, ALL_SOURCES, ROLE_TAG_KEYWORDS, SOURCE_LABELS, run_scan

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = ROOT / "data"
WATCH_PATH = (
    Path(tempfile.gettempdir()) / "watch_state.json"
    if (os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
    else (DATA / "watch_state.json")
)

app = Flask(__name__, static_folder=None)

_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_watch_wake = threading.Event()
_watcher_started = False
_agent_logs: list[str] = []


def _tlog(tag: str, message: str) -> None:
    """Print to terminal stdout (flushed) and append to the shared agent log buffer."""
    line = f"[{_ts_label()}] [{tag}] {message}"
    print(line, flush=True)
    with _lock:
        _agent_logs.append(line)
        if len(_agent_logs) > 250:
            del _agent_logs[:-250]


def _log_results_summary(tag: str, result: dict, new_jobs: int, new_comps: int) -> None:
    """Print per-source counts, ATS matching summary, and top results to terminal."""
    s = result.get("stats", {})
    per_src = ", ".join(f"{k}={v}" for k, v in (s.get("per_source") or {}).items())
    _tlog(tag, f"SOURCES: {per_src}")
    _tlog(
        tag,
        f"SUMMARY: raw={s.get('raw', 0)} | fresher={s.get('fresher', 0)} | "
        f"matched_filters={s.get('after_filters', 0)} | shown={s.get('shown', 0)} | "
        f"new={new_jobs} (new_co={new_comps}) | hidden_scam={s.get('hidden_scam', 0)} | "
        f"online_checked={s.get('online_checked', 0)} | ats_sorted={s.get('ats_sorted', False)}",
    )
    jobs = result.get("jobs") or []
    for idx, j in enumerate(jobs[:15], 1):
        ats = f"ATS={j['ats_score']}% " if j.get("ats_score") is not None else ""
        mk = f" [+{','.join(j['ats_matched'][:4])}]" if j.get("ats_matched") else ""
        nw = " *NEW*" if j.get("is_new") else ""
        _tlog(
            tag,
            f"  #{idx:02d} {ats}{j.get('company')} — {j.get('title')} "
            f"({j.get('level')}, {j.get('loc_bucket')}, {j.get('source')}, {j.get('check')}){nw}{mk} -> {j.get('url')}",
        )
    if len(jobs) > 15:
        _tlog(tag, f"  ... and {len(jobs) - 15} more roles (query GET /api/agent/results).")
    for h in (result.get("hidden") or [])[:5]:
        _tlog(tag, f"  HIDDEN_SCAM: {h.get('company')} — {h.get('title')} ({h.get('reason')})")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_label() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _default_opts() -> dict:
    return {
        "query": "",
        "role_tags": [],
        "levels": ["internship", "fresher"],
        "location": "",
        "location_modes": ["india_onsite", "india_remote", "outside_remote"],
        "verify_online": True,
        "show_unverified": False,
        "resume_text": "",
        "sources": list(ALL_SOURCES),
        "max_jobs": 400,
        "max_online_checks": 120,
    }


def _parse_opts(body: dict) -> dict:
    modes = body.get("location_modes")
    if not isinstance(modes, list):
        modes = ["india_onsite", "india_remote", "outside_remote"]
    modes = [m for m in modes if m in ALL_LOCATION_MODES]
    return {
        "query": body.get("query", ""),
        "role_tags": body.get("role_tags") if isinstance(body.get("role_tags"), list) else [],
        "levels": body.get("levels") if isinstance(body.get("levels"), list) else ["internship", "fresher"],
        "location": body.get("location", ""),
        "location_modes": modes,
        "verify_online": bool(body.get("verify_online", True)),
        "show_unverified": bool(body.get("show_unverified", False)),
        "resume_text": body.get("resume_text", ""),
        "sources": body.get("sources") or list(ALL_SOURCES),
        "max_jobs": int(body.get("max_jobs") or 400),
        "max_online_checks": int(body.get("max_online_checks") or 120),
    }


def _default_mail() -> dict:
    return {
        "enabled": False,
        "to_email": "",
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "smtp_user": "",
        "smtp_pass": "",
        "mode": "interval",
        "interval_minutes": 60,
        "daily_time": "09:00",
        "only_new": True,
        "last_sent_at": None,
        "last_sent_date": None,
        "last_error": None,
    }


def _load_watch_state() -> dict:
    state = {
        "enabled": False,
        "interval_minutes": 15,
        "opts": _default_opts(),
        "mail": _default_mail(),
        "seen_jobs": {},
        "seen_companies": {},
        "last_run_at": None,
        "next_run_at": None,
        "last_result": None,
    }
    if WATCH_PATH.exists():
        try:
            saved = json.loads(WATCH_PATH.read_text(encoding="utf-8"))
            for k in ("enabled", "interval_minutes", "opts", "mail", "seen_jobs",
                      "seen_companies", "last_run_at", "next_run_at", "last_result"):
                if k in saved and saved[k] is not None:
                    if k == "mail" and isinstance(saved[k], dict):
                        m = _default_mail()
                        m.update(saved[k])
                        state["mail"] = m
                    else:
                        state[k] = saved[k]
        except Exception:
            pass
    return state


_watch_state = _load_watch_state()
try:
    db.init_db()
    if (_watch_state.get("mail") or {}).get("to_email") and (_watch_state.get("mail") or {}).get("smtp_pass"):
        m_init = dict(_watch_state["mail"])
        m_init["opts"] = dict(_watch_state.get("opts") or _default_opts())
        db.upsert_sub(m_init)
except Exception:
    pass
_watch_runtime = {
    "status": "idle",
    "progress": 0,
    "message": "Watcher ready.",
    "logs": [],
    "error": None,
    "new_jobs_count": 0,
    "new_companies_count": 0,
}


def _save_watch_state() -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        WATCH_PATH.write_text(json.dumps(_watch_state, indent=0), encoding="utf-8")
    except Exception:
        pass


def _job_key(j: dict) -> str:
    return j.get("url") or f"{(j.get('company') or '').lower()}|{(j.get('title') or '').lower()}"


def _annotate_and_track(result: dict) -> tuple[dict, int, int]:
    """Mark new jobs & new companies against persistent watch_state, then save."""
    now = _now_iso()
    new_jobs = 0
    new_companies = 0
    with _lock:
        seen_jobs = _watch_state["seen_jobs"]
        seen_companies = _watch_state["seen_companies"]
        first_baseline = len(seen_jobs) == 0

        for j in result.get("jobs", []):
            jk = _job_key(j)
            ck = (j.get("company") or "").strip().lower()

            is_new_job = jk not in seen_jobs
            is_new_comp = bool(ck) and (ck not in seen_companies)

            if is_new_job:
                seen_jobs[jk] = now
                if not first_baseline:
                    new_jobs += 1
            if is_new_comp:
                seen_companies[ck] = now
                if not first_baseline:
                    new_companies += 1

            j["is_new"] = False if first_baseline else is_new_job
            j["is_new_company"] = False if first_baseline else is_new_comp
            j["first_seen"] = seen_jobs[jk]

        # Sort by ATS score if resume was provided, otherwise newest discoveries first
        if result.get("stats", {}).get("ats_sorted"):
            result["jobs"].sort(
                key=lambda j: (
                    -(j.get("ats_score") or 0.0),
                    0 if j.get("is_new") else 1,
                    (j.get("company") or "").lower(),
                )
            )
        else:
            result["jobs"].sort(
                key=lambda j: (
                    0 if j.get("is_new") else 1,
                    0 if j.get("is_new_company") else 1,
                    (j.get("company") or "").lower(),
                    (j.get("title") or "").lower(),
                )
            )
        result["stats"]["new_jobs"] = new_jobs
        result["stats"]["new_companies"] = new_companies
        result["stats"]["tracked_companies"] = len(seen_companies)
        result["stats"]["tracked_jobs"] = len(seen_jobs)
        _watch_state["last_result"] = result
        _save_watch_state()
    return result, new_jobs, new_companies


def _run_watch_once() -> None:
    with _lock:
        opts = dict(_watch_state["opts"])
        interval = max(1, int(_watch_state.get("interval_minutes") or 15))
        _watch_runtime["status"] = "running"
        _watch_runtime["progress"] = 1
        _watch_runtime["message"] = "Watch scan starting..."
        _watch_runtime["logs"] = [f"[{_ts_label()}] Watch scan started."]
        _watch_runtime["error"] = None

    def progress(message: str, pct: int = 0) -> None:
        _tlog("WATCH", f"({pct}%) {message}")
        with _lock:
            _watch_runtime["progress"] = int(pct)
            _watch_runtime["message"] = message
            logs = _watch_runtime["logs"]
            line = f"[{_ts_label()}] {message}"
            if not logs or logs[-1] != line:
                logs.append(line)
                if len(logs) > 80:
                    del logs[:-80]

    try:
        _tlog("WATCH", "Starting scheduled watch scan...")
        result = asyncio.run(run_scan(opts, progress))
        result, new_jobs, new_comps = _annotate_and_track(result)
        _log_results_summary("WATCH", result, new_jobs, new_comps)
        now_dt = datetime.now(timezone.utc)
        next_dt = now_dt + timedelta(minutes=interval)
        with _lock:
            _watch_state["last_run_at"] = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            _watch_state["next_run_at"] = next_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            _watch_runtime["status"] = "idle"
            _watch_runtime["progress"] = 100
            _watch_runtime["new_jobs_count"] = new_jobs
            _watch_runtime["new_companies_count"] = new_comps
            msg = (
                f"Done: {result['stats']['shown']} roles shown "
                f"({new_jobs} new, {new_comps} new companies), "
                f"{result['stats']['hidden_scam']} hidden as spam/scam."
            )
            _watch_runtime["message"] = msg
            _watch_runtime["logs"].append(f"[{_ts_label()}] {msg}")
            _save_watch_state()
    except Exception as ex:  # noqa: BLE001
        with _lock:
            _watch_runtime["status"] = "error"
            _watch_runtime["error"] = f"{type(ex).__name__}: {ex}"
            _watch_runtime["message"] = f"Watch scan failed: {ex}"
            _watch_runtime["logs"].append(f"[{_ts_label()}] ERROR: {ex}")


def _is_mass_or_top_hire(j: dict) -> bool:
    src = (j.get("source") or "").lower()
    if src in ("offcampusjobs4u", "freshersnow", "freshersvoice"):
        return True
    if j.get("check") == "verified":
        return True
    return False


def _send_mail_digest(sub: dict | None = None, test_only: bool = False, fresh_scan: bool = False) -> tuple[bool, str]:
    """Send structured HTML + text digest of mass hirings and >=60% ATS matches."""
    with _lock:
        m = dict(sub or _watch_state.get("mail") or _default_mail())
        res = _watch_state.get("last_result") or {}
        fallback_opts = dict(_watch_state.get("opts") or _default_opts())

    to_email = (m.get("to_email") or "").strip()
    smtp_host = (m.get("smtp_host") or "smtp.gmail.com").strip()
    smtp_port = int(m.get("smtp_port") or 587)
    smtp_user = (m.get("smtp_user") or to_email).strip()
    smtp_pass = m.get("smtp_pass") or ""

    if not to_email or not smtp_user or not smtp_pass:
        msg = "Missing email / SMTP user / app password."
        if to_email:
            db.update_sub_send_status(to_email, last_error=msg)
        return False, msg

    if fresh_scan or not res.get("jobs"):
        scan_opts = dict(fallback_opts)
        if isinstance(m.get("opts"), dict) and m["opts"]:
            scan_opts.update(m["opts"])
        _tlog("MAIL", f"Running background scan for {to_email}...")
        try:
            res = asyncio.run(run_scan(scan_opts, lambda msg, pct=0: _tlog("MAIL_SCAN", f"({pct}%) {msg}")))
            res, new_jobs, new_comps = _annotate_and_track(res)
            _log_results_summary("MAIL_SCAN", res, new_jobs, new_comps)
        except Exception as ex:  # noqa: BLE001
            err_msg = f"Scan failed: {type(ex).__name__}: {ex}"
            db.update_sub_send_status(to_email, last_error=err_msg)
            return False, err_msg

    all_jobs = list(res.get("jobs") or [])
    if not test_only and m.get("only_new", True) and all_jobs:
        all_keys = [_job_key(j) for j in all_jobs]
        unsent = db.filter_unsent_keys(to_email, all_keys)
        all_jobs = [j for j in all_jobs if _job_key(j) in unsent]

    # Separate important mass hirings (always at top) and >= 60% ATS matches
    mass_jobs = [j for j in all_jobs if _is_mass_or_top_hire(j)]
    has_ats = any(j.get("ats_score") is not None for j in all_jobs)
    if has_ats:
        ats_jobs = [
            j for j in all_jobs
            if not _is_mass_or_top_hire(j) and (j.get("ats_score") or 0) >= 60.0
        ]
        ats_jobs.sort(key=lambda x: -(x.get("ats_score") or 0))
    else:
        ats_jobs = [j for j in all_jobs if not _is_mass_or_top_hire(j)]

    mass_jobs.sort(key=lambda x: (-(x.get("ats_score") or 0), 0 if x.get("is_new") else 1))
    combined = (mass_jobs + ats_jobs)[:100]

    if not test_only and not combined:
        now_iso = _now_iso()
        today = datetime.now().strftime("%Y-%m-%d")
        db.update_sub_send_status(to_email, last_sent_at=now_iso, last_sent_date=today)
        return True, "No new mass hirings or >=60% matches to email."

    msg_obj = EmailMessage()
    msg_obj["From"] = smtp_user
    msg_obj["To"] = to_email
    if test_only:
        msg_obj["Subject"] = "[LastResort] Test Email — Mail Alerts Ready"
    else:
        msg_obj["Subject"] = f"[LastResort] {len(combined)} Jobs ({len(mass_jobs)} Mass/Verified, {len(ats_jobs)} >=60% Match)"

    def fmt_line(j: dict) -> str:
        ats = f"[{j['ats_score']}%] " if j.get("ats_score") is not None else ""
        nw = "[NEW] " if j.get("is_new") else ""
        return f"- {nw}{ats}{j.get('company')} — {j.get('title')} ({j.get('level')}, {j.get('location')}, {j.get('source')}) -> {j.get('url')}"

    text_parts = []
    if test_only:
        text_parts.append("LastResort test email succeeded!\n")
    if mass_jobs:
        text_parts.append("=== IMPORTANT MASS HIRINGS & VERIFIED COMPANIES ===")
        text_parts.extend(fmt_line(j) for j in mass_jobs[:50])
        text_parts.append("")
    if ats_jobs:
        text_parts.append("=== TOP MATCHES (60%+ ATS) ===")
        text_parts.extend(fmt_line(j) for j in ats_jobs[:50])
    if not text_parts:
        text_parts.append("No matching roles found in the latest scan yet.")
    msg_obj.set_content("\n".join(text_parts))

    def html_rows(items: list[dict]) -> str:
        out = []
        for j in items:
            ats = f"{j['ats_score']}%" if j.get("ats_score") is not None else "—"
            nw = "<strong>[NEW]</strong> " if j.get("is_new") else ""
            out.append(
                f"<tr>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'>{ats}</td>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'>{nw}{j.get('company','')}</td>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'>{j.get('title','')}</td>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'>{j.get('level','')}</td>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'>{j.get('location','')}</td>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'>{j.get('source','')}</td>"
                f"<td style='padding:6px 8px;border-bottom:1px solid #ddd;'><a href='{j.get('url','')}'>Apply</a></td>"
                f"</tr>"
            )
        return "".join(out)

    html_sections = ["<div style='font-family:monospace;font-size:13px;color:#111;'>"]
    if test_only:
        html_sections.append("<p><strong>LastResort Test Email:</strong> Your mail alerts are working.</p>")
    if mass_jobs:
        html_sections.append("<h3>Important Mass Hirings &amp; Verified Companies</h3>")
        html_sections.append(
            "<table style='border-collapse:collapse;width:100%;'>"
            "<tr style='background:#f4f4f4;text-align:left;'>"
            "<th style='padding:6px 8px;'>ATS</th><th style='padding:6px 8px;'>Company</th>"
            "<th style='padding:6px 8px;'>Role</th><th style='padding:6px 8px;'>Type</th>"
            "<th style='padding:6px 8px;'>Location</th><th style='padding:6px 8px;'>Source</th>"
            "<th style='padding:6px 8px;'>Link</th></tr>"
            + html_rows(mass_jobs[:50]) + "</table>"
        )
    if ats_jobs:
        html_sections.append("<h3>Top Matches (60%+ ATS)</h3>")
        html_sections.append(
            "<table style='border-collapse:collapse;width:100%;'>"
            "<tr style='background:#f4f4f4;text-align:left;'>"
            "<th style='padding:6px 8px;'>ATS</th><th style='padding:6px 8px;'>Company</th>"
            "<th style='padding:6px 8px;'>Role</th><th style='padding:6px 8px;'>Type</th>"
            "<th style='padding:6px 8px;'>Location</th><th style='padding:6px 8px;'>Source</th>"
            "<th style='padding:6px 8px;'>Link</th></tr>"
            + html_rows(ats_jobs[:50]) + "</table>"
        )
    html_sections.append("</div>")
    msg_obj.add_alternative("".join(html_sections), subtype="html")

    try:
        ctx = ssl.create_default_context()
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, context=ctx, timeout=25) as srv:
                srv.login(smtp_user, smtp_pass)
                srv.send_message(msg_obj)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=25) as srv:
                srv.starttls(context=ctx)
                srv.login(smtp_user, smtp_pass)
                srv.send_message(msg_obj)
        now_iso = _now_iso()
        today = datetime.now().strftime("%Y-%m-%d")
        db.update_sub_send_status(to_email, last_sent_at=now_iso, last_sent_date=today)
        if not test_only and combined:
            db.mark_keys_sent(to_email, [_job_key(j) for j in combined])
        with _lock:
            _watch_state["mail"]["last_sent_at"] = now_iso
            _watch_state["mail"]["last_sent_date"] = today
            _watch_state["mail"]["last_error"] = None
            _save_watch_state()
        ok_msg = f"Sent {len(combined) if not test_only else 'test'} email to {to_email}."
        _tlog("MAIL", ok_msg)
        return True, ok_msg
    except Exception as ex:  # noqa: BLE001
        err_msg = f"{type(ex).__name__}: {ex}"
        db.update_sub_send_status(to_email, last_error=err_msg)
        with _lock:
            _watch_state["mail"]["last_error"] = err_msg
            _save_watch_state()
        _tlog("MAIL", f"ERROR: {err_msg}")
        return False, err_msg


def _maybe_send_scheduled_mail() -> None:
    subs = db.list_enabled_subs()
    for m in subs:
        mode = m.get("mode", "interval")
        if mode == "daily_time":
            target = (m.get("daily_time") or "09:00").strip()
            now_local = datetime.now()
            today = now_local.strftime("%Y-%m-%d")
            if m.get("last_sent_date") == today:
                continue
            if now_local.strftime("%H:%M") >= target:
                _send_mail_digest(sub=m, test_only=False, fresh_scan=True)
        else:
            interval = max(1, int(m.get("interval_minutes") or 60))
            last_sent = m.get("last_sent_at")
            if last_sent:
                try:
                    last_dt = datetime.strptime(last_sent, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    if (datetime.now(timezone.utc) - last_dt).total_seconds() < interval * 60:
                        continue
                except Exception:
                    pass
            _send_mail_digest(sub=m, test_only=False, fresh_scan=True)


def _watch_loop() -> None:
    while True:
        with _lock:
            enabled = bool(_watch_state.get("enabled", True))
            interval = max(1, int(_watch_state.get("interval_minutes") or 15))
            last_run = _watch_state.get("last_run_at")

        if enabled:
            should_run = True
            if last_run:
                try:
                    last_dt = datetime.strptime(last_run, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
                    if elapsed < interval * 60:
                        should_run = False
                except Exception:
                    should_run = True
            if should_run:
                _run_watch_once()
        _maybe_send_scheduled_mail()

        with _lock:
            interval = max(1, int(_watch_state.get("interval_minutes") or 15))
        _watch_wake.wait(timeout=min(60, interval * 60))
        _watch_wake.clear()


def ensure_watcher_started() -> None:
    global _watcher_started
    with _lock:
        if _watcher_started:
            return
        _watcher_started = True
    threading.Thread(target=_watch_loop, daemon=True).start()


def _new_job() -> str:
    jid = uuid.uuid4().hex[:12]
    with _lock:
        _jobs[jid] = {
            "id": jid,
            "status": "queued",
            "cancelled": False,
            "progress": 0,
            "message": "Queued",
            "logs": [f"[{_ts_label()}] Scan queued."],
            "started_at": _now_iso(),
            "result": None,
            "error": None,
        }
    return jid


def _is_cancelled(jid: str) -> bool:
    with _lock:
        return bool((_jobs.get(jid) or {}).get("cancelled"))


def _update(jid: str, **kw) -> None:
    with _lock:
        if jid in _jobs:
            _jobs[jid].update(kw)


def _append_log(jid: str, message: str) -> None:
    with _lock:
        if jid in _jobs:
            logs = _jobs[jid]["logs"]
            line = f"[{_ts_label()}] {message}"
            if not logs or logs[-1] != line:
                logs.append(line)
                if len(logs) > 80:
                    del logs[:-80]


def _worker(jid: str, opts: dict) -> None:
    tag = f"SCAN:{jid[:6]}"

    def progress(message: str, pct: int = 0) -> None:
        if _is_cancelled(jid):
            return
        _tlog(tag, f"({pct}%) {message}")
        _update(jid, status="running", message=message, progress=int(pct))
        _append_log(jid, message)

    try:
        _update(jid, status="running", message="Starting scan...", progress=1)
        _append_log(jid, "Starting manual scan...")
        _tlog(tag, f"Starting manual scan (query='{opts.get('query', '')}', role_tags={opts.get('role_tags')}, loc_modes={opts.get('location_modes')}, has_resume={bool(opts.get('resume_text'))})")
        result = asyncio.run(run_scan(opts, progress, is_cancelled=lambda: _is_cancelled(jid)))
        if _is_cancelled(jid):
            _tlog(tag, "Scan cancelled.")
            return
        result, new_jobs, new_comps = _annotate_and_track(result)
        _log_results_summary(tag, result, new_jobs, new_comps)
        now_dt = datetime.now(timezone.utc)
        with _lock:
            interval = max(1, int(_watch_state.get("interval_minutes") or 15))
            _watch_state["last_run_at"] = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            _watch_state["next_run_at"] = (now_dt + timedelta(minutes=interval)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _save_watch_state()
        msg = (
            f"Done: {result['stats']['shown']} roles shown "
            f"({new_jobs} new, {new_comps} new companies), "
            f"{result['stats']['hidden_scam']} hidden as spam/scam."
        )
        _append_log(jid, msg)
        _update(jid, status="done", progress=100, message=msg, result=result)
    except asyncio.CancelledError:
        _tlog(tag, "Scan cancelled by user.")
        _append_log(jid, "Scan cancelled.")
        _update(jid, status="cancelled", message="Scan cancelled.")
    except Exception as ex:  # noqa: BLE001
        _tlog(tag, f"ERROR: {type(ex).__name__}: {ex}")
        _append_log(jid, f"ERROR: {type(ex).__name__}: {ex}")
        _update(jid, status="error", message="Scan failed", error=f"{type(ex).__name__}: {ex}")


@app.get("/")
def index():
    ensure_watcher_started()
    resp = send_from_directory(WEB, "index.html")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.get("/api/sources")
def sources():
    return jsonify({"sources": [{"id": k, "label": v} for k, v in SOURCE_LABELS.items()]})


@app.get("/api/watch")
def get_watch():
    ensure_watcher_started()
    with _lock:
        return jsonify({
            "enabled": _watch_state["enabled"],
            "interval_minutes": _watch_state["interval_minutes"],
            "opts": _watch_state["opts"],
            "last_run_at": _watch_state["last_run_at"],
            "next_run_at": _watch_state["next_run_at"],
            "tracked_companies": len(_watch_state["seen_companies"]),
            "tracked_jobs": len(_watch_state["seen_jobs"]),
            "runtime": dict(_watch_runtime),
            "last_result": _watch_state["last_result"],
        })


@app.post("/api/watch")
def update_watch():
    ensure_watcher_started()
    body = request.get_json(silent=True) or {}
    with _lock:
        if "enabled" in body:
            _watch_state["enabled"] = bool(body["enabled"])
        if "interval_minutes" in body:
            _watch_state["interval_minutes"] = max(1, min(180, int(body["interval_minutes"] or 15)))
        if "opts" in body and isinstance(body["opts"], dict):
            _watch_state["opts"] = _parse_opts(body["opts"])
        if body.get("run_now"):
            _watch_state["last_run_at"] = None
        _save_watch_state()
    _watch_wake.set()
    return get_watch()


@app.post("/api/scan")
def start_scan():
    ensure_watcher_started()
    body = request.get_json(silent=True) or {}
    opts = _parse_opts(body)
    with _lock:
        _watch_state["opts"] = opts
        if "auto_watch" in body:
            _watch_state["enabled"] = bool(body["auto_watch"])
        if "interval_minutes" in body:
            _watch_state["interval_minutes"] = max(1, min(180, int(body["interval_minutes"] or 15)))
        _save_watch_state()
    _watch_wake.set()
    jid = _new_job()
    threading.Thread(target=_worker, args=(jid, opts), daemon=True).start()
    return jsonify({"id": jid, "status": "queued"})


@app.get("/api/scan/<jid>")
def scan_status(jid: str):
    with _lock:
        job = _jobs.get(jid)
        if not job:
            return jsonify({"error": "unknown scan id"}), 404
        return jsonify(job)


@app.post("/api/scan/<jid>/cancel")
def cancel_scan(jid: str):
    with _lock:
        job = _jobs.get(jid)
        if not job:
            return jsonify({"error": "unknown scan id"}), 404
        job["cancelled"] = True
        if job["status"] in ("queued", "running"):
            job["status"] = "cancelled"
            job["message"] = "Scan cancelled."
        return jsonify({"ok": True, "id": jid, "status": job["status"]})


# --------------------------------------------------------------------------- AI Agent API
@app.get("/api/mail")
def get_mail():
    email = (request.args.get("email") or "").strip().lower()
    sub = db.get_sub(email) if email else None
    m = dict(sub) if sub else _default_mail()
    has_pass = bool(m.get("smtp_pass"))
    m["smtp_pass"] = ""
    m["to_email"] = ""
    m["smtp_user"] = ""
    m["has_pass"] = has_pass
    return jsonify(m)


@app.post("/api/mail")
def save_mail():
    body = request.get_json(silent=True) or {}
    to_email = (body.get("to_email") or "").strip().lower()
    if not to_email:
        return jsonify({"ok": False, "error": "My Email is required"}), 400
    payload = {
        "to_email": to_email,
        "smtp_host": (body.get("smtp_host") or "smtp.gmail.com").strip(),
        "smtp_port": int(body.get("smtp_port") or 587),
        "smtp_user": (body.get("smtp_user") or to_email).strip(),
        "smtp_pass": body.get("smtp_pass") or "",
        "mode": (body.get("mode") or "interval").strip(),
        "interval_minutes": max(1, min(1440, int(body.get("interval_minutes") or 60))),
        "daily_time": (body.get("daily_time") or "09:00").strip(),
        "only_new": bool(body.get("only_new", True)),
        "enabled": bool(body.get("enabled", False)),
        "opts": _parse_opts(body["opts"]) if isinstance(body.get("opts"), dict) else None,
    }
    saved = db.upsert_sub(payload)
    _watch_wake.set()
    saved["smtp_pass"] = ""
    saved["to_email"] = ""
    saved["smtp_user"] = ""
    saved["has_pass"] = bool(db.get_sub(to_email).get("smtp_pass"))
    return jsonify(saved)


@app.post("/api/mail/send")
def send_mail_now():
    body = request.get_json(silent=True) or {}
    to_email = (body.get("to_email") or "").strip().lower()
    sub = db.get_sub(to_email) if to_email else None
    ok, msg = _send_mail_digest(sub=sub, test_only=bool(body.get("test_only", False)), fresh_scan=False)
    return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@app.get("/api/mail/cron")
def mail_cron():
    """Trigger scheduled mail checks (for Vercel Cron or external cron services)."""
    secret = os.environ.get("CRON_SECRET")
    if secret and request.args.get("secret") != secret and request.headers.get("Authorization") != f"Bearer {secret}":
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    _maybe_send_scheduled_mail()
    return jsonify({"ok": True, "checked_subs": len(db.list_enabled_subs())})


@app.get("/api/agent")
@app.get("/api/agent/schema")
def agent_schema():
    """Self-describing API manifest for AI agents managing LastResort."""
    return jsonify({
        "name": "LastResort",
        "description": "Fresher & internship aggregator with local TF-IDF+BM25 ATS matching, online scam check, and 15-min watcher.",
        "endpoints": {
            "GET /api/agent/status": "Current watcher state, active scans, config, and latest stats.",
            "GET /api/agent/results": "Query latest jobs (?limit=50&min_ats=0&level=internship|fresher&loc_bucket=...&only_new=true&q=...).",
            "GET /api/agent/logs": "Read terminal/scan log lines (?limit=100).",
            "POST /api/agent/scan": "Run a scan. Pass wait=true for synchronous results, or wait=false for async job id.",
            "POST /api/agent/config": "Update watcher enabled, interval_minutes, run_now, and opts (resume_text, role_tags, location_modes, sources).",
            "POST /api/agent/reset": "Reset tracked history (seen=true, results=true, resume=true).",
        },
        "available_sources": list(ALL_SOURCES),
        "available_role_tags": list(ROLE_TAG_KEYWORDS),
        "available_location_modes": list(ALL_LOCATION_MODES),
        "available_levels": ["internship", "fresher"],
    })


@app.get("/api/agent/status")
def agent_status():
    ensure_watcher_started()
    with _lock:
        last_res = _watch_state.get("last_result") or {}
        active_jobs = [
            {"id": j["id"], "status": j["status"], "progress": j["progress"], "message": j["message"]}
            for j in _jobs.values()
        ][-10:]
        opts = dict(_watch_state["opts"])
        opts["resume_length"] = len(opts.get("resume_text") or "")
        return jsonify({
            "project": "LastResort",
            "watcher": {
                "enabled": _watch_state["enabled"],
                "interval_minutes": _watch_state["interval_minutes"],
                "last_run_at": _watch_state["last_run_at"],
                "next_run_at": _watch_state["next_run_at"],
                "tracked_companies": len(_watch_state["seen_companies"]),
                "tracked_jobs": len(_watch_state["seen_jobs"]),
                "runtime": {k: v for k, v in _watch_runtime.items() if k != "logs"},
            },
            "opts": opts,
            "last_stats": last_res.get("stats"),
            "recent_scans": active_jobs,
        })


@app.get("/api/agent/logs")
def agent_logs():
    limit = max(1, min(250, int(request.args.get("limit") or 100)))
    with _lock:
        return jsonify({"logs": _agent_logs[-limit:], "total": len(_agent_logs)})


@app.get("/api/agent/results")
def agent_results():
    ensure_watcher_started()
    limit = max(1, min(400, int(request.args.get("limit") or 50)))
    min_ats = float(request.args.get("min_ats") or 0)
    level = (request.args.get("level") or "").strip().lower()
    loc_bucket = (request.args.get("loc_bucket") or "").strip().lower()
    only_new = (request.args.get("only_new") or "").lower() in ("1", "true", "yes")
    q = (request.args.get("q") or "").strip().lower()

    with _lock:
        res = _watch_state.get("last_result")
    if not res:
        return jsonify({"jobs": [], "hidden": [], "stats": None, "message": "No scan results yet."})

    jobs = res.get("jobs") or []
    filtered = []
    for j in jobs:
        if min_ats and (j.get("ats_score") or 0) < min_ats:
            continue
        if level and (j.get("level") or "").lower() != level:
            continue
        if loc_bucket and (j.get("loc_bucket") or "").lower() != loc_bucket:
            continue
        if only_new and not j.get("is_new"):
            continue
        if q and q not in f"{j.get('company', '')} {j.get('title', '')} {j.get('snippet', '')}".lower():
            continue
        filtered.append(j)

    return jsonify({
        "generated_at": res.get("generated_at"),
        "stats": res.get("stats"),
        "matched_count": len(filtered),
        "jobs": filtered[:limit],
        "hidden": res.get("hidden") or [],
    })


@app.post("/api/agent/config")
def agent_config():
    return update_watch()


@app.post("/api/agent/scan")
def agent_scan():
    ensure_watcher_started()
    body = request.get_json(silent=True) or {}
    wait = bool(body.get("wait", False))
    with _lock:
        merged = dict(_watch_state["opts"])
    merged.update({k: v for k, v in body.items() if k != "wait"})
    opts = _parse_opts(merged)

    if not wait:
        with _lock:
            _watch_state["opts"] = opts
            _save_watch_state()
        jid = _new_job()
        threading.Thread(target=_worker, args=(jid, opts), daemon=True).start()
        return jsonify({"id": jid, "status": "queued", "poll_url": f"/api/scan/{jid}"})

    tag = "AGENT_SCAN"
    _tlog(tag, "Starting synchronous agent scan...")
    result = asyncio.run(run_scan(opts, lambda msg, pct=0: _tlog(tag, f"({pct}%) {msg}")))
    result, new_jobs, new_comps = _annotate_and_track(result)
    _log_results_summary(tag, result, new_jobs, new_comps)
    with _lock:
        _watch_state["opts"] = opts
        _save_watch_state()
    return jsonify(result)


@app.post("/api/agent/reset")
def agent_reset():
    body = request.get_json(silent=True) or {}
    with _lock:
        if body.get("seen", True):
            _watch_state["seen_jobs"] = {}
            _watch_state["seen_companies"] = {}
        if body.get("results", False):
            _watch_state["last_result"] = None
        if body.get("resume", False):
            _watch_state["opts"]["resume_text"] = ""
        _save_watch_state()
    _tlog("AGENT", f"Reset state: {body}")
    return jsonify({"ok": True, "tracked_jobs": len(_watch_state["seen_jobs"]), "tracked_companies": len(_watch_state["seen_companies"])})


# --------------------------------------------------------------------------- Workstation API
@app.get("/api/profile")
def api_get_profile():
    p = profile_store.load_profile()
    # Mask API key in GET
    cfg = dict(p.get("settings") or {})
    cfg["has_api_key"] = bool(cfg.get("ai_api_key"))
    cfg["ai_api_key"] = ""
    p["settings"] = cfg
    return jsonify(p)


@app.put("/api/profile")
def api_save_profile():
    body = request.get_json(silent=True) or {}
    if isinstance(body.get("settings"), dict) and not body["settings"].get("ai_api_key"):
        # Preserve existing API key if blank
        cur_key = (profile_store.load_profile().get("settings") or {}).get("ai_api_key", "")
        body["settings"]["ai_api_key"] = cur_key
    saved = profile_store.save_profile(body)
    cfg = dict(saved.get("settings") or {})
    cfg["has_api_key"] = bool(cfg.get("ai_api_key"))
    cfg["ai_api_key"] = ""
    saved["settings"] = cfg
    return jsonify(saved)


@app.post("/api/jobs/analyze")
def api_analyze_job():
    job = request.get_json(silent=True) or {}
    profile = profile_store.load_profile()
    jd_info = eligibility.extract_jd_info(job.get("company", ""), job.get("title", ""), job.get("description", ""))
    analysis = eligibility.check_eligibility(jd_info, profile)
    return jsonify(analysis)


@app.post("/api/resumes/generate")
def api_generate_resume():
    job = request.get_json(silent=True) or {}
    profile = profile_store.load_profile()
    res = tailor.tailor_resume(job, profile)
    analysis = res["analysis"]
    tailored = res["tailored"]

    jk = _job_key(job)
    ver = db.next_resume_version(jk)
    files = resume_gen.build_and_save_resume(job, tailored, profile, analysis, version=ver)
    rid = uuid.uuid4().hex[:12]
    rec = db.save_resume_record({
        "id": rid,
        "job_key": jk,
        "company": job.get("company") or "Company",
        "title": job.get("title") or "Role",
        "content": tailored,
        "analysis": analysis,
        "tex_path": files["tex_path"],
        "pdf_path": files["pdf_path"],
        "folder_path": files["folder_path"],
        "compiler": files["compiler"],
        "version": ver,
    })
    db.upsert_application({
        "id": uuid.uuid4().hex[:12],
        "job_key": jk,
        "company": job.get("company") or "Company",
        "title": job.get("title") or "Role",
        "location": job.get("location") or "",
        "url": job.get("url") or "",
        "source": job.get("source") or "",
        "jd_text": job.get("description") or "",
        "resume_id": rid,
        "pdf_path": files["pdf_path"],
        "status": "ready",
    })
    _tlog("RESUME", f"Generated v{ver} ({files['compiler']}) -> {files['pdf_path']}")
    return jsonify(rec)


@app.put("/api/resumes/<rid>")
def api_update_resume(rid: str):
    existing = db.get_resume_record(rid)
    if not existing:
        return jsonify({"error": "resume not found"}), 404
    body = request.get_json(silent=True) or {}
    profile = profile_store.load_profile()
    validated = tailor.validate_tailored(body, profile)
    job = {"company": existing["company"], "title": existing["title"], "description": ""}
    files = resume_gen.build_and_save_resume(
        job, validated, profile, existing.get("analysis") or {}, version=existing.get("version") or 1
    )
    rec = db.save_resume_record({
        "id": rid,
        "job_key": existing["job_key"],
        "company": existing["company"],
        "title": existing["title"],
        "content": validated,
        "analysis": existing.get("analysis") or {},
        "tex_path": files["tex_path"],
        "pdf_path": files["pdf_path"],
        "folder_path": files["folder_path"],
        "compiler": files["compiler"],
        "version": existing.get("version") or 1,
    })
    return jsonify(rec)


@app.get("/api/resumes")
def api_list_resumes():
    return jsonify({"resumes": db.list_resumes()})


@app.get("/api/resumes/<rid>/pdf")
def api_get_resume_pdf(rid: str):
    rec = db.get_resume_record(rid)
    if not rec:
        return jsonify({"error": "resume not found"}), 404
    pdf_path = Path(rec["pdf_path"])
    if not pdf_path.exists():
        return jsonify({"error": "pdf file missing on disk"}), 404
    as_dl = request.args.get("download") in ("1", "true")
    return send_file(str(pdf_path), mimetype="application/pdf", as_attachment=as_dl, download_name=pdf_path.name)


@app.post("/api/resumes/<rid>/open-folder")
def api_open_resume_folder(rid: str):
    rec = db.get_resume_record(rid)
    if not rec:
        return jsonify({"error": "resume not found"}), 404
    folder = Path(rec["pdf_path"]).parent
    if not folder.exists():
        return jsonify({"error": "folder not found"}), 404
    try:
        if os.name == "nt":
            os.startfile(str(folder))  # noqa: S606
        else:
            import subprocess
            subprocess.Popen(["xdg-open", str(folder)])  # noqa: S603,S607
        return jsonify({"ok": True, "folder": str(folder)})
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex), "folder": str(folder)}), 500


@app.get("/api/applications")
def api_list_applications():
    return jsonify({"applications": db.list_applications()})


@app.post("/api/applications")
def api_save_application():
    body = request.get_json(silent=True) or {}
    jk = body.get("job_key") or _job_key(body)
    rec = db.upsert_application({
        "id": uuid.uuid4().hex[:12],
        "job_key": jk,
        "company": body.get("company") or "",
        "title": body.get("title") or "",
        "location": body.get("location") or "",
        "url": body.get("url") or "",
        "source": body.get("source") or "",
        "jd_text": body.get("jd_text") or body.get("description") or "",
        "resume_id": body.get("resume_id") or "",
        "pdf_path": body.get("pdf_path") or "",
        "status": body.get("status") or "saved",
        "notes": body.get("notes") or "",
        "recruiter": body.get("recruiter") or "",
    })
    return jsonify(rec)


@app.patch("/api/applications/<aid>")
def api_patch_application(aid: str):
    body = request.get_json(silent=True) or {}
    rec = db.update_application(aid, body)
    if not rec:
        return jsonify({"error": "application not found"}), 404
    return jsonify(rec)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 5000)))
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()
    ensure_watcher_started()
    print(f"\n  LastResort GUI -> http://{args.host}:{args.port}\n")
    app.run(host=args.host, port=args.port, debug=args.debug, threaded=True)


if __name__ == "__main__":
    main()
