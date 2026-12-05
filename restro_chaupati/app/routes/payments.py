"""Payment recording and gateway webhook routes."""

from __future__ import annotations

from flask import Blueprint, current_app, flash, jsonify, redirect, request, url_for

from app.models.billing import get_invoice_by_id, get_payment_by_id
from app.services.payment_service import (
    PaymentError,
    initiate_online_upi_payment,
    mark_payment_refunded,
    process_gateway_webhook,
    record_manual_payment,
    verify_webhook_signature,
)
from app.utils.auth import current_operator, staff_required

payments_bp = Blueprint("payments", __name__, url_prefix="/payments")


@payments_bp.route("/record/<int:invoice_id>", methods=["POST"])
@staff_required
def record_payment(invoice_id: int):
    invoice = get_invoice_by_id(invoice_id)
    if invoice is None:
        flash("Invoice not found.", "error")
        return redirect(url_for("staff.dashboard"))

    method = (request.form.get("method") or "Cash").strip()
    amount = (request.form.get("amount") or "0").strip()
    reference = (request.form.get("reference") or "").strip()
    op = current_operator()

    try:
        record_manual_payment(
            invoice_id=invoice_id,
            method=method,
            amount=amount,
            user_id=op["id"] if op else None,
            reference=reference,
        )
        flash(f"Recorded {method} payment of ₹{amount}.", "success")
    except PaymentError as exc:
        flash(str(exc), "error")

    return redirect(url_for("billing.table_bill", table_id=invoice["table_id"]))


@payments_bp.route("/online/initiate/<int:invoice_id>", methods=["POST"])
@staff_required
def initiate_online(invoice_id: int):
    invoice = get_invoice_by_id(invoice_id)
    if invoice is None:
        flash("Invoice not found.", "error")
        return redirect(url_for("staff.dashboard"))

    op = current_operator()
    try:
        pay = initiate_online_upi_payment(
            invoice_id=invoice_id,
            user_id=op["id"] if op else None,
        )
        flash(
            f"Online UPI request {pay['gateway_reference']} initiated (awaiting gateway webhook confirmation).",
            "success",
        )
    except PaymentError as exc:
        flash(str(exc), "error")

    return redirect(url_for("billing.table_bill", table_id=invoice["table_id"]))


@payments_bp.route("/refund/<int:payment_id>", methods=["POST"])
@staff_required
def refund_payment(payment_id: int):
    payment = get_payment_by_id(payment_id)
    if payment is None:
        flash("Payment record not found.", "error")
        return redirect(url_for("staff.dashboard"))

    reason = (request.form.get("reason") or "").strip()
    op = current_operator()
    try:
        mark_payment_refunded(
            payment_id,
            reason=reason,
            user_id=op["id"] if op else None,
        )
        flash(f"Payment of ₹{payment['amount']} marked as Refunded.", "success")
    except PaymentError as exc:
        flash(str(exc), "error")

    return redirect(url_for("billing.table_bill", table_id=payment["table_id"]))


@payments_bp.route("/webhook", methods=["POST"])
def gateway_webhook():
    """Signed server-to-server payment gateway callback."""
    secret = current_app.config.get("PAYMENT_WEBHOOK_SECRET", "")
    signature = request.headers.get("X-Payment-Signature", "")
    raw_body = request.get_data()

    if not verify_webhook_signature(raw_body, signature, secret):
        return jsonify({"ok": False, "error": "Invalid webhook signature"}), 401

    payload = request.get_json(silent=True) or {}
    try:
        updated = process_gateway_webhook(payload)
    except PaymentError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    return jsonify(
        {
            "ok": True,
            "gateway_reference": updated["gateway_reference"],
            "status": updated["status"],
        }
    )
