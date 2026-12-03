"""Modal dialogs for creating, editing, and inspecting suppliers."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from services.supplier_service import (
    SupplierInput,
    SupplierPurchaseRow,
    SupplierSummary,
)
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency


class SupplierFormDialog(QDialog):
    """Modal dialog for adding or editing a wholesale supplier."""

    def __init__(
        self,
        supplier: SupplierSummary | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._supplier = supplier
        self.setWindowTitle("Edit Supplier" if supplier else "Add New Supplier")
        self.setMinimumWidth(500)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        title = QLabel("Edit Supplier Details" if supplier else "Create Supplier")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(title)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)

        self.name_input = QLineEdit(supplier.name if supplier else "")
        self.name_input.setPlaceholderText("e.g. Northstar Wholesale Distributors")
        form.addRow("Supplier Name *", self.name_input)

        self.contact_input = QLineEdit(supplier.contact_person if supplier else "")
        self.contact_input.setPlaceholderText("Primary contact person")
        form.addRow("Contact Person", self.contact_input)

        self.phone_input = QLineEdit(supplier.phone if supplier else "")
        self.phone_input.setPlaceholderText("e.g. +92 300 1234567")
        form.addRow("Phone Number", self.phone_input)

        self.email_input = QLineEdit(supplier.email if supplier else "")
        self.email_input.setPlaceholderText("orders@supplier.com")
        form.addRow("Email Address", self.email_input)

        self.city_input = QLineEdit(supplier.city if supplier else "")
        self.city_input.setPlaceholderText("e.g. Lahore, Karachi, Islamabad")
        form.addRow("City", self.city_input)

        self.address_input = QLineEdit(supplier.address if supplier else "")
        self.address_input.setPlaceholderText("Warehouse or office street address")
        form.addRow("Business Address", self.address_input)

        self.notes_input = QTextEdit()
        self.notes_input.setPlaceholderText("Payment terms, lead times, or account notes")
        self.notes_input.setFixedHeight(76)
        if supplier:
            self.notes_input.setPlainText(supplier.notes)
        form.addRow("Notes", self.notes_input)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save Changes" if supplier else "Create Supplier")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _on_submit(self) -> None:
        if not self.name_input.text().strip():
            self.error_banner.show_error("Supplier name is required.")
            self.name_input.setFocus()
            return
        self.accept()

    def to_supplier_input(self) -> SupplierInput:
        return SupplierInput(
            name=self.name_input.text().strip(),
            contact_person=self.contact_input.text().strip(),
            phone=self.phone_input.text().strip(),
            email=self.email_input.text().strip(),
            address=self.address_input.text().strip(),
            city=self.city_input.text().strip(),
            notes=self.notes_input.toPlainText().strip(),
        )


class SupplierDetailDialog(QDialog):
    """Displays supplier contact details, financial balances, and purchase history."""

    def __init__(
        self,
        supplier: SupplierSummary,
        purchases: list[SupplierPurchaseRow],
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Supplier Details — {supplier.name}")
        self.resize(840, 560)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)

        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t_lbl = QLabel(supplier.name)
        t_lbl.setStyleSheet(f"font-size: 18px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        s_lbl = QLabel(
            f"Contact: {supplier.contact_person or '—'} • "
            f"Phone: {supplier.phone or '—'} • "
            f"City: {supplier.city or '—'}"
        )
        s_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        title_col.addWidget(t_lbl)
        title_col.addWidget(s_lbl)
        hdr.addLayout(title_col)
        hdr.addStretch(1)
        hdr.addWidget(
            make_badge(
                "Active" if supplier.is_active else "Archived",
                "sage" if supplier.is_active else "neutral",
            )
        )
        layout.addLayout(hdr)

        info_card = Card()
        grid = QGridLayout(info_card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        details = [
            ("Email", supplier.email or "—"),
            ("Address", supplier.address or "—"),
            ("Total Purchases", f"{supplier.purchase_count} order(s)"),
            ("Total Purchase Value", format_currency(supplier.total_purchase_value, currency_code)),
            ("Total Amount Paid", format_currency(supplier.total_paid, currency_code)),
            ("Outstanding Balance", format_currency(supplier.outstanding_balance, currency_code)),
            (
                "Pending Draft Commitments",
                format_currency(supplier.pending_commitments, currency_code),
            ),
            ("Notes", supplier.notes or "—"),
            ("Created Date", supplier.created_at.strftime("%d %b %Y")),
        ]
        for idx, (k, v) in enumerate(details):
            row = idx // 2
            col = (idx % 2) * 2
            kl = QLabel(k)
            kl.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
            vl = QLabel(v)
            vl.setWordWrap(True)
            vl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {Colors.TEXT_MAIN};")
            grid.addWidget(kl, row, col)
            grid.addWidget(vl, row, col + 1)
        layout.addWidget(info_card)

        hist_title = QLabel("Supplier Purchase History")
        hist_title.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(hist_title)

        if not purchases:
            layout.addWidget(
                EmptyStateWidget(
                    icon_name="purchases",
                    title="No purchases recorded yet",
                    message="Purchases placed with this supplier will appear here.",
                ),
                stretch=1,
            )
        else:
            table = QTableWidget(len(purchases), 7)
            table.setHorizontalHeaderLabels(
                [
                    "Purchase #",
                    "Date",
                    "Invoice #",
                    "Status",
                    "Payment",
                    "Total",
                    "Balance Due",
                ]
            )
            table.verticalHeader().setVisible(False)
            table.verticalHeader().setDefaultSectionSize(38)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setAlternatingRowColors(True)
            table.setShowGrid(False)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

            for idx, po in enumerate(purchases):
                table.setItem(idx, 0, QTableWidgetItem(po.purchase_number))
                table.setItem(idx, 1, QTableWidgetItem(po.purchase_date.strftime("%d %b %Y")))
                table.setItem(idx, 2, QTableWidgetItem(po.invoice_number or "—"))

                st_tone = (
                    "sage"
                    if po.status == "received"
                    else ("red" if po.status == "cancelled" else "amber")
                )
                table.setCellWidget(idx, 3, make_badge(po.status.capitalize(), st_tone))

                pay_tone = (
                    "sage"
                    if po.payment_status == "paid"
                    else ("amber" if po.payment_status == "partial" else "red")
                )
                table.setCellWidget(idx, 4, make_badge(po.payment_status.capitalize(), pay_tone))
                table.setItem(
                    idx, 5, QTableWidgetItem(format_currency(po.total_amount, currency_code))
                )
                table.setItem(
                    idx,
                    6,
                    QTableWidgetItem(format_currency(po.outstanding_balance, currency_code)),
                )

            layout.addWidget(table, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)
