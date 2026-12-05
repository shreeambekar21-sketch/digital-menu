"""Decimal-safe monetary arithmetic and INR formatting helpers."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

TWO_PLACES = Decimal("0.01")


def to_decimal(value: str | int | float | Decimal | None) -> Decimal:
    """Convert any numeric/string input into a quantized 2-decimal Decimal."""
    if value is None or value == "":
        return Decimal("0.00")
    if isinstance(value, Decimal):
        d = value
    else:
        d = Decimal(str(value).strip())
    return d.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def money_str(value: str | int | float | Decimal | None) -> str:
    """Return canonical 2-decimal string representation for SQLite storage."""
    return f"{to_decimal(value):.2f}"


def format_inr(value: str | int | float | Decimal | None) -> str:
    """Format a money value in Indian Rupees for display."""
    return f"₹{money_str(value)}"
