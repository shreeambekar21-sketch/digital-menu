"""Table-specific QR code generation gated on production HTTPS URL validation."""

from __future__ import annotations

import io
from urllib.parse import urlparse

import qrcode
from PIL import Image, ImageDraw, ImageFont


def validate_production_base_url(base_url: str) -> tuple[bool, str]:
    """Ensure QR codes are generated only for a stable, non-localhost HTTPS URL."""
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        return False, "APP_BASE_URL is not configured yet."

    parsed = urlparse(clean)
    if parsed.scheme.lower() != "https":
        return False, "Production QR URL must use HTTPS (e.g. https://menu.restrochaupati.com)."

    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return False, f"Refusing to generate printable QR codes for local host '{host}'."

    return True, clean


def build_table_qr_url(base_url: str, table_code: str) -> str:
    return f"{base_url.rstrip('/')}/menu?table={table_code}"


def generate_table_qr_card_png(
    *,
    target_url: str,
    table_code: str,
    display_name: str,
    brand_name: str = "RESTRO CHAUPATI",
) -> bytes:
    """Render a print-ready branded table QR card PNG."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=2,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#241812", back_color="#FFFFFF").convert("RGB")
    qr_img = qr_img.resize((360, 360), Image.Resampling.NEAREST)

    card_w, card_h = 460, 580
    card = Image.new("RGB", (card_w, card_h), "#FAF6EF")
    draw = ImageDraw.Draw(card)

    # Top Deep Cocoa header band
    draw.rectangle([(0, 0), (card_w, 84)], fill="#241812")
    draw.rectangle([(0, 84), (card_w, 88)], fill="#D6A85F")

    font = ImageFont.load_default()
    draw.text((card_w // 2, 32), brand_name, fill="#D6A85F", anchor="mm", font=font)
    draw.text((card_w // 2, 58), "SCAN TO ORDER", fill="#FAF6EF", anchor="mm", font=font)

    # Paste QR in crisp white frame
    frame_pad = 14
    qr_x = (card_w - 360) // 2
    qr_y = 112
    draw.rounded_rectangle(
        [(qr_x - frame_pad, qr_y - frame_pad), (qr_x + 360 + frame_pad, qr_y + 360 + frame_pad)],
        radius=16,
        fill="#FFFFFF",
        outline="#D6A85F",
        width=3,
    )
    card.paste(qr_img, (qr_x, qr_y))

    # Table label pill
    draw.rounded_rectangle([(90, 500), (card_w - 90, 544)], radius=20, fill="#B85C38")
    draw.text(
        (card_w // 2, 522),
        f"{display_name.upper()} ({table_code})",
        fill="#FFFFFF",
        anchor="mm",
        font=font,
    )
    draw.text(
        (card_w // 2, 562),
        "Good Food. Great Moments.",
        fill="#64748B",
        anchor="mm",
        font=font,
    )

    out = io.BytesIO()
    card.save(out, format="PNG", optimize=True)
    return out.getvalue()
