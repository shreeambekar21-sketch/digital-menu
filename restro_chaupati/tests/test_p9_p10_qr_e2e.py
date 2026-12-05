"""Tests for P9 (QR production URL gating & backup/restore) & P10 (End-to-End simulation)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import create_app
from app.models.billing import list_invoices_for_session
from app.models.menu import list_menu_items
from app.models.tables import get_open_session_for_table, get_table_by_code
from app.services.qr_service import validate_production_base_url
from app.utils.rate_limit import login_rate_limiter
from config import TestingConfig
from scripts.backup_db import backup_system, restore_system


def test_qr_url_validation_blocks_localhost_and_plain_http():
    assert validate_production_base_url("")[0] is False
    assert validate_production_base_url("http://restro.example.com")[0] is False
    assert validate_production_base_url("https://localhost:5000")[0] is False
    assert validate_production_base_url("https://127.0.0.1:5000")[0] is False
    ok, clean = validate_production_base_url("https://menu.restrochaupati.com/")
    assert ok is True
    assert clean == "https://menu.restrochaupati.com"


def test_qr_download_blocked_on_localhost_and_succeeds_with_https(tmp_path):
    login_rate_limiter._attempts.clear()
    app = create_app(
        {
            **TestingConfig.__dict__,
            "DATABASE_PATH": str(tmp_path / "qr.db"),
            "APP_BASE_URL": "http://localhost:5000",
        }
    )
    client = app.test_client()
    client.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )

    blocked = client.get("/admin/qr/T05/download")
    assert blocked.status_code == 400

    # Configure production HTTPS domain
    app.config["APP_BASE_URL"] = "https://menu.restrochaupati.com"
    ok = client.get("/admin/qr/T05/download")
    assert ok.status_code == 200
    assert ok.mimetype == "image/png"
    assert ok.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_backup_and_restore_roundtrip(tmp_path):
    db_path = tmp_path / "instance" / "restro_chaupati.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True)
    (uploads_dir / "sample.jpg").write_bytes(b"fake-jpg-bytes")

    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(db_path)})
    client = app.test_client()
    with app.app_context():
        item = next(i for i in list_menu_items() if i["available"])
    client.post(
        "/order/submit",
        json={
            "table_code": "T01",
            "items": [{"menu_item_id": item["id"], "quantity": 1}],
            "idempotency_key": "backup-order-1",
        },
    )

    backup_dir = backup_system(db_path, uploads_dir, tmp_path / "backups")
    assert (backup_dir / "restro_chaupati.db").exists()
    assert (backup_dir / "uploads" / "sample.jpg").exists()

    # Delete original files and restore
    db_path.unlink()
    (uploads_dir / "sample.jpg").unlink()
    restore_system(backup_dir, db_path, uploads_dir)
    assert db_path.exists()
    assert (uploads_dir / "sample.jpg").read_bytes() == b"fake-jpg-bytes"


def test_end_to_end_restaurant_dining_lifecycle(tmp_path):
    login_rate_limiter._attempts.clear()
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "e2e.db")})
    cust = app.test_client()
    staff = app.test_client()
    admin = app.test_client()

    # 1. Admin logs in, verifies & enables 5% GST exclusive
    admin.post(
        "/admin/login",
        data={"username": "admin", "password": TestingConfig.DEFAULT_ADMIN_PASSWORD},
    )
    admin.post(
        "/admin/settings",
        data={
            "form_type": "restaurant",
            "restaurant_name": "RESTRO CHAUPATI",
            "legal_name": "Restro Chaupati Hospitality Pvt Ltd",
            "gstin": "27AABCU9603R1ZM",
            "tax_verified": "on",
            "tax_enabled": "on",
            "tax_rate_percent": "5.00",
            "tax_label": "GST",
            "invoice_prefix": "RC-INV-",
        },
    )

    # 2. Customer opens /menu?table=T09 and places two orders
    menu_resp = cust.get("/menu?table=T09")
    assert menu_resp.status_code == 200

    with app.app_context():
        items = list_menu_items()
        pav = next(i for i in items if "Pav Bhaji" in i["name"])  # 180.00
        lassi = next(i for i in items if "Mango Lassi" in i["name"])  # 140.00
        table = get_table_by_code("T09")

    o1 = cust.post(
        "/order/submit",
        json={"table_code": "T09", "items": [{"menu_item_id": pav["id"], "quantity": 1}], "idempotency_key": "e2e-1"},
    ).get_json()
    o2 = cust.post(
        "/order/submit",
        json={"table_code": "T09", "items": [{"menu_item_id": lassi["id"], "quantity": 1}], "idempotency_key": "e2e-2"},
    ).get_json()
    assert o1["ok"] and o2["ok"]

    # 3. Staff logs in with PIN, advances orders to Served
    staff.post("/staff/login", data={"pin": "2468"})
    for oid in (o1["order_id"], o2["order_id"]):
        for st in ("Accepted", "Preparing", "Ready", "Served"):
            staff.post(f"/staff/orders/{oid}/status", json={"status": st})

    # 4. Staff finalizes running bill (180 + 140 = 320.00 + 5% = 336.00)
    staff.post(f"/billing/table/{table['id']}/finalize", data={"discount": "0.00"})
    with app.app_context():
        sess = get_open_session_for_table(table["id"])
        inv = list_invoices_for_session(sess["id"])[0]
        assert inv["total"] == "336.00"
        inv_id = inv["id"]

    # 5. Staff records full UPI payment and closes table session
    staff.post(f"/payments/record/{inv_id}", data={"method": "UPI", "amount": "336.00", "reference": "UPI-9988"})
    staff.post(f"/billing/table/{table['id']}/close")

    # 6. Table is now Available again and Admin reports reflect ₹336.00 invoiced
    with app.app_context():
        assert get_open_session_for_table(table["id"]) is None

    rep = admin.get("/admin/reports")
    assert "336.00" in rep.get_data(as_text=True)
