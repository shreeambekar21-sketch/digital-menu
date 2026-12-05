"""Tests for P2 & P3: Cart validation, idempotent order submission, snapshots, and sessions."""

from __future__ import annotations

import pytest

from app import create_app
from app.models.menu import list_menu_items, update_menu_item
from app.models.orders import get_order_by_id, list_orders_for_session
from app.models.tables import get_open_session_for_table, get_table_by_code
from config import TestingConfig


@pytest.fixture()
def app_ctx(tmp_path):
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "p2.db")})
    return app


def test_cart_preview_rejects_unavailable_item(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        items = list_menu_items()
        sold_out = next(i for i in items if not i["available"])

    resp = client.post(
        "/api/cart/preview",
        json={
            "table_code": "T05",
            "items": [{"menu_item_id": sold_out["id"], "quantity": 1}],
        },
    )
    assert resp.status_code == 400
    assert "sold out" in resp.get_json()["error"].lower()


def test_order_submit_uses_server_price_and_is_idempotent(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        items = list_menu_items()
        pav_bhaji = next(i for i in items if "Pav Bhaji" in i["name"])
        item_id = pav_bhaji["id"]

    payload = {
        "table_code": "T05",
        "items": [{"menu_item_id": item_id, "quantity": 2, "price": "1.00"}],  # forged price ignored
        "special_notes": "Extra butter",
        "idempotency_key": "idem-double-tap-001",
    }

    r1 = client.post("/order/submit", json=payload)
    assert r1.status_code == 201
    d1 = r1.get_json()
    assert d1["ok"] is True
    assert d1["created"] is True

    # Second tap with same idempotency_key must NOT create a second order
    r2 = client.post("/order/submit", json=payload)
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["ok"] is True
    assert d2["created"] is False
    assert d2["order_id"] == d1["order_id"]
    assert d2["order_number"] == d1["order_number"]

    with app_ctx.app_context():
        order = get_order_by_id(d1["order_id"])
        assert order["items"][0]["unit_price_snapshot"] == "180.00"
        assert order["items"][0]["item_name_snapshot"] == "Amul Butter Pav Bhaji"

        # Price update later must NOT mutate historical order snapshot
        update_menu_item(
            item_id,
            category_id=pav_bhaji["category_id"],
            name="Amul Butter Pav Bhaji Supreme",
            description=pav_bhaji["description"],
            ingredients=pav_bhaji["ingredients"],
            allergens=pav_bhaji["allergens"],
            food_type=pav_bhaji["food_type"],
            price="220.00",
            available=True,
        )
        old_order = get_order_by_id(d1["order_id"])
        assert old_order["items"][0]["unit_price_snapshot"] == "180.00"
        assert old_order["items"][0]["item_name_snapshot"] == "Amul Butter Pav Bhaji"


def test_multiple_orders_share_one_open_table_session_and_token_security(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        items = list_menu_items()
        available = [i for i in items if i["available"]]

    r1 = client.post(
        "/order/submit",
        json={
            "table_code": "T03",
            "items": [{"menu_item_id": available[0]["id"], "quantity": 1}],
            "idempotency_key": "idem-t03-1",
        },
    )
    r2 = client.post(
        "/order/submit",
        json={
            "table_code": "T03",
            "items": [{"menu_item_id": available[1]["id"], "quantity": 2}],
            "idempotency_key": "idem-t03-2",
        },
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    d1 = r1.get_json()
    d2 = r2.get_json()

    with app_ctx.app_context():
        t3 = get_table_by_code("T03")
        sess = get_open_session_for_table(t3["id"])
        assert sess is not None
        orders = list_orders_for_session(sess["id"])
        assert len(orders) == 2

    # Valid token link succeeds; missing/wrong token is blocked
    ok_resp = client.get(d1["status_url"])
    assert ok_resp.status_code == 200
    assert d1["order_number"] in ok_resp.get_data(as_text=True)

    no_tok = client.get(f"/order/{d1['order_id']}")
    assert no_tok.status_code == 403
    bad_tok = client.get(f"/order/{d1['order_id']}?token=wrongtoken")
    assert bad_tok.status_code == 403
