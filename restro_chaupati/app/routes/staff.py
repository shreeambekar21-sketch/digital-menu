"""Protected staff routes (PIN login, live order board, table overview, staff add-order)."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from app.models.menu import list_menu_items
from app.models.orders import list_active_orders_for_staff, list_all_orders
from app.models.settings import get_setting
from app.models.tables import get_open_session_for_table, list_tables
from app.models.users import verify_staff_pin
from app.services.billing_service import (
    calculate_bill_breakdown,
    collect_billable_lines_for_session,
)
from app.services.order_service import (
    OrderValidationError,
    compute_order_subtotal,
    submit_order,
    update_order_status,
)
from app.utils.auth import (
    clear_operator_session,
    current_operator,
    is_shared_device_authorized,
    set_operator_session,
    staff_required,
)
from app.utils.rate_limit import login_rate_limiter

staff_bp = Blueprint("staff", __name__, url_prefix="/staff")


def _elapsed_label(iso_ts: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        mins = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 60))
        if mins < 1:
            return "Just now"
        if mins < 60:
            return f"{mins}m ago"
        hrs = mins // 60
        return f"{hrs}h {mins % 60}m ago"
    except Exception:
        return ""


def _build_dashboard_context() -> dict:
    active_orders = list_active_orders_for_staff()
    for o in active_orders:
        o["elapsed"] = _elapsed_label(o["created_at"])
        o["subtotal"] = compute_order_subtotal(o)
        o.pop("public_token", None)
        o.pop("idempotency_key", None)

    grouped = {
        "New": [],
        "Accepted": [],
        "Preparing": [],
        "Ready": [],
        "Served": [],
        "Cancelled": [],
    }
    for o in active_orders:
        grouped.setdefault(o["status"], []).append(o)

    # Include recent cancelled orders if none in active sessions
    if not grouped["Cancelled"]:
        cancelled_list = []
        for o in list_all_orders(limit=30):
            if o["status"] == "Cancelled":
                o.pop("public_token", None)
                o.pop("idempotency_key", None)
                cancelled_list.append({**o, "elapsed": _elapsed_label(o["created_at"]), "subtotal": compute_order_subtotal(o)})
        grouped["Cancelled"] = cancelled_list[:6]

    tables = list_tables(active_only=True)
    table_cards = []
    for t in tables:
        sess = get_open_session_for_table(t["id"])
        running_total = "0.00"
        if sess is None:
            state = "Available"
        else:
            state = "Billing" if sess["status"] == "BILLING" else "Occupied"
            _orders, lines = collect_billable_lines_for_session(sess["id"])
            if lines:
                running_total = calculate_bill_breakdown(lines=lines)["total"]
        table_cards.append(
            {
                **t,
                "state": state,
                "session_id": sess["id"] if sess else None,
                "running_bill_total": running_total,
            }
        )

    available_menu = [m for m in list_menu_items() if m["available"]]
    return {
        "grouped_orders": grouped,
        "table_cards": table_cards,
        "available_menu": available_menu,
        "sound_enabled": get_setting("sound_notifications_enabled", "1") == "1",
        "counts": {k: len(v) for k, v in grouped.items()},
    }


@staff_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_operator() and current_operator()["role"] in ("staff", "admin"):
        return redirect(url_for("staff.dashboard"))

    error = None
    client_ip = request.remote_addr or "unknown"
    rate_key = f"staff:{client_ip}"

    if request.method == "POST":
        if login_rate_limiter.is_limited(rate_key):
            error = "Too many failed PIN attempts. Please wait a few minutes before retrying."
            return render_template("staff/login.html", error=error, shared_allowed=is_shared_device_authorized()), 429

        pin = (request.form.get("pin") or "").strip()
        user = verify_staff_pin(pin)
        if user is None:
            login_rate_limiter.record_failure(rate_key)
            error = "Invalid staff PIN. Please try again."
            return render_template("staff/login.html", error=error, shared_allowed=is_shared_device_authorized()), 401

        login_rate_limiter.reset(rate_key)
        set_operator_session(user)
        next_url = request.args.get("next") or url_for("staff.dashboard")
        if not next_url.startswith("/"):
            next_url = url_for("staff.dashboard")
        return redirect(next_url)

    return render_template("staff/login.html", error=error, shared_allowed=is_shared_device_authorized())


@staff_bp.route("/logout", methods=["POST"])
def logout():
    clear_operator_session()
    return redirect(url_for("staff.login"))


@staff_bp.route("")
@staff_bp.route("/")
@staff_required
def dashboard():
    ctx = _build_dashboard_context()
    return render_template("staff/dashboard.html", operator=current_operator(), **ctx)


@staff_bp.route("/api/orders")
@staff_required
def orders_api():
    ctx = _build_dashboard_context()
    return jsonify(
        {
            "ok": True,
            "counts": ctx["counts"],
            "grouped_orders": ctx["grouped_orders"],
            "table_cards": ctx["table_cards"],
        }
    )


@staff_bp.route("/orders/<int:order_id>/status", methods=["POST"])
@staff_required
def change_order_status(order_id: int):
    payload = request.get_json(silent=True)
    if payload is None:
        new_status = (request.form.get("status") or "").strip()
        reason = (request.form.get("reason") or "").strip()
    else:
        new_status = str(payload.get("status") or "").strip()
        reason = str(payload.get("reason") or "").strip()

    op = current_operator()
    try:
        updated = update_order_status(
            order_id=order_id,
            new_status=new_status,
            user_id=op["id"] if op else None,
            user_role=op["role"] if op else "staff",
            reason=reason,
        )
    except OrderValidationError as exc:
        if request.is_json:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return redirect(url_for("staff.dashboard"))

    if request.is_json:
        return jsonify({"ok": True, "order_id": updated["id"], "status": updated["status"]})
    return redirect(url_for("staff.dashboard"))


@staff_bp.route("/orders/add", methods=["POST"])
@staff_required
def add_staff_order():
    """Allow staff to add an approved order directly to a table's open session."""
    payload = request.get_json(silent=True) or {}
    table_code = str(payload.get("table_code") or "").strip()
    raw_items = payload.get("items") or []
    special_notes = str(payload.get("special_notes") or "")
    op = current_operator()

    try:
        order, _ = submit_order(
            table_code=table_code,
            raw_items=raw_items,
            special_notes=special_notes,
            created_by_role="staff",
            created_by_user_id=op["id"] if op else None,
        )
    except OrderValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    return jsonify({"ok": True, "order_id": order["id"], "order_number": order["order_number"]}), 201
