"""Customer-facing routes (welcome landing, table menu, cart, order submission & status)."""

from __future__ import annotations

import hmac
import secrets

from flask import Blueprint, jsonify, render_template, request, url_for

from app.models.menu import list_categories, list_menu_items
from app.models.orders import get_order_by_id
from app.models.tables import get_open_session_for_table, get_table_by_code, list_tables
from app.services.order_service import (
    OrderValidationError,
    compute_order_subtotal,
    submit_order,
    validate_cart_items,
)

customer_bp = Blueprint("customer", __name__)


@customer_bp.route("/")
def landing():
    """Public restaurant landing page with cinematic welcome and table links."""
    tables = list_tables(active_only=True)
    featured_items = [
        item
        for item in list_menu_items(include_archived=False, active_categories_only=True)
        if item.get("featured") and item.get("available")
    ][:4]
    return render_template(
        "customer/landing.html",
        tables=tables,
        featured_items=featured_items,
        show_welcome=True,
    )


@customer_bp.route("/menu")
def menu():
    """Table-specific digital menu opened via QR code (/menu?table=T05)."""
    table_code = (request.args.get("table") or "").strip()
    if not table_code:
        tables = list_tables(active_only=True)
        return render_template(
            "customer/landing.html",
            tables=tables,
            featured_items=[],
            show_welcome=False,
            table_prompt="Please select your dining table or scan the QR code on your table.",
        )

    table = get_table_by_code(table_code, active_only=True)
    if table is None:
        return (
            render_template(
                "customer/error.html",
                code=404,
                title="Table Not Found",
                message=(
                    f"Table '{table_code}' is not active or does not exist. "
                    "Please scan the QR code on your dining table or ask our staff for assistance."
                ),
            ),
            404,
        )

    categories = list_categories(active_only=True)
    items = list_menu_items(include_archived=False, active_categories_only=True)

    items_by_category: dict[int, list[dict]] = {cat["id"]: [] for cat in categories}
    for item in items:
        if item["category_id"] in items_by_category:
            items_by_category[item["category_id"]].append(item)

    non_empty_categories = [c for c in categories if items_by_category.get(c["id"])]
    open_session = get_open_session_for_table(table["id"])

    return render_template(
        "customer/menu.html",
        table=table,
        categories=non_empty_categories,
        items=items,
        items_by_category=items_by_category,
        open_session=open_session,
        show_welcome=True,
    )


@customer_bp.route("/cart")
def cart():
    """Cart review page before order submission."""
    table_code = (request.args.get("table") or "").strip()
    table = get_table_by_code(table_code, active_only=True) if table_code else None
    if table is None:
        return (
            render_template(
                "customer/error.html",
                code=404,
                title="Table Required",
                message="Please open the menu using your table QR code before reviewing a cart.",
            ),
            404,
        )

    open_session = get_open_session_for_table(table["id"])
    idempotency_key = secrets.token_urlsafe(20)
    return render_template(
        "customer/cart.html",
        table=table,
        open_session=open_session,
        idempotency_key=idempotency_key,
        show_welcome=False,
    )


@customer_bp.route("/api/cart/preview", methods=["POST"])
def cart_preview():
    """Server-side validation & Decimal subtotal calculation for cart contents."""
    payload = request.get_json(silent=True) or {}
    table_code = str(payload.get("table_code") or "").strip()
    table = get_table_by_code(table_code, active_only=True)
    if table is None:
        return jsonify({"ok": False, "error": "Invalid or inactive dining table."}), 400

    try:
        validated = validate_cart_items(payload.get("items") or [])
    except OrderValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    return jsonify(
        {
            "ok": True,
            "table_code": table["table_code"],
            "table_display_name": table["display_name"],
            "items": validated["items"],
            "subtotal": validated["subtotal"],
        }
    )


@customer_bp.route("/order/submit", methods=["POST"])
def order_submit():
    """Validate and submit a customer table order with idempotency protection."""
    payload = request.get_json(silent=True) or {}
    table_code = str(payload.get("table_code") or "").strip()
    raw_items = payload.get("items") or []
    special_notes = str(payload.get("special_notes") or "")
    idempotency_key = str(payload.get("idempotency_key") or "")

    try:
        order, created = submit_order(
            table_code=table_code,
            raw_items=raw_items,
            special_notes=special_notes,
            idempotency_key=idempotency_key,
            created_by_role="customer",
        )
    except OrderValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    status_url = url_for(
        "customer.order_status",
        order_id=order["id"],
        token=order["public_token"],
    )
    return jsonify(
        {
            "ok": True,
            "created": created,
            "order_id": order["id"],
            "order_number": order["order_number"],
            "status": order["status"],
            "status_url": status_url,
        }
    ), (201 if created else 200)


def _authorize_order_token(order_id: int) -> dict | None:
    token = (request.args.get("token") or "").strip()
    if not token:
        return None
    order = get_order_by_id(order_id)
    if order is None:
        return None
    if not hmac.compare_digest(order["public_token"], token):
        return None
    return order


@customer_bp.route("/order/<int:order_id>")
def order_status(order_id: int):
    """Token-scoped public order confirmation & live status page."""
    order = _authorize_order_token(order_id)
    if order is None:
        return (
            render_template(
                "customer/error.html",
                code=403,
                title="Order Access Denied",
                message="This order link is invalid or missing its verification token.",
            ),
            403,
        )

    subtotal = compute_order_subtotal(order)
    return render_template(
        "customer/order_status.html",
        order=order,
        subtotal=subtotal,
        table={"table_code": order["table_code"], "display_name": order["table_display_name"]},
        show_welcome=False,
    )


@customer_bp.route("/api/order/<int:order_id>")
def order_status_api(order_id: int):
    """Token-scoped JSON status endpoint for live polling on the customer confirmation screen."""
    order = _authorize_order_token(order_id)
    if order is None:
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    return jsonify(
        {
            "ok": True,
            "order_id": order["id"],
            "order_number": order["order_number"],
            "status": order["status"],
            "rejection_reason": order["rejection_reason"],
            "updated_at": order["updated_at"],
        }
    )
