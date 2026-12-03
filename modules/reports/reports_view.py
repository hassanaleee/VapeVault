"""Comprehensive Financial Reports screen with presets, charts, and PDF/CSV/Excel exports."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.report_export_service import (
    ExportPayload,
    ReportExportService,
    build_inventory_valuation_payload,
    build_performance_payload,
    build_profit_loss_payload,
    build_purchase_supplier_payload,
    build_sales_payload,
)
from services.report_service import (
    InventoryValuationReport,
    PerformanceReport,
    ProfitLossReport,
    PurchaseSupplierReport,
    ReportService,
    SalesReport,
    resolve_date_preset,
)
from services.settings_service import SettingsService, ShopProfile
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget, KpiCard
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_number


class ProfitLossChart(QWidget):
    """Restrained dark-theme Matplotlib bar summary of P&L components."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(240)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._figure = Figure(figsize=(5, 2.8), dpi=100, facecolor=Colors.BG_SURFACE)
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self._canvas)

    def update_report(self, report: ProfitLossReport, currency: str) -> None:
        self._figure.clear()
        ax = self._figure.add_subplot(111)
        ax.set_facecolor(Colors.BG_SURFACE)

        labels = ["Net Revenue", "COGS", "Gross Profit", "Expenses", "Net Profit"]
        values = [
            float(report.net_sales_revenue),
            float(report.cogs),
            float(report.gross_profit),
            float(report.operating_expenses),
            float(report.net_profit),
        ]
        bar_colors = [
            Colors.PRIMARY,
            "#4A6155",
            Colors.ACCENT_SAGE,
            Colors.WARNING_AMBER,
            Colors.ACCENT_SAGE if report.net_profit >= 0 else Colors.CRITICAL_RED,
        ]
        x = list(range(len(labels)))
        ax.bar(x, values, width=0.5, color=bar_colors, edgecolor=Colors.BORDER_STRONG, zorder=2)
        ax.axhline(0, color=Colors.BORDER_STRONG, linewidth=0.9, zorder=1)
        ax.grid(axis="y", color=Colors.BORDER_SUBTLE, linewidth=0.7, zorder=1)
        ax.set_axisbelow(True)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        for s in ("left", "bottom"):
            ax.spines[s].set_color(Colors.BORDER_SUBTLE)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, fontsize=8.5, color=Colors.TEXT_SECONDARY)
        ax.tick_params(axis="y", colors=Colors.TEXT_SECONDARY, labelsize=8.5)
        ax.set_ylabel(currency, color=Colors.TEXT_SECONDARY, fontsize=8.5)
        self._figure.tight_layout(pad=1.0)
        self._canvas.draw_idle()


class ReportsView(QWidget):
    """Dedicated Financial Reporting workspace with 5 accounting modules and exports."""

    def __init__(
        self,
        *,
        report_service: ReportService,
        export_service: ReportExportService,
        settings_service: SettingsService,
        current_user: AuthenticatedUser,
    ) -> None:
        super().__init__()
        self._service = report_service
        self._export = export_service
        self._settings = settings_service
        self._user = current_user
        self._shop: ShopProfile = self._settings.get_shop_profile()

        self._pl_report: ProfitLossReport | None = None
        self._sales_report: SalesReport | None = None
        self._perf_report: PerformanceReport | None = None
        self._val_report: InventoryValuationReport | None = None
        self._purch_report: PurchaseSupplierReport | None = None

        self._build_ui()
        self._on_preset_changed()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 24)
        root.setSpacing(12)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        # Top Date Filter & Export Bar
        ctrl_bar = QHBoxLayout()
        ctrl_bar.setSpacing(8)

        ctrl_bar.addWidget(QLabel("Period:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItem("Today", "today")
        self.preset_combo.addItem("This Week", "this_week")
        self.preset_combo.addItem("This Month", "this_month")
        self.preset_combo.addItem("This Year", "this_year")
        self.preset_combo.addItem("Custom Range", "custom")
        self.preset_combo.setCurrentIndex(2)  # This Month default
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        ctrl_bar.addWidget(self.preset_combo)

        self.start_date_edit = QDateEdit(QDate.currentDate())
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setDisplayFormat("dd MMM yyyy")
        self.start_date_edit.dateChanged.connect(self._on_custom_date_edited)
        ctrl_bar.addWidget(self.start_date_edit)

        ctrl_bar.addWidget(QLabel("to"))
        self.end_date_edit = QDateEdit(QDate.currentDate())
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setDisplayFormat("dd MMM yyyy")
        self.end_date_edit.dateChanged.connect(self._on_custom_date_edited)
        ctrl_bar.addWidget(self.end_date_edit)

        self.refresh_btn = QPushButton(" Apply")
        self.refresh_btn.setProperty("variant", "secondary")
        self.refresh_btn.setIcon(get_icon("refresh", color=Colors.TEXT_MAIN, size=14))
        self.refresh_btn.clicked.connect(self.refresh_data)
        ctrl_bar.addWidget(self.refresh_btn)

        ctrl_bar.addStretch(1)

        self.export_pdf_btn = QPushButton("Export PDF")
        self.export_pdf_btn.setProperty("variant", "secondary")
        self.export_pdf_btn.setIcon(get_icon("printer", color=Colors.TEXT_MAIN, size=14))
        self.export_pdf_btn.clicked.connect(lambda: self._export_current("pdf"))
        ctrl_bar.addWidget(self.export_pdf_btn)

        self.export_csv_btn = QPushButton("Export CSV")
        self.export_csv_btn.setProperty("variant", "secondary")
        self.export_csv_btn.clicked.connect(lambda: self._export_current("csv"))
        ctrl_bar.addWidget(self.export_csv_btn)

        self.export_xlsx_btn = QPushButton("Export Excel")
        self.export_xlsx_btn.setProperty("variant", "primary")
        self.export_xlsx_btn.clicked.connect(lambda: self._export_current("xlsx"))
        ctrl_bar.addWidget(self.export_xlsx_btn)

        root.addLayout(ctrl_bar)

        # Sub-tab Bar
        tab_row = QHBoxLayout()
        tab_row.setSpacing(6)
        self._tab_group = QButtonGroup(self)
        tabs = [
            "Profit & Loss",
            "Sales Report",
            "Product Performance",
            "Inventory Valuation",
            "Purchases & Suppliers",
        ]
        for idx, label in enumerate(tabs):
            btn = QPushButton(label)
            btn.setProperty("segment", True)
            btn.setCheckable(True)
            if idx == 0:
                btn.setChecked(True)
            self._tab_group.addButton(btn, idx)
            tab_row.addWidget(btn)
        tab_row.addStretch(1)
        self._tab_group.idClicked.connect(self._switch_tab)
        root.addLayout(tab_row)

        # Scrollable Tab Stack
        self.tab_stack = QStackedWidget()
        self.tab_stack.addWidget(self._build_pl_tab())
        self.tab_stack.addWidget(self._build_sales_tab())
        self.tab_stack.addWidget(self._build_performance_tab())
        self.tab_stack.addWidget(self._build_valuation_tab())
        self.tab_stack.addWidget(self._build_purchases_tab())
        root.addWidget(self.tab_stack, stretch=1)

    def _build_pl_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setSpacing(14)

        kpis = QGridLayout()
        kpis.setSpacing(12)
        self.pl_net_rev = KpiCard("Net Sales Revenue", "sales", Colors.ACCENT_SAGE)
        self.pl_cogs = KpiCard("Refund-Adjusted COGS", "layers", Colors.TEXT_SECONDARY)
        self.pl_gross_profit = KpiCard("Gross Profit", "trending_up", Colors.ACCENT_SAGE)
        self.pl_expenses = KpiCard("Operating Expenses", "expenses", Colors.WARNING_AMBER)
        self.pl_net_profit = KpiCard("Net Profit", "wallet", Colors.ACCENT_SAGE)
        kpis.addWidget(self.pl_net_rev, 0, 0)
        kpis.addWidget(self.pl_cogs, 0, 1)
        kpis.addWidget(self.pl_gross_profit, 0, 2)
        kpis.addWidget(self.pl_expenses, 0, 3)
        kpis.addWidget(self.pl_net_profit, 0, 4)
        layout.addLayout(kpis)

        split = QHBoxLayout()
        split.setSpacing(14)

        stmt_card = Card()
        stmt_l = QVBoxLayout(stmt_card)
        stmt_l.setContentsMargins(16, 14, 16, 14)
        stmt_title = QLabel("Profit & Loss Statement")
        stmt_title.setProperty("cardTitle", True)
        stmt_l.addWidget(stmt_title)

        self.pl_table = QTableWidget(0, 2)
        self.pl_table.setHorizontalHeaderLabels(["Accounting Line Item", "Amount"])
        self.pl_table.verticalHeader().setVisible(False)
        self.pl_table.verticalHeader().setDefaultSectionSize(36)
        self.pl_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pl_table.setAlternatingRowColors(True)
        self.pl_table.setShowGrid(False)
        self.pl_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        stmt_l.addWidget(self.pl_table)
        split.addWidget(stmt_card, stretch=1)

        chart_card = Card()
        chart_l = QVBoxLayout(chart_card)
        chart_l.setContentsMargins(16, 14, 16, 14)
        ch_title = QLabel("Profitability Breakdown")
        ch_title.setProperty("cardTitle", True)
        chart_l.addWidget(ch_title)
        self.pl_chart = ProfitLossChart()
        chart_l.addWidget(self.pl_chart, stretch=1)
        split.addWidget(chart_card, stretch=1)

        layout.addLayout(split, stretch=1)
        return scroll

    def _build_sales_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)

        kpis = QGridLayout()
        kpis.setSpacing(12)
        self.sr_count = KpiCard("Completed Sales", "sales", Colors.ACCENT_SAGE)
        self.sr_gross = KpiCard("Gross Sales", "wallet", Colors.ACCENT_SAGE)
        self.sr_net = KpiCard("Net Revenue", "trending_up", Colors.ACCENT_SAGE)
        self.sr_avg = KpiCard("Avg Sale Value", "reports", Colors.ACCENT_SAGE)
        kpis.addWidget(self.sr_count, 0, 0)
        kpis.addWidget(self.sr_gross, 0, 1)
        kpis.addWidget(self.sr_net, 0, 2)
        kpis.addWidget(self.sr_avg, 0, 3)
        layout.addLayout(kpis)

        split = QHBoxLayout()
        split.setSpacing(14)

        day_card = Card()
        dl = QVBoxLayout(day_card)
        dl.setContentsMargins(14, 12, 14, 12)
        d_title = QLabel("Sales Grouped by Day")
        d_title.setProperty("cardTitle", True)
        dl.addWidget(d_title)

        self.sr_day_stack = QStackedLayout()
        self.sr_day_table = QTableWidget(0, 7)
        self.sr_day_table.setHorizontalHeaderLabels(
            ["Date", "Sales", "Gross", "Discounts", "Refunds", "Net Revenue", "Gross Profit"]
        )
        self.sr_day_table.verticalHeader().setVisible(False)
        self.sr_day_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sr_day_table.setAlternatingRowColors(True)
        self.sr_day_table.setShowGrid(False)
        self.sr_day_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sr_day_empty = EmptyStateWidget("sales", "No daily sales", "No sales recorded in this date range.")
        day_host = QWidget()
        day_host.setLayout(self.sr_day_stack)
        self.sr_day_stack.addWidget(self.sr_day_table)
        self.sr_day_stack.addWidget(self.sr_day_empty)
        dl.addWidget(day_host, stretch=1)
        split.addWidget(day_card, stretch=2)

        meth_card = Card()
        ml = QVBoxLayout(meth_card)
        ml.setContentsMargins(14, 12, 14, 12)
        m_title = QLabel("Sales by Payment Method")
        m_title.setProperty("cardTitle", True)
        ml.addWidget(m_title)

        self.sr_method_stack = QStackedLayout()
        self.sr_method_table = QTableWidget(0, 4)
        self.sr_method_table.setHorizontalHeaderLabels(
            ["Method", "Sales", "Refunds", "Net Total"]
        )
        self.sr_method_table.verticalHeader().setVisible(False)
        self.sr_method_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sr_method_table.setAlternatingRowColors(True)
        self.sr_method_table.setShowGrid(False)
        self.sr_method_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sr_method_empty = EmptyStateWidget("wallet", "No payment data", "No transactions in this period.")
        meth_host = QWidget()
        meth_host.setLayout(self.sr_method_stack)
        self.sr_method_stack.addWidget(self.sr_method_table)
        self.sr_method_stack.addWidget(self.sr_method_empty)
        ml.addWidget(meth_host, stretch=1)
        split.addWidget(meth_card, stretch=1)

        layout.addLayout(split, stretch=1)
        return w

    def _build_performance_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)

        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("Rank Products By:"))
        self.perf_rank_combo = QComboBox()
        self.perf_rank_combo.addItem("Net Revenue (Highest First)", "net_revenue")
        self.perf_rank_combo.addItem("Net Quantity Sold (Highest First)", "net_units")
        self.perf_rank_combo.addItem("Gross Profit (Highest First)", "gross_profit")
        self.perf_rank_combo.currentIndexChanged.connect(self._render_performance_tab)
        top_bar.addWidget(self.perf_rank_combo)
        top_bar.addStretch(1)
        layout.addLayout(top_bar)

        prod_card = Card()
        pl = QVBoxLayout(prod_card)
        pl.setContentsMargins(14, 12, 14, 12)
        p_title = QLabel("Product Performance (Historical Snapshots)")
        p_title.setProperty("cardTitle", True)
        pl.addWidget(p_title)
        self.perf_prod_table = QTableWidget(0, 9)
        self.perf_prod_table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Brand", "Sold", "Refunded", "Net Qty", "Net Revenue", "COGS", "Gross Profit"]
        )
        self.perf_prod_table.verticalHeader().setVisible(False)
        self.perf_prod_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.perf_prod_table.setAlternatingRowColors(True)
        self.perf_prod_table.setShowGrid(False)
        self.perf_prod_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        pl.addWidget(self.perf_prod_table)
        layout.addWidget(prod_card, stretch=2)

        bottom = QHBoxLayout()
        bottom.setSpacing(14)

        b_card = Card()
        bl = QVBoxLayout(b_card)
        bl.setContentsMargins(14, 12, 14, 12)
        b_title = QLabel("Brand Performance")
        b_title.setProperty("cardTitle", True)
        bl.addWidget(b_title)
        self.perf_brand_table = QTableWidget(0, 5)
        self.perf_brand_table.setHorizontalHeaderLabels(
            ["Brand", "Net Qty", "Refunds", "Net Revenue", "Gross Profit"]
        )
        self.perf_brand_table.verticalHeader().setVisible(False)
        self.perf_brand_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.perf_brand_table.setAlternatingRowColors(True)
        self.perf_brand_table.setShowGrid(False)
        self.perf_brand_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        bl.addWidget(self.perf_brand_table)
        bottom.addWidget(b_card, stretch=1)

        c_card = Card()
        cl = QVBoxLayout(c_card)
        cl.setContentsMargins(14, 12, 14, 12)
        c_title = QLabel("Category Performance")
        c_title.setProperty("cardTitle", True)
        cl.addWidget(c_title)
        self.perf_cat_table = QTableWidget(0, 5)
        self.perf_cat_table.setHorizontalHeaderLabels(
            ["Category", "Net Qty", "Refunds", "Net Revenue", "Gross Profit"]
        )
        self.perf_cat_table.verticalHeader().setVisible(False)
        self.perf_cat_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.perf_cat_table.setAlternatingRowColors(True)
        self.perf_cat_table.setShowGrid(False)
        self.perf_cat_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        cl.addWidget(self.perf_cat_table)
        bottom.addWidget(c_card, stretch=1)

        layout.addLayout(bottom, stretch=1)
        return w

    def _build_valuation_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)

        kpis = QGridLayout()
        kpis.setSpacing(12)
        self.val_skus = KpiCard("Active SKUs", "inventory", Colors.ACCENT_SAGE)
        self.val_units = KpiCard("Total Units", "layers", Colors.ACCENT_SAGE)
        self.val_low = KpiCard("Low / Out of Stock", "alert_triangle", Colors.WARNING_AMBER)
        self.val_total = KpiCard("Total Inventory Value", "wallet", Colors.ACCENT_SAGE)
        kpis.addWidget(self.val_skus, 0, 0)
        kpis.addWidget(self.val_units, 0, 1)
        kpis.addWidget(self.val_low, 0, 2)
        kpis.addWidget(self.val_total, 0, 3)
        layout.addLayout(kpis)

        card = Card()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)
        hdr = QHBoxLayout()
        v_title = QLabel("Weighted-Average Inventory Valuation")
        v_title.setProperty("cardTitle", True)
        hdr.addWidget(v_title)
        hdr.addStretch(1)
        self.val_low_only_check = QCheckBox("Low / Out of Stock Only")
        self.val_low_only_check.stateChanged.connect(self._render_valuation_tab)
        hdr.addWidget(self.val_low_only_check)
        cl.addLayout(hdr)

        self.val_table = QTableWidget(0, 8)
        self.val_table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Brand", "Category", "Qty", "Min Stock", "Avg Unit Cost", "Total Value"]
        )
        self.val_table.verticalHeader().setVisible(False)
        self.val_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.val_table.setAlternatingRowColors(True)
        self.val_table.setShowGrid(False)
        self.val_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        cl.addWidget(self.val_table)
        layout.addWidget(card, stretch=1)
        return w

    def _build_purchases_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)

        kpis = QGridLayout()
        kpis.setSpacing(12)
        self.ps_count = KpiCard("Purchases Received", "purchases", Colors.ACCENT_SAGE)
        self.ps_value = KpiCard("Purchase Value", "wallet", Colors.ACCENT_SAGE)
        self.ps_paid = KpiCard("Paid to Suppliers", "check", Colors.ACCENT_SAGE)
        self.ps_due = KpiCard("Outstanding Balances", "alert_triangle", Colors.WARNING_AMBER)
        kpis.addWidget(self.ps_count, 0, 0)
        kpis.addWidget(self.ps_value, 0, 1)
        kpis.addWidget(self.ps_paid, 0, 2)
        kpis.addWidget(self.ps_due, 0, 3)
        layout.addLayout(kpis)

        card = Card()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        p_title = QLabel("Supplier-Wise Purchase & Payment Summary")
        p_title.setProperty("cardTitle", True)
        cl.addWidget(p_title)

        self.ps_table = QTableWidget(0, 7)
        self.ps_table.setHorizontalHeaderLabels(
            [
                "Supplier",
                "Status",
                "Orders Received",
                "Purchase Value",
                "Paid in Period",
                "Outstanding Balance",
                "Pending Drafts (Unreceived)",
            ]
        )
        self.ps_table.verticalHeader().setVisible(False)
        self.ps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ps_table.setAlternatingRowColors(True)
        self.ps_table.setShowGrid(False)
        self.ps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        cl.addWidget(self.ps_table)
        layout.addWidget(card, stretch=1)
        return w

    def _switch_tab(self, index: int) -> None:
        self.tab_stack.setCurrentIndex(index)

    def _on_preset_changed(self) -> None:
        preset = self.preset_combo.currentData()
        if preset != "custom":
            sd, ed = resolve_date_preset(str(preset))
            self.start_date_edit.blockSignals(True)
            self.end_date_edit.blockSignals(True)
            self.start_date_edit.setDate(QDate(sd.year, sd.month, sd.day))
            self.end_date_edit.setDate(QDate(ed.year, ed.month, ed.day))
            self.start_date_edit.blockSignals(False)
            self.end_date_edit.blockSignals(False)
        self.refresh_data()

    def _on_custom_date_edited(self) -> None:
        idx = self.preset_combo.findData("custom")
        if idx >= 0 and self.preset_combo.currentData() != "custom":
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(idx)
            self.preset_combo.blockSignals(False)
        self.refresh_data()

    def _current_date_range(self) -> tuple[date, date]:
        qs = self.start_date_edit.date()
        qe = self.end_date_edit.date()
        return date(qs.year(), qs.month(), qs.day()), date(qe.year(), qe.month(), qe.day())

    def refresh_data(self) -> None:
        self._shop = self._settings.get_shop_profile()
        sd, ed = self._current_date_range()
        try:
            self._pl_report = self._service.get_profit_loss_report(sd, ed, user=self._user)
            self._sales_report = self._service.get_sales_report(sd, ed, user=self._user)
            self._perf_report = self._service.get_performance_report(sd, ed, user=self._user)
            self._val_report = self._service.get_inventory_valuation_report(user=self._user)
            self._purch_report = self._service.get_purchase_supplier_report(
                sd, ed, user=self._user
            )
            self.banner.hide()
        except ServiceError as exc:
            self.banner.show_error(str(exc))
            return

        self._render_pl_tab()
        self._render_sales_tab()
        self._render_performance_tab()
        self._render_valuation_tab()
        self._render_purchases_tab()

    def _render_pl_tab(self) -> None:
        r = self._pl_report
        if r is None:
            return
        cur = self._shop.currency_code
        self.pl_net_rev.set_value(
            format_currency(r.net_sales_revenue, cur),
            f"Gross {format_currency(r.gross_sales, cur)} - Disc/Ref",
        )
        self.pl_cogs.set_value(
            format_currency(r.cogs, cur),
            f"Gross COGS {format_currency(r.gross_cogs, cur)} - Rev {format_currency(r.cogs_reversed, cur)}",
        )
        self.pl_gross_profit.set_value(
            format_currency(r.gross_profit, cur), "Net Sales Revenue - COGS"
        )
        self.pl_expenses.set_value(
            format_currency(r.operating_expenses, cur),
            f"{len(r.expenses_by_category)} expense category(ies)",
            alert=r.operating_expenses > 0,
        )
        self.pl_net_profit.set_value(
            format_currency(r.net_profit, cur),
            "Gross Profit - Operating Expenses",
            alert=r.net_profit < 0,
        )

        rows: list[tuple[str, str]] = [
            ("Gross Sales (Before Discounts)", format_currency(r.gross_sales, cur)),
            ("Less: Sales Discounts", f"-{format_currency(r.discounts, cur)}"),
            ("Less: Customer Refunds", f"-{format_currency(r.refunds, cur)}"),
            ("Net Sales Revenue", format_currency(r.net_sales_revenue, cur)),
            ("Less: Cost of Goods Sold (Refund-Adjusted)", f"-{format_currency(r.cogs, cur)}"),
            ("Gross Profit", format_currency(r.gross_profit, cur)),
        ]
        for cat, amt in r.expenses_by_category:
            rows.append((f"  Expense: {cat}", f"-{format_currency(amt, cur)}"))
        rows.append(("Total Operating Expenses", f"-{format_currency(r.operating_expenses, cur)}"))
        rows.append(("Net Profit", format_currency(r.net_profit, cur)))

        self.pl_table.setRowCount(len(rows))
        for idx, (label, val) in enumerate(rows):
            self.pl_table.setItem(idx, 0, QTableWidgetItem(label))
            amt_item = QTableWidgetItem(val)
            amt_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.pl_table.setItem(idx, 1, amt_item)

        self.pl_chart.update_report(r, cur)

    def _render_sales_tab(self) -> None:
        r = self._sales_report
        if r is None:
            return
        cur = self._shop.currency_code
        self.sr_count.set_value(format_number(r.completed_sales_count), "Checkout transactions")
        self.sr_gross.set_value(
            format_currency(r.gross_sales, cur),
            f"Discounts: {format_currency(r.discounts, cur)}",
        )
        self.sr_net.set_value(
            format_currency(r.net_revenue, cur),
            f"Refunds: {format_currency(r.refunds, cur)}",
        )
        self.sr_avg.set_value(
            format_currency(r.average_sale_value, cur),
            f"Gross Profit: {format_currency(r.gross_profit, cur)}",
        )

        if not r.sales_by_day:
            self.sr_day_stack.setCurrentWidget(self.sr_day_empty)
        else:
            self.sr_day_stack.setCurrentWidget(self.sr_day_table)
            self.sr_day_table.setRowCount(len(r.sales_by_day))
            for idx, d in enumerate(r.sales_by_day):
                self.sr_day_table.setItem(idx, 0, QTableWidgetItem(d.day.strftime("%d %b %Y")))
                self.sr_day_table.setItem(idx, 1, QTableWidgetItem(str(d.sale_count)))
                self.sr_day_table.setItem(idx, 2, QTableWidgetItem(format_currency(d.gross_sales, cur)))
                self.sr_day_table.setItem(idx, 3, QTableWidgetItem(format_currency(d.discounts, cur)))
                self.sr_day_table.setItem(idx, 4, QTableWidgetItem(format_currency(d.refunds, cur)))
                self.sr_day_table.setItem(idx, 5, QTableWidgetItem(format_currency(d.net_revenue, cur)))
                self.sr_day_table.setItem(idx, 6, QTableWidgetItem(format_currency(d.gross_profit, cur)))

        if not r.sales_by_payment_method:
            self.sr_method_stack.setCurrentWidget(self.sr_method_empty)
        else:
            self.sr_method_stack.setCurrentWidget(self.sr_method_table)
            self.sr_method_table.setRowCount(len(r.sales_by_payment_method))
            for idx, m in enumerate(r.sales_by_payment_method):
                self.sr_method_table.setItem(idx, 0, QTableWidgetItem(m.payment_method))
                self.sr_method_table.setItem(idx, 1, QTableWidgetItem(str(m.sale_count)))
                self.sr_method_table.setItem(idx, 2, QTableWidgetItem(format_currency(m.refunds, cur)))
                self.sr_method_table.setItem(idx, 3, QTableWidgetItem(format_currency(m.net_amount, cur)))

    def _render_performance_tab(self) -> None:
        r = self._perf_report
        if r is None:
            return
        cur = self._shop.currency_code
        rank_key = str(self.perf_rank_combo.currentData() or "net_revenue")
        sorted_products = sorted(r.by_product, key=lambda x: getattr(x, rank_key), reverse=True)

        self.perf_prod_table.setRowCount(len(sorted_products))
        for idx, p in enumerate(sorted_products):
            self.perf_prod_table.setItem(idx, 0, QTableWidgetItem(p.sku))
            self.perf_prod_table.setItem(idx, 1, QTableWidgetItem(p.product_name))
            self.perf_prod_table.setItem(idx, 2, QTableWidgetItem(p.brand_name))
            self.perf_prod_table.setItem(idx, 3, QTableWidgetItem(str(p.units_sold)))
            self.perf_prod_table.setItem(idx, 4, QTableWidgetItem(str(p.units_refunded)))
            self.perf_prod_table.setItem(idx, 5, QTableWidgetItem(str(p.net_units)))
            self.perf_prod_table.setItem(idx, 6, QTableWidgetItem(format_currency(p.net_revenue, cur)))
            self.perf_prod_table.setItem(idx, 7, QTableWidgetItem(format_currency(p.cogs, cur)))
            self.perf_prod_table.setItem(idx, 8, QTableWidgetItem(format_currency(p.gross_profit, cur)))

        self.perf_brand_table.setRowCount(len(r.by_brand))
        for idx, b in enumerate(r.by_brand):
            self.perf_brand_table.setItem(idx, 0, QTableWidgetItem(b.name))
            self.perf_brand_table.setItem(idx, 1, QTableWidgetItem(str(b.net_units)))
            self.perf_brand_table.setItem(idx, 2, QTableWidgetItem(format_currency(b.refund_value, cur)))
            self.perf_brand_table.setItem(idx, 3, QTableWidgetItem(format_currency(b.net_revenue, cur)))
            self.perf_brand_table.setItem(idx, 4, QTableWidgetItem(format_currency(b.gross_profit, cur)))

        self.perf_cat_table.setRowCount(len(r.by_category))
        for idx, c in enumerate(r.by_category):
            self.perf_cat_table.setItem(idx, 0, QTableWidgetItem(c.name))
            self.perf_cat_table.setItem(idx, 1, QTableWidgetItem(str(c.net_units)))
            self.perf_cat_table.setItem(idx, 2, QTableWidgetItem(format_currency(c.refund_value, cur)))
            self.perf_cat_table.setItem(idx, 3, QTableWidgetItem(format_currency(c.net_revenue, cur)))
            self.perf_cat_table.setItem(idx, 4, QTableWidgetItem(format_currency(c.gross_profit, cur)))

    def _render_valuation_tab(self) -> None:
        r = self._val_report
        if r is None:
            return
        cur = self._shop.currency_code
        self.val_skus.set_value(format_number(len(r.items)), "Active catalog SKUs")
        self.val_units.set_value(format_number(r.total_units), "Total physical units")
        self.val_low.set_value(
            format_number(len(r.low_stock_items)),
            "At or below threshold",
            alert=len(r.low_stock_items) > 0,
        )
        self.val_total.set_value(
            format_currency(r.total_inventory_value, cur), "Weighted-average cost basis"
        )

        rows = r.low_stock_items if self.val_low_only_check.isChecked() else r.items
        self.val_table.setRowCount(len(rows))
        for idx, item in enumerate(rows):
            self.val_table.setItem(idx, 0, QTableWidgetItem(item.sku))
            self.val_table.setItem(idx, 1, QTableWidgetItem(item.name))
            self.val_table.setItem(idx, 2, QTableWidgetItem(item.brand_name))
            self.val_table.setItem(idx, 3, QTableWidgetItem(item.category_name))
            self.val_table.setItem(idx, 4, QTableWidgetItem(format_number(item.quantity)))
            self.val_table.setItem(idx, 5, QTableWidgetItem(format_number(item.min_stock_threshold)))
            self.val_table.setItem(idx, 6, QTableWidgetItem(format_currency(item.avg_unit_cost, cur)))
            self.val_table.setItem(idx, 7, QTableWidgetItem(format_currency(item.inventory_value, cur)))

    def _render_purchases_tab(self) -> None:
        r = self._purch_report
        if r is None:
            return
        cur = self._shop.currency_code
        self.ps_count.set_value(format_number(r.total_purchases_received), "Received in period")
        self.ps_value.set_value(
            format_currency(r.total_purchase_value, cur), "Total received purchase value"
        )
        self.ps_paid.set_value(
            format_currency(r.amount_paid_to_suppliers, cur), "Supplier payments in period"
        )
        self.ps_due.set_value(
            format_currency(r.outstanding_supplier_balances, cur),
            f"Received PO debt • Pending drafts: {format_currency(r.total_pending_commitments, cur)}",
            alert=r.outstanding_supplier_balances > 0,
        )

        self.ps_table.setRowCount(len(r.supplier_summaries))
        for idx, s in enumerate(r.supplier_summaries):
            self.ps_table.setItem(idx, 0, QTableWidgetItem(s.supplier_name))
            self.ps_table.setCellWidget(
                idx,
                1,
                make_badge(
                    "Active" if s.is_active else "Archived",
                    "sage" if s.is_active else "neutral",
                ),
            )
            self.ps_table.setItem(idx, 2, QTableWidgetItem(str(s.received_purchases)))
            self.ps_table.setItem(idx, 3, QTableWidgetItem(format_currency(s.purchase_value, cur)))
            self.ps_table.setItem(idx, 4, QTableWidgetItem(format_currency(s.amount_paid, cur)))
            self.ps_table.setItem(idx, 5, QTableWidgetItem(format_currency(s.outstanding_balance, cur)))
            self.ps_table.setItem(
                idx, 6, QTableWidgetItem(format_currency(s.pending_commitments, cur))
            )

    def build_current_export_payload(self) -> tuple[ExportPayload, str]:
        cur = self._shop.currency_code
        tab_idx = self.tab_stack.currentIndex()
        sd, ed = self._current_date_range()
        stamp = f"{sd.strftime('%Y%m%d')}_{ed.strftime('%Y%m%d')}"

        if tab_idx == 0 and self._pl_report is not None:
            return build_profit_loss_payload(self._pl_report, cur), f"Profit_Loss_{stamp}"
        if tab_idx == 1 and self._sales_report is not None:
            return build_sales_payload(self._sales_report, cur), f"Sales_Report_{stamp}"
        if tab_idx == 2 and self._perf_report is not None:
            return build_performance_payload(self._perf_report, cur), f"Product_Performance_{stamp}"
        if tab_idx == 3 and self._val_report is not None:
            return (
                build_inventory_valuation_payload(self._val_report, cur),
                f"Inventory_Valuation_{ed.strftime('%Y%m%d')}",
            )
        if self._purch_report is not None:
            return (
                build_purchase_supplier_payload(self._purch_report, cur),
                f"Purchase_Supplier_Summary_{stamp}",
            )
        raise ServiceError("Report data is not loaded yet.")

    def _export_current(self, fmt: str) -> None:
        try:
            payload, base_name = self.build_current_export_payload()
        except ServiceError as exc:
            self.banner.show_error(str(exc))
            return

        ext_filter = {
            "pdf": ("Save PDF Report", f"{base_name}.pdf", "PDF Files (*.pdf)"),
            "csv": ("Save CSV Report", f"{base_name}.csv", "CSV Files (*.csv)"),
            "xlsx": ("Save Excel Report", f"{base_name}.xlsx", "Excel Files (*.xlsx)"),
        }[fmt]

        chosen, _ = QFileDialog.getSaveFileName(self, ext_filter[0], ext_filter[1], ext_filter[2])
        if not chosen:
            return

        try:
            if fmt == "pdf":
                out = self._export.export_pdf(payload, self._shop, chosen)
            elif fmt == "csv":
                out = self._export.export_csv(payload, self._shop, chosen)
            else:
                out = self._export.export_excel(payload, self._shop, chosen)
            self.banner.show_success(f"Report exported successfully: {out}")
        except Exception as exc:
            self.banner.show_error(f"Export failed: {exc}")
