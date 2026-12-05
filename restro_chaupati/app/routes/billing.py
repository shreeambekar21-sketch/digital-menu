"""Staff billing, running bill, invoice finalization, print, and PDF routes."""

from __future__ import annotations

import json
from decimal import Decimal

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for

from app.models.billing import get_invoice_by_id, list_invoices_for_session
from app.models.tables import get_open_session_for_table, get_table_by_id
from app.services.billing_service import (
    BillingError,
    calculate_bill_breakdown,
    close_table_session,
    collect_billable_lines_for_session,
    compute_invoice_payment_summary,
    finalize_table_bill,
    issue_credit_note,
    issue_supplementary_invoice,
)
from app.services.invoice_service import build_invoice_pdf
from app.utils.auth import current_operator, staff_required

billing_bp = Blueprint("billing", __name__, url_prefix="/billing")


@billing_bp.route("/table/<int:table_id>")
@staff_required
def table_bill(table_id: int):
    table = get_table_by_id(table_id)
    if table is None:
        return render_template("customer/error.html", code=404, title="Table Not Found", message="Table not found."), 404

    session_row = get_open_session_for_table(table["id"])
    if session_row is None:
        return render_template(
            "staff/billing.html",
            table=table,
            table_session=None,
            orders=[],
            lines=[],
            breakdown=None,
            invoices=[],
            payment_summaries={},
        )

    orders, lines = collect_billable_lines_for_session(session_row["id"])
    breakdown = calculate_bill_breakdown(lines=lines) if lines else None
    invoices = list_invoices_for_session(session_row["id"])
    payment_summaries = {inv["id"]: compute_invoice_payment_summary(inv) for inv in invoices}

    return render_template(
        "staff/billing.html",
        table=table,
        table_session=session_row,
        orders=orders,
        lines=lines,
        breakdown=breakdown,
        invoices=invoices,
        payment_summaries=payment_summaries,
    )


@billing_bp.route("/table/<int:table_id>/finalize", methods=["POST"])
@staff_required
def finalize_bill(table_id: int):
    session_row = get_open_session_for_table(table_id)
    if session_row is None:
        flash("No open dining session found for this table.", "error")
        return redirect(url_for("staff.dashboard"))

    discount = (request.form.get("discount") or "0.00").strip()
    notes = (request.form.get("notes") or "").strip()
    op = current_operator()
    try:
        inv = finalize_table_bill(
            table_session_id=session_row["id"],
            issued_by_user_id=op["id"] if op else None,
            discount=discount,
            notes=notes,
        )
        flash(f"Bill finalized & locked as {inv['invoice_number']}.", "success")
    except BillingError as exc:
        flash(str(exc), "error")
    return redirect(url_for("billing.table_bill", table_id=table_id))


@billing_bp.route("/invoice/<int:invoice_id>/supplementary", methods=["POST"])
@staff_required
def create_supplementary(invoice_id: int):
    parent = get_invoice_by_id(invoice_id)
    if parent is None:
        flash("Invoice not found.", "error")
        return redirect(url_for("staff.dashboard"))

    desc = (request.form.get("description") or "").strip()
    amount = (request.form.get("amount") or "0.00").strip()
    op = current_operator()
    try:
        supp = issue_supplementary_invoice(
            parent_invoice_id=invoice_id,
            extra_description=desc,
            amount=amount,
            issued_by_user_id=op["id"] if op else None,
        )
        flash(f"Issued supplementary invoice {supp['invoice_number']}.", "success")
    except BillingError as exc:
        flash(str(exc), "error")
    return redirect(url_for("billing.table_bill", table_id=parent["table_id"]))


@billing_bp.route("/invoice/<int:invoice_id>/credit-note", methods=["POST"])
@staff_required
def create_credit_note(invoice_id: int):
    parent = get_invoice_by_id(invoice_id)
    if parent is None:
        flash("Invoice not found.", "error")
        return redirect(url_for("staff.dashboard"))

    amount = (request.form.get("amount") or "0.00").strip()
    reason = (request.form.get("reason") or "").strip()
    op = current_operator()
    try:
        cn = issue_credit_note(
            parent_invoice_id=invoice_id,
            amount=amount,
            reason=reason,
            issued_by_user_id=op["id"] if op else None,
        )
        flash(f"Issued Credit Note {cn['invoice_number']} for ₹{amount}.", "success")
    except BillingError as exc:
        flash(str(exc), "error")
    return redirect(url_for("billing.table_bill", table_id=parent["table_id"]))


@billing_bp.route("/table/<int:table_id>/close", methods=["POST"])
@staff_required
def close_session(table_id: int):
    session_row = get_open_session_for_table(table_id)
    if session_row is None:
        flash("No open session to close.", "error")
        return redirect(url_for("staff.dashboard"))
    try:
        close_table_session(session_row["id"])
        flash("Table session closed. Table is now marked Available.", "success")
        return redirect(url_for("staff.dashboard"))
    except BillingError as exc:
        flash(str(exc), "error")
        return redirect(url_for("billing.table_bill", table_id=table_id))


@billing_bp.route("/invoice/<int:invoice_id>/print")
@staff_required
def print_invoice(invoice_id: int):
    invoice = get_invoice_by_id(invoice_id)
    if invoice is None:
        return render_template("customer/error.html", code=404, title="Invoice Not Found", message="Invoice not found."), 404
    details = json.loads(invoice.get("tax_details_json") or "{}")
    payment_summary = compute_invoice_payment_summary(invoice)
    half_rate = (Decimal(invoice["tax_rate_percent"]) / Decimal("2")).quantize(Decimal("0.01"))
    return render_template(
        "staff/invoice_print.html",
        invoice=invoice,
        details=details,
        identity=details.get("restaurant_identity", {}),
        lines=details.get("lines", []),
        payment_summary=payment_summary,
        half_rate=str(half_rate),
    )


@billing_bp.route("/invoice/<int:invoice_id>/pdf")
@staff_required
def download_invoice_pdf(invoice_id: int):
    invoice = get_invoice_by_id(invoice_id)
    if invoice is None:
        return render_template("customer/error.html", code=404, title="Invoice Not Found", message="Invoice not found."), 404
    payment_summary = compute_invoice_payment_summary(invoice)
    pdf_bytes = build_invoice_pdf(invoice, payment_summary)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{invoice["invoice_number"]}.pdf"'
        },
    )
