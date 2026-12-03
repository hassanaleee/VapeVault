"""ReportLab PDF receipt generator supporting A4 and compact 80mm receipt layouts."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

from services.sales_service import SaleDetail
from services.settings_service import ShopProfile
from utils.formatters import format_currency, format_datetime_short


def _resolve_non_overwriting_path(target_dir: Path, base_filename: str) -> Path:
    """Ensure generated receipt paths never overwrite an unrelated existing file."""
    target_dir.mkdir(parents=True, exist_ok=True)
    candidate = target_dir / f"{base_filename}.pdf"
    if not candidate.exists():
        return candidate
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = target_dir / f"{base_filename}_{stamp}.pdf"
    counter = 1
    while candidate.exists():
        candidate = target_dir / f"{base_filename}_{stamp}_{counter}.pdf"
        counter += 1
    return candidate


class ReceiptService:
    """Generates clean, printable retail PDF receipts using ReportLab."""

    def generate_receipt_pdf(
        self,
        sale: SaleDetail,
        shop: ShopProfile,
        *,
        output_dir: Path | str | None = None,
        explicit_path: Path | str | None = None,
        page_format: str | None = None,
    ) -> Path:
        fmt = (page_format or shop.receipt_page_format or "A4").strip().lower()
        is_compact = fmt in ("80mm", "compact", "thermal")

        if explicit_path is not None:
            dest = Path(explicit_path)
            if dest.exists():
                dest = _resolve_non_overwriting_path(dest.parent, dest.stem)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
        else:
            out_dir = Path(output_dir) if output_dir is not None else shop.resolved_receipt_dir()
            suffix = "80mm" if is_compact else "A4"
            dest = _resolve_non_overwriting_path(out_dir, f"Receipt_{sale.transaction_id}_{suffix}")

        if is_compact:
            # Dynamic compact receipt height based on line item count
            est_height = (175 + len(sale.items) * 14 + len(sale.refunds) * 14) * mm
            pagesize = (80 * mm, max(160 * mm, est_height))
            margin = 5 * mm
        else:
            pagesize = A4
            margin = 16 * mm

        doc = SimpleDocTemplate(
            str(dest),
            pagesize=pagesize,
            leftMargin=margin,
            rightMargin=margin,
            topMargin=margin,
            bottomMargin=margin,
            title=f"Receipt {sale.transaction_id}",
        )

        styles = getSampleStyleSheet()
        font_sz = 8 if is_compact else 10
        title_sz = 12 if is_compact else 16

        title_style = ParagraphStyle(
            "ShopTitle",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=title_sz,
            leading=title_sz + 3,
            alignment=1,
            textColor=colors.HexColor("#17231D"),
            spaceAfter=2,
        )
        center_muted = ParagraphStyle(
            "CenterMuted",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=font_sz - 1,
            leading=font_sz + 2,
            alignment=1,
            textColor=colors.HexColor("#4B5B53"),
        )
        normal_style = ParagraphStyle(
            "ReceiptNormal",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=font_sz,
            leading=font_sz + 3,
            textColor=colors.HexColor("#111815"),
        )
        bold_style = ParagraphStyle(
            "ReceiptBold",
            parent=normal_style,
            fontName="Helvetica-Bold",
        )

        story: list = []

        # Optional Shop Logo
        logo_path = Path(shop.shop_logo_path.strip()) if shop.shop_logo_path.strip() else None
        if logo_path and logo_path.exists() and logo_path.is_file():
            try:
                img_reader = ImageReader(str(logo_path))
                iw, ih = img_reader.getSize()
                max_w = 28 * mm if is_compact else 38 * mm
                scale = min(1.0, max_w / max(iw, 1))
                logo = Image(str(logo_path), width=iw * scale, height=ih * scale)
                logo.hAlign = "CENTER"
                story.append(logo)
                story.append(Spacer(1, 3 * mm))
            except Exception:
                pass

        story.append(Paragraph(shop.shop_name, title_style))
        if shop.shop_address.strip():
            story.append(Paragraph(shop.shop_address, center_muted))
        if shop.shop_phone.strip():
            story.append(Paragraph(f"Tel: {shop.shop_phone}", center_muted))
        story.append(Spacer(1, 3 * mm))

        # Transaction Metadata
        meta_rows = [
            ["Receipt #:", sale.transaction_id],
            ["Date:", format_datetime_short(sale.created_at)],
            ["Cashier:", sale.cashier_name],
            ["Status:", sale.status.replace("_", " ").title()],
        ]
        if sale.customer_name:
            meta_rows.append(["Customer:", sale.customer_name])
        if sale.customer_phone:
            meta_rows.append(["Phone:", sale.customer_phone])

        avail_width = pagesize[0] - (2 * margin)
        meta_table = Table(meta_rows, colWidths=[avail_width * 0.34, avail_width * 0.66])
        meta_table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("FONTNAME", (1, 0), (1, -1), "Helvetica"),
                    ("FONTSIZE", (0, 0), (-1, -1), font_sz),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                    ("TOPPADDING", (0, 0), (-1, -1), 1),
                    ("LINEABOVE", (0, 0), (-1, 0), 0.6, colors.HexColor("#CBD5CE")),
                    ("LINEBELOW", (0, -1), (-1, -1), 0.6, colors.HexColor("#CBD5CE")),
                ]
            )
        )
        story.append(meta_table)
        story.append(Spacer(1, 3 * mm))

        # Line Items Table
        cur = shop.currency_code
        item_rows = [["Item", "Qty", "Price", "Total"]]
        for it in sale.items:
            desc = f"{it.product_name}\n({it.sku})"
            if it.discount_amount > Decimal("0.00"):
                desc += f"\nDisc: -{format_currency(it.discount_amount, cur)}"
            item_rows.append(
                [
                    Paragraph(desc.replace("\n", "<br/>"), normal_style),
                    str(it.quantity),
                    format_currency(it.unit_selling_price, cur),
                    format_currency(it.line_total, cur),
                ]
            )

        col_widths = (
            [avail_width * 0.44, avail_width * 0.12, avail_width * 0.22, avail_width * 0.22]
            if is_compact
            else [avail_width * 0.48, avail_width * 0.10, avail_width * 0.21, avail_width * 0.21]
        )
        items_table = Table(item_rows, colWidths=col_widths, repeatRows=1)
        items_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17231D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F1F5F2")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), font_sz),
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("ALIGN", (0, 0), (0, -1), "LEFT"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.4, colors.HexColor("#DCE4DF")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(items_table)
        story.append(Spacer(1, 3 * mm))

        # Totals & Payment Table
        totals_rows = [
            ["Subtotal:", format_currency(sale.subtotal, cur)],
            ["Discount:", f"-{format_currency(sale.discount_amount, cur)}"],
            ["Grand Total:", format_currency(sale.total_amount, cur)],
            ["Payment Method:", sale.payment_method],
            ["Amount Paid:", format_currency(sale.amount_tendered, cur)],
        ]
        if sale.payment_method.lower() == "cash" or sale.change_due > Decimal("0.00"):
            totals_rows.append(["Change Due:", format_currency(sale.change_due, cur)])
        if sale.payment_reference:
            totals_rows.append(["Payment Ref:", sale.payment_reference])

        totals_table = Table(totals_rows, colWidths=[avail_width * 0.52, avail_width * 0.48])
        totals_table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                    ("FONTNAME", (0, 2), (-1, 2), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), font_sz),
                    ("FONTSIZE", (0, 2), (-1, 2), font_sz + 1),
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                    ("LINEABOVE", (0, 2), (-1, 2), 0.7, colors.HexColor("#17231D")),
                    ("LINEBELOW", (0, 2), (-1, 2), 0.7, colors.HexColor("#17231D")),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(totals_table)

        # Linked Refunds Summary if any
        if sale.refunds:
            story.append(Spacer(1, 3 * mm))
            story.append(Paragraph("Linked Refunds", bold_style))
            for rf in sale.refunds:
                story.append(
                    Paragraph(
                        f"{rf.refund_number} ({format_datetime_short(rf.created_at)}): "
                        f"-{format_currency(rf.total_refund_amount, cur)} • {rf.reason}",
                        normal_style,
                    )
                )

        # Age Verification Confirmation Notice
        if shop.require_age_verification or sale.age_verified:
            story.append(Spacer(1, 3 * mm))
            age_txt = (
                f"Age Verification ({sale.age_threshold_snapshot}+): Confirmed by {sale.age_verified_by_name}"
                if sale.age_verified
                else "Age Verification: Not Confirmed"
            )
            story.append(Paragraph(age_txt, center_muted))

        if shop.receipt_footer.strip():
            story.append(Spacer(1, 4 * mm))
            story.append(Paragraph(shop.receipt_footer, center_muted))

        doc.build(story)
        return dest
