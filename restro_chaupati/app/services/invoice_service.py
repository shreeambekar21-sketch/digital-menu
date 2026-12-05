"""ReportLab PDF invoice generation for Restro Chaupati."""

from __future__ import annotations

import io
import json

from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet


def build_invoice_pdf(invoice: dict, payment_summary: dict) -> bytes:
    """Generate a clean, printable PDF invoice from a finalized Invoice snapshot."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    details = json.loads(invoice.get("tax_details_json") or "{}")
    identity = details.get("restaurant_identity", {})
    lines = details.get("lines", [])

    story = []
    brand = identity.get("restaurant_name") or "RESTRO CHAUPATI"
    legal = identity.get("legal_name") or ""
    address = identity.get("address") or ""
    phone = identity.get("phone") or ""
    gstin = identity.get("gstin") or ""

    story.append(Paragraph(f"<b>{brand}</b>", styles["Title"]))
    if legal:
        story.append(Paragraph(legal, styles["Normal"]))
    if address or phone:
        story.append(Paragraph(f"{address} &bull; {phone}".strip(" •"), styles["Normal"]))
    if gstin:
        story.append(Paragraph(f"<b>GSTIN:</b> {gstin}", styles["Normal"]))
    story.append(Spacer(1, 6 * mm))

    meta_data = [
        ["Invoice #:", invoice["invoice_number"], "Type:", invoice["invoice_type"]],
        ["Table:", f"{invoice['table_display_name']} ({invoice['table_code']})", "Issued:", invoice["issued_at"]],
    ]
    meta_table = Table(meta_data, colWidths=[28 * mm, 65 * mm, 24 * mm, 61 * mm])
    meta_table.setStyle(
        TableStyle(
            [
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(meta_table)
    story.append(Spacer(1, 5 * mm))

    table_rows = [["Item", "Qty", "Rate (INR)", "Amount (INR)"]]
    for line in lines:
        table_rows.append(
            [
                line.get("name", ""),
                str(line.get("quantity", 1)),
                str(line.get("unit_price", "0.00")),
                str(line.get("line_total", "0.00")),
            ]
        )

    items_table = Table(table_rows, colWidths=[96 * mm, 18 * mm, 32 * mm, 32 * mm])
    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#241812")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#FAF6EF")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(items_table)
    story.append(Spacer(1, 5 * mm))

    totals_rows = [
        ["Subtotal", f"INR {invoice['subtotal']}"],
    ]
    if invoice["discount"] != "0.00":
        totals_rows.append(["Discount", f"- INR {invoice['discount']}"])
    svc = details.get("service_charge", "0.00")
    if svc != "0.00":
        totals_rows.append(["Service Charge", f"INR {svc}"])
    if invoice["tax_rate_percent"] != "0.00":
        totals_rows.append(["Taxable Value", f"INR {invoice['taxable_value']}"])
        half_rate = (Decimal(invoice["tax_rate_percent"]) / Decimal("2")).quantize(Decimal("0.01"))
        totals_rows.append([f"CGST ({half_rate}%)", f"INR {invoice['cgst_amount']}"])
        totals_rows.append([f"SGST ({half_rate}%)", f"INR {invoice['sgst_amount']}"])
    totals_rows.append(["Grand Total", f"INR {invoice['total']}"])
    totals_rows.append(["Paid", f"INR {payment_summary['paid_amount']}"])
    totals_rows.append(["Balance Due", f"INR {payment_summary['balance_due']}"])

    totals_table = Table(totals_rows, colWidths=[136 * mm, 42 * mm])
    totals_table.setStyle(
        TableStyle(
            [
                ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
                ("FONTNAME", (0, -3), (-1, -1), "Helvetica-Bold"),
                ("LINEABOVE", (0, -3), (-1, -3), 0.8, colors.HexColor("#241812")),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(totals_table)
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph("Thank you for dining with Restro Chaupati!", styles["Italic"]))

    doc.build(story)
    return buffer.getvalue()
