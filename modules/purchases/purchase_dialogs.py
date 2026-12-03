"""Modal dialogs for creating/editing purchase drafts, recording supplier payments, and receiving stock."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.purchase_service import (
    PurchaseDetail,
    PurchaseInput,
    PurchaseItemInput,
    PurchaseProductChoice,
    PurchaseService,
)
from services.supplier_service import SupplierChoice
from ui.assets.icons import get_icon
from ui.components.cards import Card
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_datetime_short


PAYMENT_METHODS = ["Cash", "Bank Transfer", "Card", "Cheque", "JazzCash / Easypaisa", "Other"]


class SupplierPaymentDialog(QDialog):
    """Modal for recording a partial or full supplier payment on a purchase."""

    def __init__(
        self,
        *,
        purchase_number: str,
        supplier_name: str,
        total_amount: Decimal,
        paid_amount: Decimal,
        outstanding_balance: Decimal,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._outstanding = outstanding_balance
        self._currency = currency_code
        self.idempotency_key = str(uuid.uuid4())

        self.setWindowTitle(f"Record Payment — {purchase_number}")
        self.setMinimumWidth(460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        title = QLabel(f"Supplier Payment: {purchase_number}")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        sub = QLabel(
            f"Supplier: {supplier_name} • "
            f"Total: {format_currency(total_amount, currency_code)} • "
            f"Paid: {format_currency(paid_amount, currency_code)} • "
            f"Due: {format_currency(outstanding_balance, currency_code)}"
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        layout.addWidget(title)
        layout.addWidget(sub)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)

        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd MMM yyyy")
        form.addRow("Payment Date *", self.date_edit)

        self.amount_spin = QDoubleSpinBox()
        self.amount_spin.setRange(0.01, max(0.01, float(outstanding_balance)))
        self.amount_spin.setDecimals(2)
        self.amount_spin.setPrefix(f"{currency_code} ")
        self.amount_spin.setValue(float(outstanding_balance))
        form.addRow("Payment Amount *", self.amount_spin)

        self.method_combo = QComboBox()
        self.method_combo.addItems(PAYMENT_METHODS)
        form.addRow("Payment Method", self.method_combo)

        self.ref_input = QLineEdit()
        self.ref_input.setPlaceholderText("Bank ref, cheque #, or receipt #")
        form.addRow("Reference #", self.ref_input)

        self.notes_input = QLineEdit()
        self.notes_input.setPlaceholderText("Optional payment note")
        form.addRow("Notes", self.notes_input)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Record Payment")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _on_submit(self) -> None:
        amt = Decimal(f"{self.amount_spin.value():.2f}")
        if amt <= Decimal("0.00"):
            self.error_banner.show_error("Payment amount must be greater than zero.")
            return
        if amt > self._outstanding:
            self.error_banner.show_error(
                f"Payment cannot exceed outstanding balance ({format_currency(self._outstanding, self._currency)})."
            )
            return
        self.accept()

    def values(self) -> dict:
        qd = self.date_edit.date()
        return {
            "amount": Decimal(f"{self.amount_spin.value():.2f}"),
            "payment_date": date(qd.year(), qd.month(), qd.day()),
            "payment_method": self.method_combo.currentText(),
            "reference_number": self.ref_input.text().strip(),
            "notes": self.notes_input.text().strip(),
            "idempotency_key": self.idempotency_key,
        }


class PurchaseFormDialog(QDialog):
    """Modal dialog for creating or editing a supplier purchase draft."""

    def __init__(
        self,
        *,
        suppliers: list[SupplierChoice],
        products: list[PurchaseProductChoice],
        purchase: PurchaseDetail | None = None,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._suppliers = suppliers
        self._products = products
        self._product_map = {p.id: p for p in products}
        self._purchase = purchase
        self._currency = currency_code
        self._is_edit = purchase is not None
        self.receive_immediately = False

        # Internal line state: list of dicts
        self._lines: list[dict] = []

        self.setWindowTitle(
            f"Edit Purchase Draft — {purchase.purchase_number}"
            if purchase
            else "Create Purchase Order"
        )
        self.resize(920, 680)
        self.setModal(True)

        self._build_ui()
        if purchase is not None:
            self._populate_draft(purchase)
        self._recalculate_totals()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        hdr = QLabel(
            f"Edit Draft {self._purchase.purchase_number}"
            if self._purchase
            else "New Supplier Purchase Order"
        )
        hdr.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        outer.addWidget(hdr)

        self.error_banner = FeedbackBanner()
        outer.addWidget(self.error_banner)

        # Top Metadata Grid
        meta_group = QGroupBox("Purchase Header")
        meta_grid = QGridLayout(meta_group)
        meta_grid.setSpacing(10)

        self.supplier_combo = QComboBox()
        for s in self._suppliers:
            self.supplier_combo.addItem(s.name, s.id)
        meta_grid.addWidget(QLabel("Supplier *"), 0, 0)
        meta_grid.addWidget(self.supplier_combo, 0, 1)

        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd MMM yyyy")
        meta_grid.addWidget(QLabel("Purchase Date *"), 0, 2)
        meta_grid.addWidget(self.date_edit, 0, 3)

        self.invoice_input = QLineEdit()
        self.invoice_input.setPlaceholderText("Supplier invoice # (optional)")
        meta_grid.addWidget(QLabel("Invoice Number"), 1, 0)
        meta_grid.addWidget(self.invoice_input, 1, 1)

        self.method_combo = QComboBox()
        self.method_combo.addItems(PAYMENT_METHODS)
        meta_grid.addWidget(QLabel("Payment Method"), 1, 2)
        meta_grid.addWidget(self.method_combo, 1, 3)

        self.notes_input = QLineEdit()
        self.notes_input.setPlaceholderText("Delivery notes or purchase remarks")
        meta_grid.addWidget(QLabel("Notes"), 2, 0)
        meta_grid.addWidget(self.notes_input, 2, 1, 1, 3)

        outer.addWidget(meta_group)

        # Add Line Item Row
        add_group = QGroupBox("Add Product Line")
        add_row = QHBoxLayout(add_group)
        add_row.setSpacing(8)

        self.product_combo = QComboBox()
        self.product_combo.setMinimumWidth(260)
        for p in self._products:
            label = f"{p.name} ({p.sku}) — Stock: {p.quantity}"
            self.product_combo.addItem(label, p.id)
        self.product_combo.currentIndexChanged.connect(self._on_product_selected)
        add_row.addWidget(self.product_combo, stretch=2)

        add_row.addWidget(QLabel("Qty:"))
        self.line_qty_spin = QSpinBox()
        self.line_qty_spin.setRange(1, 100_000)
        self.line_qty_spin.setValue(1)
        add_row.addWidget(self.line_qty_spin)

        add_row.addWidget(QLabel("Unit Cost:"))
        self.line_cost_spin = QDoubleSpinBox()
        self.line_cost_spin.setRange(0.0, 9_999_999.99)
        self.line_cost_spin.setDecimals(2)
        self.line_cost_spin.setPrefix(f"{self._currency} ")
        add_row.addWidget(self.line_cost_spin)

        add_row.addWidget(QLabel("Line Disc:"))
        self.line_disc_spin = QDoubleSpinBox()
        self.line_disc_spin.setRange(0.0, 9_999_999.99)
        self.line_disc_spin.setDecimals(2)
        self.line_disc_spin.setPrefix(f"{self._currency} ")
        add_row.addWidget(self.line_disc_spin)

        add_line_btn = QPushButton(" Add Item")
        add_line_btn.setProperty("variant", "secondary")
        add_line_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=14))
        add_line_btn.clicked.connect(self._add_line_item)
        add_row.addWidget(add_line_btn)

        outer.addWidget(add_group)

        # Items Table
        self.items_table = QTableWidget(0, 7)
        self.items_table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Qty", "Unit Cost", "Line Discount", "Line Total", "Remove"]
        )
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.verticalHeader().setDefaultSectionSize(38)
        self.items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items_table.setAlternatingRowColors(True)
        self.items_table.setShowGrid(False)
        hdr_view = self.items_table.horizontalHeader()
        hdr_view.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr_view.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.items_table.setColumnWidth(6, 90)
        outer.addWidget(self.items_table, stretch=1)

        # Bottom Totals & Payment
        totals_card = Card()
        tot_grid = QGridLayout(totals_card)
        tot_grid.setContentsMargins(16, 12, 16, 12)
        tot_grid.setHorizontalSpacing(16)
        tot_grid.setVerticalSpacing(8)

        self.discount_spin = QDoubleSpinBox()
        self.discount_spin.setRange(0.0, 9_999_999.99)
        self.discount_spin.setDecimals(2)
        self.discount_spin.setPrefix(f"{self._currency} ")
        self.discount_spin.valueChanged.connect(self._recalculate_totals)

        self.charges_spin = QDoubleSpinBox()
        self.charges_spin.setRange(0.0, 9_999_999.99)
        self.charges_spin.setDecimals(2)
        self.charges_spin.setPrefix(f"{self._currency} ")
        self.charges_spin.valueChanged.connect(self._recalculate_totals)

        self.initial_paid_spin = QDoubleSpinBox()
        self.initial_paid_spin.setRange(0.0, 9_999_999.99)
        self.initial_paid_spin.setDecimals(2)
        self.initial_paid_spin.setPrefix(f"{self._currency} ")
        self.initial_paid_spin.valueChanged.connect(self._recalculate_totals)

        self.pay_ref_input = QLineEdit()
        self.pay_ref_input.setPlaceholderText("Optional payment ref #")

        if self._is_edit:
            self.initial_paid_spin.setEnabled(False)
            self.pay_ref_input.setEnabled(False)
            self.initial_paid_spin.setToolTip(
                "Use 'Record Payment' on the purchase order to add payments."
            )

        self.subtotal_label = QLabel("PKR 0")
        self.grand_total_label = QLabel("PKR 0")
        self.grand_total_label.setStyleSheet(
            f"font-size: 15px; font-weight: 700; color: {Colors.ACCENT_SAGE};"
        )
        self.balance_label = QLabel("PKR 0")
        self.balance_label.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Colors.WARNING_AMBER};"
        )

        tot_grid.addWidget(QLabel("Order Discount:"), 0, 0)
        tot_grid.addWidget(self.discount_spin, 0, 1)
        tot_grid.addWidget(QLabel("Additional Charges:"), 0, 2)
        tot_grid.addWidget(self.charges_spin, 0, 3)

        tot_grid.addWidget(QLabel("Amount Paid Now:"), 1, 0)
        tot_grid.addWidget(self.initial_paid_spin, 1, 1)
        tot_grid.addWidget(QLabel("Payment Reference:"), 1, 2)
        tot_grid.addWidget(self.pay_ref_input, 1, 3)

        tot_grid.addWidget(QLabel("Subtotal:"), 0, 4)
        tot_grid.addWidget(self.subtotal_label, 0, 5)
        tot_grid.addWidget(QLabel("Grand Total:"), 1, 4)
        tot_grid.addWidget(self.grand_total_label, 1, 5)
        tot_grid.addWidget(QLabel("Outstanding:"), 2, 4)
        tot_grid.addWidget(self.balance_label, 2, 5)

        outer.addWidget(totals_card)

        # Action Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        draft_btn = QPushButton("Update Draft" if self._is_edit else "Save as Draft")
        draft_btn.setProperty("variant", "secondary")
        draft_btn.clicked.connect(lambda: self._on_submit(receive=False))
        btn_row.addWidget(draft_btn)

        if not self._is_edit:
            recv_btn = QPushButton("Save & Receive Stock")
            recv_btn.setProperty("variant", "primary")
            recv_btn.clicked.connect(lambda: self._on_submit(receive=True))
            btn_row.addWidget(recv_btn)

        outer.addLayout(btn_row)
        self._on_product_selected()

    def _on_product_selected(self) -> None:
        pid = self.product_combo.currentData()
        prod = self._product_map.get(pid)
        if prod is not None:
            self.line_cost_spin.setValue(float(prod.purchase_price))

    def _add_line_item(self) -> None:
        pid = self.product_combo.currentData()
        prod = self._product_map.get(pid)
        if prod is None:
            self.error_banner.show_error("Please select a product to add.")
            return
        qty = self.line_qty_spin.value()
        cost = Decimal(f"{self.line_cost_spin.value():.2f}")
        disc = Decimal(f"{self.line_disc_spin.value():.2f}")
        gross = qty * cost
        if disc > gross:
            self.error_banner.show_error("Line discount cannot exceed line gross total.")
            return

        self._lines.append(
            {
                "product_id": prod.id,
                "sku": prod.sku,
                "name": prod.name,
                "quantity": qty,
                "unit_cost": cost,
                "line_discount": disc,
                "line_total": gross - disc,
            }
        )
        self.line_disc_spin.setValue(0.0)
        self.error_banner.hide()
        self._render_lines()
        self._recalculate_totals()

    def _remove_line(self, index: int) -> None:
        if 0 <= index < len(self._lines):
            self._lines.pop(index)
            self._render_lines()
            self._recalculate_totals()

    def _render_lines(self) -> None:
        self.items_table.setRowCount(len(self._lines))
        for idx, line in enumerate(self._lines):
            self.items_table.setItem(idx, 0, QTableWidgetItem(line["sku"]))
            self.items_table.setItem(idx, 1, QTableWidgetItem(line["name"]))
            self.items_table.setItem(idx, 2, QTableWidgetItem(str(line["quantity"])))
            self.items_table.setItem(
                idx, 3, QTableWidgetItem(format_currency(line["unit_cost"], self._currency))
            )
            self.items_table.setItem(
                idx, 4, QTableWidgetItem(format_currency(line["line_discount"], self._currency))
            )
            self.items_table.setItem(
                idx, 5, QTableWidgetItem(format_currency(line["line_total"], self._currency))
            )
            rm_btn = QPushButton("Remove")
            rm_btn.setProperty("tableAction", True)
            rm_btn.clicked.connect(lambda _c=False, i=idx: self._remove_line(i))
            self.items_table.setCellWidget(idx, 6, rm_btn)

    def _recalculate_totals(self) -> None:
        subtotal = sum((l["line_total"] for l in self._lines), Decimal("0.00"))
        discount = Decimal(f"{self.discount_spin.value():.2f}")
        charges = Decimal(f"{self.charges_spin.value():.2f}")
        grand = subtotal - discount + charges
        paid = Decimal(f"{self.initial_paid_spin.value():.2f}")
        bal = grand - paid

        self.subtotal_label.setText(format_currency(subtotal, self._currency))
        self.grand_total_label.setText(format_currency(max(Decimal("0.00"), grand), self._currency))
        self.balance_label.setText(format_currency(max(Decimal("0.00"), bal), self._currency))

    def _populate_draft(self, p: PurchaseDetail) -> None:
        s_idx = self.supplier_combo.findData(p.supplier_id)
        if s_idx >= 0:
            self.supplier_combo.setCurrentIndex(s_idx)
        self.date_edit.setDate(QDate(p.purchase_date.year, p.purchase_date.month, p.purchase_date.day))
        self.invoice_input.setText(p.invoice_number)
        m_idx = self.method_combo.findText(p.payment_method)
        if m_idx >= 0:
            self.method_combo.setCurrentIndex(m_idx)
        self.notes_input.setText(p.notes)
        self.discount_spin.setValue(float(p.discount_amount))
        self.charges_spin.setValue(float(p.additional_charges))
        self.initial_paid_spin.setValue(float(p.paid_amount))

        self._lines = [
            {
                "product_id": it.product_id,
                "sku": it.sku,
                "name": it.product_name,
                "quantity": it.quantity,
                "unit_cost": it.unit_cost,
                "line_discount": it.line_discount,
                "line_total": it.line_total,
            }
            for it in p.items
        ]
        self._render_lines()

    def _on_submit(self, *, receive: bool) -> None:
        if self.supplier_combo.currentData() is None:
            self.error_banner.show_error("Please select an active supplier.")
            return
        if not self._lines:
            self.error_banner.show_error("Please add at least one product line item.")
            return

        subtotal = sum((l["line_total"] for l in self._lines), Decimal("0.00"))
        discount = Decimal(f"{self.discount_spin.value():.2f}")
        charges = Decimal(f"{self.charges_spin.value():.2f}")
        if discount > subtotal:
            self.error_banner.show_error("Order discount cannot exceed subtotal.")
            return
        grand = subtotal - discount + charges
        paid = Decimal(f"{self.initial_paid_spin.value():.2f}")
        if paid > grand:
            self.error_banner.show_error("Payment cannot exceed grand total.")
            return

        if receive:
            if not confirm_action(
                self,
                "Confirm & Receive Stock",
                "Receiving this purchase will immediately increase inventory quantities and recalculate weighted-average costs. Proceed?",
                confirm_label="Receive Stock",
            ):
                return

        self.receive_immediately = receive
        self.accept()

    def to_purchase_input(self) -> PurchaseInput:
        qd = self.date_edit.date()
        return PurchaseInput(
            supplier_id=int(self.supplier_combo.currentData()),
            purchase_date=date(qd.year(), qd.month(), qd.day()),
            invoice_number=self.invoice_input.text().strip(),
            discount_amount=Decimal(f"{self.discount_spin.value():.2f}"),
            additional_charges=Decimal(f"{self.charges_spin.value():.2f}"),
            payment_method=self.method_combo.currentText(),
            initial_paid_amount=Decimal(f"{self.initial_paid_spin.value():.2f}"),
            payment_reference=self.pay_ref_input.text().strip(),
            notes=self.notes_input.text().strip(),
            items=[
                PurchaseItemInput(
                    product_id=l["product_id"],
                    quantity=l["quantity"],
                    unit_cost=l["unit_cost"],
                    line_discount=l["line_discount"],
                )
                for l in self._lines
            ],
        )


class PurchaseDetailDialog(QDialog):
    """Displays complete purchase details, items, payment ledger, and receiving actions."""

    def __init__(
        self,
        *,
        purchase_service: PurchaseService,
        current_user: AuthenticatedUser,
        purchase_id: int,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = purchase_service
        self._user = current_user
        self._purchase_id = purchase_id
        self._currency = currency_code
        self.changed = False

        self.setWindowTitle("Purchase Order Details")
        self.resize(900, 650)
        self.setModal(True)

        self._build_ui()
        self._load_data()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        self.banner = FeedbackBanner()
        layout.addWidget(self.banner)

        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.title_label = QLabel("")
        self.title_label.setStyleSheet(
            f"font-size: 18px; font-weight: 600; color: {Colors.TEXT_MAIN};"
        )
        self.subtitle_label = QLabel("")
        self.subtitle_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)
        hdr.addLayout(title_col)
        hdr.addStretch(1)

        self.badge_row = QHBoxLayout()
        self.badge_row.setSpacing(8)
        hdr.addLayout(self.badge_row)

        self.pay_btn = QPushButton(" Record Payment")
        self.pay_btn.setProperty("variant", "secondary")
        self.pay_btn.setIcon(get_icon("wallet", color=Colors.TEXT_MAIN, size=14))
        self.pay_btn.clicked.connect(self._open_payment)
        hdr.addWidget(self.pay_btn)

        self.receive_btn = QPushButton(" Confirm & Receive Stock")
        self.receive_btn.setProperty("variant", "primary")
        self.receive_btn.setIcon(get_icon("check", color=Colors.TEXT_MAIN, size=14))
        self.receive_btn.clicked.connect(self._receive_stock)
        hdr.addWidget(self.receive_btn)

        layout.addLayout(hdr)

        info_card = Card()
        self._info_grid = QGridLayout(info_card)
        self._info_grid.setContentsMargins(16, 12, 16, 12)
        self._info_grid.setHorizontalSpacing(18)
        self._info_grid.setVerticalSpacing(6)
        layout.addWidget(info_card)

        items_lbl = QLabel("Purchase Line Items")
        items_lbl.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(items_lbl)

        self.items_table = QTableWidget(0, 6)
        self.items_table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Qty", "Unit Cost", "Line Discount", "Line Total"]
        )
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.verticalHeader().setDefaultSectionSize(36)
        self.items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items_table.setAlternatingRowColors(True)
        self.items_table.setShowGrid(False)
        self.items_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.items_table, stretch=1)

        pay_lbl = QLabel("Supplier Payment History")
        pay_lbl.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(pay_lbl)

        self.payments_table = QTableWidget(0, 6)
        self.payments_table.setHorizontalHeaderLabels(
            ["Date", "Method", "Reference", "Amount", "Notes", "Recorded By"]
        )
        self.payments_table.verticalHeader().setVisible(False)
        self.payments_table.verticalHeader().setDefaultSectionSize(36)
        self.payments_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.payments_table.setAlternatingRowColors(True)
        self.payments_table.setShowGrid(False)
        self.payments_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.payments_table.setMaximumHeight(170)
        layout.addWidget(self.payments_table)

        footer = QHBoxLayout()
        self.cancel_draft_btn = QPushButton("Cancel Draft")
        self.cancel_draft_btn.setProperty("variant", "danger")
        self.cancel_draft_btn.clicked.connect(self._cancel_draft)
        footer.addWidget(self.cancel_draft_btn)
        footer.addStretch(1)

        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _load_data(self) -> None:
        d = self._service.get_purchase_detail(self._purchase_id, user=self._user)
        self._detail = d

        self.title_label.setText(d.purchase_number)
        self.subtitle_label.setText(
            f"Supplier: {d.supplier_name} • Date: {d.purchase_date.strftime('%d %b %Y')} • "
            f"Invoice: {d.invoice_number or '—'}"
        )

        self._clear_layout(self.badge_row)
        st_tone = (
            "sage"
            if d.status == "received"
            else ("red" if d.status == "cancelled" else "amber")
        )
        self.badge_row.addWidget(make_badge(d.status.capitalize(), st_tone))
        pay_tone = (
            "sage"
            if d.payment_status == "paid"
            else ("amber" if d.payment_status == "partial" else "red")
        )
        self.badge_row.addWidget(make_badge(d.payment_status.capitalize(), pay_tone))

        can_manage = self._user.has_permission("can_manage_purchases")
        self.receive_btn.setEnabled(can_manage and d.status == "draft")
        self.pay_btn.setEnabled(
            can_manage and d.status != "cancelled" and d.outstanding_balance > Decimal("0.00")
        )
        self.cancel_draft_btn.setVisible(
            can_manage and d.status == "draft" and d.paid_amount == Decimal("0.00")
        )

        self._clear_layout(self._info_grid)
        pairs = [
            ("Subtotal", format_currency(d.subtotal, self._currency)),
            ("Discount", format_currency(d.discount_amount, self._currency)),
            ("Additional Charges", format_currency(d.additional_charges, self._currency)),
            ("Grand Total", format_currency(d.total_amount, self._currency)),
            ("Amount Paid", format_currency(d.paid_amount, self._currency)),
            ("Outstanding Balance", format_currency(d.outstanding_balance, self._currency)),
            ("Created By", d.created_by_name),
            (
                "Received By",
                f"{d.received_by_name} ({format_datetime_short(d.received_at)})"
                if d.received_at
                else "Pending Receipt",
            ),
            ("Notes", d.notes or "—"),
        ]
        for idx, (k, v) in enumerate(pairs):
            row = idx // 3
            col = (idx % 3) * 2
            kl = QLabel(k)
            kl.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
            vl = QLabel(v)
            vl.setWordWrap(True)
            vl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {Colors.TEXT_MAIN};")
            self._info_grid.addWidget(kl, row, col)
            self._info_grid.addWidget(vl, row, col + 1)

        self.items_table.setRowCount(len(d.items))
        for idx, it in enumerate(d.items):
            self.items_table.setItem(idx, 0, QTableWidgetItem(it.sku))
            self.items_table.setItem(idx, 1, QTableWidgetItem(it.product_name))
            self.items_table.setItem(idx, 2, QTableWidgetItem(str(it.quantity)))
            self.items_table.setItem(
                idx, 3, QTableWidgetItem(format_currency(it.unit_cost, self._currency))
            )
            self.items_table.setItem(
                idx, 4, QTableWidgetItem(format_currency(it.line_discount, self._currency))
            )
            self.items_table.setItem(
                idx, 5, QTableWidgetItem(format_currency(it.line_total, self._currency))
            )

        self.payments_table.setRowCount(len(d.payments))
        for idx, pay in enumerate(d.payments):
            self.payments_table.setItem(
                idx, 0, QTableWidgetItem(pay.payment_date.strftime("%d %b %Y"))
            )
            self.payments_table.setItem(idx, 1, QTableWidgetItem(pay.payment_method))
            self.payments_table.setItem(idx, 2, QTableWidgetItem(pay.reference_number or "—"))
            self.payments_table.setItem(
                idx, 3, QTableWidgetItem(format_currency(pay.amount, self._currency))
            )
            self.payments_table.setItem(idx, 4, QTableWidgetItem(pay.notes or "—"))
            self.payments_table.setItem(idx, 5, QTableWidgetItem(pay.created_by_name))

    def _receive_stock(self) -> None:
        if not confirm_action(
            self,
            "Confirm & Receive Purchase",
            (
                f"Receive all items on {self._detail.purchase_number}? "
                "This updates stock quantities, weighted-average costs, and stock movement history."
            ),
            confirm_label="Receive Stock",
        ):
            return
        try:
            self._service.receive_purchase(self._user, self._purchase_id)
            self.changed = True
            self.banner.show_success("Stock received and weighted-average costs updated.")
            self._load_data()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _open_payment(self) -> None:
        dlg = SupplierPaymentDialog(
            purchase_number=self._detail.purchase_number,
            supplier_name=self._detail.supplier_name,
            total_amount=self._detail.total_amount,
            paid_amount=self._detail.paid_amount,
            outstanding_balance=self._detail.outstanding_balance,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == SupplierPaymentDialog.DialogCode.Accepted:
            try:
                self._service.record_payment(self._user, self._purchase_id, **dlg.values())
                self.changed = True
                self.banner.show_success("Supplier payment recorded.")
                self._load_data()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _cancel_draft(self) -> None:
        if not confirm_action(
            self,
            "Cancel Purchase Draft",
            f"Cancel draft {self._detail.purchase_number}? This action cannot be undone.",
            confirm_label="Cancel Draft",
        ):
            return
        try:
            self._service.cancel_purchase_draft(self._user, self._purchase_id)
            self.changed = True
            self.banner.show_success("Purchase draft cancelled.")
            self._load_data()
        except ServiceError as exc:
            self.banner.show_error(str(exc))
