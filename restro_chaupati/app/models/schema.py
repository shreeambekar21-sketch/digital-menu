"""SQLite schema initialization and development seed data for Restro Chaupati."""

from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timezone

from flask import current_app
from werkzeug.security import generate_password_hash

from app.db import _open_connection

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    pin_hash TEXT,
    role TEXT NOT NULL CHECK (role IN ('admin', 'staff')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dining_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_code TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    capacity INTEGER NOT NULL DEFAULT 4,
    active INTEGER NOT NULL DEFAULT 1,
    qr_token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS menu_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    ingredients TEXT NOT NULL DEFAULT '',
    allergens TEXT NOT NULL DEFAULT '',
    food_type TEXT NOT NULL CHECK (food_type IN ('Veg', 'Non-Veg', 'Vegan', 'Egg')),
    price TEXT NOT NULL,
    image_path TEXT NOT NULL DEFAULT '',
    available INTEGER NOT NULL DEFAULT 1,
    archived INTEGER NOT NULL DEFAULT 0,
    featured INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories(id)
);

CREATE TABLE IF NOT EXISTS table_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_id INTEGER NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'BILLING', 'CLOSED')),
    FOREIGN KEY (table_id) REFERENCES dining_tables(id)
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT NOT NULL UNIQUE,
    public_token TEXT NOT NULL UNIQUE,
    idempotency_key TEXT UNIQUE,
    table_session_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('New', 'Accepted', 'Preparing', 'Ready', 'Served', 'Cancelled')),
    special_notes TEXT NOT NULL DEFAULT '',
    rejection_reason TEXT NOT NULL DEFAULT '',
    created_by_role TEXT NOT NULL CHECK (created_by_role IN ('customer', 'staff')),
    created_by_user_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (table_session_id) REFERENCES table_sessions(id),
    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    menu_item_id INTEGER NOT NULL,
    item_name_snapshot TEXT NOT NULL,
    unit_price_snapshot TEXT NOT NULL,
    food_type_snapshot TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    notes TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
    FOREIGN KEY (menu_item_id) REFERENCES menu_items(id)
);

CREATE TABLE IF NOT EXISTS order_status_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    changed_by_user_id INTEGER,
    changed_by_role TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
    FOREIGN KEY (changed_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_number TEXT NOT NULL UNIQUE,
    parent_invoice_id INTEGER,
    invoice_type TEXT NOT NULL DEFAULT 'FINAL' CHECK (invoice_type IN ('FINAL', 'SUPPLEMENTARY', 'CREDIT_NOTE')),
    table_session_id INTEGER NOT NULL,
    subtotal TEXT NOT NULL,
    discount TEXT NOT NULL DEFAULT '0.00',
    taxable_value TEXT NOT NULL,
    tax_rate_percent TEXT NOT NULL DEFAULT '0.00',
    tax_inclusive INTEGER NOT NULL DEFAULT 0,
    cgst_amount TEXT NOT NULL DEFAULT '0.00',
    sgst_amount TEXT NOT NULL DEFAULT '0.00',
    tax_details_json TEXT NOT NULL DEFAULT '{}',
    total TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'FINALIZED' CHECK (status IN ('FINALIZED', 'VOIDED')),
    issued_by_user_id INTEGER,
    issued_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (parent_invoice_id) REFERENCES invoices(id),
    FOREIGN KEY (table_session_id) REFERENCES table_sessions(id),
    FOREIGN KEY (issued_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    method TEXT NOT NULL CHECK (method IN ('Cash', 'UPI', 'Card', 'Online_UPI')),
    amount TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Pending', 'Initiated', 'Paid', 'Failed', 'Refunded')),
    gateway_reference TEXT UNIQUE,
    gateway_payload TEXT NOT NULL DEFAULT '',
    recorded_by_user_id INTEGER,
    paid_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (invoice_id) REFERENCES invoices(id),
    FOREIGN KEY (recorded_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS restaurant_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notification_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER,
    invoice_id INTEGER,
    channel TEXT NOT NULL,
    recipient TEXT NOT NULL DEFAULT '',
    template_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'skipped')),
    provider_response TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id),
    FOREIGN KEY (invoice_id) REFERENCES invoices(id)
);

CREATE INDEX IF NOT EXISTS idx_menu_items_category ON menu_items(category_id);
CREATE INDEX IF NOT EXISTS idx_table_sessions_table_status ON table_sessions(table_id, status);
CREATE INDEX IF NOT EXISTS idx_orders_session_status ON orders(table_session_id, status);
CREATE INDEX IF NOT EXISTS idx_invoices_session ON invoices(table_session_id);
CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments(invoice_id);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def init_db(db_path: str | None = None) -> None:
    """Create all tables if they do not exist."""
    path = db_path or current_app.config["DATABASE_PATH"]
    conn = _open_connection(path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def seed_initial_data(
    db_path: str | None = None,
    *,
    default_admin_pw: str | None = None,
    default_staff_pin: str | None = None,
) -> None:
    """Seed initial restaurant settings, tables, menu, and bootstrap users if empty."""
    path = db_path or current_app.config["DATABASE_PATH"]
    conn = _open_connection(path)
    now = _now_iso()
    admin_pw = (default_admin_pw or "").strip() or secrets.token_urlsafe(18)
    staff_pin = (default_staff_pin or "").strip() or f"{secrets.randbelow(900000) + 100000}"
    try:
        conn.execute("BEGIN IMMEDIATE;")
        _seed_settings(conn)
        _seed_users(conn, now, admin_pw, staff_pin)
        _seed_tables(conn, now)
        _seed_menu(conn, now)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _seed_settings(conn: sqlite3.Connection) -> None:
    defaults = {
        "restaurant_name": "RESTRO CHAUPATI",
        "tagline": "Good Food. Great Moments.",
        "legal_name": "Restro Chaupati Hospitality (Placeholder — Verify Before Production)",
        "address": "Chaupati Promenade, City Center (Update in Admin Settings)",
        "phone": "+91 00000 00000",
        "gstin": "",
        "tax_enabled": "0",
        "tax_verified": "0",
        "tax_rate_percent": "0.00",
        "tax_inclusive": "0",
        "tax_label": "GST",
        "service_charge_enabled": "0",
        "service_charge_percent": "0.00",
        "invoice_prefix": "RC-INV-",
        "next_invoice_seq": "1",
        "sound_notifications_enabled": "1",
        "shared_device_mode_enabled": "0",
    }
    for key, value in defaults.items():
        conn.execute(
            "INSERT OR IGNORE INTO restaurant_settings (key, value) VALUES (?, ?);",
            (key, value),
        )


def _seed_users(conn: sqlite3.Connection, now: str, admin_pw: str, staff_pin: str) -> None:
    existing = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0]
    if existing > 0:
        return
    conn.execute(
        """
        INSERT INTO users (username, display_name, password_hash, pin_hash, role, active, created_at)
        VALUES (?, ?, ?, NULL, 'admin', 1, ?);
        """,
        ("admin", "Owner / Admin", generate_password_hash(admin_pw), now),
    )
    conn.execute(
        """
        INSERT INTO users (username, display_name, password_hash, pin_hash, role, active, created_at)
        VALUES (?, ?, ?, ?, 'staff', 1, ?);
        """,
        (
            "staff1",
            "Floor & Kitchen Staff",
            generate_password_hash(secrets.token_urlsafe(16)),
            generate_password_hash(staff_pin),
            now,
        ),
    )


def _seed_tables(conn: sqlite3.Connection, now: str) -> None:
    existing = conn.execute("SELECT COUNT(*) FROM dining_tables;").fetchone()[0]
    if existing > 0:
        return
    for num in range(1, 11):
        code = f"T{num:02d}"
        conn.execute(
            """
            INSERT INTO dining_tables (table_code, display_name, capacity, active, qr_token, created_at)
            VALUES (?, ?, ?, 1, ?, ?);
            """,
            (code, f"Table {num:02d}", 4 if num <= 6 else 6, secrets.token_urlsafe(12), now),
        )


def _seed_menu(conn: sqlite3.Connection, now: str) -> None:
    existing = conn.execute("SELECT COUNT(*) FROM categories;").fetchone()[0]
    if existing > 0:
        return

    categories = [
        ("Chaupati Specials", "Signature Mumbai street-style classics crafted fresh to order.", 1),
        ("Tandoor & Starters", "Smoky charcoal-kissed starters & crispy small plates.", 2),
        ("Main Course", "Rich homestyle curries, dals & regional favorites.", 3),
        ("Breads & Biryani", "Hand-rolled rotis, buttery pavs & aromatic dum rice.", 4),
        ("Beverages & Desserts", "Cooling lassis, masala chai & warm Indian sweets.", 5),
    ]
    cat_ids: dict[str, int] = {}
    for name, desc, sort_order in categories:
        cur = conn.execute(
            "INSERT INTO categories (name, description, sort_order, active) VALUES (?, ?, ?, 1);",
            (name, desc, sort_order),
        )
        cat_ids[name] = int(cur.lastrowid)

    items = [
        (
            cat_ids["Chaupati Specials"],
            "Mumbai Classic Pani Puri",
            "Eight crisp semolina puris served with chilled mint-coriander teekha pani, sweet dates-tamarind chutney & spiced potato ragda.",
            "Semolina puris, boiled potatoes, chickpeas, fresh mint, coriander, tamarind, jaggery, black salt, roasted cumin",
            "Contains Gluten",
            "Vegan",
            "110.00",
            "/static/images/pani-puri.jpg",
            1,
            1,
            1,
        ),
        (
            cat_ids["Chaupati Specials"],
            "Amul Butter Pav Bhaji",
            "Slow-mashed spiced vegetable medley finished with roasted kasuri methi & butter, paired with two soft toasted ladi pavs.",
            "Potatoes, cauliflower, green peas, tomatoes, capsicum, butter, Pav Bhaji masala, ladi pav, red onions, lemon",
            "Contains Dairy, Gluten",
            "Veg",
            "180.00",
            "/static/images/pav-bhaji.jpg",
            1,
            1,
            2,
        ),
        (
            cat_ids["Chaupati Specials"],
            "Dahi Sev Puri Chaat",
            "Crisp flat puris layered with chilled whipped yogurt, sweet tamarind, zesty green chutney, pomegranate & nylon sev.",
            "Wheat puris, yogurt, potatoes, onions, tamarind chutney, mint chutney, gram flour sev, pomegranate",
            "Contains Dairy, Gluten",
            "Veg",
            "130.00",
            "/static/images/dahi-sev-puri.jpg",
            1,
            0,
            3,
        ),
        (
            cat_ids["Chaupati Specials"],
            "Mumbai Masala Vada Pav",
            "Hot golden batata vada tucked inside butter-toasted ladi pav with spicy garlic dry chutney & blistered green chilli.",
            "Potatoes, gram flour batter, mustard seeds, curry leaves, garlic-coconut dry chutney, ladi pav, butter, green chilli",
            "Contains Gluten, Dairy",
            "Veg",
            "85.00",
            "/static/images/vada-pav.jpg",
            1,
            1,
            4,
        ),
        (
            cat_ids["Tandoor & Starters"],
            "Smoky Malai Paneer Tikka",
            "Char-grilled cottage cheese cubes marinated in hung curd, cardamom, ginger & Kashmiri chilli, served with mint dip.",
            "Fresh paneer, hung yogurt, bell peppers, onions, ginger-garlic, Kashmiri chilli, chaat masala, mustard oil",
            "Contains Dairy",
            "Veg",
            "260.00",
            "/static/images/paneer-tikka.jpg",
            1,
            1,
            1,
        ),
        (
            cat_ids["Tandoor & Starters"],
            "Old Delhi Chicken Tikka",
            "Succulent boneless chicken thighs roasted in the clay tandoor with smoked paprika, fenugreek & charred lemon.",
            "Boneless chicken, hung yogurt, garlic, ginger, kasuri methi, red chilli, lemon juice, butter glaze",
            "Contains Dairy",
            "Non-Veg",
            "320.00",
            "/static/images/chicken-tikka.jpg",
            1,
            0,
            2,
        ),
        (
            cat_ids["Tandoor & Starters"],
            "Crispy Corn & Pepper",
            "Golden wok-tossed sweet corn kernels with crushed black pepper, spring onions & curry leaf crunch.",
            "Sweet corn, cornflour, spring onion, crushed black pepper, curry leaves, green chilli",
            "",
            "Vegan",
            "190.00",
            "/static/images/crispy-corn.jpg",
            0,  # Seeded unavailable item to demonstrate Sold Out state
            0,
            3,
        ),
        (
            cat_ids["Tandoor & Starters"],
            "Hara Bhara Spinach Kabab",
            "Crisp griddled patties of fresh spinach, green peas & roasted spices studded with cashews, served with mint chutney.",
            "Spinach, green peas, mashed potato, ginger, green chilli, garam masala, roasted cashews, mint dip",
            "Contains Tree Nuts",
            "Vegan",
            "220.00",
            "/static/images/hara-bhara-kabab.jpg",
            1,
            0,
            4,
        ),
        (
            cat_ids["Main Course"],
            "24-Hour Dal Chaupati",
            "Whole black urad lentils simmered overnight over slow embers with vine-ripened tomatoes, cream & smoky ghee tadka.",
            "Black urad dal, red kidney beans, tomato puree, ginger, butter, cream, fenugreek leaves",
            "Contains Dairy",
            "Veg",
            "250.00",
            "/static/images/dal-chaupati.jpg",
            1,
            0,
            1,
        ),
        (
            cat_ids["Main Course"],
            "Butter Chicken Masala",
            "Tandoor-charred chicken simmered in velvety makhani tomato gravy with toasted kasuri methi & light cream.",
            "Tandoori chicken, heirloom tomatoes, cashews, butter, honey, ginger, green cardamom, cream",
            "Contains Dairy, Tree Nuts",
            "Non-Veg",
            "350.00",
            "/static/images/butter-chicken.jpg",
            1,
            0,
            2,
        ),
        (
            cat_ids["Main Course"],
            "Paneer Butter Masala",
            "Soft cottage cheese cubes folded into rich tomato-cashew butter gravy finished with cream & crushed kasuri methi.",
            "Fresh paneer, ripe tomatoes, cashews, butter, cream, ginger, cardamom, Kashmiri chilli",
            "Contains Dairy, Tree Nuts",
            "Veg",
            "290.00",
            "/static/images/paneer-butter-masala.jpg",
            1,
            1,
            3,
        ),
        (
            cat_ids["Breads & Biryani"],
            "Garlic Butter Naan",
            "Blistered clay-oven flatbread brushed with roasted garlic butter & chopped coriander.",
            "Refined flour, yogurt, garlic, cultured butter, coriander",
            "Contains Gluten, Dairy",
            "Veg",
            "75.00",
            "/static/images/garlic-naan.jpg",
            1,
            0,
            1,
        ),
        (
            cat_ids["Breads & Biryani"],
            "Subz Dum Handi Biryani",
            "Long-grain aged basmati layered with seasonal vegetables, saffron milk, caramelized onions & mint, served with raita.",
            "Basmati rice, seasonal vegetables, saffron, caramelized onions, mint, ghee, whole spices, yogurt raita",
            "Contains Dairy",
            "Veg",
            "280.00",
            "/static/images/subz-biryani.jpg",
            1,
            0,
            2,
        ),
        (
            cat_ids["Beverages & Desserts"],
            "Kesar Alphonso Mango Lassi",
            "Thick churned curd blended with Ratnagiri Alphonso mango pulp, Kashmiri saffron & roasted pistachio crumble.",
            "Fresh yogurt, Alphonso mango pulp, saffron, green cardamom, pistachios, raw cane sugar",
            "Contains Dairy, Tree Nuts",
            "Veg",
            "140.00",
            "/static/images/mango-lassi.jpg",
            1,
            1,
            1,
        ),
        (
            cat_ids["Beverages & Desserts"],
            "Cutting Masala Chai",
            "Brewed Assam CTC tea simmered with crushed ginger, green cardamom & whole milk.",
            "Assam tea leaves, fresh ginger, green cardamom, whole milk, sugar",
            "Contains Dairy",
            "Veg",
            "60.00",
            "/static/images/masala-chai.jpg",
            1,
            0,
            2,
        ),
        (
            cat_ids["Beverages & Desserts"],
            "Warm Gulab Jamun",
            "Two melt-in-mouth khoya dumplings soaked in warm cardamom-rose syrup & topped with slivered pistachios.",
            "Milk solids (khoya), refined flour, cardamom, rose water, raw sugar syrup, pistachios",
            "Contains Dairy, Gluten, Tree Nuts",
            "Veg",
            "120.00",
            "/static/images/gulab-jamun.jpg",
            1,
            0,
            3,
        ),
    ]

    for (
        cat_id,
        name,
        desc,
        ingredients,
        allergens,
        food_type,
        price,
        image_path,
        available,
        featured,
        sort_order,
    ) in items:
        conn.execute(
            """
            INSERT INTO menu_items (
                category_id, name, description, ingredients, allergens,
                food_type, price, image_path, available, archived, featured, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?);
            """,
            (
                cat_id,
                name,
                desc,
                ingredients,
                allergens,
                food_type,
                price,
                image_path,
                available,
                featured,
                sort_order,
                now,
                now,
            ),
        )
