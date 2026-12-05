"""Invoice and Payment data access helpers."""

from __future__ import annotations

from app.db import get_db


def get_invoice_by_id(invoice_id: int) -> dict | None:
    row = get_db().execute(
        """
        SELECT inv.*, ts.table_id, ts.status AS session_status,
               dt.table_code, dt.display_name AS table_display_name
        FROM invoices inv
        JOIN table_sessions ts ON ts.id = inv.table_session_id
        JOIN dining_tables dt ON dt.id = ts.table_id
        WHERE inv.id = ?;
        """,
        (invoice_id,),
    ).fetchone()
    return dict(row) if row else None


def list_invoices_for_session(table_session_id: int) -> list[dict]:
    rows = get_db().execute(
        """
        SELECT * FROM invoices
        WHERE table_session_id = ?
        ORDER BY id ASC;
        """,
        (table_session_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_payments_for_invoice(invoice_id: int) -> list[dict]:
    rows = get_db().execute(
        """
        SELECT p.*, u.display_name AS recorded_by_name
        FROM payments p
        LEFT JOIN users u ON u.id = p.recorded_by_user_id
        WHERE p.invoice_id = ?
        ORDER BY p.id ASC;
        """,
        (invoice_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_payment_by_id(payment_id: int) -> dict | None:
    row = get_db().execute(
        """
        SELECT p.*, inv.table_session_id, ts.table_id
        FROM payments p
        JOIN invoices inv ON inv.id = p.invoice_id
        JOIN table_sessions ts ON ts.id = inv.table_session_id
        WHERE p.id = ?;
        """,
        (payment_id,),
    ).fetchone()
    return dict(row) if row else None


def get_payment_by_gateway_ref(gateway_reference: str) -> dict | None:
    if not gateway_reference:
        return None
    row = get_db().execute(
        "SELECT * FROM payments WHERE gateway_reference = ?;",
        (gateway_reference,),
    ).fetchone()
    return dict(row) if row else None
