"""Authentication decorators and session helpers for staff and admin routes."""

from __future__ import annotations

from functools import wraps

from flask import current_app, g, jsonify, redirect, request, session, url_for

from app.models.settings import get_setting
from app.models.users import get_default_shared_staff_user, get_user_by_id


def current_operator() -> dict | None:
    if hasattr(g, "_operator"):
        return g._operator
    user_id = session.get("user_id")
    role = session.get("user_role")
    if user_id and role in ("staff", "admin"):
        user = get_user_by_id(int(user_id))
        if user and user["active"]:
            g._operator = user
            return user
    g._operator = None
    return None


def is_shared_device_authorized() -> bool:
    """Allow shared-device staff session only when enabled AND client IP is allowlisted."""
    if get_setting("shared_device_mode_enabled", "0") != "1":
        return False
    allowlist = current_app.config.get("STAFF_SHARED_DEVICE_ALLOWLIST") or []
    remote_ip = (request.remote_addr or "").strip()
    return remote_ip in allowlist


def set_operator_session(user: dict) -> None:
    session.clear()
    session["user_id"] = user["id"]
    session["user_role"] = user["role"]
    session["user_name"] = user["display_name"]
    session.permanent = True


def clear_operator_session() -> None:
    session.clear()


def staff_required(view):
    """Require an authenticated staff or admin session (or authorized shared device)."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_operator()
        if user is None and is_shared_device_authorized():
            shared = get_default_shared_staff_user()
            if shared:
                set_operator_session(shared)
                user = shared

        if user is None or user["role"] not in ("staff", "admin"):
            if request.path.startswith("/staff/api") or request.is_json:
                return jsonify({"ok": False, "error": "Staff authentication required."}), 401
            return redirect(url_for("staff.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    """Require an authenticated admin session."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_operator()
        if user is None or user["role"] != "admin":
            if request.path.startswith("/admin/api") or request.is_json:
                return jsonify({"ok": False, "error": "Admin authentication required."}), 401
            return redirect(url_for("admin.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped
