"""User authentication and role data access functions."""

from __future__ import annotations

from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from app.db import get_db


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_user_by_id(user_id: int) -> dict | None:
    row = get_db().execute("SELECT * FROM users WHERE id = ?;", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_by_username(username: str) -> dict | None:
    row = get_db().execute(
        "SELECT * FROM users WHERE LOWER(username) = LOWER(?);", (username.strip(),)
    ).fetchone()
    return dict(row) if row else None


def list_users() -> list[dict]:
    rows = get_db().execute("SELECT id, username, display_name, role, active, created_at FROM users ORDER BY id ASC;").fetchall()
    return [dict(r) for r in rows]


def verify_admin_credentials(username: str, password: str) -> dict | None:
    user = get_user_by_username(username)
    if not user or not user["active"] or user["role"] != "admin":
        return None
    if check_password_hash(user["password_hash"], password):
        return user
    return None


def verify_staff_pin(pin: str) -> dict | None:
    clean_pin = (pin or "").strip()
    if not clean_pin:
        return None
    rows = get_db().execute(
        "SELECT * FROM users WHERE role IN ('staff', 'admin') AND active = 1 AND pin_hash IS NOT NULL;"
    ).fetchall()
    for row in rows:
        if check_password_hash(row["pin_hash"], clean_pin):
            return dict(row)
    return None


def get_default_shared_staff_user() -> dict | None:
    row = get_db().execute(
        "SELECT * FROM users WHERE role = 'staff' AND active = 1 ORDER BY id ASC LIMIT 1;"
    ).fetchone()
    return dict(row) if row else None


def update_staff_pin(user_id: int, new_pin: str) -> None:
    db = get_db()
    db.execute(
        "UPDATE users SET pin_hash = ? WHERE id = ?;",
        (generate_password_hash(new_pin.strip()), user_id),
    )
    db.commit()


def update_admin_password(user_id: int, new_password: str) -> None:
    db = get_db()
    db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ? AND role = 'admin';",
        (generate_password_hash(new_password), user_id),
    )
    db.commit()


def create_staff_user(username: str, display_name: str, pin: str) -> int:
    db = get_db()
    cur = db.execute(
        """
        INSERT INTO users (username, display_name, password_hash, pin_hash, role, active, created_at)
        VALUES (?, ?, ?, ?, 'staff', 1, ?);
        """,
        (
            username.strip(),
            display_name.strip(),
            generate_password_hash(pin.strip() + "_unused_pw"),
            generate_password_hash(pin.strip()),
            _now_iso(),
        ),
    )
    db.commit()
    return int(cur.lastrowid)
