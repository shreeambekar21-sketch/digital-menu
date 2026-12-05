"""Decimal-safe running bill calculation, invoice finalization, and session closure."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from app.db import get_db, transaction
from app.models.billing import get_invoice_by_id, list_invoices_for_session, list_payments_for_invoice
from app.models.orders import list_orders_for_session
from app.models.settings import get_all_settings
from app.utils.money import money_str, to_decimal

TWO_PLACES = Decimal("0.01")


class BillingError(ValueError):
    """Raised when a billing or invoice transition is invalid."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def calculate_bill_breakdown(
    *,
    lines: list[dict],
    discount: str | Decimal = "0.00",
    settings: dict[str, str] | None = None,
) -> dict:
    """Compute Decimal-safe subtotal, discount, taxable value, CGST/SGST, and final total."""
    cfg = settings or get_all_settings()

    subtotal = Decimal("0.00")
    for line in lines:
        unit = to_decimal(line["unit_price"])
        qty = int(line["quantity"])
        subtotal += (unit * qty).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    disc = to_decimal(discount)
    if disc < Decimal("0.00"):
        raise BillingError("Discount cannot be negative.")
    if disc > subtotal:
        raise BillingError("Discount cannot exceed subtotal.")

    net_after_discount = (subtotal - disc).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    svc_enabled = cfg.get("service_charge_enabled") == "1"
    svc_rate = to_decimal(cfg.get("service_charge_percent", "0.00")) if svc_enabled else Decimal("0.00")
    service_charge = (
        (net_after_discount * svc_rate / Decimal("100")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if svc_enabled and svc_rate > Decimal("0.00")
        else Decimal("0.00")
    )

    tax_base_input = (net_after_discount + service_charge).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    tax_enabled = cfg.get("tax_enabled") == "1" and cfg.get("tax_verified") == "1"
    tax_rate = to_decimal(cfg.get("tax_rate_percent", "0.00")) if tax_enabled else Decimal("0.00")
    tax_inclusive = cfg.get("tax_inclusive") == "1"
    tax_label = cfg.get("tax_label", "GST")

    if tax_enabled and tax_rate > Decimal("0.00"):
        if tax_inclusive:
            divisor = Decimal("1.00") + (tax_rate / Decimal("100"))
            taxable_value = (tax_base_input / divisor).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            total_tax = (tax_base_input - taxable_value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            final_total = tax_base_input
        else:
            taxable_value = tax_base_input
            total_tax = (taxable_value * tax_rate / Decimal("100")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            final_total = (taxable_value + total_tax).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

        cgst = (total_tax / Decimal("2")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sgst = (total_tax - cgst).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    else:
        taxable_value = tax_base_input
        cgst = Decimal("0.00")
        sgst = Decimal("0.00")
        final_total = tax_base_input

    return {
        "subtotal": money_str(subtotal),
        "discount": money_str(disc),
        "service_charge": money_str(service_charge),
        "taxable_value": money_str(taxable_value),
        "tax_enabled": tax_enabled,
        "tax_label": tax_label,
        "tax_rate_percent": money_str(tax_rate),
        "tax_inclusive": tax_inclusive,
        "cgst_amount": money_str(cgst),
        "sgst_amount": money_str(sgst),
        "total": money_str(final_total),
        "restaurant_identity": {
            "restaurant_name": cfg.get("restaurant_name", "RESTRO CHAUPATI"),
            "legal_name": cfg.get("legal_name", ""),
            "address": cfg.get("address", ""),
            "phone": cfg.get("phone", ""),
            "gstin": cfg.get("gstin", ""),
        },
    }


def collect_billable_lines_for_session(table_session_id: int) -> tuple[list[dict], list[dict]]:
    """Aggregate all non-cancelled order items in a TableSession."""
    orders = list_orders_for_session(table_session_id)
    billable_orders = [o for o in orders if o["status"] != "Cancelled"]
    lines: list[dict] = []
    for o in billable_orders:
        for item in o["items"]:
            unit = to_decimal(item["unit_price_snapshot"])
            qty = int(item["quantity"])
            lines.append(
                {
                    "order_id": o["id"],
                    "order_number": o["order_number"],
                    "menu_item_id": item["menu_item_id"],
                    "name": item["item_name_snapshot"],
                    "food_type": item["food_type_snapshot"],
                    "unit_price": money_str(unit),
                    "quantity": qty,
                    "line_total": money_str(unit * qty),
                }
            )
    return billable_orders, lines


def _next_invoice_number(conn) -> str:
    prefix_row = conn.execute(
        "SELECT value FROM restaurant_settings WHERE key = 'invoice_prefix';"
    ).fetchone()
    seq_row = conn.execute(
        "SELECT value FROM restaurant_settings WHERE key = 'next_invoice_seq';"
    ).fetchone()
    prefix = prefix_row["value"] if prefix_row else "RC-INV-"
    seq = int(seq_row["value"]) if seq_row else 1
    candidate = f"{prefix}{seq:04d}"
    while conn.execute("SELECT 1 FROM invoices WHERE invoice_number = ?;", (candidate,)).fetchone():
        seq += 1
        candidate = f"{prefix}{seq:04d}"
    conn.execute(
        """
        INSERT INTO restaurant_settings (key, value) VALUES ('next_invoice_seq', ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value;
        """,
        (str(seq + 1),),
    )
    return candidate


def finalize_table_bill(
    *,
    table_session_id: int,
    issued_by_user_id: int | None,
    discount: str = "0.00",
    notes: str = "",
) -> dict:
    """Finalize the running bill into a locked, sequential FINAL invoice."""
    existing_invoices = list_invoices_for_session(table_session_id)
    existing_final = next(
        (inv for inv in existing_invoices if inv["invoice_type"] == "FINAL" and inv["status"] == "FINALIZED"),
        None,
    )
    if existing_final is not None:
        raise BillingError(
            f"Bill is already finalized as {existing_final['invoice_number']}. Use a supplementary invoice for post-finalization additions."
        )

    billable_orders, lines = collect_billable_lines_for_session(table_session_id)
    if not lines:
        raise BillingError("Cannot finalize an empty bill with no accepted/active items.")

    settings = get_all_settings()
    calc = calculate_bill_breakdown(lines=lines, discount=discount, settings=settings)
    now = _now_iso()

    details_payload = {
        "lines": lines,
        "service_charge": calc["service_charge"],
        "tax_label": calc["tax_label"],
        "tax_enabled": calc["tax_enabled"],
        "restaurant_identity": calc["restaurant_identity"],
    }

    with transaction() as conn:
        inv_number = _next_invoice_number(conn)
        cur = conn.execute(
            """
            INSERT INTO invoices (
                invoice_number, parent_invoice_id, invoice_type, table_session_id,
                subtotal, discount, taxable_value, tax_rate_percent, tax_inclusive,
                cgst_amount, sgst_amount, tax_details_json, total, status,
                issued_by_user_id, issued_at, notes
            ) VALUES (?, NULL, 'FINAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'FINALIZED', ?, ?, ?);
            """,
            (
                inv_number,
                table_session_id,
                calc["subtotal"],
                calc["discount"],
                calc["taxable_value"],
                calc["tax_rate_percent"],
                1 if calc["tax_inclusive"] else 0,
                calc["cgst_amount"],
                calc["sgst_amount"],
                json.dumps(details_payload),
                calc["total"],
                issued_by_user_id,
                now,
                notes.strip()[:240],
            ),
        )
        invoice_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE table_sessions SET status = 'BILLING' WHERE id = ? AND status = 'OPEN';",
            (table_session_id,),
        )

    return get_invoice_by_id(invoice_id)  # type: ignore[return-value]


def issue_supplementary_invoice(
    *,
    parent_invoice_id: int,
    extra_description: str,
    amount: str,
    issued_by_user_id: int | None,
) -> dict:
    """Create a documented SUPPLEMENTARY invoice without modifying the locked FINAL invoice."""
    parent = get_invoice_by_id(parent_invoice_id)
    if parent is None or parent["status"] != "FINALIZED":
        raise BillingError("Parent finalized invoice not found.")

    amt = to_decimal(amount)
    if amt <= Decimal("0.00"):
        raise BillingError("Supplementary adjustment amount must be greater than zero.")

    lines = [
        {
            "order_id": None,
            "order_number": "SUPP",
            "menu_item_id": None,
            "name": extra_description.strip() or "Additional Table Item / Adjustment",
            "food_type": "Veg",
            "unit_price": money_str(amt),
            "quantity": 1,
            "line_total": money_str(amt),
        }
    ]
    settings = get_all_settings()
    calc = calculate_bill_breakdown(lines=lines, discount="0.00", settings=settings)
    now = _now_iso()
    details_payload = {
        "lines": lines,
        "service_charge": calc["service_charge"],
        "tax_label": calc["tax_label"],
        "tax_enabled": calc["tax_enabled"],
        "restaurant_identity": calc["restaurant_identity"],
        "parent_invoice_number": parent["invoice_number"],
    }

    with transaction() as conn:
        inv_number = _next_invoice_number(conn)
        cur = conn.execute(
            """
            INSERT INTO invoices (
                invoice_number, parent_invoice_id, invoice_type, table_session_id,
                subtotal, discount, taxable_value, tax_rate_percent, tax_inclusive,
                cgst_amount, sgst_amount, tax_details_json, total, status,
                issued_by_user_id, issued_at, notes
            ) VALUES (?, ?, 'SUPPLEMENTARY', ?, ?, '0.00', ?, ?, ?, ?, ?, ?, ?, 'FINALIZED', ?, ?, ?);
            """,
            (
                inv_number,
                parent_invoice_id,
                parent["table_session_id"],
                calc["subtotal"],
                calc["taxable_value"],
                calc["tax_rate_percent"],
                1 if calc["tax_inclusive"] else 0,
                calc["cgst_amount"],
                calc["sgst_amount"],
                json.dumps(details_payload),
                calc["total"],
                issued_by_user_id,
                now,
                extra_description.strip()[:240],
            ),
        )
        supp_id = int(cur.lastrowid)

    return get_invoice_by_id(supp_id)  # type: ignore[return-value]


def compute_invoice_payment_summary(invoice: dict) -> dict:
    """Compute total paid and remaining balance for an invoice."""
    payments = list_payments_for_invoice(invoice["id"])
    paid = sum(
        (to_decimal(p["amount"]) for p in payments if p["status"] == "Paid"),
        Decimal("0.00"),
    )
    refunded = sum(
        (to_decimal(p["amount"]) for p in payments if p["status"] == "Refunded"),
        Decimal("0.00"),
    )
    total = to_decimal(invoice["total"])
    if invoice.get("invoice_type") == "CREDIT_NOTE":
        balance = Decimal("0.00")
    else:
        balance = max(Decimal("0.00"), (total - paid).quantize(TWO_PLACES))
    return {
        "payments": payments,
        "paid_amount": money_str(paid),
        "refunded_amount": money_str(refunded),
        "balance_due": money_str(balance),
        "is_fully_paid": balance == Decimal("0.00") and total > Decimal("0.00"),
    }


def issue_credit_note(
    *,
    parent_invoice_id: int,
    amount: str,
    reason: str,
    issued_by_user_id: int | None,
) -> dict:
    """Issue a CREDIT_NOTE against a finalized paid invoice with a compulsory reason."""
    parent = get_invoice_by_id(parent_invoice_id)
    if parent is None or parent["status"] != "FINALIZED":
        raise BillingError("Parent finalized invoice not found.")
    if parent["invoice_type"] == "CREDIT_NOTE":
        raise BillingError("Cannot issue a credit note against another credit note.")

    summary = compute_invoice_payment_summary(parent)
    if to_decimal(summary["paid_amount"]) <= Decimal("0.00"):
        raise BillingError("Credit notes can only be issued against a paid invoice.")

    clean_reason = (reason or "").strip()[:240]
    if not clean_reason:
        raise BillingError("A credit note reason is compulsory.")

    amt = to_decimal(amount)
    parent_total = to_decimal(parent["total"])
    if amt <= Decimal("0.00"):
        raise BillingError("Credit note amount must be greater than zero.")
    if amt > parent_total:
        raise BillingError(
            f"Credit note amount ₹{money_str(amt)} cannot exceed invoice total ₹{money_str(parent_total)}."
        )

    tax_rate = to_decimal(parent.get("tax_rate_percent", "0.00"))
    if tax_rate > Decimal("0.00"):
        divisor = Decimal("1.00") + (tax_rate / Decimal("100"))
        taxable_mag = (amt / divisor).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        tax_mag = (amt - taxable_mag).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        cgst_mag = (tax_mag / Decimal("2")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sgst_mag = (tax_mag - cgst_mag).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    else:
        taxable_mag = amt
        cgst_mag = Decimal("0.00")
        sgst_mag = Decimal("0.00")

    parent_details = json.loads(parent.get("tax_details_json") or "{}")
    lines = [
        {
            "order_id": None,
            "order_number": "CN",
            "menu_item_id": None,
            "name": f"Credit Note ({clean_reason})",
            "food_type": "Veg",
            "unit_price": money_str(-amt),
            "quantity": 1,
            "line_total": money_str(-amt),
        }
    ]
    details_payload = {
        "lines": lines,
        "service_charge": "0.00",
        "tax_label": parent_details.get("tax_label", "GST"),
        "tax_enabled": tax_rate > Decimal("0.00"),
        "restaurant_identity": parent_details.get("restaurant_identity", {}),
        "parent_invoice_number": parent["invoice_number"],
        "reason": clean_reason,
    }
    now = _now_iso()

    with transaction() as conn:
        inv_number = _next_invoice_number(conn)
        cur = conn.execute(
            """
            INSERT INTO invoices (
                invoice_number, parent_invoice_id, invoice_type, table_session_id,
                subtotal, discount, taxable_value, tax_rate_percent, tax_inclusive,
                cgst_amount, sgst_amount, tax_details_json, total, status,
                issued_by_user_id, issued_at, notes
            ) VALUES (?, ?, 'CREDIT_NOTE', ?, ?, '0.00', ?, ?, ?, ?, ?, ?, ?, 'FINALIZED', ?, ?, ?);
            """,
            (
                inv_number,
                parent_invoice_id,
                parent["table_session_id"],
                money_str(-amt),
                money_str(-taxable_mag),
                parent["tax_rate_percent"],
                parent["tax_inclusive"],
                money_str(-cgst_mag),
                money_str(-sgst_mag),
                json.dumps(details_payload),
                money_str(-amt),
                issued_by_user_id,
                now,
                clean_reason,
            ),
        )
        cn_id = int(cur.lastrowid)

    return get_invoice_by_id(cn_id)  # type: ignore[return-value]


def close_table_session(table_session_id: int) -> None:
    """Close a table session only after a finalized invoice exists."""
    invoices = list_invoices_for_session(table_session_id)
    has_final = any(inv["invoice_type"] == "FINAL" and inv["status"] == "FINALIZED" for inv in invoices)
    if not has_final:
        raise BillingError("Table session cannot be closed before finalizing its bill.")

    with transaction() as conn:
        conn.execute(
            "UPDATE table_sessions SET status = 'CLOSED', closed_at = ? WHERE id = ?;",
            (_now_iso(), table_session_id),
        )
