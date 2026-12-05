"""Category and MenuItem data access functions."""

from __future__ import annotations

from datetime import datetime, timezone

from app.db import get_db
from app.utils.money import money_str


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def list_categories(*, active_only: bool = True) -> list[dict]:
    query = "SELECT * FROM categories"
    if active_only:
        query += " WHERE active = 1"
    query += " ORDER BY sort_order ASC, id ASC;"
    return [dict(r) for r in get_db().execute(query).fetchall()]


def get_category(category_id: int) -> dict | None:
    row = get_db().execute("SELECT * FROM categories WHERE id = ?;", (category_id,)).fetchone()
    return dict(row) if row else None


def create_category(name: str, description: str = "", sort_order: int = 0) -> int:
    db = get_db()
    cur = db.execute(
        "INSERT INTO categories (name, description, sort_order, active) VALUES (?, ?, ?, 1);",
        (name.strip(), description.strip(), int(sort_order)),
    )
    db.commit()
    return int(cur.lastrowid)


def update_category(category_id: int, *, name: str, description: str, sort_order: int, active: bool) -> None:
    db = get_db()
    db.execute(
        "UPDATE categories SET name = ?, description = ?, sort_order = ?, active = ? WHERE id = ?;",
        (name.strip(), description.strip(), int(sort_order), 1 if active else 0, category_id),
    )
    db.commit()


def list_menu_items(*, include_archived: bool = False, active_categories_only: bool = True) -> list[dict]:
    where = []
    if not include_archived:
        where.append("m.archived = 0")
    if active_categories_only:
        where.append("c.active = 1")
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    query = f"""
        SELECT m.*, c.name AS category_name, c.sort_order AS category_sort_order
        FROM menu_items m
        JOIN categories c ON c.id = m.category_id
        {where_sql}
        ORDER BY c.sort_order ASC, m.sort_order ASC, m.id ASC;
    """
    return [dict(r) for r in get_db().execute(query).fetchall()]


def get_menu_item(item_id: int) -> dict | None:
    row = get_db().execute(
        """
        SELECT m.*, c.name AS category_name
        FROM menu_items m
        JOIN categories c ON c.id = m.category_id
        WHERE m.id = ?;
        """,
        (item_id,),
    ).fetchone()
    return dict(row) if row else None


def create_menu_item(
    *,
    category_id: int,
    name: str,
    description: str,
    ingredients: str,
    allergens: str,
    food_type: str,
    price: str,
    image_path: str = "",
    available: bool = True,
    featured: bool = False,
    sort_order: int = 0,
) -> int:
    db = get_db()
    now = _now_iso()
    cur = db.execute(
        """
        INSERT INTO menu_items (
            category_id, name, description, ingredients, allergens,
            food_type, price, image_path, available, archived, featured, sort_order, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?);
        """,
        (
            int(category_id),
            name.strip(),
            description.strip(),
            ingredients.strip(),
            allergens.strip(),
            food_type,
            money_str(price),
            image_path.strip(),
            1 if available else 0,
            1 if featured else 0,
            int(sort_order),
            now,
            now,
        ),
    )
    db.commit()
    return int(cur.lastrowid)


def update_menu_item(
    item_id: int,
    *,
    category_id: int,
    name: str,
    description: str,
    ingredients: str,
    allergens: str,
    food_type: str,
    price: str,
    image_path: str | None = None,
    available: bool = True,
    featured: bool = False,
    sort_order: int = 0,
) -> None:
    db = get_db()
    now = _now_iso()
    if image_path is not None:
        db.execute(
            """
            UPDATE menu_items
            SET category_id = ?, name = ?, description = ?, ingredients = ?, allergens = ?,
                food_type = ?, price = ?, image_path = ?, available = ?, featured = ?, sort_order = ?, updated_at = ?
            WHERE id = ?;
            """,
            (
                int(category_id),
                name.strip(),
                description.strip(),
                ingredients.strip(),
                allergens.strip(),
                food_type,
                money_str(price),
                image_path.strip(),
                1 if available else 0,
                1 if featured else 0,
                int(sort_order),
                now,
                item_id,
            ),
        )
    else:
        db.execute(
            """
            UPDATE menu_items
            SET category_id = ?, name = ?, description = ?, ingredients = ?, allergens = ?,
                food_type = ?, price = ?, available = ?, featured = ?, sort_order = ?, updated_at = ?
            WHERE id = ?;
            """,
            (
                int(category_id),
                name.strip(),
                description.strip(),
                ingredients.strip(),
                allergens.strip(),
                food_type,
                money_str(price),
                1 if available else 0,
                1 if featured else 0,
                int(sort_order),
                now,
                item_id,
            ),
        )
    db.commit()


def set_item_availability(item_id: int, available: bool) -> None:
    db = get_db()
    db.execute(
        "UPDATE menu_items SET available = ?, updated_at = ? WHERE id = ?;",
        (1 if available else 0, _now_iso(), item_id),
    )
    db.commit()


def item_has_order_history(item_id: int) -> bool:
    row = get_db().execute(
        "SELECT 1 FROM order_items WHERE menu_item_id = ? LIMIT 1;",
        (item_id,),
    ).fetchone()
    return row is not None


def archive_or_delete_menu_item(item_id: int) -> str:
    """Archive if referenced by past orders, otherwise allow soft-archive or delete."""
    db = get_db()
    if item_has_order_history(item_id):
        db.execute(
            "UPDATE menu_items SET archived = 1, available = 0, updated_at = ? WHERE id = ?;",
            (_now_iso(), item_id),
        )
        db.commit()
        return "archived"
    db.execute("DELETE FROM menu_items WHERE id = ?;", (item_id,))
    db.commit()
    return "deleted"
