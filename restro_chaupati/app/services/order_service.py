"""Order validation, idempotent creation, and status transition services."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.db import get_db, transaction
from app.models.menu import get_menu_item
from app.models.orders import (
    generate_order_number,
    generate_public_token,
    get_order_by_id,
    get_order_by_idempotency_key,
)
from app.models.tables import get_or_create_open_session, get_table_by_code
from app.utils.money import money_str, to_decimal


VALID_ORDER_STATUSES = ("New", "Accepted", "Preparing", "Ready", "Served", "Cancelled")

ALLOWED_STATUS_TRANSITIONS = {
    "New": {"Accepted", "Preparing", "Cancelled"},
    "Accepted": {"Preparing", "Ready", "Cancelled"},
    "Preparing": {"Ready", "Served", "Cancelled"},
    "Ready": {"Served", "Cancelled"},
    "Served": set(),
    "Cancelled": set(),
}


class OrderValidationError(ValueError):
    """Raised when a submitted order fails server-side validation."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_cart_items(raw_items: list[dict]) -> dict:
    """Validate cart lines against authoritative server menu data.

    Returns a dictionary containing validated line items, unavailable warnings,
    and Decimal-safe server-computed subtotal.
    """
    if not isinstance(raw_items, list) or len(raw_items) == 0:
        raise OrderValidationError("Your cart is empty. Please add at least one available dish.")

    validated_lines: list[dict] = []
    subtotal = Decimal("0.00")

    for idx, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            raise OrderValidationError(f"Invalid item format at position {idx + 1}.")
        try:
            menu_item_id = int(entry.get("menu_item_id"))
            qty = int(entry.get("quantity", 0))
        except (TypeError, ValueError) as exc:
            raise OrderValidationError("Invalid menu item ID or quantity.") from exc

        if qty < 1 or qty > 50:
            raise OrderValidationError("Item quantity must be between 1 and 50.")

        item = get_menu_item(menu_item_id)
        if item is None or item.get("archived"):
            raise OrderValidationError("One of the selected items is no longer on the menu.")
        if not item.get("available"):
            raise OrderValidationError(f"'{item['name']}' is currently sold out and cannot be ordered.")

        unit_price = to_decimal(item["price"])
        line_total = (unit_price * qty).quantize(Decimal("0.01"))
        subtotal += line_total

        notes = str(entry.get("notes") or "").strip()[:160]
        validated_lines.append(
            {
                "menu_item_id": item["id"],
                "name": item["name"],
                "food_type": item["food_type"],
                "unit_price": money_str(unit_price),
                "quantity": qty,
                "line_total": money_str(line_total),
                "notes": notes,
            }
        )

    return {
        "items": validated_lines,
        "subtotal": money_str(subtotal),
    }


def submit_order(
    *,
    table_code: str,
    raw_items: list[dict],
    special_notes: str = "",
    idempotency_key: str = "",
    created_by_role: str = "customer",
    created_by_user_id: int | None = None,
) -> tuple[dict, bool]:
    """Create a validated order inside an atomic SQLite transaction.

    Returns (order_dict, created_new_bool). Duplicate submissions sharing the
    same idempotency_key return the previously created order with created=False.
    """
    clean_idem = (idempotency_key or "").strip()[:120]
    if clean_idem:
        existing = get_order_by_idempotency_key(clean_idem)
        if existing is not None:
            return existing, False

    table = get_table_by_code(table_code, active_only=True)
    if table is None:
        raise OrderValidationError("Selected dining table is invalid or inactive.")

    validated = validate_cart_items(raw_items)
    clean_notes = (special_notes or "").strip()[:300]
    now = _now_iso()
    initial_status = "Accepted" if created_by_role == "staff" else "New"

    with transaction() as conn:
        # Re-check idempotency inside transaction lock to prevent race duplicates
        if clean_idem:
            dup_row = conn.execute(
                "SELECT id FROM orders WHERE idempotency_key = ?;", (clean_idem,)
            ).fetchone()
            if dup_row:
                return get_order_by_id(int(dup_row["id"])) or {}, False

        session = get_or_create_open_session(table["id"], conn=conn)
        order_number = generate_order_number(conn)
        public_token = generate_public_token()

        cur = conn.execute(
            """
            INSERT INTO orders (
                order_number, public_token, idempotency_key, table_session_id,
                status, special_notes, rejection_reason, created_by_role,
                created_by_user_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?);
            """,
            (
                order_number,
                public_token,
                clean_idem or None,
                session["id"],
                initial_status,
                clean_notes,
                created_by_role,
                created_by_user_id,
                now,
                now,
            ),
        )
        order_id = int(cur.lastrowid)

        for line in validated["items"]:
            conn.execute(
                """
                INSERT INTO order_items (
                    order_id, menu_item_id, item_name_snapshot,
                    unit_price_snapshot, food_type_snapshot, quantity, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    order_id,
                    line["menu_item_id"],
                    line["name"],
                    line["unit_price"],
                    line["food_type"],
                    line["quantity"],
                    line["notes"],
                ),
            )

        conn.execute(
            """
            INSERT INTO order_status_audit (
                order_id, from_status, to_status, changed_by_user_id,
                changed_by_role, reason, changed_at
            ) VALUES (?, NULL, ?, ?, ?, '', ?);
            """,
            (order_id, initial_status, created_by_user_id, created_by_role, now),
        )

    order = get_order_by_id(order_id)
    assert order is not None

    # Decoupled WhatsApp notification hook (never fails order submission)
    try:
        from app.services.notification_service import notify_new_order

        notify_new_order(order)
    except Exception:
        pass

    return order, True


def update_order_status(
    *,
    order_id: int,
    new_status: str,
    user_id: int | None,
    user_role: str = "staff",
    reason: str = "",
) -> dict:
    """Transition an order status with validation and audit logging."""
    if new_status not in VALID_ORDER_STATUSES:
        raise OrderValidationError(f"Unsupported order status: {new_status}")

    order = get_order_by_id(order_id)
    if order is None:
        raise OrderValidationError("Order not found.")

    current_status = order["status"]
    if current_status == new_status:
        return order

    allowed = ALLOWED_STATUS_TRANSITIONS.get(current_status, set())
    if new_status not in allowed:
        raise OrderValidationError(
            f"Cannot move order from '{current_status}' to '{new_status}'."
        )

    clean_reason = (reason or "").strip()[:240]
    if new_status == "Cancelled" and not clean_reason:
        clean_reason = "Cancelled by staff"

    now = _now_iso()
    with transaction() as conn:
        conn.execute(
            """
            UPDATE orders
            SET status = ?, rejection_reason = CASE WHEN ? = 'Cancelled' THEN ? ELSE rejection_reason END,
                updated_at = ?
            WHERE id = ?;
            """,
            (new_status, new_status, clean_reason, now, order_id),
        )
        conn.execute(
            """
            INSERT INTO order_status_audit (
                order_id, from_status, to_status, changed_by_user_id,
                changed_by_role, reason, changed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (order_id, current_status, new_status, user_id, user_role, clean_reason, now),
        )

    updated = get_order_by_id(order_id)
    assert updated is not None
    return updated


def compute_order_subtotal(order: dict) -> str:
    """Compute exact Decimal subtotal from stored OrderItem snapshots."""
    total = Decimal("0.00")
    for item in order.get("items", []):
        total += to_decimal(item["unit_price_snapshot"]) * int(item["quantity"])
    return money_str(total)
