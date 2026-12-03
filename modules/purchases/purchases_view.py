"""Purchases management screen for creating drafts, receiving stock, and recording payments."""

from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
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

from modules.purchases.purchase_dialogs import (
    PurchaseDetailDialog,
    PurchaseFormDialog,
    SupplierPaymentDialog,
)
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.purchase_service import PurchaseListItem, PurchaseService
from services.supplier_service import SupplierService
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_number


class PurchasesView(QWidget):
    """Purchase order list, draft creation, receiving, and payment tracking screen."""

    data_changed = Signal()
    PAGE_SIZE = 25

    def __init__(
        self,
        *,
        purchase_service: PurchaseService,
        supplier_service: SupplierService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
    ) -> None:
        super().__init__()
        self._service = purchase_service
        self._supplier_service = supplier_service
        self._user = current_user
        self._currency = currency_code

        self._page = 1
        self._total_count = 0
        self._purchases: list[PurchaseListItem] = []

        self._build_ui()
        self.refresh_filters()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(12)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by PO #, invoice #, or supplier...")
        self.search_input.setMinimumWidth(230)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.search_input, stretch=1)

        self.supplier_filter = QComboBox()
        self.supplier_filter.setMinimumWidth(160)
        self.supplier_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.supplier_filter)

        self.status_filter = QComboBox()
        self.status_filter.addItem("All Statuses", "all")
        self.status_filter.addItem("Draft", "draft")
        self.status_filter.addItem("Received", "received")
        self.status_filter.addItem("Cancelled", "cancelled")
        self.status_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.status_filter)

        self.payment_filter = QComboBox()
        self.payment_filter.addItem("All Payments", "all")
        self.payment_filter.addItem("Unpaid", "unpaid")
        self.payment_filter.addItem("Partial", "partial")
        self.payment_filter.addItem("Paid", "paid")
        self.payment_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.payment_filter)

        self.add_btn = QPushButton(" New Purchase")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setEnabled(self._user.has_permission("can_manage_purchases"))
        self.add_btn.clicked.connect(self._open_create_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 12)
        card_layout.setSpacing(10)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            [
                "Purchase #",
                "Date",
                "Supplier",
                "Invoice #",
                "Units",
                "Grand Total",
                "Paid",
                "Outstanding",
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

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(9, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(9, 250)

        self.empty_state = EmptyStateWidget(
            icon_name="purchases",
            title="No purchase orders found",
            message="Create a purchase draft to order stock from a supplier, receive inventory, and track payables.",
        )

        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        card_layout.addWidget(stack_host, stretch=1)

        pager = QHBoxLayout()
        self.summary_label = QLabel("0 purchases")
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

    def refresh_filters(self) -> None:
        cur = self.supplier_filter.currentData()
        self.supplier_filter.blockSignals(True)
        self.supplier_filter.clear()
        self.supplier_filter.addItem("All Suppliers", None)
        for s in self._supplier_service.list_suppliers(status_filter="all", user=self._user):
            label = s.name if s.is_active else f"{s.name} (Archived)"
            self.supplier_filter.addItem(label, s.id)
        if cur is not None:
            idx = self.supplier_filter.findData(cur)
            if idx >= 0:
                self.supplier_filter.setCurrentIndex(idx)
        self.supplier_filter.blockSignals(False)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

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
        offset = (self._page - 1) * self.PAGE_SIZE
        result = self._service.list_purchases(
            search=self.search_input.text(),
            status_filter=self.status_filter.currentData() or "all",
            payment_filter=self.payment_filter.currentData() or "all",
            supplier_id=self.supplier_filter.currentData(),
            limit=self.PAGE_SIZE,
            offset=offset,
            user=self._user,
        )
        self._purchases = result.items
        self._total_count = result.total_count

        total_pages = max(1, math.ceil(self._total_count / self.PAGE_SIZE))
        self.summary_label.setText(f"{format_number(self._total_count)} purchase(s)")
        self.page_label.setText(f"Page {self._page} of {total_pages}")
        self.prev_btn.setEnabled(self._page > 1)
        self.next_btn.setEnabled(self._page < total_pages)

        if not self._purchases:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        self.table.setRowCount(len(self._purchases))
        can_manage = self._user.has_permission("can_manage_purchases")

        for row_idx, po in enumerate(self._purchases):
            self.table.setItem(row_idx, 0, QTableWidgetItem(po.purchase_number))
            self.table.setItem(row_idx, 1, QTableWidgetItem(po.purchase_date.strftime("%d %b %Y")))
            self.table.setItem(row_idx, 2, QTableWidgetItem(po.supplier_name))
            self.table.setItem(row_idx, 3, QTableWidgetItem(po.invoice_number or "—"))
            self.table.setItem(
                row_idx,
                4,
                QTableWidgetItem(f"{po.total_units} ({po.line_count}L)"),
            )
            self.table.setItem(
                row_idx, 5, QTableWidgetItem(format_currency(po.total_amount, self._currency))
            )
            self.table.setItem(
                row_idx, 6, QTableWidgetItem(format_currency(po.paid_amount, self._currency))
            )
            self.table.setItem(
                row_idx,
                7,
                QTableWidgetItem(format_currency(po.outstanding_balance, self._currency)),
            )

            st_tone = (
                "sage"
                if po.status == "received"
                else ("red" if po.status == "cancelled" else "amber")
            )
            self.table.setCellWidget(row_idx, 8, make_badge(po.status.capitalize(), st_tone))

            actions_widget = QWidget()
            act_layout = QHBoxLayout(actions_widget)
            act_layout.setContentsMargins(4, 2, 4, 2)
            act_layout.setSpacing(5)

            det_btn = QPushButton("Details")
            det_btn.setProperty("tableAction", True)
            det_btn.clicked.connect(lambda _c=False, p=po: self._open_detail_dialog(p.id))
            act_layout.addWidget(det_btn)

            if po.status == "draft":
                edit_btn = QPushButton("Edit")
                edit_btn.setProperty("tableAction", True)
                edit_btn.setEnabled(can_manage)
                edit_btn.clicked.connect(lambda _c=False, p=po: self._open_edit_dialog(p.id))
                act_layout.addWidget(edit_btn)

                recv_btn = QPushButton("Receive")
                recv_btn.setProperty("tableAction", True)
                recv_btn.setEnabled(can_manage)
                recv_btn.clicked.connect(lambda _c=False, p=po: self._receive_purchase(p))
                act_layout.addWidget(recv_btn)

            if po.status != "cancelled" and po.outstanding_balance > 0:
                pay_btn = QPushButton("Pay")
                pay_btn.setProperty("tableAction", True)
                pay_btn.setEnabled(can_manage)
                pay_btn.clicked.connect(lambda _c=False, p=po: self._open_payment_dialog(p))
                act_layout.addWidget(pay_btn)

            self.table.setCellWidget(row_idx, 9, actions_widget)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._purchases):
            self._open_detail_dialog(self._purchases[row].id)

    def _open_create_dialog(self) -> None:
        suppliers = self._supplier_service.list_active_choices(user=self._user)
        if not suppliers:
            self.banner.show_error(
                "Please add at least one active supplier in Suppliers before creating a purchase."
            )
            return
        products = self._service.list_product_choices(user=self._user)
        if not products:
            self.banner.show_error(
                "Please add at least one active product in Inventory before creating a purchase."
            )
            return

        dlg = PurchaseFormDialog(
            suppliers=suppliers,
            products=products,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == PurchaseFormDialog.DialogCode.Accepted:
            try:
                created = self._service.create_purchase_draft(
                    self._user, dlg.to_purchase_input()
                )
                if dlg.receive_immediately:
                    created = self._service.receive_purchase(self._user, created.id)
                    self.banner.show_success(
                        f"Purchase {created.purchase_number} created and received into stock."
                    )
                else:
                    self.banner.show_success(
                        f"Purchase draft {created.purchase_number} saved."
                    )
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, purchase_id: int) -> None:
        detail = self._service.get_purchase_detail(purchase_id, user=self._user)
        suppliers = self._supplier_service.list_active_choices(user=self._user)
        products = self._service.list_product_choices(user=self._user)

        dlg = PurchaseFormDialog(
            suppliers=suppliers,
            products=products,
            purchase=detail,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == PurchaseFormDialog.DialogCode.Accepted:
            try:
                updated = self._service.update_purchase_draft(
                    self._user, purchase_id, dlg.to_purchase_input()
                )
                self.banner.show_success(f"Purchase draft {updated.purchase_number} updated.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _receive_purchase(self, po: PurchaseListItem) -> None:
        if not confirm_action(
            self,
            "Confirm & Receive Purchase",
            (
                f"Receive {po.purchase_number} ({po.total_units} unit(s)) from {po.supplier_name}? "
                "Inventory quantities and weighted-average costs will be updated atomically."
            ),
            confirm_label="Receive Stock",
        ):
            return
        try:
            self._service.receive_purchase(self._user, po.id)
            self.banner.show_success(f"Purchase {po.purchase_number} received into inventory.")
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _open_payment_dialog(self, po: PurchaseListItem) -> None:
        dlg = SupplierPaymentDialog(
            purchase_number=po.purchase_number,
            supplier_name=po.supplier_name,
            total_amount=po.total_amount,
            paid_amount=po.paid_amount,
            outstanding_balance=po.outstanding_balance,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == SupplierPaymentDialog.DialogCode.Accepted:
            try:
                self._service.record_payment(self._user, po.id, **dlg.values())
                self.banner.show_success(f"Payment recorded for {po.purchase_number}.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_detail_dialog(self, purchase_id: int) -> None:
        dlg = PurchaseDetailDialog(
            purchase_service=self._service,
            current_user=self._user,
            purchase_id=purchase_id,
            currency_code=self._currency,
            parent=self,
        )
        dlg.exec()
        if dlg.changed:
            self.refresh_data()
            self.data_changed.emit()
