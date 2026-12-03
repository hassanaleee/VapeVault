"""Brand management screen displaying brand valuations, sales metrics, and actions."""

from __future__ import annotations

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

from modules.brands.brand_dialogs import BrandFormDialog, BrandProductsDialog
from services.auth_service import AuthenticatedUser
from services.brand_service import BrandService, BrandSummary
from services.exceptions import ServiceError
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_number


class BrandsView(QWidget):
    """Full brand management interface backed by BrandService."""

    data_changed = Signal()

    def __init__(
        self,
        brand_service: BrandService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
    ) -> None:
        super().__init__()
        self._service = brand_service
        self._user = current_user
        self._currency = currency_code
        self._brands: list[BrandSummary] = []

        self._build_ui()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(14)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        # Toolbar
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search brands by name or country...")
        self.search_input.setMinimumWidth(260)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self.refresh_data)
        toolbar.addWidget(self.search_input)

        self.status_combo = QComboBox()
        self.status_combo.addItem("Active Brands", "active")
        self.status_combo.addItem("Archived Brands", "archived")
        self.status_combo.addItem("All Brands", "all")
        self.status_combo.currentIndexChanged.connect(self.refresh_data)
        toolbar.addWidget(self.status_combo)

        toolbar.addStretch(1)

        self.count_label = QLabel("0 brands")
        self.count_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        toolbar.addWidget(self.count_label)

        self.add_btn = QPushButton(" Add Brand")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setEnabled(self._user.has_permission("can_manage_brands"))
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        # Table card
        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            [
                "Brand",
                "Country",
                "Products",
                "Units",
                "Stock Valuation",
                "Historical Sales",
                "Status",
                "Created",
                "Actions",
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.doubleClicked.connect(self._on_row_double_clicked)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(8, 220)

        self.empty_state = EmptyStateWidget(
            icon_name="brands",
            title="No brands found",
            message="Add a vape brand to organize your product catalog and track brand valuations.",
        )

        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        card_layout.addWidget(stack_host)
        root.addWidget(card, stretch=1)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

    def refresh_data(self) -> None:
        status_filter = self.status_combo.currentData() or "active"
        search = self.search_input.text()
        self._brands = self._service.list_brands(
            search=search, status_filter=status_filter, user=self._user
        )
        self.count_label.setText(f"{len(self._brands)} brand(s)")

        if not self._brands:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._brands))

        can_edit = self._user.has_permission("can_manage_brands")
        allow_valuation = (
            self._user.has_permission("can_manage_inventory")
            or self._user.has_permission("can_view_reports")
        )
        self.table.setColumnHidden(4, not allow_valuation)

        for row_idx, brand in enumerate(self._brands):
            name_text = f"{brand.name} (Demo)" if brand.is_demo else brand.name
            self.table.setItem(row_idx, 0, QTableWidgetItem(name_text))
            self.table.setItem(row_idx, 1, QTableWidgetItem(brand.country_of_origin or "—"))
            self.table.setItem(row_idx, 2, QTableWidgetItem(format_number(brand.product_count)))
            self.table.setItem(row_idx, 3, QTableWidgetItem(format_number(brand.total_units)))
            self.table.setItem(
                row_idx,
                4,
                QTableWidgetItem(format_currency(brand.stock_valuation, self._currency)),
            )
            sales_text = (
                f"{format_currency(brand.sales_revenue, self._currency)} ({brand.units_sold})"
                if brand.units_sold > 0
                else "No sales yet"
            )
            self.table.setItem(row_idx, 5, QTableWidgetItem(sales_text))

            status_badge = make_badge(
                "Active" if brand.is_active else "Archived",
                "sage" if brand.is_active else "neutral",
            )
            self.table.setCellWidget(row_idx, 6, status_badge)
            self.table.setItem(
                row_idx, 7, QTableWidgetItem(brand.created_at.strftime("%d %b %Y"))
            )

            actions_widget = QWidget()
            act_layout = QHBoxLayout(actions_widget)
            act_layout.setContentsMargins(4, 2, 4, 2)
            act_layout.setSpacing(6)

            view_btn = QPushButton("Products")
            view_btn.setProperty("tableAction", True)
            view_btn.clicked.connect(lambda _c=False, b=brand: self._open_products_dialog(b))
            act_layout.addWidget(view_btn)

            edit_btn = QPushButton("Edit")
            edit_btn.setProperty("tableAction", True)
            edit_btn.setEnabled(can_edit)
            edit_btn.clicked.connect(lambda _c=False, b=brand: self._open_edit_dialog(b))
            act_layout.addWidget(edit_btn)

            arch_btn = QPushButton("Archive" if brand.is_active else "Restore")
            arch_btn.setProperty("tableAction", True)
            arch_btn.setEnabled(can_edit)
            arch_btn.clicked.connect(lambda _c=False, b=brand: self._toggle_archive(b))
            act_layout.addWidget(arch_btn)

            self.table.setCellWidget(row_idx, 8, actions_widget)

        self.table.setSortingEnabled(was_sorting)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._brands):
            self._open_products_dialog(self._brands[row])

    def _open_add_dialog(self) -> None:
        dlg = BrandFormDialog(parent=self)
        while dlg.exec() == BrandFormDialog.DialogCode.Accepted:
            vals = dlg.values()
            try:
                created = self._service.create_brand(self._user, **vals)
                self.banner.show_success(f"Brand '{created.name}' created.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, brand: BrandSummary) -> None:
        dlg = BrandFormDialog(brand=brand, parent=self)
        while dlg.exec() == BrandFormDialog.DialogCode.Accepted:
            vals = dlg.values()
            try:
                self._service.update_brand(self._user, brand.id, **vals)
                self.banner.show_success(f"Brand '{vals['name']}' updated.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _toggle_archive(self, brand: BrandSummary) -> None:
        target_active = not brand.is_active
        verb = "Reactivate" if target_active else "Archive"
        note = (
            f"Reactivate '{brand.name}' so it appears in new-product selections again?"
            if target_active
            else (
                f"Archive '{brand.name}'? Existing products will keep their brand association, "
                "and it will be hidden from new-product dropdowns."
            )
        )
        if not confirm_action(self, f"{verb} Brand", note, confirm_label=verb):
            return

        try:
            self._service.set_brand_active(self._user, brand.id, target_active)
            self.banner.show_success(
                f"Brand '{brand.name}' {'reactivated' if target_active else 'archived'}."
            )
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _open_products_dialog(self, brand: BrandSummary) -> None:
        products = self._service.get_brand_products(brand.id, user=self._user)
        allow_valuation = (
            self._user.has_permission("can_manage_inventory")
            or self._user.has_permission("can_view_reports")
        )
        dlg = BrandProductsDialog(
            brand, products, self._currency, allow_valuation=allow_valuation, parent=self
        )
        dlg.exec()
