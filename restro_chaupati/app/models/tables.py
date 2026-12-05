"""DiningTable and TableSession data access functions."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from app.db import get_db


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def list_tables(*, active_only: bool = False) -> list[dict]:
    db = get_db()
    query = "SELECT * FROM dining_tables"
    if active_only:
        query += " WHERE active = 1"
    query += " ORDER BY table_code ASC;"
    return [dict(r) for r in db.execute(query).fetchall()]


def get_table_by_code(table_code: str, *, active_only: bool = True) -> dict | None:
    code = (table_code or "").strip().upper()
    if not code:
        return None
    db = get_db()
    query = "SELECT * FROM dining_tables WHERE UPPER(table_code) = ?"
    if active_only:
        query += " AND active = 1"
    row = db.execute(query + ";", (code,)).fetchone()
    return dict(row) if row else None


def get_table_by_id(table_id: int) -> dict | None:
    row = get_db().execute("SELECT * FROM dining_tables WHERE id = ?;", (table_id,)).fetchone()
    return dict(row) if row else None


def create_table(table_code: str, display_name: str, capacity: int = 4) -> dict:
    db = get_db()
    code = table_code.strip().upper()
    now = _now_iso()
    token = secrets.token_urlsafe(12)
    cur = db.execute(
        """
        INSERT INTO dining_tables (table_code, display_name, capacity, active, qr_token, created_at)
        VALUES (?, ?, ?, 1, ?, ?);
        """,
        (code, display_name.strip() or f"Table {code}", int(capacity), token, now),
    )
    db.commit()
    return get_table_by_id(int(cur.lastrowid))  # type: ignore[return-value]


def toggle_table_active(table_id: int, active: bool) -> None:
    db = get_db()
    db.execute("UPDATE dining_tables SET active = ? WHERE id = ?;", (1 if active else 0, table_id))
    db.commit()


def get_open_session_for_table(table_id: int) -> dict | None:
    row = get_db().execute(
        """
        SELECT * FROM table_sessions
        WHERE table_id = ? AND status IN ('OPEN', 'BILLING')
        ORDER BY id DESC LIMIT 1;
        """,
        (table_id,),
    ).fetchone()
    return dict(row) if row else None


def get_or_create_open_session(table_id: int, conn=None) -> dict:
    db = conn or get_db()
    row = db.execute(
        """
        SELECT * FROM table_sessions
        WHERE table_id = ? AND status IN ('OPEN', 'BILLING')
        ORDER BY id DESC LIMIT 1;
        """,
        (table_id,),
    ).fetchone()
    if row:
        return dict(row)
    now = _now_iso()
    cur = db.execute(
        "INSERT INTO table_sessions (table_id, opened_at, status) VALUES (?, ?, 'OPEN');",
        (table_id, now),
    )
    return dict(db.execute("SELECT * FROM table_sessions WHERE id = ?;", (cur.lastrowid,)).fetchone())
