"""Tests for P4: Staff authentication, order status workflow, and staff add-order."""

from __future__ import annotations

import pytest

from app import create_app
from app.models.menu import list_menu_items
from app.models.orders import get_order_audit, get_order_by_id, list_orders_for_session
from app.models.tables import get_open_session_for_table, get_table_by_code
from app.utils.rate_limit import login_rate_limiter
from config import TestingConfig


@pytest.fixture()
def app_ctx(tmp_path):
    login_rate_limiter._attempts.clear()
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "p4.db")})
    return app


def test_unauthenticated_staff_is_blocked(app_ctx):
    client = app_ctx.test_client()
    r_html = client.get("/staff/")
    assert r_html.status_code == 302
    assert "/staff/login" in r_html.headers["Location"]

    r_api = client.get("/staff/api/orders")
    assert r_api.status_code == 401


def test_staff_pin_login_and_order_workflow(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        item = next(i for i in list_menu_items() if i["available"])

    # Customer places order at T02
    sub = client.post(
        "/order/submit",
        json={
            "table_code": "T02",
            "items": [{"menu_item_id": item["id"], "quantity": 1}],
            "special_notes": "Make it crispy",
            "idempotency_key": "staff-flow-1",
        },
    ).get_json()
    order_id = sub["order_id"]

    # Wrong PIN fails
    bad = client.post("/staff/login", data={"pin": "0000"})
    assert bad.status_code == 401

    # Valid PIN succeeds
    ok = client.post("/staff/login", data={"pin": "2468"}, follow_redirects=True)
    assert ok.status_code == 200
    assert sub["order_number"] in ok.get_data(as_text=True)
    assert "Make it crispy" in ok.get_data(as_text=True)

    # Staff accepts -> preparing -> ready -> served
    for st in ("Accepted", "Preparing", "Ready", "Served"):
        res = client.post(f"/staff/orders/{order_id}/status", json={"status": st})
        assert res.status_code == 200
        assert res.get_json()["status"] == st

    # Customer status API reflects Served
    cust_status = client.get(f"/api/order/{order_id}?token={sub['status_url'].split('token=')[1]}")
    assert cust_status.get_json()["status"] == "Served"

    with app_ctx.app_context():
        audit = get_order_audit(order_id)
        assert [a["to_status"] for a in audit] == ["New", "Accepted", "Preparing", "Ready", "Served"]


def test_staff_can_reject_with_reason_and_add_order_to_open_session(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        item = next(i for i in list_menu_items() if i["available"])

    sub = client.post(
        "/order/submit",
        json={
            "table_code": "T04",
            "items": [{"menu_item_id": item["id"], "quantity": 1}],
            "idempotency_key": "staff-reject-1",
        },
    ).get_json()

    client.post("/staff/login", data={"pin": "2468"})

    # Reject order with reason
    rej = client.post(
        f"/staff/orders/{sub['order_id']}/status",
        json={"status": "Cancelled", "reason": "Kitchen out of stock"},
    )
    assert rej.status_code == 200

    # Staff adds replacement order directly to T04 open session
    add_res = client.post(
        "/staff/orders/add",
        json={
            "table_code": "T04",
            "items": [{"menu_item_id": item["id"], "quantity": 2}],
            "special_notes": "Added by captain",
        },
    )
    assert add_res.status_code == 201

    with app_ctx.app_context():
        o1 = get_order_by_id(sub["order_id"])
        assert o1["status"] == "Cancelled"
        assert o1["rejection_reason"] == "Kitchen out of stock"

        t4 = get_table_by_code("T04")
        sess = get_open_session_for_table(t4["id"])
        orders = list_orders_for_session(sess["id"])
        assert len(orders) == 2
        assert orders[1]["created_by_role"] == "staff"
