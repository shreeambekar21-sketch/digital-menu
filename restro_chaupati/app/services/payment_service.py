"""Payment recording, split payment validation, and signed gateway webhook verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone
from decimal import Decimal

from app.db import transaction
from app.models.billing import (
    get_invoice_by_id,
    get_payment_by_gateway_ref,
    get_payment_by_id,
    list_payments_for_invoice,
)
from app.services.billing_service import compute_invoice_payment_summary
from app.utils.money import money_str, to_decimal


class PaymentError(ValueError):
    """Raised when payment recording or gateway verification fails."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def record_manual_payment(
    *,
    invoice_id: int,
    method: str,
    amount: str,
    user_id: int | None,
    reference: str = "",
) -> dict:
    """Record a Cash, UPI, or Card payment by staff without exceeding balance due."""
    if method not in ("Cash", "UPI", "Card"):
        raise PaymentError("Unsupported manual payment method.")

    invoice = get_invoice_by_id(invoice_id)
    if invoice is None or invoice["status"] != "FINALIZED":
        raise PaymentError("Only finalized invoices can accept payments.")

    amt = to_decimal(amount)
    if amt <= Decimal("0.00"):
        raise PaymentError("Payment amount must be greater than zero.")

    summary = compute_invoice_payment_summary(invoice)
    balance = to_decimal(summary["balance_due"])
    if amt > balance:
        raise PaymentError(
            f"Payment amount ₹{money_str(amt)} exceeds remaining balance ₹{money_str(balance)}."
        )

    clean_ref = (reference or "").strip()[:80]
    if clean_ref and get_payment_by_gateway_ref(clean_ref) is not None:
        raise PaymentError("Duplicate payment reference detected.")

    now = _now_iso()
    with transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO payments (
                invoice_id, method, amount, status, gateway_reference,
                gateway_payload, recorded_by_user_id, paid_at, created_at
            ) VALUES (?, ?, ?, 'Paid', ?, '', ?, ?, ?);
            """,
            (
                invoice_id,
                method,
                money_str(amt),
                clean_ref or None,
                user_id,
                now,
                now,
            ),
        )
        pay_id = int(cur.lastrowid)

    payments = list_payments_for_invoice(invoice_id)
    return next(p for p in payments if p["id"] == pay_id)


def initiate_online_upi_payment(*, invoice_id: int, user_id: int | None) -> dict:
    """Create a server-side Initiated online payment request for the remaining balance."""
    invoice = get_invoice_by_id(invoice_id)
    if invoice is None or invoice["status"] != "FINALIZED":
        raise PaymentError("Invoice not found or not finalized.")

    summary = compute_invoice_payment_summary(invoice)
    balance = to_decimal(summary["balance_due"])
    if balance <= Decimal("0.00"):
        raise PaymentError("Invoice is already fully paid.")

    gateway_ref = f"RC-PAY-{secrets.token_hex(8).upper()}"
    now = _now_iso()
    with transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO payments (
                invoice_id, method, amount, status, gateway_reference,
                gateway_payload, recorded_by_user_id, paid_at, created_at
            ) VALUES (?, 'Online_UPI', ?, 'Initiated', ?, '', ?, NULL, ?);
            """,
            (invoice_id, money_str(balance), gateway_ref, user_id, now),
        )
        pay_id = int(cur.lastrowid)

    payments = list_payments_for_invoice(invoice_id)
    return next(p for p in payments if p["id"] == pay_id)


def verify_webhook_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Verify HMAC-SHA256 webhook signature using constant-time comparison."""
    if not secret or not signature_header:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature_header.strip()
    if provided.startswith("sha256="):
        provided = provided[7:]
    return hmac.compare_digest(expected, provided)


def process_gateway_webhook(payload: dict) -> dict:
    """Idempotently update an Initiated online payment from a verified gateway webhook."""
    gateway_ref = str(payload.get("gateway_reference") or "").strip()
    event_status = str(payload.get("status") or "").strip().lower()

    if not gateway_ref:
        raise PaymentError("Missing gateway_reference in webhook payload.")

    payment = get_payment_by_gateway_ref(gateway_ref)
    if payment is None:
        raise PaymentError("Unknown gateway_reference.")

    status_map = {
        "paid": "Paid",
        "captured": "Paid",
        "success": "Paid",
        "failed": "Failed",
        "refunded": "Refunded",
        "pending": "Pending",
    }
    target_status = status_map.get(event_status)
    if target_status is None:
        raise PaymentError(f"Unsupported webhook status: {event_status}")

    # Idempotent: if already Paid and another Paid webhook arrives, return cleanly
    if payment["status"] == target_status:
        return payment
    if payment["status"] == "Paid" and target_status == "Failed":
        # Do not regress a confirmed Paid record to Failed
        return payment

    now = _now_iso()
    paid_at = now if target_status == "Paid" else payment["paid_at"]
    with transaction() as conn:
        conn.execute(
            """
            UPDATE payments
            SET status = ?, paid_at = ?, gateway_payload = ?
            WHERE id = ?;
            """,
            (target_status, paid_at, json.dumps(payload)[:1000], payment["id"]),
        )

    return get_payment_by_gateway_ref(gateway_ref)  # type: ignore[return-value]


def mark_payment_refunded(
    payment_id: int,
    *,
    reason: str = "",
    user_id: int | None = None,
) -> dict:
    """Mark an existing Paid payment as Refunded with an audit reason."""
    payment = get_payment_by_id(payment_id)
    if payment is None:
        raise PaymentError("Payment record not found.")
    if payment["status"] != "Paid":
        raise PaymentError("Only Paid payments can be refunded.")

    clean_reason = (reason or "").strip()[:240]
    if not clean_reason:
        raise PaymentError("A refund reason is compulsory.")

    audit_payload = json.dumps(
        {
            "refund_reason": clean_reason,
            "refunded_by_user_id": user_id,
            "refunded_at": _now_iso(),
        }
    )
    with transaction() as conn:
        conn.execute(
            "UPDATE payments SET status = 'Refunded', gateway_payload = ? WHERE id = ? AND status = 'Paid';",
            (audit_payload, payment_id),
        )
    return get_payment_by_id(payment_id)  # type: ignore[return-value]
