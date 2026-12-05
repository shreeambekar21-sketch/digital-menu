"""Tests for P6: Running bills, GST inclusive/exclusive Decimal math, invoice lock, supplementary & PDF."""

from __future__ import annotations

import pytest

from app import create_app
from app.models.billing import get_invoice_by_id, list_invoices_for_session
from app.models.menu import list_menu_items
from app.models.settings import update_settings
from app.models.tables import get_open_session_for_table, get_table_by_code
from app.services.billing_service import calculate_bill_breakdown
from app.utils.rate_limit import login_rate_limiter
from config import TestingConfig


@pytest.fixture()
def app_ctx(tmp_path):
    login_rate_limiter._attempts.clear()
    return create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "p6.db")})


def test_decimal_tax_exclusive_and_inclusive_math():
    lines = [{"unit_price": "105.00", "quantity": 2}]  # 210.00
    excl = calculate_bill_breakdown(
        lines=lines,
        settings={"tax_enabled": "1", "tax_verified": "1", "tax_rate_percent": "5.00", "tax_inclusive": "0"},
    )
    assert excl["taxable_value"] == "210.00"
    assert excl["cgst_amount"] == "5.25"
    assert excl["sgst_amount"] == "5.25"
    assert excl["total"] == "220.50"

    incl = calculate_bill_breakdown(
        lines=lines,
        settings={"tax_enabled": "1", "tax_verified": "1", "tax_rate_percent": "5.00", "tax_inclusive": "1"},
    )
    # Must not double-charge GST on tax-inclusive menu prices
    assert incl["total"] == "210.00"
    assert incl["taxable_value"] == "200.00"
    assert incl["cgst_amount"] == "5.00"
    assert incl["sgst_amount"] == "5.00"


def test_finalize_invoice_locks_and_tax_change_does_not_alter_old_invoice(app_ctx):
    client = app_ctx.test_client()
    with app_ctx.app_context():
        update_settings(
            {
                "tax_verified": "1",
                "tax_enabled": "1",
                "tax_rate_percent": "5.00",
                "tax_inclusive": "0",
            }
        )
        items = list_menu_items()
        pav = next(i for i in items if "Pav Bhaji" in i["name"])  # 180.00
        chai = next(i for i in items if "Masala Chai" in i["name"])  # 60.00
        table = get_table_by_code("T06")

    # Table places two separate orders -> both appear in same running bill
    client.post(
        "/order/submit",
        json={"table_code": "T06", "items": [{"menu_item_id": pav["id"], "quantity": 1}], "idempotency_key": "p6-o1"},
    )
    client.post(
        "/order/submit",
        json={"table_code": "T06", "items": [{"menu_item_id": chai["id"], "quantity": 2}], "idempotency_key": "p6-o2"},
    )

    client.post("/staff/login", data={"pin": "2468"})
    bill_page = client.get(f"/billing/table/{table['id']}")
    assert bill_page.status_code == 200
    assert "300.00" in bill_page.get_data(as_text=True)

    # Finalize bill (300.00 + 5% = 315.00)
    fin = client.post(f"/billing/table/{table['id']}/finalize", data={"discount": "0.00"}, follow_redirects=True)
    assert fin.status_code == 200
    assert "RC-INV-0001" in fin.get_data(as_text=True)

    with app_ctx.app_context():
        sess = get_open_session_for_table(table["id"])
        invs = list_invoices_for_session(sess["id"])
        assert len(invs) == 1
        inv = invs[0]
        assert inv["total"] == "315.00"
        inv_id = inv["id"]

        # Admin changes tax rate to 18% -> old invoice MUST stay 315.00!
        update_settings({"tax_rate_percent": "18.00"})
        unchanged = get_invoice_by_id(inv_id)
        assert unchanged["total"] == "315.00"
        assert unchanged["tax_rate_percent"] == "5.00"

    # Second finalize attempt is rejected (locked)
    dup_fin = client.post(f"/billing/table/{table['id']}/finalize", data={"discount": "0.00"}, follow_redirects=True)
    assert "already finalized" in dup_fin.get_data(as_text=True).lower()

    # Supplementary invoice works without touching original
    supp = client.post(
        f"/billing/invoice/{inv_id}/supplementary",
        data={"description": "Extra Gulab Jamun", "amount": "100.00"},
        follow_redirects=True,
    )
    assert "RC-INV-0002" in supp.get_data(as_text=True)

    # Printable layout & ReportLab PDF download work
    p_html = client.get(f"/billing/invoice/{inv_id}/print")
    assert p_html.status_code == 200
    assert "RC-INV-0001" in p_html.get_data(as_text=True)

    pdf_resp = client.get(f"/billing/invoice/{inv_id}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert pdf_resp.data[:4] == b"%PDF"
