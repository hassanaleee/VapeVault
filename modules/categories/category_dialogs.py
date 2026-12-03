"""Dialogs for adding, editing, and inspecting category products."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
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

from services.category_service import (
    ATTRIBUTE_TEMPLATE_LABELS,
    CategoryProductRow,
    CategorySummary,
)
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency


class CategoryFormDialog(QDialog):
    """Modal dialog for creating or editing a product category."""

    def __init__(
        self,
        category: CategorySummary | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._category = category
        self.setWindowTitle("Edit Category" if category else "Add New Category")
        self.setMinimumWidth(460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        title = QLabel("Edit Category Details" if category else "Create Category")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(title)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.name_input = QLineEdit(category.name if category else "")
        self.name_input.setPlaceholderText("e.g. Nicotine Pouches, Chargers")
        form.addRow("Category Name *", self.name_input)

        self.template_combo = QComboBox()
        for key, label in ATTRIBUTE_TEMPLATE_LABELS.items():
            self.template_combo.addItem(label, key)
        if category:
            idx = self.template_combo.findData(category.attribute_type)
            if idx >= 0:
                self.template_combo.setCurrentIndex(idx)
        form.addRow("Attribute Fields", self.template_combo)

        self.description_input = QTextEdit()
        self.description_input.setPlaceholderText("Optional category description")
        self.description_input.setFixedHeight(84)
        if category:
            self.description_input.setPlainText(category.description)
        form.addRow("Description", self.description_input)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save Changes" if category else "Create Category")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _on_submit(self) -> None:
        if not self.name_input.text().strip():
            self.error_banner.show_error("Category name is required.")
            self.name_input.setFocus()
            return
        self.accept()

    def values(self) -> dict[str, str]:
        return {
            "name": self.name_input.text().strip(),
            "attribute_type": str(self.template_combo.currentData() or "general"),
            "description": self.description_input.toPlainText().strip(),
        }


class CategoryProductsDialog(QDialog):
    """Displays all products assigned to a category."""

    def __init__(
        self,
        category: CategorySummary,
        products: list[CategoryProductRow],
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{category.name} — Products")
        self.resize(760, 440)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        t_lbl = QLabel(f"{category.name} ({len(products)} product(s))")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(t_lbl)

        table = QTableWidget(len(products), 7)
        table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Brand", "Variant", "Qty", "Selling Price", "Status"]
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
            table.setItem(idx, 2, QTableWidgetItem(p.brand_name))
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
