"""Decoupled WhatsApp Business Platform / provider notification adapter.

Important rule (Documentation Section 5.5):
- Use an authorized WhatsApp Business Platform or supported provider integration.
- Never block or fail an order because WhatsApp is unavailable or unconfigured.
- Avoid exposing unnecessary customer personal data.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone

from flask import current_app

from app.db import get_db


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _log_notification(
    *,
    order_id: int | None,
    invoice_id: int | None,
    recipient: str,
    template_name: str,
    status: str,
    provider_response: str,
) -> None:
    try:
        db = get_db()
        db.execute(
            """
            INSERT INTO notification_logs (
                order_id, invoice_id, channel, recipient, template_name,
                status, provider_response, created_at
            ) VALUES (?, ?, 'whatsapp', ?, ?, ?, ?, ?);
            """,
            (
                order_id,
                invoice_id,
                recipient,
                template_name,
                status,
                provider_response[:500],
                _now_iso(),
            ),
        )
        db.commit()
    except Exception:
        # Logging failure must never break order placement
        pass


def send_whatsapp_template(
    *,
    recipient: str,
    template_name: str,
    body_text: str,
    order_id: int | None = None,
    invoice_id: int | None = None,
) -> str:
    """Send an authorized WhatsApp Business message if enabled, otherwise skip safely."""
    enabled = current_app.config.get("WHATSAPP_ENABLED", False)
    api_url = (current_app.config.get("WHATSAPP_API_URL") or "").strip()
    token = (current_app.config.get("WHATSAPP_ACCESS_TOKEN") or "").strip()

    if not enabled or not api_url or not token or not recipient:
        _log_notification(
            order_id=order_id,
            invoice_id=invoice_id,
            recipient=recipient or "",
            template_name=template_name,
            status="skipped",
            provider_response="WhatsApp provider not enabled/configured.",
        )
        return "skipped"

    payload = json.dumps(
        {
            "messaging_product": "whatsapp",
            "to": recipient,
            "type": "text",
            "text": {"body": body_text},
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        api_url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            resp_body = resp.read().decode("utf-8", errors="replace")
            _log_notification(
                order_id=order_id,
                invoice_id=invoice_id,
                recipient=recipient,
                template_name=template_name,
                status="sent",
                provider_response=resp_body,
            )
            return "sent"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        _log_notification(
            order_id=order_id,
            invoice_id=invoice_id,
            recipient=recipient,
            template_name=template_name,
            status="failed",
            provider_response=str(exc),
        )
        return "failed"


def notify_new_order(order: dict) -> str:
    """Send non-blocking staff kitchen alert for a new order (no PII included)."""
    recipient = (current_app.config.get("WHATSAPP_STAFF_RECIPIENT") or "").strip()
    item_summary = ", ".join(
        f"{i['quantity']}x {i['item_name_snapshot']}" for i in order.get("items", [])
    )
    msg = (
        f"New Order {order['order_number']} | Table {order['table_code']}: "
        f"{item_summary}"
    )
    return send_whatsapp_template(
        recipient=recipient,
        template_name="new_table_order",
        body_text=msg,
        order_id=order["id"],
    )
