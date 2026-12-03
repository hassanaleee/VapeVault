"""Executive retail dashboard backed by real-time database queries."""

from __future__ import annotations

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from services.dashboard_service import DashboardService, DashboardSnapshot, DailySalesPoint
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget, KpiCard
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_datetime_short, format_number


class SalesPerformanceChart(QWidget):
    """Flat, restrained Matplotlib bar + line chart matching the VapeVault dark theme."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(230)
        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)

        self._figure = Figure(figsize=(6, 2.8), dpi=100, facecolor=Colors.BG_SURFACE)
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._stack.addWidget(self._canvas)

        self._empty = EmptyStateWidget(
            icon_name="reports",
            title="No sales recorded yet",
            message="Sales revenue and gross profit trends will appear here once transactions are completed.",
        )
        self._stack.addWidget(self._empty)

    def update_series(self, points: list[DailySalesPoint], currency_code: str = "PKR") -> None:
        has_sales = any(p.revenue > 0 or p.gross_profit > 0 for p in points)
        if not points or not has_sales:
            self._stack.setCurrentWidget(self._empty)
            return

        self._stack.setCurrentWidget(self._canvas)
        self._figure.clear()
        ax = self._figure.add_subplot(111)
        ax.set_facecolor(Colors.BG_SURFACE)

        labels = [p.day.strftime("%d %b") for p in points]
        revenues = [float(p.revenue) for p in points]
        profits = [float(p.gross_profit) for p in points]
        x = list(range(len(labels)))

        ax.bar(
            x,
            revenues,
            width=0.52,
            color=Colors.PRIMARY,
            edgecolor=Colors.ACCENT_SAGE,
            linewidth=0.8,
            label="Revenue",
            zorder=2,
        )
        ax.plot(
            x,
            profits,
            color=Colors.ACCENT_SAGE,
            linewidth=2.0,
            marker="o",
            markersize=4,
            label="Gross Profit",
            zorder=3,
        )

        ax.grid(axis="y", color=Colors.BORDER_SUBTLE, linestyle="-", linewidth=0.7, zorder=1)
        ax.set_axisbelow(True)

        for spine_name in ("top", "right"):
            ax.spines[spine_name].set_visible(False)
        for spine_name in ("left", "bottom"):
            ax.spines[spine_name].set_color(Colors.BORDER_SUBTLE)
            ax.spines[spine_name].set_linewidth(0.8)

        step = 1 if len(labels) <= 10 else max(1, len(labels) // 6)
        tick_positions = [i for i in x if i % step == 0 or i == len(x) - 1]
        ax.set_xticks(tick_positions)
        ax.set_xticklabels([labels[i] for i in tick_positions], fontsize=8.5, color=Colors.TEXT_SECONDARY)
        ax.tick_params(axis="y", colors=Colors.TEXT_SECONDARY, labelsize=8.5)
        ax.tick_params(axis="x", colors=Colors.TEXT_SECONDARY, length=0, pad=6)
        ax.set_ylabel(currency_code, color=Colors.TEXT_SECONDARY, fontsize=8.5)
        ax.set_ylim(bottom=0)

        legend = ax.legend(
            loc="upper left",
            frameon=False,
            fontsize=8.5,
            ncol=2,
        )
        for text in legend.get_texts():
            text.set_color(Colors.TEXT_SECONDARY)

        self._figure.tight_layout(pad=1.1)
        self._canvas.draw_idle()


class InventoryHealthBar(QFrame):
    """Segmented flat bar visualizing Healthy / Low Stock / Out of Stock SKUs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(10)
        self.setStyleSheet(
            f"background-color: {Colors.BG_INPUT}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 5px;"
        )
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._healthy = QFrame()
        self._healthy.setStyleSheet(f"background-color: {Colors.ACCENT_SAGE}; border-radius: 0px;")
        self._low = QFrame()
        self._low.setStyleSheet(f"background-color: {Colors.WARNING_AMBER}; border-radius: 0px;")
        self._out = QFrame()
        self._out.setStyleSheet(f"background-color: {Colors.CRITICAL_RED}; border-radius: 0px;")

        self._layout.addWidget(self._healthy)
        self._layout.addWidget(self._low)
        self._layout.addWidget(self._out)

    def set_counts(self, healthy: int, low: int, out: int) -> None:
        total = healthy + low + out
        if total <= 0:
            self._healthy.setVisible(False)
            self._low.setVisible(False)
            self._out.setVisible(False)
            return

        self._healthy.setVisible(healthy > 0)
        self._low.setVisible(low > 0)
        self._out.setVisible(out > 0)
        self._layout.setStretch(0, max(healthy, 0))
        self._layout.setStretch(1, max(low, 0))
        self._layout.setStretch(2, max(out, 0))


class DashboardView(QWidget):
    """Main retail overview showing live database metrics, alerts, and sales trends."""

    def __init__(
        self,
        dashboard_service: DashboardService,
        currency_code: str = "PKR",
        current_user=None,
    ) -> None:
        super().__init__()
        self._service = dashboard_service
        self._currency = currency_code
        self._user = current_user
        self._chart_days = 7
        self._search_query = ""
        self._last_snapshot: DashboardSnapshot | None = None

        self._build_ui()
        self._apply_role_visibility()
        self.refresh_data()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        scroll.setWidget(container)

        root = QVBoxLayout(container)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(16)

        # Sub-toolbar
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        overview_note = QLabel("Live store metrics computed from local inventory and sales records")
        overview_note.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        toolbar.addWidget(overview_note)
        toolbar.addStretch(1)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setProperty("variant", "secondary")
        self.refresh_btn.setIcon(get_icon("refresh", color=Colors.TEXT_MAIN, size=14))
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh_data)
        toolbar.addWidget(self.refresh_btn)
        root.addLayout(toolbar)

        # Row 1: 8 KPI Cards (4x2 grid)
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(14)

        self.kpi_products = KpiCard("Total Products", "inventory", Colors.ACCENT_SAGE)
        self.kpi_brands = KpiCard("Total Brands", "brands", Colors.ACCENT_SAGE)
        self.kpi_suppliers = KpiCard("Active Suppliers", "suppliers", Colors.ACCENT_SAGE)
        self.kpi_units = KpiCard("Units in Stock", "layers", Colors.ACCENT_SAGE)
        self.kpi_valuation = KpiCard("Inventory Valuation", "wallet", Colors.ACCENT_SAGE)
        self.kpi_purchases = KpiCard("Period Purchases", "purchases", Colors.ACCENT_SAGE)
        self.kpi_today_sales = KpiCard("Today's Sales", "sales", Colors.ACCENT_SAGE)
        self.kpi_today_profit = KpiCard("Today's Gross Profit", "trending_up", Colors.ACCENT_SAGE)

        kpi_grid.addWidget(self.kpi_products, 0, 0)
        kpi_grid.addWidget(self.kpi_brands, 0, 1)
        kpi_grid.addWidget(self.kpi_suppliers, 0, 2)
        kpi_grid.addWidget(self.kpi_units, 0, 3)
        kpi_grid.addWidget(self.kpi_valuation, 1, 0)
        kpi_grid.addWidget(self.kpi_purchases, 1, 1)
        kpi_grid.addWidget(self.kpi_today_sales, 1, 2)
        kpi_grid.addWidget(self.kpi_today_profit, 1, 3)
        root.addLayout(kpi_grid)

        # Row 1b: Today vs This Month Financial Pulse (using ReportRepository logic)
        fin_pulse_row = QHBoxLayout()
        fin_pulse_row.setSpacing(14)

        (
            self.today_card,
            self.today_net_sales_val,
            self.today_gross_profit_val,
            self.today_expenses_val,
            self.today_net_profit_val,
        ) = self._build_financial_pulse_card(
            "Today's Financial Summary",
            "Net sales, gross profit, operating expenses & net profit today",
        )
        (
            self.month_card,
            self.month_net_sales_val,
            self.month_gross_profit_val,
            self.month_expenses_val,
            self.month_net_profit_val,
        ) = self._build_financial_pulse_card(
            "This Month Financial Summary",
            "Month-to-date P&L totals (purchases excluded from expenses)",
        )
        fin_pulse_row.addWidget(self.today_card, stretch=1)
        fin_pulse_row.addWidget(self.month_card, stretch=1)
        root.addLayout(fin_pulse_row)

        # Row 2: Sales Performance Chart (2/3) + Inventory Health Overview (1/3)
        mid_row = QHBoxLayout()
        mid_row.setSpacing(14)

        self.chart_card = Card()
        chart_card = self.chart_card
        chart_layout = QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(18, 16, 18, 14)
        chart_layout.setSpacing(10)

        chart_hdr = QHBoxLayout()
        chart_title_col = QVBoxLayout()
        chart_title_col.setSpacing(2)
        c_title = QLabel("Sales Performance")
        c_title.setProperty("cardTitle", True)
        c_sub = QLabel("Daily retail revenue and gross profit")
        c_sub.setProperty("cardSubtitle", True)
        chart_title_col.addWidget(c_title)
        chart_title_col.addWidget(c_sub)
        chart_hdr.addLayout(chart_title_col)
        chart_hdr.addStretch(1)

        self._range_group = QButtonGroup(self)
        self.btn_7d = QPushButton("7 Days")
        self.btn_7d.setProperty("segment", True)
        self.btn_7d.setCheckable(True)
        self.btn_7d.setChecked(True)
        self.btn_30d = QPushButton("30 Days")
        self.btn_30d.setProperty("segment", True)
        self.btn_30d.setCheckable(True)
        self._range_group.addButton(self.btn_7d, 7)
        self._range_group.addButton(self.btn_30d, 30)
        self._range_group.idClicked.connect(self._on_chart_range_changed)
        chart_hdr.addWidget(self.btn_7d)
        chart_hdr.addWidget(self.btn_30d)
        chart_layout.addLayout(chart_hdr)

        self.sales_chart = SalesPerformanceChart()
        chart_layout.addWidget(self.sales_chart)
        mid_row.addWidget(chart_card, stretch=2)

        # Inventory Health Card
        health_card = Card()
        health_layout = QVBoxLayout(health_card)
        health_layout.setContentsMargins(18, 16, 18, 16)
        health_layout.setSpacing(14)

        h_title = QLabel("Inventory Health Overview")
        h_title.setProperty("cardTitle", True)
        h_sub = QLabel("Active SKU availability breakdown")
        h_sub.setProperty("cardSubtitle", True)
        health_layout.addWidget(h_title)
        health_layout.addWidget(h_sub)

        self.health_bar = InventoryHealthBar()
        health_layout.addWidget(self.health_bar)

        self.health_healthy_val = self._add_health_row(
            health_layout, "In Stock (Healthy)", Colors.ACCENT_SAGE
        )
        self.health_low_val = self._add_health_row(
            health_layout, "Low Stock Alert", Colors.WARNING_AMBER
        )
        self.health_out_val = self._add_health_row(
            health_layout, "Out of Stock", Colors.CRITICAL_RED
        )

        health_divider = QFrame()
        health_divider.setFixedHeight(1)
        health_divider.setStyleSheet(f"background-color: {Colors.BORDER_SUBTLE};")
        health_layout.addWidget(health_divider)

        self.health_summary_label = QLabel("No active products in catalog yet.")
        self.health_summary_label.setWordWrap(True)
        self.health_summary_label.setStyleSheet(
            f"font-size: 12px; color: {Colors.TEXT_SECONDARY};"
        )
        health_layout.addWidget(self.health_summary_label)
        health_layout.addStretch(1)

        mid_row.addWidget(health_card, stretch=1)
        root.addLayout(mid_row)

        # Row 3: 2x2 Operational Tables (Low-Stock, Recent Purchases, Top-Selling, Recent Sales)
        bottom_grid = QGridLayout()
        bottom_grid.setSpacing(14)

        self.low_stock_stack, self.low_stock_table, low_card = self._build_table_card(
            title="Low-Stock Products",
            subtitle="Active SKUs at or below threshold",
            headers=["SKU", "Product", "Qty", "Min", "Status"],
            empty_icon="alert_triangle",
            empty_title="No low-stock alerts",
            empty_msg="Products below their minimum threshold will appear here.",
        )
        bottom_grid.addWidget(low_card, 0, 0)

        self.recent_purch_stack, self.recent_purch_table, self.purch_card = self._build_table_card(
            title="Recent Purchases",
            subtitle="Latest supplier purchase orders and balances",
            headers=["PO #", "Supplier", "Status", "Total"],
            empty_icon="purchases",
            empty_title="No purchases yet",
            empty_msg="Supplier purchase drafts and receipts will appear here.",
        )
        bottom_grid.addWidget(self.purch_card, 0, 1)

        self.top_products_stack, self.top_products_table, top_card = self._build_table_card(
            title="Top-Selling Products",
            subtitle="Last 30 days by units sold",
            headers=["Product", "SKU", "Sold", "Revenue"],
            empty_icon="trending_up",
            empty_title="No top sellers yet",
            empty_msg="Best-selling items will rank here after checkout activity.",
        )
        bottom_grid.addWidget(top_card, 1, 0)

        self.recent_tx_stack, self.recent_tx_table, tx_card = self._build_table_card(
            title="Recent Transactions",
            subtitle="Latest POS checkout records (refund-adjusted)",
            headers=["Receipt ID", "Status", "Method", "Net Total"],
            empty_icon="sales",
            empty_title="No transactions yet",
            empty_msg="Completed retail sales will appear here in real time.",
        )
        bottom_grid.addWidget(tx_card, 1, 1)

        root.addLayout(bottom_grid)

    def set_current_user(self, user) -> None:
        self._user = user
        self._apply_role_visibility()

    def _apply_role_visibility(self) -> None:
        """Hide inventory valuation, supplier payables, expenses, and profits from unauthorized staff."""
        if self._user is None:
            return
        can_inv = self._user.has_permission("can_manage_inventory")
        can_purch = self._user.has_permission("can_manage_purchases") or self._user.has_permission(
            "can_manage_suppliers"
        )
        can_rep = self._user.has_permission("can_view_reports")
        can_exp = self._user.has_permission("can_manage_expenses")

        self.kpi_valuation.setVisible(can_inv or can_rep)
        self.kpi_suppliers.setVisible(can_purch)
        self.kpi_purchases.setVisible(can_purch)
        self.purch_card.setVisible(can_purch)
        self.kpi_today_profit.setVisible(can_rep)
        self.today_card.setVisible(can_rep or can_exp)
        self.month_card.setVisible(can_rep or can_exp)
        self.chart_card.setVisible(can_rep)

    def _build_financial_pulse_card(
        self, title: str, subtitle: str
    ) -> tuple[Card, QLabel, QLabel, QLabel, QLabel]:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        t_lbl = QLabel(title)
        t_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: 700; color: {Colors.TEXT_MAIN};"
        )
        s_lbl = QLabel(subtitle)
        s_lbl.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_MUTED};")
        layout.addWidget(t_lbl)
        layout.addWidget(s_lbl)

        cols = QHBoxLayout()
        cols.setSpacing(12)

        def _metric_box(caption: str) -> QLabel:
            box = QFrame()
            box.setStyleSheet(
                f"background-color: {Colors.BG_INPUT}; border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 6px;"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 8, 10, 8)
            bl.setSpacing(2)
            cap = QLabel(caption)
            cap.setStyleSheet(
                f"font-size: 10px; font-weight: 600; color: {Colors.TEXT_MUTED}; border: none; background: transparent;"
            )
            val = QLabel("PKR 0.00")
            val.setStyleSheet(
                f"font-size: 13px; font-weight: 700; color: {Colors.TEXT_MAIN}; border: none; background: transparent;"
            )
            bl.addWidget(cap)
            bl.addWidget(val)
            cols.addWidget(box, stretch=1)
            return val

        net_sales_lbl = _metric_box("Net Sales")
        gross_profit_lbl = _metric_box("Gross Profit")
        expenses_lbl = _metric_box("Expenses")
        net_profit_lbl = _metric_box("Net Profit")

        layout.addLayout(cols)
        return card, net_sales_lbl, gross_profit_lbl, expenses_lbl, net_profit_lbl

    def _update_financial_pulse(
        self,
        net_sales,
        gross_profit,
        expenses,
        net_profit,
        sales_lbl: QLabel,
        gp_lbl: QLabel,
        exp_lbl: QLabel,
        np_lbl: QLabel,
    ) -> None:
        sales_lbl.setText(format_currency(net_sales, self._currency))
        gp_lbl.setText(format_currency(gross_profit, self._currency))
        exp_lbl.setText(format_currency(expenses, self._currency))
        np_lbl.setText(format_currency(net_profit, self._currency))
        np_color = Colors.ACCENT_SAGE if net_profit >= 0 else Colors.CRITICAL_RED
        np_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {np_color}; border: none; background: transparent;"
        )

    def _add_health_row(self, parent_layout: QVBoxLayout, label: str, dot_color: str) -> QLabel:
        row = QHBoxLayout()
        row.setSpacing(8)

        dot = QFrame()
        dot.setFixedSize(9, 9)
        dot.setStyleSheet(f"background-color: {dot_color}; border-radius: 4px;")
        row.addWidget(dot)

        text_lbl = QLabel(label)
        text_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        row.addWidget(text_lbl)
        row.addStretch(1)

        val_lbl = QLabel("0")
        val_lbl.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        row.addWidget(val_lbl)

        parent_layout.addLayout(row)
        return val_lbl

    def _build_table_card(
        self,
        title: str,
        subtitle: str,
        headers: list[str],
        empty_icon: str,
        empty_title: str,
        empty_msg: str,
    ) -> tuple[QStackedLayout, QTableWidget, Card]:
        card = Card()
        card.setMinimumHeight(250)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        t_lbl = QLabel(title)
        t_lbl.setProperty("cardTitle", True)
        s_lbl = QLabel(subtitle)
        s_lbl.setProperty("cardSubtitle", True)
        layout.addWidget(t_lbl)
        layout.addWidget(s_lbl)

        stack_host = QWidget()
        stack = QStackedLayout(stack_host)
        stack.setContentsMargins(0, 0, 0, 0)

        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)

        empty = EmptyStateWidget(empty_icon, empty_title, empty_msg)
        stack.addWidget(table)
        stack.addWidget(empty)
        stack.setCurrentWidget(empty)

        layout.addWidget(stack_host, stretch=1)
        return stack, table, card

    def _on_chart_range_changed(self, days: int) -> None:
        self._chart_days = days
        self.refresh_data()

    def set_search_filter(self, query: str) -> None:
        """Filter dashboard tables when the header search bar is used on Dashboard."""
        self._search_query = query.strip().lower()
        if self._last_snapshot is not None:
            self._render_tables(self._last_snapshot)

    def refresh_data(self) -> None:
        snapshot = self._service.get_snapshot(chart_days=self._chart_days, user=self._user)
        self._last_snapshot = snapshot

        # KPI cards
        self.kpi_products.set_value(
            format_number(snapshot.total_products),
            "Active catalog SKUs" if snapshot.total_products else "No products added yet",
        )
        self.kpi_brands.set_value(
            format_number(snapshot.total_brands),
            "Active vape brands" if snapshot.total_brands else "No brands added yet",
        )
        self.kpi_suppliers.set_value(
            format_number(snapshot.total_suppliers),
            "Active wholesale suppliers"
            if snapshot.total_suppliers
            else "No suppliers added yet",
        )
        self.kpi_units.set_value(
            format_number(snapshot.total_units),
            f"{snapshot.low_stock_count + snapshot.out_of_stock_count} SKUs need attention"
            if (snapshot.low_stock_count + snapshot.out_of_stock_count) > 0
            else "All stock levels nominal",
            alert=(snapshot.low_stock_count + snapshot.out_of_stock_count) > 0,
        )
        self.kpi_valuation.set_value(
            format_currency(snapshot.inventory_valuation, self._currency),
            "Weighted average cost basis",
        )
        purch_sub = (
            f"{snapshot.period_purchase_count} order(s) ({self._chart_days}d) • "
            f"Due: {format_currency(snapshot.outstanding_payables, self._currency)}"
        )
        if snapshot.pending_draft_commitments > 0:
            purch_sub += f" • Drafts: {format_currency(snapshot.pending_draft_commitments, self._currency)}"
        self.kpi_purchases.set_value(
            format_currency(snapshot.period_purchase_value, self._currency),
            purch_sub,
            alert=snapshot.outstanding_payables > 0,
        )
        self.kpi_today_sales.set_value(
            format_currency(snapshot.today_sales, self._currency),
            f"{snapshot.today_total_transactions} transaction(s) today",
        )
        self.kpi_today_profit.set_value(
            format_currency(snapshot.today_gross_profit, self._currency),
            "Net revenue minus COGS",
        )

        self._update_financial_pulse(
            snapshot.today_sales,
            snapshot.today_gross_profit,
            snapshot.today_expenses,
            snapshot.today_net_profit,
            self.today_net_sales_val,
            self.today_gross_profit_val,
            self.today_expenses_val,
            self.today_net_profit_val,
        )
        self._update_financial_pulse(
            snapshot.month_sales,
            snapshot.month_gross_profit,
            snapshot.month_expenses,
            snapshot.month_net_profit,
            self.month_net_sales_val,
            self.month_gross_profit_val,
            self.month_expenses_val,
            self.month_net_profit_val,
        )

        # Chart
        self.sales_chart.update_series(snapshot.sales_series, self._currency)

        # Inventory health
        self.health_bar.set_counts(
            snapshot.healthy_stock_count,
            snapshot.low_stock_count,
            snapshot.out_of_stock_count,
        )
        self.health_healthy_val.setText(format_number(snapshot.healthy_stock_count))
        self.health_low_val.setText(format_number(snapshot.low_stock_count))
        self.health_out_val.setText(format_number(snapshot.out_of_stock_count))

        total_skus = (
            snapshot.healthy_stock_count
            + snapshot.low_stock_count
            + snapshot.out_of_stock_count
        )
        if total_skus == 0:
            self.health_summary_label.setText(
                "Catalog is currently empty. Add brands and products in Milestone 2 to track stock health."
            )
        else:
            healthy_pct = round((snapshot.healthy_stock_count / total_skus) * 100)
            self.health_summary_label.setText(
                f"{healthy_pct}% of {total_skus} active SKU(s) are stocked above minimum thresholds."
            )

        self._render_tables(snapshot)

    def _render_tables(self, snapshot: DashboardSnapshot) -> None:
        q = self._search_query

        # 1. Low-stock table
        low_items = [
            item
            for item in snapshot.low_stock_items
            if not q or q in item.name.lower() or q in item.sku.lower() or q in item.brand_name.lower()
        ]
        if not low_items:
            self.low_stock_stack.setCurrentIndex(1)
        else:
            self.low_stock_stack.setCurrentIndex(0)
            self.low_stock_table.setRowCount(len(low_items))
            for row_idx, item in enumerate(low_items):
                self.low_stock_table.setItem(row_idx, 0, QTableWidgetItem(item.sku))
                self.low_stock_table.setItem(row_idx, 1, QTableWidgetItem(item.name))
                self.low_stock_table.setItem(row_idx, 2, QTableWidgetItem(str(item.quantity)))
                self.low_stock_table.setItem(
                    row_idx, 3, QTableWidgetItem(str(item.min_stock_threshold))
                )
                status_label = QLabel("Out" if item.quantity == 0 else "Low")
                status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                status_label.setProperty("badge", "red" if item.quantity == 0 else "amber")
                self.low_stock_table.setCellWidget(row_idx, 4, status_label)

        # 2. Top-selling products
        top_items = [
            item
            for item in snapshot.top_selling_products
            if not q or q in item.name.lower() or q in item.sku.lower()
        ]
        if not top_items:
            self.top_products_stack.setCurrentIndex(1)
        else:
            self.top_products_stack.setCurrentIndex(0)
            self.top_products_table.setRowCount(len(top_items))
            for row_idx, item in enumerate(top_items):
                self.top_products_table.setItem(row_idx, 0, QTableWidgetItem(item.name))
                self.top_products_table.setItem(row_idx, 1, QTableWidgetItem(item.sku))
                self.top_products_table.setItem(row_idx, 2, QTableWidgetItem(str(item.units_sold)))
                self.top_products_table.setItem(
                    row_idx, 3, QTableWidgetItem(format_currency(item.revenue, self._currency))
                )

        # 4. Recent purchases
        purch_items = [
            po
            for po in snapshot.recent_purchases
            if not q or q in po.purchase_number.lower() or q in po.supplier_name.lower()
        ]
        if not purch_items:
            self.recent_purch_stack.setCurrentIndex(1)
        else:
            self.recent_purch_stack.setCurrentIndex(0)
            self.recent_purch_table.setRowCount(len(purch_items))
            for row_idx, po in enumerate(purch_items):
                self.recent_purch_table.setItem(row_idx, 0, QTableWidgetItem(po.purchase_number))
                self.recent_purch_table.setItem(row_idx, 1, QTableWidgetItem(po.supplier_name))
                tone = (
                    "sage"
                    if po.status == "received"
                    else ("red" if po.status == "cancelled" else "amber")
                )
                badge = QLabel(po.status.capitalize())
                badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                badge.setProperty("badge", tone)
                self.recent_purch_table.setCellWidget(row_idx, 2, badge)
                self.recent_purch_table.setItem(
                    row_idx, 3, QTableWidgetItem(format_currency(po.total_amount, self._currency))
                )

        # 3. Recent transactions
        recent_items = [
            tx
            for tx in snapshot.recent_transactions
            if not q or q in tx.transaction_id.lower() or q in tx.payment_method.lower()
        ]
        if not recent_items:
            self.recent_tx_stack.setCurrentIndex(1)
        else:
            self.recent_tx_stack.setCurrentIndex(0)
            self.recent_tx_table.setRowCount(len(recent_items))
            for row_idx, tx in enumerate(recent_items):
                self.recent_tx_table.setItem(row_idx, 0, QTableWidgetItem(tx.transaction_id))
                st_tone = (
                    "sage"
                    if tx.status == "completed"
                    else ("amber" if tx.status == "partially_refunded" else "red")
                )
                st_lbl = QLabel(
                    "Completed"
                    if tx.status == "completed"
                    else ("Partial" if tx.status == "partially_refunded" else "Refunded")
                )
                st_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                st_lbl.setProperty("badge", st_tone)
                self.recent_tx_table.setCellWidget(row_idx, 1, st_lbl)
                self.recent_tx_table.setItem(row_idx, 2, QTableWidgetItem(tx.payment_method))
                self.recent_tx_table.setItem(
                    row_idx, 3, QTableWidgetItem(format_currency(tx.total_amount, self._currency))
                )
