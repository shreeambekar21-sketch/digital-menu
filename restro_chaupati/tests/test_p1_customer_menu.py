"""Tests for P1: Cinematic Welcome & Customer QR Menu."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import create_app
from app.models.menu import list_menu_items
from config import TestingConfig


@pytest.fixture()
def client(tmp_path):
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "p1.db")})
    return app.test_client()


def test_landing_page_renders_welcome_and_tables(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "RESTRO CHAUPATI" in html
    assert "Good Food. Great Moments." in html
    assert "Skip / Explore Menu" in html
    assert "/menu?table=T01" in html


def test_valid_table_menu_renders_items_and_unavailable_state(client):
    resp = client.get("/menu?table=T05")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Table T05" in html
    assert "Amul Butter Pav Bhaji" in html
    assert "VEG" in html
    assert "NON-VEG" in html
    assert "VEGAN" in html
    # Seeded unavailable item must be visibly marked Sold Out and disabled
    assert "Crispy Corn &amp; Pepper" in html or "Crispy Corn & Pepper" in html
    assert "Sold Out" in html
    assert 'aria-disabled="true"' in html


def test_invalid_table_is_rejected_safely(client):
    resp = client.get("/menu?table=NO_SUCH_TABLE")
    assert resp.status_code == 404
    html = resp.get_data(as_text=True)
    assert "Table Not Found" in html
    assert "/admin" not in html
    assert "/staff" not in html


def test_every_seeded_dish_has_unique_existing_image(tmp_path):
    app = create_app({**TestingConfig.__dict__, "DATABASE_PATH": str(tmp_path / "imgs.db")})
    with app.app_context():
        items = list_menu_items()
        assert len(items) == 16
        paths = [i["image_path"] for i in items]
        assert len(paths) == len(set(paths))
        static_root = Path(app.root_path)
        for p in paths:
            rel = p.lstrip("/")
            assert (static_root / rel).exists(), f"Missing image: {rel}"
