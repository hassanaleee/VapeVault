"""Modal dialogs for inspecting sales, generating receipts, and processing refunds."""

from __future__ import annotations

import uuid
from decimal import Decimal

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.receipt_service import ReceiptService
from services.sales_service import (
    RefundInput,
    RefundItemInput,
    SaleDetail,
    SalesService,
)
from services.settings_service import ShopProfile
from ui.assets.icons import get_icon
from ui.components.cards import Card
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_datetime_short


class RefundDialog(QDialog):
    """Controlled item-level refund dialog validating quantities and resalable condition."""

    def __init__(
        self,
        *,
        sales_service: SalesService,
        sale: SaleDetail,
        payment_methods: list[str],
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = sales_service
        self._sale = sale
        self._currency = currency_code
        self.idempotency_key = str(uuid.uuid4())
        self._row_controls: list[tuple[int, QSpinBox, QCheckBox]] = []

        self.setWindowTitle(f"Process Refund — {sale.transaction_id}")
        self.resize(780, 520)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        hdr = QLabel(f"Refund / Return for {sale.transaction_id}")
        hdr.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(hdr)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        self.items_table = QTableWidget(0, 7)
        self.items_table.setHorizontalHeaderLabels(
            [
                "SKU",
                "Product",
                "Sold",
                "Already Refunded",
                "Refundable",
                "Return Qty",
                "Resalable Stock?",
            ]
        )
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.verticalHeader().setDefaultSectionSize(40)
        self.items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items_table.setAlternatingRowColors(True)
        self.items_table.setShowGrid(False)
        self.items_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        refundable_items = [it for it in sale.items if it.remaining_refundable > 0]
        self.items_table.setRowCount(len(refundable_items))
        for idx, it in enumerate(refundable_items):
            self.items_table.setItem(idx, 0, QTableWidgetItem(it.sku))
            self.items_table.setItem(idx, 1, QTableWidgetItem(it.product_name))
            self.items_table.setItem(idx, 2, QTableWidgetItem(str(it.quantity)))
            self.items_table.setItem(idx, 3, QTableWidgetItem(str(it.refunded_quantity)))
            self.items_table.setItem(idx, 4, QTableWidgetItem(str(it.remaining_refundable)))

            qty_spin = QSpinBox()
            qty_spin.setRange(0, it.remaining_refundable)
            qty_spin.setValue(0)
            qty_spin.valueChanged.connect(self._update_preview)
            self.items_table.setCellWidget(idx, 5, qty_spin)

            resale_box = QCheckBox("Resalable (Restock)")
            resale_box.setChecked(True)
            self.items_table.setCellWidget(idx, 6, resale_box)

            self._row_controls.append((it.id, qty_spin, resale_box))

        layout.addWidget(self.items_table, stretch=1)

        # Preview Card
        preview_card = Card()
        prev_row = QHBoxLayout(preview_card)
        prev_row.setContentsMargins(14, 10, 14, 10)
        self.refund_amt_lbl = QLabel(f"Refund Amount: {format_currency(0, currency_code)}")
        self.refund_amt_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {Colors.WARNING_AMBER};"
        )
        self.cogs_rev_lbl = QLabel(f"COGS Reversed: {format_currency(0, currency_code)}")
        self.cogs_rev_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        self.profit_rev_lbl = QLabel(f"Profit Reversed: {format_currency(0, currency_code)}")
        self.profit_rev_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        prev_row.addWidget(self.refund_amt_lbl)
        prev_row.addStretch(1)
        prev_row.addWidget(self.cogs_rev_lbl)
        prev_row.addSpacing(16)
        prev_row.addWidget(self.profit_rev_lbl)
        layout.addWidget(preview_card)

        form = QFormLayout()
        form.setSpacing(10)
        self.method_combo = QComboBox()
        self.method_combo.addItems(payment_methods or ["Cash"])
        m_idx = self.method_combo.findText(sale.payment_method)
        if m_idx >= 0:
            self.method_combo.setCurrentIndex(m_idx)
        form.addRow("Refund Method", self.method_combo)

        self.reason_input = QLineEdit()
        self.reason_input.setPlaceholderText("Required (e.g. Defective pod, Customer return)")
        form.addRow("Refund Reason *", self.reason_input)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        confirm_btn = QPushButton("Confirm Refund")
        confirm_btn.setProperty("variant", "danger")
        confirm_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(confirm_btn)
        layout.addLayout(btn_row)

    def _collect_items(self) -> list[RefundItemInput]:
        return [
            RefundItemInput(
                sale_item_id=si_id,
                quantity_returned=spin.value(),
                is_resalable=chk.isChecked(),
            )
            for si_id, spin, chk in self._row_controls
            if spin.value() > 0
        ]

    def _update_preview(self) -> None:
        items = self._collect_items()
        if not items:
            self.refund_amt_lbl.setText(f"Refund Amount: {format_currency(0, self._currency)}")
            self.cogs_rev_lbl.setText(f"COGS Reversed: {format_currency(0, self._currency)}")
            self.profit_rev_lbl.setText(f"Profit Reversed: {format_currency(0, self._currency)}")
            return
        try:
            prev = self._service.preview_refund(self._sale.id, items)
            self.refund_amt_lbl.setText(
                f"Refund Amount: {format_currency(prev['refund_amount'], self._currency)}"
            )
            self.cogs_rev_lbl.setText(
                f"COGS Reversed: {format_currency(prev['cogs_reversed'], self._currency)}"
            )
            self.profit_rev_lbl.setText(
                f"Profit Reversed: {format_currency(prev['gross_profit_reversed'], self._currency)}"
            )
        except ServiceError as exc:
            self.error_banner.show_error(str(exc))

    def _on_submit(self) -> None:
        if not self._collect_items():
            self.error_banner.show_error("Select at least one item quantity to refund.")
            return
        if not self.reason_input.text().strip():
            self.error_banner.show_error("Please provide a reason for this refund.")
            self.reason_input.setFocus()
            return
        if not confirm_action(
            self,
            "Confirm Refund",
            "Process this refund? A linked refund record will be created while preserving the original sale.",
            confirm_label="Process Refund",
        ):
            return
        self.accept()

    def to_refund_input(self) -> RefundInput:
        return RefundInput(
            sale_id=self._sale.id,
            reason=self.reason_input.text().strip(),
            refund_method=self.method_combo.currentText(),
            items=self._collect_items(),
            idempotency_key=self.idempotency_key,
        )


class SaleDetailDialog(QDialog):
    """Displays sale metadata, historical item snapshots, refund ledger, and receipt export."""

    def __init__(
        self,
        *,
        sales_service: SalesService,
        receipt_service: ReceiptService,
        shop_profile: ShopProfile,
        current_user: AuthenticatedUser,
        sale_id: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._sales_service = sales_service
        self._receipt_service = receipt_service
        self._shop = shop_profile
        self._user = current_user
        self._sale_id = sale_id
        self.changed = False

        self.setWindowTitle("Sale Transaction Details")
        self.resize(920, 680)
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

        self.badge_slot = QHBoxLayout()
        hdr.addLayout(self.badge_slot)

        a4_btn = QPushButton(" A4 PDF")
        a4_btn.setProperty("variant", "secondary")
        a4_btn.setIcon(get_icon("printer", color=Colors.TEXT_MAIN, size=14))
        a4_btn.clicked.connect(lambda: self._generate_receipt("A4"))
        hdr.addWidget(a4_btn)

        compact_btn = QPushButton("80mm PDF")
        compact_btn.setProperty("variant", "secondary")
        compact_btn.clicked.connect(lambda: self._generate_receipt("80mm"))
        hdr.addWidget(compact_btn)

        save_btn = QPushButton("Save As...")
        save_btn.setProperty("variant", "secondary")
        save_btn.clicked.connect(self._save_receipt_as)
        hdr.addWidget(save_btn)

        self.refund_btn = QPushButton(" Process Refund")
        self.refund_btn.setProperty("variant", "danger")
        self.refund_btn.setIcon(get_icon("rotate_ccw", color=Colors.CRITICAL_RED, size=14))
        self.refund_btn.clicked.connect(self._open_refund)
        hdr.addWidget(self.refund_btn)

        layout.addLayout(hdr)

        info_card = Card()
        self._info_grid = QGridLayout(info_card)
        self._info_grid.setContentsMargins(16, 12, 16, 12)
        self._info_grid.setHorizontalSpacing(18)
        self._info_grid.setVerticalSpacing(6)
        layout.addWidget(info_card)

        items_lbl = QLabel("Original Sale Line Items (Historical Snapshots)")
        items_lbl.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(items_lbl)

        self.items_table = QTableWidget(0, 8)
        self.items_table.setHorizontalHeaderLabels(
            [
                "SKU",
                "Product",
                "Sold",
                "Refunded",
                "Unit Price",
                "Discount",
                "Line Total",
                "Hist. Cost",
            ]
        )
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.verticalHeader().setDefaultSectionSize(36)
        self.items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items_table.setAlternatingRowColors(True)
        self.items_table.setShowGrid(False)
        self.items_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.items_table, stretch=1)

        rf_lbl = QLabel("Linked Refunds & Returns")
        rf_lbl.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(rf_lbl)

        self.refunds_table = QTableWidget(0, 7)
        self.refunds_table.setHorizontalHeaderLabels(
            [
                "Refund #",
                "Date & Time",
                "Method",
                "Reason",
                "Refunded Amt",
                "COGS Reversed",
                "Processed By",
            ]
        )
        self.refunds_table.verticalHeader().setVisible(False)
        self.refunds_table.verticalHeader().setDefaultSectionSize(36)
        self.refunds_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.refunds_table.setAlternatingRowColors(True)
        self.refunds_table.setShowGrid(False)
        self.refunds_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.refunds_table.setMaximumHeight(165)
        layout.addWidget(self.refunds_table)

        footer = QHBoxLayout()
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
        d = self._sales_service.get_sale_detail(self._sale_id, user=self._user)
        self._detail = d
        cur = self._shop.currency_code
        can_view_cost_profit = (
            self._user.has_permission("can_view_reports")
            or self._user.has_permission("can_manage_inventory")
        )
        self.items_table.setColumnHidden(7, not can_view_cost_profit)
        self.refunds_table.setColumnHidden(5, not can_view_cost_profit)

        self.title_label.setText(d.transaction_id)
        self.subtitle_label.setText(
            f"Date: {format_datetime_short(d.created_at)} • "
            f"Cashier: {d.cashier_name} • Payment: {d.payment_method}"
        )

        self._clear_layout(self.badge_slot)
        tone = (
            "sage"
            if d.status == "completed"
            else ("amber" if d.status == "partially_refunded" else "red")
        )
        label = (
            "Completed"
            if d.status == "completed"
            else ("Partially Refunded" if d.status == "partially_refunded" else "Refunded")
        )
        self.badge_slot.addWidget(make_badge(label, tone))

        has_refundable = any(it.remaining_refundable > 0 for it in d.items)
        self.refund_btn.setEnabled(self._user.has_permission("can_refund") and has_refundable)

        self._clear_layout(self._info_grid)
        age_str = (
            f"Confirmed ({d.age_threshold_snapshot}+) by {d.age_verified_by_name}"
            if d.age_verified
            else "Not Required / Unverified"
        )
        pairs = [
            ("Subtotal", format_currency(d.subtotal, cur)),
            ("Discount", format_currency(d.discount_amount, cur)),
            ("Original Total", format_currency(d.total_amount, cur)),
        ]
        if can_view_cost_profit:
            pairs.extend(
                [
                    ("Original COGS", format_currency(d.total_cost, cur)),
                    ("Original Gross Profit", format_currency(d.gross_profit, cur)),
                ]
            )
        pairs.append(("Retained Revenue", format_currency(d.retained_revenue, cur)))
        if can_view_cost_profit:
            pairs.append(
                ("Retained Gross Profit", format_currency(d.retained_gross_profit, cur))
            )
        pairs.extend(
            [
                ("Tendered / Change", f"{format_currency(d.amount_tendered, cur)} / {format_currency(d.change_due, cur)}"),
                ("Age Verification", age_str),
                ("Customer", f"{d.customer_name or '—'} ({d.customer_phone or '—'})"),
                ("Payment Ref", d.payment_reference or "—"),
            ]
        )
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
            self.items_table.setItem(idx, 3, QTableWidgetItem(str(it.refunded_quantity)))
            self.items_table.setItem(
                idx, 4, QTableWidgetItem(format_currency(it.unit_selling_price, cur))
            )
            self.items_table.setItem(
                idx, 5, QTableWidgetItem(format_currency(it.discount_amount, cur))
            )
            self.items_table.setItem(
                idx, 6, QTableWidgetItem(format_currency(it.line_total, cur))
            )
            self.items_table.setItem(
                idx,
                7,
                QTableWidgetItem(
                    format_currency(it.unit_cost_snapshot, cur)
                    if can_view_cost_profit
                    else "Restricted"
                ),
            )

        self.refunds_table.setRowCount(len(d.refunds))
        for idx, rf in enumerate(d.refunds):
            self.refunds_table.setItem(idx, 0, QTableWidgetItem(rf.refund_number))
            self.refunds_table.setItem(
                idx, 1, QTableWidgetItem(format_datetime_short(rf.created_at))
            )
            self.refunds_table.setItem(idx, 2, QTableWidgetItem(rf.refund_method))
            self.refunds_table.setItem(idx, 3, QTableWidgetItem(rf.reason))
            self.refunds_table.setItem(
                idx, 4, QTableWidgetItem(format_currency(rf.total_refund_amount, cur))
            )
            self.refunds_table.setItem(
                idx,
                5,
                QTableWidgetItem(
                    format_currency(rf.total_cogs_reversed, cur)
                    if can_view_cost_profit
                    else "Restricted"
                ),
            )
            self.refunds_table.setItem(idx, 6, QTableWidgetItem(rf.processed_by_name))

    def _generate_receipt(self, fmt: str) -> None:
        path = self._receipt_service.generate_receipt_pdf(
            self._detail, self._shop, page_format=fmt
        )
        self.banner.show_success(f"PDF Receipt generated: {path}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _save_receipt_as(self) -> None:
        default_dir = self._shop.resolved_receipt_dir()
        suggested = str(default_dir / f"Receipt_{self._detail.transaction_id}.pdf")
        chosen, _ = QFileDialog.getSaveFileName(
            self, "Save PDF Receipt", suggested, "PDF Files (*.pdf)"
        )
        if not chosen:
            return
        path = self._receipt_service.generate_receipt_pdf(
            self._detail, self._shop, explicit_path=chosen
        )
        self.banner.show_success(f"PDF Receipt saved: {path}")

    def _open_refund(self) -> None:
        dlg = RefundDialog(
            sales_service=self._sales_service,
            sale=self._detail,
            payment_methods=self._shop.payment_methods,
            currency_code=self._shop.currency_code,
            parent=self,
        )
        while dlg.exec() == RefundDialog.DialogCode.Accepted:
            try:
                self._sales_service.process_refund(self._user, dlg.to_refund_input())
                self.changed = True
                self.banner.show_success("Refund processed and linked to original transaction.")
                self._load_data()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))
