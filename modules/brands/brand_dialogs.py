"""Dialogs for creating, editing, and inspecting brands."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFormLayout,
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

from services.brand_service import BrandProductRow, BrandSummary
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency


class BrandFormDialog(QDialog):
    """Modal dialog for adding or editing a vape brand."""

    def __init__(
        self,
        brand: BrandSummary | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._brand = brand
        self.setWindowTitle("Edit Brand" if brand else "Add New Brand")
        self.setMinimumWidth(440)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        title = QLabel("Edit Brand Details" if brand else "Create Brand")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(title)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.name_input = QLineEdit(brand.name if brand else "")
        self.name_input.setPlaceholderText("e.g. Vaporesso, Uwell, Pod Salt")
        form.addRow("Brand Name *", self.name_input)

        self.country_input = QLineEdit(brand.country_of_origin if brand else "")
        self.country_input.setPlaceholderText("Optional (e.g. UK, USA, China)")
        form.addRow("Country of Origin", self.country_input)

        self.description_input = QTextEdit()
        self.description_input.setPlaceholderText("Optional brand notes or specialty")
        self.description_input.setFixedHeight(84)
        if brand:
            self.description_input.setPlainText(brand.description)
        form.addRow("Description", self.description_input)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save Changes" if brand else "Create Brand")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _on_submit(self) -> None:
        if not self.name_input.text().strip():
            self.error_banner.show_error("Brand name is required.")
            self.name_input.setFocus()
            return
        self.accept()

    def values(self) -> dict[str, str]:
        return {
            "name": self.name_input.text().strip(),
            "country_of_origin": self.country_input.text().strip(),
            "description": self.description_input.toPlainText().strip(),
        }


class BrandProductsDialog(QDialog):
    """Displays all products associated with a brand."""

    def __init__(
        self,
        brand: BrandSummary,
        products: list[BrandProductRow],
        currency_code: str = "PKR",
        allow_valuation: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{brand.name} — Associated Products")
        self.resize(780, 460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t_lbl = QLabel(f"{brand.name}")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        sub_txt = f"{len(products)} product(s)"
        if allow_valuation:
            sub_txt += f" • Stock Valuation: {format_currency(brand.stock_valuation, currency_code)}"
        s_lbl = QLabel(sub_txt)
        s_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        title_col.addWidget(t_lbl)
        title_col.addWidget(s_lbl)
        hdr.addLayout(title_col)
        hdr.addStretch(1)
        layout.addLayout(hdr)

        table = QTableWidget(len(products), 7)
        table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Category", "Variant", "Qty", "Selling Price", "Status"]
        )
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        for idx, p in enumerate(products):
            table.setItem(idx, 0, QTableWidgetItem(p.sku))
            table.setItem(idx, 1, QTableWidgetItem(p.name))
            table.setItem(idx, 2, QTableWidgetItem(p.category_name))
            table.setItem(idx, 3, QTableWidgetItem(p.variant or "—"))
            table.setItem(idx, 4, QTableWidgetItem(str(p.quantity)))
            table.setItem(
                idx, 5, QTableWidgetItem(format_currency(p.selling_price, currency_code))
            )
            badge = make_badge(
                "Active" if p.is_active else "Archived",
                "sage" if p.is_active else "neutral",
            )
            table.setCellWidget(idx, 6, badge)

        layout.addWidget(table, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)
