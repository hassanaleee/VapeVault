"""Sales History & Refunds screen with date-range, payment, and status filters."""

from __future__ import annotations

import math
from datetime import date

from PySide6.QtCore import QDate, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.sales.sale_dialogs import RefundDialog, SaleDetailDialog
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.receipt_service import ReceiptService
from services.sales_service import SaleListItem, SalesService
from services.settings_service import SettingsService, ShopProfile
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_datetime_short, format_number


class SalesHistoryView(QWidget):
    """Searchable, filterable historical sales ledger with receipt and refund actions."""

    data_changed = Signal()
    PAGE_SIZE = 25

    def __init__(
        self,
        *,
        sales_service: SalesService,
        settings_service: SettingsService,
        receipt_service: ReceiptService,
        current_user: AuthenticatedUser,
    ) -> None:
        super().__init__()
        self._service = sales_service
        self._settings_service = settings_service
        self._receipt_service = receipt_service
        self._user = current_user
        self._shop: ShopProfile = self._settings_service.get_shop_profile()

        self._page = 1
        self._total_count = 0
        self._sales: list[SaleListItem] = []

        self._build_ui()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search receipt #, customer, or cashier...")
        self.search_input.setMinimumWidth(210)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.search_input, stretch=1)

        self.date_filter_check = QCheckBox("Date Range:")
        self.date_filter_check.setChecked(False)
        self.date_filter_check.stateChanged.connect(self._on_date_toggle)
        toolbar.addWidget(self.date_filter_check)

        self.start_date_edit = QDateEdit(QDate.currentDate().addDays(-30))
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setDisplayFormat("dd MMM yy")
        self.start_date_edit.setEnabled(False)
        self.start_date_edit.dateChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.start_date_edit)

        self.end_date_edit = QDateEdit(QDate.currentDate())
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setDisplayFormat("dd MMM yy")
        self.end_date_edit.setEnabled(False)
        self.end_date_edit.dateChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.end_date_edit)

        self.method_filter = QComboBox()
        self.method_filter.addItem("All Methods", "all")
        for m in self._shop.payment_methods:
            self.method_filter.addItem(m, m)
        self.method_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.method_filter)

        self.status_filter = QComboBox()
        self.status_filter.addItem("All Statuses", "all")
        self.status_filter.addItem("Completed", "completed")
        self.status_filter.addItem("Partially Refunded", "partially_refunded")
        self.status_filter.addItem("Refunded", "refunded")
        self.status_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.status_filter)

        root.addLayout(toolbar)

        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 12)
        card_layout.setSpacing(10)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 12)
        self.table.setHorizontalHeaderLabels(
            [
                "Receipt #",
                "Date & Time",
                "Items",
                "Cashier",
                "Method",
                "Subtotal",
                "Discount",
                "Total",
                "COGS",
                "Gross Profit",
                "Status",
                "Actions",
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.doubleClicked.connect(self._on_row_double_clicked)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(11, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(11, 210)

        self.empty_state = EmptyStateWidget(
            icon_name="sales",
            title="No sales transactions found",
            message="Completed POS checkouts will appear here with receipt printing and refund options.",
        )

        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        card_layout.addWidget(stack_host, stretch=1)

        pager = QHBoxLayout()
        self.summary_label = QLabel("0 sales")
        self.summary_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        pager.addWidget(self.summary_label)
        pager.addStretch(1)

        self.prev_btn = QPushButton("Previous")
        self.prev_btn.setProperty("variant", "secondary")
        self.prev_btn.setIcon(get_icon("chevron_left", color=Colors.TEXT_MAIN, size=14))
        self.prev_btn.clicked.connect(self._prev_page)
        pager.addWidget(self.prev_btn)

        self.page_label = QLabel("Page 1 of 1")
        self.page_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY}; padding: 0 8px;")
        pager.addWidget(self.page_label)

        self.next_btn = QPushButton("Next")
        self.next_btn.setProperty("variant", "secondary")
        self.next_btn.setIcon(get_icon("chevron_right", color=Colors.TEXT_MAIN, size=14))
        self.next_btn.clicked.connect(self._next_page)
        pager.addWidget(self.next_btn)

        card_layout.addLayout(pager)
        root.addWidget(card, stretch=1)

    def refresh_settings(self) -> None:
        self._shop = self._settings_service.get_shop_profile()
        cur = self.method_filter.currentData()
        self.method_filter.blockSignals(True)
        self.method_filter.clear()
        self.method_filter.addItem("All Methods", "all")
        for m in self._shop.payment_methods:
            self.method_filter.addItem(m, m)
        idx = self.method_filter.findData(cur)
        if idx >= 0:
            self.method_filter.setCurrentIndex(idx)
        self.method_filter.blockSignals(False)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

    def _on_date_toggle(self) -> None:
        enabled = self.date_filter_check.isChecked()
        self.start_date_edit.setEnabled(enabled)
        self.end_date_edit.setEnabled(enabled)
        self._on_filter_changed()

    def _on_filter_changed(self) -> None:
        self._page = 1
        self.refresh_data()

    def _prev_page(self) -> None:
        if self._page > 1:
            self._page -= 1
            self.refresh_data()

    def _next_page(self) -> None:
        total_pages = max(1, math.ceil(self._total_count / self.PAGE_SIZE))
        if self._page < total_pages:
            self._page += 1
            self.refresh_data()

    def refresh_data(self) -> None:
        start_d: date | None = None
        end_d: date | None = None
        if self.date_filter_check.isChecked():
            qs = self.start_date_edit.date()
            qe = self.end_date_edit.date()
            start_d = date(qs.year(), qs.month(), qs.day())
            end_d = date(qe.year(), qe.month(), qe.day())

        offset = (self._page - 1) * self.PAGE_SIZE
        result = self._service.list_sales(
            search=self.search_input.text(),
            start_date=start_d,
            end_date=end_d,
            payment_method=self.method_filter.currentData() or "all",
            status_filter=self.status_filter.currentData() or "all",
            limit=self.PAGE_SIZE,
            offset=offset,
            user=self._user,
        )
        self._sales = result.items
        self._total_count = result.total_count

        total_pages = max(1, math.ceil(self._total_count / self.PAGE_SIZE))
        self.summary_label.setText(f"{format_number(self._total_count)} transaction(s)")
        self.page_label.setText(f"Page {self._page} of {total_pages}")
        self.prev_btn.setEnabled(self._page > 1)
        self.next_btn.setEnabled(self._page < total_pages)

        if not self._sales:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        self.table.setRowCount(len(self._sales))
        cur = self._shop.currency_code
        can_refund = self._user.has_permission("can_refund")
        can_view_cost_profit = (
            self._user.has_permission("can_view_reports")
            or self._user.has_permission("can_manage_inventory")
        )
        self.table.setColumnHidden(8, not can_view_cost_profit)
        self.table.setColumnHidden(9, not can_view_cost_profit)

        for idx, s in enumerate(self._sales):
            self.table.setItem(idx, 0, QTableWidgetItem(s.transaction_id))
            self.table.setItem(idx, 1, QTableWidgetItem(format_datetime_short(s.created_at)))
            self.table.setItem(idx, 2, QTableWidgetItem(f"{s.total_units} ({s.line_count}L)"))
            self.table.setItem(idx, 3, QTableWidgetItem(s.cashier_name))
            self.table.setItem(idx, 4, QTableWidgetItem(s.payment_method))
            self.table.setItem(idx, 5, QTableWidgetItem(format_currency(s.subtotal, cur)))
            self.table.setItem(idx, 6, QTableWidgetItem(format_currency(s.discount_amount, cur)))
            self.table.setItem(idx, 7, QTableWidgetItem(format_currency(s.total_amount, cur)))
            self.table.setItem(
                idx,
                8,
                QTableWidgetItem(
                    format_currency(s.total_cost, cur) if can_view_cost_profit else "Restricted"
                ),
            )
            self.table.setItem(
                idx,
                9,
                QTableWidgetItem(
                    format_currency(s.gross_profit, cur) if can_view_cost_profit else "Restricted"
                ),
            )

            tone = (
                "sage"
                if s.status == "completed"
                else ("amber" if s.status == "partially_refunded" else "red")
            )
            st_lbl = (
                "Completed"
                if s.status == "completed"
                else ("Partial" if s.status == "partially_refunded" else "Refunded")
            )
            self.table.setCellWidget(idx, 10, make_badge(st_lbl, tone))

            act_w = QWidget()
            act_l = QHBoxLayout(act_w)
            act_l.setContentsMargins(4, 2, 4, 2)
            act_l.setSpacing(5)

            det_btn = QPushButton("Details")
            det_btn.setProperty("tableAction", True)
            det_btn.clicked.connect(lambda _c=False, sid=s.id: self._open_detail_dialog(sid))
            act_l.addWidget(det_btn)

            pdf_btn = QPushButton("Receipt")
            pdf_btn.setProperty("tableAction", True)
            pdf_btn.clicked.connect(lambda _c=False, sid=s.id: self._print_receipt(sid))
            act_l.addWidget(pdf_btn)

            rf_btn = QPushButton("Refund")
            rf_btn.setProperty("tableAction", True)
            rf_btn.setEnabled(can_refund and s.status != "refunded")
            rf_btn.clicked.connect(lambda _c=False, sid=s.id: self._open_refund_dialog(sid))
            act_l.addWidget(rf_btn)

            self.table.setCellWidget(idx, 11, act_w)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._sales):
            self._open_detail_dialog(self._sales[row].id)

    def _open_detail_dialog(self, sale_id: int) -> None:
        dlg = SaleDetailDialog(
            sales_service=self._service,
            receipt_service=self._receipt_service,
            shop_profile=self._shop,
            current_user=self._user,
            sale_id=sale_id,
            parent=self,
        )
        dlg.exec()
        if dlg.changed:
            self.refresh_data()
            self.data_changed.emit()

    def _print_receipt(self, sale_id: int) -> None:
        detail = self._service.get_sale_detail(sale_id, user=self._user)
        path = self._receipt_service.generate_receipt_pdf(detail, self._shop)
        self.banner.show_success(f"Receipt generated: {path}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_refund_dialog(self, sale_id: int) -> None:
        detail = self._service.get_sale_detail(sale_id, user=self._user)
        dlg = RefundDialog(
            sales_service=self._service,
            sale=detail,
            payment_methods=self._shop.payment_methods,
            currency_code=self._shop.currency_code,
            parent=self,
        )
        while dlg.exec() == RefundDialog.DialogCode.Accepted:
            try:
                self._service.process_refund(self._user, dlg.to_refund_input())
                self.banner.show_success(f"Refund processed for {detail.transaction_id}.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))
