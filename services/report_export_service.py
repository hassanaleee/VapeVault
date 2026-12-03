"""PDF, CSV, and Excel (.xlsx) export service for VapeVault financial reports."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from services.report_service import (
    InventoryValuationReport,
    PerformanceReport,
    ProfitLossReport,
    PurchaseSupplierReport,
    SalesReport,
)
from services.settings_service import ShopProfile
from utils.formatters import format_currency


@dataclass(frozen=True)
class ExportPayload:
    """Structured tabular report payload shared across PDF, CSV, and Excel exporters."""

    title: str
    period_label: str
    summary_rows: list[tuple[str, str]]
    headers: list[str]
    rows: list[list[Any]]
    totals_row: list[Any] | None = None
    currency_cols: set[int] | None = None
    empty_message: str = "No records found for the selected period."


def build_profit_loss_payload(report: ProfitLossReport, currency: str) -> ExportPayload:
    summary = [
        ("Completed Sales Count", str(report.completed_sales_count)),
        ("Gross Sales (Before Discounts)", format_currency(report.gross_sales, currency)),
        ("Discounts", f"-{format_currency(report.discounts, currency)}"),
        ("Refunds", f"-{format_currency(report.refunds, currency)}"),
        ("Net Sales Revenue", format_currency(report.net_sales_revenue, currency)),
        ("Cost of Goods Sold (Refund-Adjusted)", format_currency(report.cogs, currency)),
        ("Gross Profit", format_currency(report.gross_profit, currency)),
        ("Operating Expenses", format_currency(report.operating_expenses, currency)),
        ("Net Profit", format_currency(report.net_profit, currency)),
    ]
    rows: list[list[Any]] = [
        ["Gross Sales (Before Discounts)", report.gross_sales],
        ["Less: Sales Discounts", -report.discounts],
        ["Less: Customer Refunds", -report.refunds],
        ["Net Sales Revenue", report.net_sales_revenue],
        ["Less: Cost of Goods Sold (COGS, Refund-Adjusted)", -report.cogs],
        ["Gross Profit", report.gross_profit],
    ]
    for cat, amt in report.expenses_by_category:
        rows.append([f"Operating Expense — {cat}", -amt])
    rows.append(["Total Operating Expenses", -report.operating_expenses])
    return ExportPayload(
        title="Profit & Loss Statement",
        period_label=f"{report.start_date.strftime('%d %b %Y')} to {report.end_date.strftime('%d %b %Y')}",
        summary_rows=summary,
        headers=["Line Item", f"Amount ({currency})"],
        rows=rows,
        totals_row=["Net Profit", report.net_profit],
        currency_cols={1},
    )


def build_sales_payload(report: SalesReport, currency: str) -> ExportPayload:
    summary = [
        ("Completed Sales", str(report.completed_sales_count)),
        ("Gross Sales", format_currency(report.gross_sales, currency)),
        ("Discounts", format_currency(report.discounts, currency)),
        ("Refunds", format_currency(report.refunds, currency)),
        ("Net Revenue", format_currency(report.net_revenue, currency)),
        ("COGS (Refund-Adjusted)", format_currency(report.cogs, currency)),
        ("Gross Profit", format_currency(report.gross_profit, currency)),
        ("Average Sale Value", format_currency(report.average_sale_value, currency)),
    ]
    rows: list[list[Any]] = [
        [
            r.day.strftime("%Y-%m-%d"),
            r.sale_count,
            r.gross_sales,
            r.discounts,
            r.refunds,
            r.net_revenue,
            r.cogs,
            r.gross_profit,
        ]
        for r in report.sales_by_day
    ]
    totals = (
        [
            "TOTAL",
            report.completed_sales_count,
            report.gross_sales,
            report.discounts,
            report.refunds,
            report.net_revenue,
            report.cogs,
            report.gross_profit,
        ]
        if rows
        else None
    )
    return ExportPayload(
        title="Sales Report",
        period_label=f"{report.start_date.strftime('%d %b %Y')} to {report.end_date.strftime('%d %b %Y')}",
        summary_rows=summary,
        headers=[
            "Date",
            "Sales",
            f"Gross ({currency})",
            f"Discounts ({currency})",
            f"Refunds ({currency})",
            f"Net Revenue ({currency})",
            f"COGS ({currency})",
            f"Gross Profit ({currency})",
        ],
        rows=rows,
        totals_row=totals,
        currency_cols={2, 3, 4, 5, 6, 7},
        empty_message="No sales or refund activity recorded in the selected date range.",
    )


def build_performance_payload(report: PerformanceReport, currency: str) -> ExportPayload:
    rows: list[list[Any]] = [
        [
            r.sku,
            r.product_name,
            r.brand_name,
            r.category_name,
            r.units_sold,
            r.units_refunded,
            r.net_units,
            r.net_revenue,
            r.cogs,
            r.gross_profit,
        ]
        for r in report.by_product
    ]
    total_net_units = sum(r.net_units for r in report.by_product)
    total_rev = sum((r.net_revenue for r in report.by_product), Decimal("0.00"))
    total_cogs = sum((r.cogs for r in report.by_product), Decimal("0.00"))
    total_gp = sum((r.gross_profit for r in report.by_product), Decimal("0.00"))
    totals = (
        [
            "TOTAL",
            "",
            "",
            "",
            sum(r.units_sold for r in report.by_product),
            sum(r.units_refunded for r in report.by_product),
            total_net_units,
            total_rev,
            total_cogs,
            total_gp,
        ]
        if rows
        else None
    )
    return ExportPayload(
        title="Product Performance Report",
        period_label=f"{report.start_date.strftime('%d %b %Y')} to {report.end_date.strftime('%d %b %Y')}",
        summary_rows=[
            ("Products Sold", str(len(report.by_product))),
            ("Net Units Sold", str(total_net_units)),
            ("Net Revenue", format_currency(total_rev, currency)),
            ("Gross Profit", format_currency(total_gp, currency)),
        ],
        headers=[
            "SKU",
            "Product (Snapshot)",
            "Brand",
            "Category",
            "Sold",
            "Refunded",
            "Net Qty",
            f"Net Revenue ({currency})",
            f"COGS ({currency})",
            f"Gross Profit ({currency})",
        ],
        rows=rows,
        totals_row=totals,
        currency_cols={7, 8, 9},
        empty_message="No product sales recorded in the selected date range.",
    )


def build_inventory_valuation_payload(
    report: InventoryValuationReport, currency: str
) -> ExportPayload:
    rows: list[list[Any]] = [
        [
            r.sku,
            r.name,
            r.brand_name,
            r.category_name,
            r.quantity,
            r.min_stock_threshold,
            r.avg_unit_cost,
            r.inventory_value,
            r.stock_status,
        ]
        for r in report.items
    ]
    totals = (
        [
            "TOTAL",
            f"{len(report.items)} SKU(s)",
            "",
            "",
            report.total_units,
            "",
            "",
            report.total_inventory_value,
            "",
        ]
        if rows
        else None
    )
    return ExportPayload(
        title="Inventory Valuation Report",
        period_label=f"As of {datetime.now().strftime('%d %b %Y')}",
        summary_rows=[
            ("Active SKUs", str(len(report.items))),
            ("Total Units in Stock", str(report.total_units)),
            ("Low / Out-of-Stock SKUs", str(len(report.low_stock_items))),
            ("Total Inventory Value", format_currency(report.total_inventory_value, currency)),
        ],
        headers=[
            "SKU",
            "Product",
            "Brand",
            "Category",
            "Qty",
            "Min Stock",
            f"Avg Cost ({currency})",
            f"Total Value ({currency})",
            "Status",
        ],
        rows=rows,
        totals_row=totals,
        currency_cols={6, 7},
        empty_message="No active inventory products found.",
    )


def build_purchase_supplier_payload(
    report: PurchaseSupplierReport, currency: str
) -> ExportPayload:
    rows: list[list[Any]] = [
        [
            r.supplier_name,
            "Active" if r.is_active else "Archived",
            r.received_purchases,
            r.purchase_value,
            r.amount_paid,
            r.outstanding_balance,
            r.pending_commitments,
        ]
        for r in report.supplier_summaries
    ]
    totals = (
        [
            "TOTAL",
            "",
            report.total_purchases_received,
            report.total_purchase_value,
            report.amount_paid_to_suppliers,
            report.outstanding_supplier_balances,
            report.total_pending_commitments,
        ]
        if rows
        else None
    )
    return ExportPayload(
        title="Purchase & Supplier Summary",
        period_label=f"{report.start_date.strftime('%d %b %Y')} to {report.end_date.strftime('%d %b %Y')}",
        summary_rows=[
            ("Purchases Received", str(report.total_purchases_received)),
            ("Purchase Value (Received)", format_currency(report.total_purchase_value, currency)),
            ("Paid to Suppliers", format_currency(report.amount_paid_to_suppliers, currency)),
            (
                "Outstanding Balances (Received POs)",
                format_currency(report.outstanding_supplier_balances, currency),
            ),
            (
                "Pending Draft Commitments (Unreceived)",
                format_currency(report.total_pending_commitments, currency),
            ),
        ],
        headers=[
            "Supplier",
            "Status",
            "Orders Received",
            f"Purchase Value ({currency})",
            f"Paid in Period ({currency})",
            f"Outstanding Balance ({currency})",
            f"Pending Drafts ({currency})",
        ],
        rows=rows,
        totals_row=totals,
        currency_cols={3, 4, 5, 6},
        empty_message="No suppliers or purchases found.",
    )


class ReportExportService:
    """Exports structured financial reports to PDF, CSV, and Excel (.xlsx)."""

    def _format_cell_text(
        self, val: Any, col_idx: int, currency_cols: set[int] | None, currency: str
    ) -> str:
        if val == "" or val is None:
            return ""
        if currency_cols and col_idx in currency_cols:
            return format_currency(val, currency)
        return str(val)

    def export_csv(
        self, payload: ExportPayload, shop: ShopProfile, dest_path: Path | str
    ) -> Path:
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        generated_at = datetime.now().strftime("%d %b %Y %I:%M %p")
        cur = shop.currency_code

        with dest.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Shop", shop.shop_name])
            writer.writerow(["Report", payload.title])
            writer.writerow(["Period", payload.period_label])
            writer.writerow(["Generated", generated_at])
            writer.writerow(["Currency", cur])
            writer.writerow([])

            if payload.summary_rows:
                writer.writerow(["Summary Metric", "Value"])
                for k, v in payload.summary_rows:
                    writer.writerow([k, v])
                writer.writerow([])

            writer.writerow(payload.headers)
            if not payload.rows:
                writer.writerow([payload.empty_message])
            else:
                for row in payload.rows:
                    writer.writerow(
                        [
                            self._format_cell_text(val, i, payload.currency_cols, cur)
                            for i, val in enumerate(row)
                        ]
                    )
                if payload.totals_row:
                    writer.writerow(
                        [
                            self._format_cell_text(val, i, payload.currency_cols, cur)
                            for i, val in enumerate(payload.totals_row)
                        ]
                    )
        return dest

    def export_excel(
        self, payload: ExportPayload, shop: ShopProfile, dest_path: Path | str
    ) -> Path:
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        generated_at = datetime.now().strftime("%d %b %Y %I:%M %p")
        cur = shop.currency_code

        wb = Workbook()
        ws = wb.active
        ws.title = payload.title[:31]

        title_font = Font(name="Calibri", size=14, bold=True, color="17231D")
        meta_font = Font(name="Calibri", size=10, color="4B5B53")
        hdr_fill = PatternFill(start_color="17231D", end_color="17231D", fill_type="solid")
        hdr_font = Font(name="Calibri", size=10, bold=True, color="F1F5F2")
        tot_fill = PatternFill(start_color="E7EFEA", end_color="E7EFEA", fill_type="solid")
        tot_font = Font(name="Calibri", size=10, bold=True, color="111815")
        num_fmt = f'"{cur}" #,##0.00'

        ws.append([f"{shop.shop_name} — {payload.title}"])
        ws["A1"].font = title_font
        ws.append([f"Period: {payload.period_label} | Generated: {generated_at} | Currency: {cur}"])
        ws["A2"].font = meta_font
        ws.append([])

        if payload.summary_rows:
            ws.append(["Summary", "Value"])
            r_idx = ws.max_row
            ws.cell(r_idx, 1).font = hdr_font
            ws.cell(r_idx, 1).fill = hdr_fill
            ws.cell(r_idx, 2).font = hdr_font
            ws.cell(r_idx, 2).fill = hdr_fill
            for k, v in payload.summary_rows:
                ws.append([k, v])
            ws.append([])

        ws.append(payload.headers)
        hdr_row = ws.max_row
        for c_idx in range(1, len(payload.headers) + 1):
            cell = ws.cell(hdr_row, c_idx)
            cell.font = hdr_font
            cell.fill = hdr_fill
            cell.alignment = Alignment(
                horizontal="right"
                if (payload.currency_cols and (c_idx - 1) in payload.currency_cols)
                else "left"
            )

        if not payload.rows:
            ws.append([payload.empty_message])
        else:
            for row in payload.rows:
                excel_row = [
                    float(val)
                    if (payload.currency_cols and i in payload.currency_cols and isinstance(val, Decimal))
                    else val
                    for i, val in enumerate(row)
                ]
                ws.append(excel_row)
                cur_r = ws.max_row
                if payload.currency_cols:
                    for c_i in payload.currency_cols:
                        c = ws.cell(cur_r, c_i + 1)
                        if isinstance(c.value, (int, float)):
                            c.number_format = num_fmt

            if payload.totals_row:
                tot_excel = [
                    float(val)
                    if (payload.currency_cols and i in payload.currency_cols and isinstance(val, Decimal))
                    else val
                    for i, val in enumerate(payload.totals_row)
                ]
                ws.append(tot_excel)
                tot_r = ws.max_row
                for c_idx in range(1, len(payload.headers) + 1):
                    c = ws.cell(tot_r, c_idx)
                    c.font = tot_font
                    c.fill = tot_fill
                    if payload.currency_cols and (c_idx - 1) in payload.currency_cols and isinstance(c.value, (int, float)):
                        c.number_format = num_fmt

        for col_cells in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col_cells[0].column)
            for c in col_cells:
                if c.row <= 2:
                    continue
                val_len = len(str(c.value or ""))
                if val_len > max_len:
                    max_len = val_len
            ws.column_dimensions[col_letter].width = max(14, min(max_len + 4, 42))

        wb.save(dest)
        return dest

    def export_pdf(
        self, payload: ExportPayload, shop: ShopProfile, dest_path: Path | str
    ) -> Path:
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        generated_at = datetime.now().strftime("%d %b %Y %I:%M %p")
        cur = shop.currency_code

        use_landscape = len(payload.headers) >= 6
        pagesize = landscape(A4) if use_landscape else A4
        margin = 14 * mm

        doc = SimpleDocTemplate(
            str(dest),
            pagesize=pagesize,
            leftMargin=margin,
            rightMargin=margin,
            topMargin=margin,
            bottomMargin=margin,
            title=f"{shop.shop_name} — {payload.title}",
        )

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "RepTitle",
            parent=styles["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=15,
            textColor=colors.HexColor("#17231D"),
            spaceAfter=3,
        )
        sub_style = ParagraphStyle(
            "RepSub",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=9,
            textColor=colors.HexColor("#4B5B53"),
            spaceAfter=8,
        )
        cell_style = ParagraphStyle(
            "RepCell",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#111815"),
        )

        story: list = [
            Paragraph(f"{shop.shop_name} — {payload.title}", title_style),
            Paragraph(
                f"Period: {payload.period_label} &nbsp;|&nbsp; Generated: {generated_at} &nbsp;|&nbsp; Currency: {cur}",
                sub_style,
            ),
        ]

        avail_w = pagesize[0] - 2 * margin
        if payload.summary_rows:
            sum_table = Table(
                [["Metric", "Value"], *[[k, v] for k, v in payload.summary_rows]],
                colWidths=[avail_w * 0.55, avail_w * 0.45],
            )
            sum_table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#254C40")),
                        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F1F5F2")),
                        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D2DDD7")),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(sum_table)
            story.append(Spacer(1, 6 * mm))

        if not payload.rows:
            story.append(Paragraph(payload.empty_message, cell_style))
        else:
            table_data = [payload.headers]
            for row in payload.rows:
                table_data.append(
                    [
                        Paragraph(
                            self._format_cell_text(val, i, payload.currency_cols, cur),
                            cell_style,
                        )
                        if i in (0, 1)
                        else self._format_cell_text(val, i, payload.currency_cols, cur)
                        for i, val in enumerate(row)
                    ]
                )
            if payload.totals_row:
                table_data.append(
                    [
                        self._format_cell_text(val, i, payload.currency_cols, cur)
                        for i, val in enumerate(payload.totals_row)
                    ]
                )

            col_count = len(payload.headers)
            col_w = avail_w / col_count
            tbl = Table(table_data, colWidths=[col_w] * col_count, repeatRows=1)
            style_cmds = [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17231D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F1F5F2")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F7F5")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D2DDD7")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
            if payload.currency_cols:
                for c_idx in payload.currency_cols:
                    style_cmds.append(("ALIGN", (c_idx, 0), (c_idx, -1), "RIGHT"))
            if payload.totals_row:
                style_cmds.extend(
                    [
                        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E1ECE6")),
                        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                    ]
                )
            tbl.setStyle(TableStyle(style_cmds))
            story.append(tbl)

        doc.build(story)
        return dest
