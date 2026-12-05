"""Order, OrderItem, and OrderStatusAudit data access functions."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from app.db import get_db


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_order_by_id(order_id: int) -> dict | None:
    db = get_db()
    row = db.execute(
        """
        SELECT o.*, ts.table_id, ts.status AS session_status,
               dt.table_code, dt.display_name AS table_display_name
        FROM orders o
        JOIN table_sessions ts ON ts.id = o.table_session_id
        JOIN dining_tables dt ON dt.id = ts.table_id
        WHERE o.id = ?;
        """,
        (order_id,),
    ).fetchone()
    if not row:
        return None
    order = dict(row)
    items = db.execute(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY id ASC;",
        (order_id,),
    ).fetchall()
    order["items"] = [dict(i) for i in items]
    return order


def get_order_by_idempotency_key(idempotency_key: str) -> dict | None:
    if not idempotency_key:
        return None
    row = get_db().execute(
        "SELECT id FROM orders WHERE idempotency_key = ?;",
        (idempotency_key,),
    ).fetchone()
    if not row:
        return None
    return get_order_by_id(int(row["id"]))


def list_orders_for_session(table_session_id: int) -> list[dict]:
    db = get_db()
    rows = db.execute(
        """
        SELECT * FROM orders
        WHERE table_session_id = ?
        ORDER BY id ASC;
        """,
        (table_session_id,),
    ).fetchall()
    orders = []
    for r in rows:
        o = dict(r)
        items = db.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id ASC;",
            (o["id"],),
        ).fetchall()
        o["items"] = [dict(i) for i in items]
        orders.append(o)
    return orders


def list_active_orders_for_staff() -> list[dict]:
    """List orders belonging to open/billing sessions plus recent closed orders."""
    db = get_db()
    rows = db.execute(
        """
        SELECT o.*, ts.table_id, ts.status AS session_status,
               dt.table_code, dt.display_name AS table_display_name
        FROM orders o
        JOIN table_sessions ts ON ts.id = o.table_session_id
        JOIN dining_tables dt ON dt.id = ts.table_id
        WHERE ts.status IN ('OPEN', 'BILLING')
        ORDER BY
            CASE o.status
                WHEN 'New' THEN 1
                WHEN 'Accepted' THEN 2
                WHEN 'Preparing' THEN 3
                WHEN 'Ready' THEN 4
                WHEN 'Served' THEN 5
                ELSE 6
            END,
            o.id DESC;
        """
    ).fetchall()
    result = []
    for r in rows:
        o = dict(r)
        items = db.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id ASC;",
            (o["id"],),
        ).fetchall()
        o["items"] = [dict(i) for i in items]
        result.append(o)
    return result


def list_all_orders(limit: int = 100) -> list[dict]:
    db = get_db()
    rows = db.execute(
        """
        SELECT o.*, ts.table_id, ts.status AS session_status,
               dt.table_code, dt.display_name AS table_display_name
        FROM orders o
        JOIN table_sessions ts ON ts.id = o.table_session_id
        JOIN dining_tables dt ON dt.id = ts.table_id
        ORDER BY o.id DESC
        LIMIT ?;
        """,
        (int(limit),),
    ).fetchall()
    result = []
    for r in rows:
        o = dict(r)
        items = db.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id ASC;",
            (o["id"],),
        ).fetchall()
        o["items"] = [dict(i) for i in items]
        result.append(o)
    return result


def get_order_audit(order_id: int) -> list[dict]:
    rows = get_db().execute(
        """
        SELECT a.*, u.display_name AS user_display_name
        FROM order_status_audit a
        LEFT JOIN users u ON u.id = a.changed_by_user_id
        WHERE a.order_id = ?
        ORDER BY a.id ASC;
        """,
        (order_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def generate_order_number(conn) -> str:
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    prefix = f"RC-{today}-"
    row = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE order_number LIKE ?;",
        (prefix + "%",),
    ).fetchone()
    seq = int(row[0]) + 1
    candidate = f"{prefix}{seq:04d}"
    # Guard against race/collision
    while conn.execute("SELECT 1 FROM orders WHERE order_number = ?;", (candidate,)).fetchone():
        seq += 1
        candidate = f"{prefix}{seq:04d}"
    return candidate


def generate_public_token() -> str:
    return secrets.token_urlsafe(24)
