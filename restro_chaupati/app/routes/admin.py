"""Protected admin routes (login, menu/category CRUD, tables, orders, settings, reports)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for

from app.db import get_db
from app.models.menu import (
    archive_or_delete_menu_item,
    create_category,
    create_menu_item,
    get_menu_item,
    list_categories,
    list_menu_items,
    set_item_availability,
    update_category,
    update_menu_item,
)
from app.models.orders import list_all_orders
from app.models.settings import get_all_settings, update_settings
from app.models.tables import create_table, get_table_by_code, list_tables, toggle_table_active
from app.models.users import (
    list_users,
    update_admin_password,
    update_staff_pin,
    verify_admin_credentials,
)
from app.services.order_service import compute_order_subtotal
from app.services.qr_service import (
    build_table_qr_url,
    generate_table_qr_card_png,
    validate_production_base_url,
)
from app.utils.auth import (
    admin_required,
    clear_operator_session,
    current_operator,
    set_operator_session,
)
from app.utils.images import ImageUploadError, save_optimized_menu_image
from app.utils.money import money_str
from app.utils.rate_limit import login_rate_limiter

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    op = current_operator()
    if op and op["role"] == "admin":
        return redirect(url_for("admin.overview"))

    error = None
    client_ip = request.remote_addr or "unknown"
    rate_key = f"admin:{client_ip}"

    if request.method == "POST":
        if login_rate_limiter.is_limited(rate_key):
            error = "Too many failed login attempts. Please wait a few minutes."
            return render_template("admin/login.html", error=error), 429

        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        user = verify_admin_credentials(username, password)
        if user is None:
            login_rate_limiter.record_failure(rate_key)
            error = "Invalid admin username or password."
            return render_template("admin/login.html", error=error), 401

        login_rate_limiter.reset(rate_key)
        set_operator_session(user)
        next_url = request.args.get("next") or url_for("admin.overview")
        if not next_url.startswith("/"):
            next_url = url_for("admin.overview")
        return redirect(next_url)

    return render_template("admin/login.html", error=error)


@admin_bp.route("/logout", methods=["POST"])
def logout():
    clear_operator_session()
    return redirect(url_for("admin.login"))


@admin_bp.route("")
@admin_bp.route("/")
@admin_required
def overview():
    items = list_menu_items(include_archived=False, active_categories_only=False)
    tables = list_tables(active_only=False)
    orders = list_all_orders(limit=25)
    db = get_db()
    open_sessions = db.execute(
        "SELECT COUNT(*) FROM table_sessions WHERE status IN ('OPEN', 'BILLING');"
    ).fetchone()[0]
    inv_rows = db.execute("SELECT total, issued_at FROM invoices WHERE status = 'FINALIZED';").fetchall()
    total_billed = sum((Decimal(r["total"]) for r in inv_rows), Decimal("0.00"))

    # Last 7 days sales series
    today = datetime.now(timezone.utc).date()
    day_keys = [(today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    sales_by_day: dict[str, Decimal] = {d: Decimal("0.00") for d in day_keys}
    for r in inv_rows:
        day_part = (r["issued_at"] or "")[:10]
        if day_part in sales_by_day:
            sales_by_day[day_part] += Decimal(r["total"])

    chart_sales = {
        "labels": [datetime.fromisoformat(d).strftime("%d %b") for d in day_keys],
        "values": [float(sales_by_day[d]) for d in day_keys],
    }

    # Top 5 dishes
    top5_rows = db.execute(
        """
        SELECT oi.item_name_snapshot AS name, SUM(oi.quantity) AS qty_sold
        FROM order_items oi
        JOIN orders o ON o.id = oi.order_id
        WHERE o.status != 'Cancelled'
        GROUP BY oi.item_name_snapshot
        ORDER BY qty_sold DESC
        LIMIT 5;
        """
    ).fetchall()
    chart_dishes = {
        "labels": [r["name"] for r in top5_rows],
        "values": [int(r["qty_sold"]) for r in top5_rows],
    }

    return render_template(
        "admin/overview.html",
        active_nav="overview",
        operator=current_operator(),
        stats={
            "menu_count": len(items),
            "available_count": sum(1 for i in items if i["available"]),
            "table_count": sum(1 for t in tables if t["active"]),
            "open_sessions": open_sessions,
            "recent_orders": len(orders),
            "total_billed": money_str(total_billed),
        },
        recent_orders=orders[:8],
        chart_sales=chart_sales,
        chart_dishes=chart_dishes,
    )


@admin_bp.route("/menu", methods=["GET", "POST"])
@admin_required
def menu_manage():
    if request.method == "POST":
        action = (request.form.get("action") or "create").strip()

        if action == "toggle_availability":
            item_id = int(request.form.get("item_id"))
            new_avail = request.form.get("available") == "1"
            set_item_availability(item_id, new_avail)
            flash("Item availability updated.", "success")
            return redirect(url_for("admin.menu_manage"))

        if action == "archive_delete":
            item_id = int(request.form.get("item_id"))
            outcome = archive_or_delete_menu_item(item_id)
            flash(
                "Item archived to preserve past order history."
                if outcome == "archived"
                else "Item removed from menu.",
                "success",
            )
            return redirect(url_for("admin.menu_manage"))

        if action in ("create", "update"):
            try:
                price_raw = request.form.get("price") or "0"
                price_dec = Decimal(price_raw)
                if price_dec < 0:
                    raise InvalidOperation("Negative price")
            except (InvalidOperation, ValueError):
                flash("Please enter a valid non-negative price.", "error")
                return redirect(url_for("admin.menu_manage"))

            name = (request.form.get("name") or "").strip()
            if not name:
                flash("Dish name is required.", "error")
                return redirect(url_for("admin.menu_manage"))

            food_type = request.form.get("food_type") or "Veg"
            if food_type not in ("Veg", "Non-Veg", "Vegan", "Egg"):
                food_type = "Veg"

            try:
                uploaded_path = save_optimized_menu_image(
                    request.files.get("image"),
                    current_app.config["UPLOAD_FOLDER"],
                    current_app.config.get("ALLOWED_IMAGE_EXTENSIONS"),
                )
            except ImageUploadError as exc:
                flash(str(exc), "error")
                return redirect(url_for("admin.menu_manage"))

            if action == "create":
                create_menu_item(
                    category_id=int(request.form.get("category_id")),
                    name=name,
                    description=request.form.get("description") or "",
                    ingredients=request.form.get("ingredients") or "",
                    allergens=request.form.get("allergens") or "",
                    food_type=food_type,
                    price=money_str(price_dec),
                    image_path=uploaded_path or "/static/images/welcome-hero.jpg",
                    available=request.form.get("available") == "on",
                    featured=request.form.get("featured") == "on",
                    sort_order=int(request.form.get("sort_order") or 0),
                )
                flash(f"Added '{name}' to menu.", "success")
            else:
                item_id = int(request.form.get("item_id"))
                update_menu_item(
                    item_id,
                    category_id=int(request.form.get("category_id")),
                    name=name,
                    description=request.form.get("description") or "",
                    ingredients=request.form.get("ingredients") or "",
                    allergens=request.form.get("allergens") or "",
                    food_type=food_type,
                    price=money_str(price_dec),
                    image_path=uploaded_path,
                    available=request.form.get("available") == "on",
                    featured=request.form.get("featured") == "on",
                    sort_order=int(request.form.get("sort_order") or 0),
                )
                flash(f"Updated '{name}'.", "success")
            return redirect(url_for("admin.menu_manage"))

    edit_id = request.args.get("edit", type=int)
    editing_item = get_menu_item(edit_id) if edit_id else None
    categories = list_categories(active_only=False)
    items = list_menu_items(include_archived=False, active_categories_only=False)
    return render_template(
        "admin/menu.html",
        active_nav="menu",
        operator=current_operator(),
        categories=categories,
        items=items,
        editing_item=editing_item,
    )


@admin_bp.route("/categories", methods=["GET", "POST"])
@admin_required
def categories_manage():
    if request.method == "POST":
        action = request.form.get("action") or "create"
        name = (request.form.get("name") or "").strip()
        desc = (request.form.get("description") or "").strip()
        sort_order = int(request.form.get("sort_order") or 0)
        if not name:
            flash("Category name is required.", "error")
            return redirect(url_for("admin.categories_manage"))
        if action == "create":
            try:
                create_category(name, desc, sort_order)
                flash(f"Category '{name}' created.", "success")
            except Exception:
                flash(f"Category '{name}' already exists.", "error")
        elif action == "update":
            cat_id = int(request.form.get("category_id"))
            active = request.form.get("active") == "on"
            update_category(cat_id, name=name, description=desc, sort_order=sort_order, active=active)
            flash(f"Category '{name}' updated.", "success")
        return redirect(url_for("admin.categories_manage"))

    return render_template(
        "admin/categories.html",
        active_nav="categories",
        operator=current_operator(),
        categories=list_categories(active_only=False),
    )


@admin_bp.route("/tables", methods=["GET", "POST"])
@admin_required
def tables_manage():
    if request.method == "POST":
        action = request.form.get("action") or "create"
        if action == "create":
            code = (request.form.get("table_code") or "").strip().upper()
            name = (request.form.get("display_name") or "").strip()
            cap = int(request.form.get("capacity") or 4)
            if not code:
                flash("Table code (e.g. T11) is required.", "error")
            else:
                try:
                    create_table(code, name or f"Table {code}", cap)
                    flash(f"Table {code} created.", "success")
                except Exception:
                    flash(f"Table code '{code}' already exists.", "error")
        elif action == "toggle":
            table_id = int(request.form.get("table_id"))
            active = request.form.get("active") == "1"
            toggle_table_active(table_id, active)
            flash("Table status updated.", "success")
        return redirect(url_for("admin.tables_manage"))

    return render_template(
        "admin/tables.html",
        active_nav="tables",
        operator=current_operator(),
        tables=list_tables(active_only=False),
    )


@admin_bp.route("/orders")
@admin_required
def orders_view():
    orders = list_all_orders(limit=100)
    for o in orders:
        o["subtotal"] = compute_order_subtotal(o)
    return render_template(
        "admin/orders.html",
        active_nav="orders",
        operator=current_operator(),
        orders=orders,
    )


@admin_bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings_manage():
    if request.method == "POST":
        form_type = request.form.get("form_type") or "restaurant"
        if form_type == "staff_pin":
            user_id = int(request.form.get("user_id"))
            new_pin = (request.form.get("new_pin") or "").strip()
            if len(new_pin) < 4:
                flash("Staff PIN must be at least 4 characters.", "error")
            else:
                update_staff_pin(user_id, new_pin)
                flash("Staff PIN updated securely.", "success")
            return redirect(url_for("admin.settings_manage"))

        if form_type == "admin_password":
            op = current_operator()
            curr_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            if not op or not verify_admin_credentials(op["username"], curr_pw):
                flash("Current admin password is incorrect.", "error")
            elif len(new_pw) < 8:
                flash("New admin password must be at least 8 characters.", "error")
            else:
                update_admin_password(op["id"], new_pw)
                flash("Admin password updated securely.", "success")
            return redirect(url_for("admin.settings_manage"))

        tax_verified = request.form.get("tax_verified") == "on"
        tax_enabled = request.form.get("tax_enabled") == "on"
        if tax_enabled and not tax_verified:
            flash(
                "Please confirm owner/accountant verification before enabling GST/tax billing.",
                "error",
            )
            return redirect(url_for("admin.settings_manage"))

        try:
            tax_rate = money_str(request.form.get("tax_rate_percent") or "0.00")
            svc_rate = money_str(request.form.get("service_charge_percent") or "0.00")
        except Exception:
            flash("Invalid tax or service charge percentage.", "error")
            return redirect(url_for("admin.settings_manage"))

        update_settings(
            {
                "restaurant_name": (request.form.get("restaurant_name") or "RESTRO CHAUPATI").strip(),
                "tagline": (request.form.get("tagline") or "Good Food. Great Moments.").strip(),
                "legal_name": (request.form.get("legal_name") or "").strip(),
                "address": (request.form.get("address") or "").strip(),
                "phone": (request.form.get("phone") or "").strip(),
                "gstin": (request.form.get("gstin") or "").strip().upper(),
                "tax_verified": "1" if tax_verified else "0",
                "tax_enabled": "1" if tax_enabled else "0",
                "tax_rate_percent": tax_rate,
                "tax_inclusive": "1" if request.form.get("tax_inclusive") == "on" else "0",
                "tax_label": (request.form.get("tax_label") or "GST").strip(),
                "service_charge_enabled": "1" if request.form.get("service_charge_enabled") == "on" else "0",
                "service_charge_percent": svc_rate,
                "invoice_prefix": (request.form.get("invoice_prefix") or "RC-INV-").strip(),
                "sound_notifications_enabled": "1" if request.form.get("sound_notifications_enabled") == "on" else "0",
                "shared_device_mode_enabled": "1" if request.form.get("shared_device_mode_enabled") == "on" else "0",
            }
        )
        flash("Settings saved. New invoices will use these verified settings; past invoices remain unchanged.", "success")
        return redirect(url_for("admin.settings_manage"))

    staff_users = [u for u in list_users() if u["role"] == "staff"]
    return render_template(
        "admin/settings.html",
        active_nav="settings",
        operator=current_operator(),
        settings=get_all_settings(),
        staff_users=staff_users,
    )


def _parse_iso_date(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    try:
        date.fromisoformat(val)
        return val
    except ValueError:
        return ""


@admin_bp.route("/reports")
@admin_required
def reports():
    db = get_db()
    start_date = _parse_iso_date(request.args.get("start_date"))
    end_date = _parse_iso_date(request.args.get("end_date"))
    if start_date and end_date and start_date > end_date:
        start_date, end_date = end_date, start_date

    inv_where = ["status = 'FINALIZED'"]
    inv_params: list[str] = []
    if start_date:
        inv_where.append("substr(issued_at, 1, 10) >= ?")
        inv_params.append(start_date)
    if end_date:
        inv_where.append("substr(issued_at, 1, 10) <= ?")
        inv_params.append(end_date)

    inv_rows = db.execute(
        f"SELECT * FROM invoices WHERE {' AND '.join(inv_where)};",
        inv_params,
    ).fetchall()
    total_invoiced = sum((Decimal(r["total"]) for r in inv_rows), Decimal("0.00"))
    total_tax = sum(
        (Decimal(r["cgst_amount"]) + Decimal(r["sgst_amount"]) for r in inv_rows),
        Decimal("0.00"),
    )

    pay_where = ["status = 'Paid'"]
    pay_params: list[str] = []
    if start_date:
        pay_where.append("substr(COALESCE(paid_at, created_at), 1, 10) >= ?")
        pay_params.append(start_date)
    if end_date:
        pay_where.append("substr(COALESCE(paid_at, created_at), 1, 10) <= ?")
        pay_params.append(end_date)

    pay_rows = db.execute(
        f"SELECT method, amount FROM payments WHERE {' AND '.join(pay_where)};",
        pay_params,
    ).fetchall()
    by_method: dict[str, Decimal] = {}
    for p in pay_rows:
        by_method[p["method"]] = by_method.get(p["method"], Decimal("0.00")) + Decimal(p["amount"])

    order_where = ["o.status != 'Cancelled'"]
    order_params: list[str] = []
    if start_date:
        order_where.append("substr(o.created_at, 1, 10) >= ?")
        order_params.append(start_date)
    if end_date:
        order_where.append("substr(o.created_at, 1, 10) <= ?")
        order_params.append(end_date)

    top_items = db.execute(
        f"""
        SELECT oi.item_name_snapshot AS name, SUM(oi.quantity) AS qty_sold
        FROM order_items oi
        JOIN orders o ON o.id = oi.order_id
        WHERE {' AND '.join(order_where)}
        GROUP BY oi.item_name_snapshot
        ORDER BY qty_sold DESC
        LIMIT 10;
        """,
        order_params,
    ).fetchall()

    sc_where = ["1=1"]
    sc_params: list[str] = []
    if start_date:
        sc_where.append("substr(created_at, 1, 10) >= ?")
        sc_params.append(start_date)
    if end_date:
        sc_where.append("substr(created_at, 1, 10) <= ?")
        sc_params.append(end_date)

    status_counts = db.execute(
        f"SELECT status, COUNT(*) AS cnt FROM orders WHERE {' AND '.join(sc_where)} GROUP BY status;",
        sc_params,
    ).fetchall()

    today = datetime.now(timezone.utc).date()
    return render_template(
        "admin/reports.html",
        active_nav="reports",
        operator=current_operator(),
        start_date=start_date,
        end_date=end_date,
        today_str=today.isoformat(),
        seven_days_ago=(today - timedelta(days=6)).isoformat(),
        thirty_days_ago=(today - timedelta(days=29)).isoformat(),
        summary={
            "invoice_count": len(inv_rows),
            "total_invoiced": money_str(total_invoiced),
            "total_tax": money_str(total_tax),
            "by_method": {k: money_str(v) for k, v in by_method.items()},
            "top_items": [dict(r) for r in top_items],
            "status_counts": [dict(r) for r in status_counts],
        },
    )


@admin_bp.route("/qr")
@admin_required
def qr_codes():
    """Table QR code management gated on production HTTPS deployment URL."""
    base_url = current_app.config.get("APP_BASE_URL", "")
    is_valid, validation_msg = validate_production_base_url(base_url)
    tables = list_tables(active_only=True)
    qr_entries = [
        {
            **t,
            "target_url": build_table_qr_url(validation_msg, t["table_code"]) if is_valid else "",
        }
        for t in tables
    ]
    return render_template(
        "admin/qr.html",
        active_nav="qr",
        operator=current_operator(),
        base_url=base_url,
        qr_ready=is_valid,
        qr_message=validation_msg if not is_valid else "",
        tables=qr_entries,
    )


@admin_bp.route("/qr/<table_code>/download")
@admin_required
def download_table_qr(table_code: str):
    base_url = current_app.config.get("APP_BASE_URL", "")
    is_valid, validation_msg = validate_production_base_url(base_url)
    if not is_valid:
        flash(validation_msg, "error")
        return redirect(url_for("admin.qr_codes")), 400

    table = get_table_by_code(table_code, active_only=True)
    if table is None:
        flash("Active table not found.", "error")
        return redirect(url_for("admin.qr_codes")), 404

    target_url = build_table_qr_url(validation_msg, table["table_code"])
    brand_name = get_all_settings().get("restaurant_name", "RESTRO CHAUPATI")
    png_bytes = generate_table_qr_card_png(
        target_url=target_url,
        table_code=table["table_code"],
        display_name=table["display_name"],
        brand_name=brand_name,
    )
    return Response(
        png_bytes,
        mimetype="image/png",
        headers={
            "Content-Disposition": f'attachment; filename="QR_{table["table_code"]}.png"'
        },
    )
