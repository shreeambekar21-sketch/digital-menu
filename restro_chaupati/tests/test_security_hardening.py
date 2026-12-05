"""Security hardening verification tests."""

from __future__ import annotations

from pathlib import Path

from app import create_app
from app.models.menu import list_menu_items
from app.utils.rate_limit import login_rate_limiter
from config import Config, TestingConfig


def test_source_config_has_no_hardcoded_weak_credentials():
    cfg_text = (Path(__file__).resolve().parent.parent / "config.py").read_text(encoding="utf-8")
    # Remove TestingConfig block before checking production Config literals
    prod_section = cfg_text.split("class TestingConfig")[0]
    assert "RestroAdmin@2026" not in prod_section
    assert "dev-only-insecure-key" not in prod_section
    assert '"2468"' not in prod_section
    assert Config.DEBUG is False


def test_sensitive_routes_disable_caching_and_strip_order_tokens(tmp_path):
    login_rate_limiter._attempts.clear()
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "sec.db")})
    client = app.test_client()

    with app.app_context():
        item = next(i for i in list_menu_items() if i["available"])

    client.post(
        "/order/submit",
        json={
            "table_code": "T01",
            "items": [{"menu_item_id": item["id"], "quantity": 1}],
            "idempotency_key": "sec-idem-1",
        },
    )

    client.post("/staff/login", data={"pin": TestingConfig.DEFAULT_STAFF_PIN})
    staff_resp = client.get("/staff/api/orders")
    assert staff_resp.status_code == 200
    assert "no-store" in staff_resp.headers.get("Cache-Control", "")
    assert staff_resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert staff_resp.headers.get("X-Frame-Options") == "SAMEORIGIN"

    payload = staff_resp.get_json()
    for order in payload["grouped_orders"]["New"]:
        assert "public_token" not in order
        assert "idempotency_key" not in order


def test_admin_password_change_requires_current_password(tmp_path):
    login_rate_limiter._attempts.clear()
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "pw.db")})
    client = app.test_client()
    client.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )

    bad = client.post(
        "/admin/settings",
        data={
            "form_type": "admin_password",
            "current_password": "wrong-current-password",
            "new_password": "NewStrongPassword!99",
        },
        follow_redirects=True,
    )
    assert "incorrect" in bad.get_data(as_text=True).lower()

    ok = client.post(
        "/admin/settings",
        data={
            "form_type": "admin_password",
            "current_password": TestingConfig.DEFAULT_ADMIN_PASSWORD,
            "new_password": "NewStrongPassword!99",
        },
        follow_redirects=True,
    )
    assert "updated securely" in ok.get_data(as_text=True).lower()

    client.post("/admin/logout")
    old_login = client.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )
    assert old_login.status_code == 401
    new_login = client.post(
        "/admin/login",
        data={"username": "admin", "password": "NewStrongPassword!99"},
    )
    assert new_login.status_code == 302
