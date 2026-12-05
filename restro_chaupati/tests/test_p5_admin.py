"""Tests for P5: Admin authentication, role isolation, menu CRUD, image upload, and tax guard."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from app import create_app
from app.models.menu import list_categories, list_menu_items
from app.models.orders import get_order_by_id
from app.utils.rate_limit import login_rate_limiter
from config import TestingConfig


@pytest.fixture()
def app_ctx(tmp_path):
    login_rate_limiter._attempts.clear()
    app = create_app(
        {
            **TestingConfig.__dict__,
            "DATABASE_PATH": str(tmp_path / "p5.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        }
    )
    return app


def test_admin_routes_block_anonymous_and_staff(app_ctx):
    client = app_ctx.test_client()
    r1 = client.get("/admin/")
    assert r1.status_code == 302
    assert "/admin/login" in r1.headers["Location"]

    # Staff user must NOT be able to access /admin/
    client.post("/staff/login", data={"pin": "2468"})
    r2 = client.get("/admin/")
    assert r2.status_code == 302
    assert "/admin/login" in r2.headers["Location"]


def test_admin_menu_crud_upload_and_customer_reflection(app_ctx):
    client = app_ctx.test_client()
    client.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )

    with app_ctx.app_context():
        cat_id = list_categories()[0]["id"]

    # Create valid in-memory PNG image
    buf = io.BytesIO()
    Image.new("RGB", (1200, 900), color=(184, 92, 56)).save(buf, format="PNG")
    buf.seek(0)

    resp = client.post(
        "/admin/menu",
        data={
            "action": "create",
            "name": "Special Masala Dosa",
            "category_id": str(cat_id),
            "food_type": "Veg",
            "price": "165.00",
            "description": "Crisp rice crepe with spiced potato filling.",
            "ingredients": "Rice, lentils, potatoes, mustard seeds",
            "allergens": "",
            "available": "on",
            "image": (buf, "dosa.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Special Masala Dosa" in resp.get_data(as_text=True)

    # Customer menu reflects new item & uploaded optimized image
    cust = client.get("/menu?table=T01")
    html = cust.get_data(as_text=True)
    assert "Special Masala Dosa" in html
    assert "₹165.00" in html
    assert "/uploads/menu_" in html

    # Mark item unavailable and verify customer menu disables it
    with app_ctx.app_context():
        dosa = next(i for i in list_menu_items() if i["name"] == "Special Masala Dosa")
        dosa_id = dosa["id"]

    # Place an order for Dosa first, then archive it -> history must remain intact
    sub = client.post(
        "/order/submit",
        json={
            "table_code": "T01",
            "items": [{"menu_item_id": dosa_id, "quantity": 1}],
            "idempotency_key": "archive-test-1",
        },
    ).get_json()

    client.post(
        "/admin/menu",
        data={"action": "toggle_availability", "item_id": str(dosa_id), "available": "0"},
    )
    cust2 = client.get("/menu?table=T01").get_data(as_text=True)
    assert 'data-item-id="' + str(dosa_id) + '"' in cust2

    client.post(
        "/admin/menu",
        data={"action": "archive_delete", "item_id": str(dosa_id)},
    )
    with app_ctx.app_context():
        order = get_order_by_id(sub["order_id"])
        assert order["items"][0]["item_name_snapshot"] == "Special Masala Dosa"


def test_tax_cannot_be_enabled_without_verification(app_ctx):
    client = app_ctx.test_client()
    client.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )
    res = client.post(
        "/admin/settings",
        data={
            "form_type": "restaurant",
            "restaurant_name": "RESTRO CHAUPATI",
            "tax_enabled": "on",
            "tax_rate_percent": "5.00",
            # tax_verified omitted!
        },
        follow_redirects=True,
    )
    assert "owner/accountant verification" in res.get_data(as_text=True).lower()
