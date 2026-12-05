"""Flask application factory for Restro Chaupati."""

from __future__ import annotations

from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from app.db import close_db
from app.extensions import csrf
from app.models.schema import init_db, seed_initial_data
from app.models.settings import get_all_settings
from app.utils.money import format_inr, money_str, to_decimal


def create_app(config_object: type[Config] | dict | None = None) -> Flask:
    """Create and configure the Restro Chaupati Flask application."""
    app = Flask(__name__, instance_relative_config=True)

    if config_object is None:
        app.config.from_object(Config)
    elif isinstance(config_object, dict):
        app.config.from_object(Config)
        app.config.update(config_object)
    else:
        app.config.from_object(config_object)

    Path(app.config["DATABASE_PATH"]).parent.mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    if not app.config.get("TESTING"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    csrf.init_app(app)
    app.teardown_appcontext(close_db)

    # Initialize SQLite schema and initial seed data
    init_db(app.config["DATABASE_PATH"])
    seed_initial_data(
        app.config["DATABASE_PATH"],
        default_admin_pw=app.config.get("DEFAULT_ADMIN_PASSWORD"),
        default_staff_pin=app.config.get("DEFAULT_STAFF_PIN"),
    )

    # Jinja helpers & global brand context
    app.jinja_env.filters["inr"] = format_inr
    app.jinja_env.globals["line_total_inr"] = lambda price, qty: format_inr(
        to_decimal(price) * int(qty)
    )
    app.jinja_env.globals["sum_inr"] = lambda a, b: format_inr(
        to_decimal(a) + to_decimal(b)
    )

    @app.context_processor
    def inject_brand_context():
        try:
            settings = get_all_settings()
        except Exception:
            settings = {}
        return {
            "brand_name": settings.get("restaurant_name", "RESTRO CHAUPATI"),
            "brand_tagline": settings.get("tagline", "Good Food. Great Moments."),
            "site_settings": settings,
        }

    # Register blueprints
    from app.routes.admin import admin_bp
    from app.routes.billing import billing_bp
    from app.routes.customer import customer_bp
    from app.routes.payments import gateway_webhook, payments_bp
    from app.routes.staff import staff_bp

    app.register_blueprint(customer_bp)
    app.register_blueprint(staff_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(payments_bp)
    csrf.exempt(gateway_webhook)

    @app.route("/health")
    def health():
        return jsonify({"status": "ok", "app": "Restro Chaupati"})

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        sensitive_prefixes = ("/staff", "/admin", "/billing", "/payments", "/order", "/cart")
        if request.path.startswith(sensitive_prefixes):
            response.headers["Cache-Control"] = "no-store, private, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.errorhandler(404)
    def not_found(_err):
        return (
            render_template(
                "customer/error.html",
                code=404,
                title="Page Not Found",
                message="We could not find the page you requested.",
            ),
            404,
        )

    @app.errorhandler(403)
    def forbidden(_err):
        return (
            render_template(
                "customer/error.html",
                code=403,
                title="Access Restricted",
                message="You do not have permission to view this page.",
            ),
            403,
        )

    @app.errorhandler(500)
    def server_error(_err):
        return (
            render_template(
                "customer/error.html",
                code=500,
                title="Something Went Wrong",
                message="An unexpected error occurred. Please try again or contact restaurant staff.",
            ),
            500,
        )

    return app
