"""SQLite persistence for LastResort mail subscriptions & per-subscriber sent history.

Stores subscriber schedules, SMTP settings, saved search/resume options, and
sent job keys in `data/lastresort.db` so background mail alerts work 24/7
regardless of whether anyone has the website open.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_db_path() -> Path:
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return Path(tempfile.gettempdir()) / "lastresort.db"
    data_dir = ROOT / "data"
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / ".write_test"
        probe.write_text("1", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return data_dir / "lastresort.db"
    except Exception:
        return Path(tempfile.gettempdir()) / "lastresort.db"


DB_PATH = _resolve_db_path()

_db_lock = threading.Lock()
_inited = False


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    global _inited
    with _db_lock:
        if _inited:
            return
        with _conn() as c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS mail_subs (
                    to_email TEXT PRIMARY KEY,
                    smtp_host TEXT NOT NULL DEFAULT 'smtp.gmail.com',
                    smtp_port INTEGER NOT NULL DEFAULT 587,
                    smtp_user TEXT NOT NULL DEFAULT '',
                    smtp_pass TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT 'interval',
                    interval_minutes INTEGER NOT NULL DEFAULT 60,
                    daily_time TEXT NOT NULL DEFAULT '09:00',
                    only_new INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    opts_json TEXT NOT NULL DEFAULT '{}',
                    last_sent_at TEXT,
                    last_sent_date TEXT,
                    last_error TEXT,
                    updated_at TEXT NOT NULL
                )
            """)
            c.execute("""
                CREATE TABLE IF NOT EXISTS sent_mail_jobs (
                    to_email TEXT NOT NULL,
                    job_key TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY (to_email, job_key)
                )
            """)
        _inited = True


def upsert_sub(data: dict) -> dict:
    init_db()
    to_email = (data.get("to_email") or "").strip().lower()
    if not to_email:
        raise ValueError("to_email is required")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _db_lock, _conn() as c:
        existing = c.execute("SELECT * FROM mail_subs WHERE to_email = ?", (to_email,)).fetchone()
        smtp_pass = data.get("smtp_pass") or (existing["smtp_pass"] if existing else "")
        opts_json = json.dumps(data.get("opts")) if isinstance(data.get("opts"), dict) else (
            existing["opts_json"] if existing else "{}"
        )
        c.execute("""
            INSERT INTO mail_subs (
                to_email, smtp_host, smtp_port, smtp_user, smtp_pass,
                mode, interval_minutes, daily_time, only_new, enabled,
                opts_json, last_sent_at, last_sent_date, last_error, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(to_email) DO UPDATE SET
                smtp_host = excluded.smtp_host,
                smtp_port = excluded.smtp_port,
                smtp_user = excluded.smtp_user,
                smtp_pass = excluded.smtp_pass,
                mode = excluded.mode,
                interval_minutes = excluded.interval_minutes,
                daily_time = excluded.daily_time,
                only_new = excluded.only_new,
                enabled = excluded.enabled,
                opts_json = excluded.opts_json,
                updated_at = excluded.updated_at
        """, (
            to_email,
            (data.get("smtp_host") or "smtp.gmail.com").strip(),
            int(data.get("smtp_port") or 587),
            (data.get("smtp_user") or to_email).strip(),
            smtp_pass,
            (data.get("mode") or "interval").strip(),
            max(1, min(1440, int(data.get("interval_minutes") or 60))),
            (data.get("daily_time") or "09:00").strip(),
            1 if data.get("only_new", True) else 0,
            1 if data.get("enabled", False) else 0,
            opts_json,
            existing["last_sent_at"] if existing else data.get("last_sent_at"),
            existing["last_sent_date"] if existing else data.get("last_sent_date"),
            existing["last_error"] if existing else None,
            now,
        ))
        row = c.execute("SELECT * FROM mail_subs WHERE to_email = ?", (to_email,)).fetchone()
        return _row_to_dict(row)


def get_sub(to_email: str) -> dict | None:
    init_db()
    with _db_lock, _conn() as c:
        row = c.execute("SELECT * FROM mail_subs WHERE to_email = ?", ((to_email or "").strip().lower(),)).fetchone()
        return _row_to_dict(row) if row else None


def list_enabled_subs() -> list[dict]:
    init_db()
    with _db_lock, _conn() as c:
        rows = c.execute("SELECT * FROM mail_subs WHERE enabled = 1").fetchall()
        return [_row_to_dict(r) for r in rows]


def update_sub_send_status(to_email: str, last_sent_at: str | None = None,
                           last_sent_date: str | None = None, last_error: str | None = None) -> None:
    init_db()
    with _db_lock, _conn() as c:
        if last_sent_at is not None:
            c.execute(
                "UPDATE mail_subs SET last_sent_at = ?, last_sent_date = ?, last_error = NULL WHERE to_email = ?",
                (last_sent_at, last_sent_date, to_email.lower()),
            )
        else:
            c.execute(
                "UPDATE mail_subs SET last_error = ? WHERE to_email = ?",
                (last_error, to_email.lower()),
            )


def filter_unsent_keys(to_email: str, keys: list[str]) -> set[str]:
    init_db()
    if not keys:
        return set()
    with _db_lock, _conn() as c:
        rows = c.execute(
            "SELECT job_key FROM sent_mail_jobs WHERE to_email = ?",
            (to_email.lower(),),
        ).fetchall()
        sent = {r["job_key"] for r in rows}
    return {k for k in keys if k not in sent}


def mark_keys_sent(to_email: str, keys: list[str]) -> None:
    init_db()
    if not keys:
        return
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _db_lock, _conn() as c:
        c.executemany(
            "INSERT OR IGNORE INTO sent_mail_jobs (to_email, job_key, sent_at) VALUES (?, ?, ?)",
            [(to_email.lower(), k, now) for k in keys],
        )


def _row_to_dict(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["enabled"] = bool(d.get("enabled"))
    d["only_new"] = bool(d.get("only_new"))
    try:
        d["opts"] = json.loads(d.pop("opts_json", "{}") or "{}")
    except Exception:
        d["opts"] = {}
    return d
