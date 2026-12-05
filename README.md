# Restro Chaupati — Digital Menu, Ordering & Billing

A QR-based digital menu and restaurant operations system built with **Flask** and **SQLite**. Guests scan a table QR code, browse the menu, and place orders from their phone. Staff run the kitchen and billing from a PIN-protected dashboard. The owner manages the menu, tables, settings, QR cards, and reports from an admin panel.

**Live:** https://fortunate-playfulness-production-937d9d68.up.railway.app

> The application lives in the [`restro_chaupati/`](restro_chaupati) directory. Set it as the **Root Directory** when deploying.

---

## Features

### Guests (no login)
- Scan a table QR code to open the menu for that table (`/menu?table=T05`).
- Browse categories and items with optimized photos, add to cart, preview totals, and submit the order.
- Orders are **idempotent** (an idempotency key stops double submissions on flaky connections).
- Track order progress live on an order status page.

### Staff (PIN login, `/staff/login`)
- Live orders dashboard with a polling JSON API (`/staff/api/orders`).
- Move orders through a validated lifecycle: `New → Accepted → Preparing → Ready → Served`, with `Cancelled` allowed before serving. Invalid jumps are rejected and every change is written to an audit trail.
- Add orders on behalf of a table (these start as `Accepted`).
- Table billing: finalize a bill, print an invoice, or download it as a PDF.
- Record manual payments (cash, UPI) and issue refunds.

### Admin (username and password login, `/admin/login`)
- Menu and category CRUD with image upload (PNG, JPG, JPEG, WebP, 5 MB limit, resized and optimized with Pillow).
- Table management and printable **QR cards** per table (PNG download).
- Order history, sales **reports**, and restaurant settings (name, address, GSTIN, tax and service charge, invoice prefix).

### Billing and payments
- **Decimal-safe money maths** (no floats), rounded half-up to 2 places.
- Discount validation, optional service charge, and optional GST with **CGST/SGST split**, tax-inclusive or tax-exclusive. Tax only applies once the owner marks it verified in settings.
- Sequential invoice numbers (default prefix `RC-INV-`), **supplementary invoices**, and **credit notes**.
- PDF invoices generated with ReportLab.
- Online UPI payment initiation through a pluggable gateway (defaults to a `mock_sandbox` provider) with an **HMAC-SHA256 signed webhook** at `/payments/webhook`, verified in constant time.
- Optional WhatsApp Business notifications for new orders, off by default and logged to a `notification_logs` table.

---

## Security
- CSRF protection on all forms (Flask-WTF).
- Sliding-window **login rate limiting** (8 failed attempts per 5 minutes per client) on admin and staff login.
- Secure, HttpOnly, SameSite=Lax session cookies; `Secure` is on by default in production.
- No hardcoded credentials: admin password and staff PIN come only from environment variables.
- Security headers on every response (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`), and `no-store` caching on staff, admin, billing, payment, and order pages.
- Debug mode is off unless `FLASK_DEBUG=true`.
- Reverse-proxy aware (`ProxyFix`) for correct HTTPS URLs behind Railway.

---

## Tech stack

| Layer | Choice |
|---|---|
| Language | Python 3.12 |
| Web framework | Flask 3.1 with Blueprints (`customer`, `staff`, `admin`, `billing`, `payments`) |
| Database | SQLite (single file) |
| Forms and CSRF | Flask-WTF |
| Images | Pillow |
| QR codes | qrcode |
| PDF invoices | ReportLab |
| Server | Gunicorn (1 worker, 4 threads) |
| Tests | pytest |

## Project structure

```
digital-menu/
└── restro_chaupati/
    ├── wsgi.py              # Gunicorn entry point (wsgi:app)
    ├── app.py               # Local dev entry point
    ├── config.py            # Environment-driven configuration
    ├── Procfile / railway.toml
    ├── app/
    │   ├── __init__.py      # App factory, /health, security headers
    │   ├── routes/          # customer, staff, admin, billing, payments
    │   ├── services/        # order, billing, payment, invoice (PDF), QR, notification
    │   ├── models/          # SQLite schema and data access
    │   ├── utils/           # auth, money, image handling, rate limiter
    │   ├── templates/       # customer / staff / admin views
    │   └── static/
    ├── scripts/backup_db.py # Hot backup and restore
    └── tests/               # pytest suites
```

Database tables: `users`, `dining_tables`, `categories`, `menu_items`, `table_sessions`, `orders`, `order_items`, `order_status_audit`, `invoices`, `payments`, `restaurant_settings`, `notification_logs`.

---

## Run locally

```bash
cd restro_chaupati
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export DEFAULT_ADMIN_PASSWORD='choose-a-password' DEFAULT_STAFF_PIN='1234'
python app.py                                        # http://127.0.0.1:5000
```

Run the tests with `pytest`.

## Deploy on Railway

1. Create a service from this repo and set **Root Directory** to `restro_chaupati`.
2. Attach a **Volume** mounted at `/data`. The app stores `restro_chaupati.db`, `uploads/`, and `.secret_key` there, so data survives deploys.
3. Set the variables below, then generate a public domain.
4. Start command (from `Procfile` / `railway.toml`): `gunicorn --workers 1 --threads 4 --timeout 60 --bind 0.0.0.0:$PORT wsgi:app`, with health check `/health`.

Keep `--workers 1`: SQLite allows one writer, and the login rate limiter is held in process memory.

| Variable | Purpose |
|---|---|
| `FLASK_ENV` | `production` |
| `FLASK_DEBUG` | `false` |
| `SESSION_COOKIE_SECURE` | `true` |
| `SECRET_KEY` | 64-character random hex; generated and saved to the volume if unset |
| `DEFAULT_ADMIN_USERNAME` / `DEFAULT_ADMIN_PASSWORD` | Initial admin login |
| `DEFAULT_STAFF_PIN` | Initial staff PIN |
| `PAYMENT_WEBHOOK_SECRET` | Signs and verifies payment webhooks |
| `APP_BASE_URL` | Optional; otherwise derived from `RAILWAY_PUBLIC_DOMAIN` |

Optional: `PAYMENT_GATEWAY_PROVIDER`, `PAYMENT_GATEWAY_KEY_ID`, `PAYMENT_GATEWAY_KEY_SECRET`, `WHATSAPP_*`, `STAFF_SHARED_DEVICE_ALLOWLIST`, `DATABASE_PATH`, `UPLOAD_FOLDER`.

After deploying, check `/health`, `/menu?table=T05`, `/staff/login`, and `/admin/login`, then generate table QR cards in `/admin/qr`. Set your legal name, address, and GSTIN in `/admin/settings` before turning on GST billing.

## Backups

```bash
python scripts/backup_db.py                                   # hot backup of the database and uploads
python scripts/backup_db.py --restore backups/backup_YYYYMMDD_HHMMSS
```

See [`restro_chaupati/DEPLOYMENT.md`](restro_chaupati/DEPLOYMENT.md) for the full operations guide.
