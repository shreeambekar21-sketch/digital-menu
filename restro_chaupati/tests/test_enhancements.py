"""Tests for customer 4-step tracker, staff table totals, refund/credit note, and admin charts/reports."""

from __future__ import annotations

import pytest

from app import create_app
from app.models.billing import list_invoices_for_session, list_payments_for_invoice
from app.models.menu import list_menu_items
from app.models.tables import get_open_session_for_table, get_table_by_code
from app.services.billing_service import compute_invoice_payment_summary
from app.utils.rate_limit import login_rate_limiter
from config import TestingConfig


@pytest.fixture()
def app_ctx(tmp_path):
    login_rate_limiter._attempts.clear()
    return create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "enh.db")})


def test_order_status_shows_four_step_tracker(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        item = next(i for i in list_menu_items() if i["available"])

    sub = client.post(
        "/order/submit",
        json={
            "table_code": "T01",
            "items": [{"menu_item_id": item["id"], "quantity": 1}],
            "idempotency_key": "enh-4step-1",
        },
    ).get_json()

    html = client.get(sub["status_url"]).get_data(as_text=True)
    for label in ("Received", "Preparing", "Ready", "Served"):
        assert label in html
    assert "order-progress-track" in html


def test_staff_dashboard_shows_running_bill_total_on_table_cards(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        pav = next(i for i in list_menu_items() if "Pav Bhaji" in i["name"])  # 180.00

    client.post(
        "/order/submit",
        json={
            "table_code": "T02",
            "items": [{"menu_item_id": pav["id"], "quantity": 2}],  # 360.00
            "idempotency_key": "enh-rb-1",
        },
    )
    client.post("/staff/login", data={"pin": "2468"})
    dash_html = client.get("/staff/").get_data(as_text=True)
    assert "Running Bill: ₹360.00" in dash_html

    api_data = client.get("/staff/api/orders").get_json()
    t02 = next(t for t in api_data["table_cards"] if t["table_code"] == "T02")
    assert t02["running_bill_total"] == "360.00"


def test_refund_and_credit_note_rules_on_paid_vs_unpaid_invoices(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        pav = next(i for i in list_menu_items() if "Pav Bhaji" in i["name"])  # 180.00
        table = get_table_by_code("T03")

    client.post(
        "/order/submit",
        json={
            "table_code": "T03",
            "items": [{"menu_item_id": pav["id"], "quantity": 2}],  # 360.00
            "idempotency_key": "enh-cn-1",
        },
    )
    client.post("/staff/login", data={"pin": "2468"})
    client.post(f"/billing/table/{table['id']}/finalize", data={"discount": "0.00"})

    with app_ctx.app_context():
        sess = get_open_session_for_table(table["id"])
        inv = list_invoices_for_session(sess["id"])[0]
        inv_id = inv["id"]

    # Credit Note on unpaid invoice must be rejected
    unpaid_cn = client.post(
        f"/billing/invoice/{inv_id}/credit-note",
        data={"amount": "50.00", "reason": "Discount correction"},
        follow_redirects=True,
    )
    assert "only be issued against a paid invoice" in unpaid_cn.get_data(as_text=True).lower()

    # Record split payments: 160 Cash + 200 UPI
    client.post(f"/payments/record/{inv_id}", data={"method": "Cash", "amount": "160.00"})
    client.post(f"/payments/record/{inv_id}", data={"method": "UPI", "amount": "200.00"})

    with app_ctx.app_context():
        pays = list_payments_for_invoice(inv_id)
        cash_id = next(p["id"] for p in pays if p["method"] == "Cash")

    # Refund without reason must be rejected
    no_reason_ref = client.post(
        f"/payments/refund/{cash_id}",
        data={"reason": "   "},
        follow_redirects=True,
    )
    assert "refund reason is compulsory" in no_reason_ref.get_data(as_text=True).lower()

    # Refund Cash 160 with valid reason -> UPI 200 remains Paid!
    ok_ref = client.post(
        f"/payments/refund/{cash_id}",
        data={"reason": "Customer switched to UPI"},
        follow_redirects=True,
    )
    assert "marked as refunded" in ok_ref.get_data(as_text=True).lower()

    with app_ctx.app_context():
        summary = compute_invoice_payment_summary(list_invoices_for_session(sess["id"])[0])
        assert summary["paid_amount"] == "200.00"
        assert summary["refunded_amount"] == "160.00"
        assert summary["balance_due"] == "160.00"

    # Credit Note without reason must be rejected
    no_reason_cn = client.post(
        f"/billing/invoice/{inv_id}/credit-note",
        data={"amount": "50.00", "reason": ""},
        follow_redirects=True,
    )
    assert "credit note reason is compulsory" in no_reason_cn.get_data(as_text=True).lower()

    # Valid Credit Note on paid invoice creates CREDIT_NOTE record
    ok_cn = client.post(
        f"/billing/invoice/{inv_id}/credit-note",
        data={"amount": "50.00", "reason": "Cold serving adjustment"},
        follow_redirects=True,
    )
    assert ok_cn.status_code == 200
    with app_ctx.app_context():
        invs = list_invoices_for_session(sess["id"])
        cn = next(i for i in invs if i["invoice_type"] == "CREDIT_NOTE")
        assert cn["total"] == "-50.00"
        assert cn["notes"] == "Cold serving adjustment"


def test_admin_overview_charts_and_reports_date_filter(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        pav = next(i for i in list_menu_items() if "Pav Bhaji" in i["name"])  # 180.00
        table = get_table_by_code("T04")

    client.post(
        "/order/submit",
        json={
            "table_code": "T04",
            "items": [{"menu_item_id": pav["id"], "quantity": 1}],
            "idempotency_key": "enh-rep-1",
        },
    )
    client.post("/staff/login", data={"pin": "2468"})
    client.post(f"/billing/table/{table['id']}/finalize", data={"discount": "0.00"})

    # Login as Admin
    client.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )

    ov_html = client.get("/admin/").get_data(as_text=True)
    assert "sales-7d-chart" in ov_html
    assert "top-dishes-chart" in ov_html
    assert "Amul Butter Pav Bhaji" in ov_html

    # Date range in past excludes today's ₹180.00 invoice
    past_rep = client.get("/admin/reports?start_date=2020-01-01&end_date=2020-01-31").get_data(as_text=True)
    assert "₹0.00" in past_rep
    assert "No paid transactions in selected range" in past_rep
