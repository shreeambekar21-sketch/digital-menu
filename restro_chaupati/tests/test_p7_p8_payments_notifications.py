"""Tests for P7 (Payments + signed webhook) & P8 (Decoupled WhatsApp notifications)."""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from app import create_app
from app.db import get_db
from app.models.billing import list_invoices_for_session, list_payments_for_invoice
from app.models.menu import list_menu_items
from app.models.orders import get_order_by_id
from app.models.tables import get_open_session_for_table, get_table_by_code
from app.services.billing_service import compute_invoice_payment_summary
from app.utils.rate_limit import login_rate_limiter
from config import TestingConfig


@pytest.fixture()
def app_ctx(tmp_path):
    login_rate_limiter._attempts.clear()
    return create_app(
        {
            **TestingConfig.__dict__,
            "DATABASE_PATH": str(tmp_path / "p7_p8.db"),
            "PAYMENT_WEBHOOK_SECRET": "super-secret-webhook-key",
            "WHATSAPP_ENABLED": True,
            "WHATSAPP_API_URL": "http://127.0.0.1:9/unreachable-whatsapp-mock",
            "WHATSAPP_ACCESS_TOKEN": "dummy-token",
            "WHATSAPP_STAFF_RECIPIENT": "+919999999999",
        }
    )


def test_whatsapp_failure_does_not_lose_order(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        item = next(i for i in list_menu_items() if i["available"])

    # Even when WhatsApp endpoint is unreachable, order MUST succeed and appear in DB/staff
    resp = client.post(
        "/order/submit",
        json={
            "table_code": "T07",
            "items": [{"menu_item_id": item["id"], "quantity": 1}],
            "idempotency_key": "wa-down-1",
        },
    )
    assert resp.status_code == 201
    order_id = resp.get_json()["order_id"]

    with app_ctx.app_context():
        order = get_order_by_id(order_id)
        assert order is not None
        log = get_db().execute(
            "SELECT * FROM notification_logs WHERE order_id = ?;", (order_id,)
        ).fetchone()
        assert log is not None
        assert log["status"] == "failed"


def test_split_payments_and_signed_gateway_webhook(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        pav = next(i for i in list_menu_items() if "Pav Bhaji" in i["name"])  # 180.00
        table = get_table_by_code("T08")

    client.post(
        "/order/submit",
        json={
            "table_code": "T08",
            "items": [{"menu_item_id": pav["id"], "quantity": 2}],  # 360.00
            "idempotency_key": "pay-test-1",
        },
    )
    client.post("/staff/login", data={"pin": "2468"})
    client.post(f"/billing/table/{table['id']}/finalize", data={"discount": "0.00"})

    with app_ctx.app_context():
        sess = get_open_session_for_table(table["id"])
        inv = list_invoices_for_session(sess["id"])[0]
        inv_id = inv["id"]

    # Split payment: 160.00 Cash recorded by staff
    client.post(
        f"/payments/record/{inv_id}",
        data={"method": "Cash", "amount": "160.00", "reference": "CASH-1"},
    )
    # Overpayment above remaining 200.00 must be rejected
    over = client.post(
        f"/payments/record/{inv_id}",
        data={"method": "Card", "amount": "250.00"},
        follow_redirects=True,
    )
    assert "exceeds remaining balance" in over.get_data(as_text=True).lower()

    # Initiate Online UPI for remaining 200.00
    client.post(f"/payments/online/initiate/{inv_id}")
    with app_ctx.app_context():
        pays = list_payments_for_invoice(inv_id)
        online = next(p for p in pays if p["method"] == "Online_UPI")
        ref = online["gateway_reference"]
        assert online["status"] == "Initiated"

    # Unsigned or tampered webhook must be rejected
    bad_wh = client.post(
        "/payments/webhook",
        data=json.dumps({"gateway_reference": ref, "status": "paid"}),
        content_type="application/json",
        headers={"X-Payment-Signature": "bad-sig"},
    )
    assert bad_wh.status_code == 401

    # Gateway reports failed payment -> invoice remains unpaid; failure recorded
    fail_body = json.dumps({"gateway_reference": ref, "status": "failed"}).encode("utf-8")
    fail_sig = hmac.new(b"super-secret-webhook-key", fail_body, hashlib.sha256).hexdigest()
    fail_wh = client.post(
        "/payments/webhook",
        data=fail_body,
        content_type="application/json",
        headers={"X-Payment-Signature": fail_sig},
    )
    assert fail_wh.status_code == 200
    with app_ctx.app_context():
        summary = compute_invoice_payment_summary(list_invoices_for_session(sess["id"])[0])
        assert summary["is_fully_paid"] is False
        assert summary["balance_due"] == "200.00"

    # Gateway reports paid -> payment marked Paid & balance becomes 0.00
    paid_body = json.dumps({"gateway_reference": ref, "status": "paid"}).encode("utf-8")
    paid_sig = hmac.new(b"super-secret-webhook-key", paid_body, hashlib.sha256).hexdigest()
    ok_wh = client.post(
        "/payments/webhook",
        data=paid_body,
        content_type="application/json",
        headers={"X-Payment-Signature": paid_sig},
    )
    assert ok_wh.status_code == 200
    with app_ctx.app_context():
        summary2 = compute_invoice_payment_summary(list_invoices_for_session(sess["id"])[0])
        assert summary2["is_fully_paid"] is True
        assert summary2["balance_due"] == "0.00"
