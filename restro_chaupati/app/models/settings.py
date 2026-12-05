"""Restaurant settings key-value access."""

from __future__ import annotations

from app.db import get_db


def get_all_settings() -> dict[str, str]:
    rows = get_db().execute("SELECT key, value FROM restaurant_settings;").fetchall()
    return {r["key"]: r["value"] for r in rows}


def get_setting(key: str, default: str = "") -> str:
    row = get_db().execute(
        "SELECT value FROM restaurant_settings WHERE key = ?;", (key,)
    ).fetchone()
    return row["value"] if row else default


def update_settings(values: dict[str, str]) -> None:
    db = get_db()
    for k, v in values.items():
        db.execute(
            """
            INSERT INTO restaurant_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value;
            """,
            (k, str(v)),
        )
    db.commit()
