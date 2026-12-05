"""Smoke tests for P0 application bootstrap."""

from __future__ import annotations

from app import create_app
from config import TestingConfig


def test_app_boots_and_health_ok(tmp_path):
    db_file = tmp_path / "test.db"
    app = create_app(TestingConfig)
    app.config["DATABASE_PATH"] = str(db_file)

    client = app.test_client()
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok", "app": "Restro Chaupati"}
