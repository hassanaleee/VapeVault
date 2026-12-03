"""Inventory management screen with search, multi-filters, sorting, and pagination."""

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

from modules.inventory.product_detail_dialog import ProductDetailDialog
from modules.inventory.product_dialog import ProductFormDialog
from modules.inventory.stock_adjustment_dialog import StockAdjustmentDialog
from services.auth_service import AuthenticatedUser
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.exceptions import ServiceError
from services.inventory_service import InventoryService, ProductListItem
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_number


class InventoryView(QWidget):
    """Complete product catalog and stock-control screen."""

    data_changed = Signal()

    PAGE_SIZE = 25

    SORTABLE_COLUMN_KEYS: dict[int, str] = {
        0: "name",
        1: "sku",
        2: "brand",
        3: "category",
        4: "variant",
        5: "purchase_price",
        6: "selling_price",
        7: "quantity",
    }

    def __init__(
        self,
        *,
        inventory_service: InventoryService,
        brand_service: BrandService,
        category_service: CategoryService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
    ) -> None:
        super().__init__()
        self._service = inventory_service
        self._brand_service = brand_service
        self._category_service = category_service
        self._user = current_user
        self._currency = currency_code

        self._page = 1
        self._total_count = 0
        self._sort_by = "name"
        self._sort_dir = "asc"
        self._products: list[ProductListItem] = []

        self._build_ui()
        self.refresh_filters()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(12)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        # Toolbar Row
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by product name, SKU, or variant...")
        self.search_input.setMinimumWidth(230)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.search_input, stretch=1)

        self.brand_filter = QComboBox()
        self.brand_filter.setMinimumWidth(140)
        self.brand_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.brand_filter)

        self.category_filter = QComboBox()
        self.category_filter.setMinimumWidth(150)
        self.category_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.category_filter)

        self.stock_filter = QComboBox()
        self.stock_filter.addItem("All Stock Levels", "all")
        self.stock_filter.addItem("In Stock", "in_stock")
        self.stock_filter.addItem("Low Stock", "low_stock")
        self.stock_filter.addItem("Out of Stock", "out_of_stock")
        self.stock_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.stock_filter)

        self.active_filter = QComboBox()
        self.active_filter.addItem("Active Products", "active")
        self.active_filter.addItem("Archived Products", "archived")
        self.active_filter.addItem("All Products", "all")
        self.active_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.active_filter)

        self.add_btn = QPushButton(" Add Product")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setEnabled(self._user.has_permission("can_manage_inventory"))
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        # Table Card
        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 12)
        card_layout.setSpacing(10)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            [
                "Product",
                "SKU",
                "Brand",
                "Category",
                "Variant",
                "Avg Cost",
                "Selling Price",
                "Qty",
                "Valuation",
                "Stock Status",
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
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(9, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(9, 108)
        header.setSectionResizeMode(10, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(10, 248)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self._on_header_clicked)

        self.empty_state = EmptyStateWidget(
            icon_name="inventory",
            title="No inventory items found",
            message="Add brands and products to start tracking stock levels, costs, and movement history.",
        )

        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        card_layout.addWidget(stack_host, stretch=1)

        # Pagination bar
        pager = QHBoxLayout()
        self.summary_label = QLabel("0 products")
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
        """Reload brand and category dropdown choices without triggering spurious resets."""
        cur_brand = self.brand_filter.currentData()
        cur_cat = self.category_filter.currentData()

        self.brand_filter.blockSignals(True)
        self.brand_filter.clear()
        self.brand_filter.addItem("All Brands", None)
        for b in self._brand_service.list_brands(status_filter="all", user=self._user):
            label = b.name if b.is_active else f"{b.name} (Archived)"
            self.brand_filter.addItem(label, b.id)
        if cur_brand is not None:
            idx = self.brand_filter.findData(cur_brand)
            if idx >= 0:
                self.brand_filter.setCurrentIndex(idx)
        self.brand_filter.blockSignals(False)

        self.category_filter.blockSignals(True)
        self.category_filter.clear()
        self.category_filter.addItem("All Categories", None)
        for c in self._category_service.list_categories(status_filter="all"):
            label = c.name if c.is_active else f"{c.name} (Archived)"
            self.category_filter.addItem(label, c.id)
        if cur_cat is not None:
            idx = self.category_filter.findData(cur_cat)
            if idx >= 0:
                self.category_filter.setCurrentIndex(idx)
        self.category_filter.blockSignals(False)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

    def _on_filter_changed(self) -> None:
        self._page = 1
        self.refresh_data()

    def _on_header_clicked(self, logical_index: int) -> None:
        col_key = self.SORTABLE_COLUMN_KEYS.get(logical_index)
        if col_key is None:
            return
        if self._sort_by == col_key:
            self._sort_dir = "desc" if self._sort_dir == "asc" else "asc"
        else:
            self._sort_by = col_key
            self._sort_dir = "asc"

        order = (
            Qt.SortOrder.DescendingOrder
            if self._sort_dir == "desc"
            else Qt.SortOrder.AscendingOrder
        )
        self.table.horizontalHeader().setSortIndicator(logical_index, order)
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
        result = self._service.list_products(
            search=self.search_input.text(),
            brand_id=self.brand_filter.currentData(),
            category_id=self.category_filter.currentData(),
            stock_status=self.stock_filter.currentData() or "all",
            active_filter=self.active_filter.currentData() or "active",
            sort_by=self._sort_by,
            sort_dir=self._sort_dir,
            limit=self.PAGE_SIZE,
            offset=offset,
            user=self._user,
        )
        self._products = result.items
        self._total_count = result.total_count

        total_pages = max(1, math.ceil(self._total_count / self.PAGE_SIZE))
        self.summary_label.setText(f"{format_number(self._total_count)} matching product(s)")
        self.page_label.setText(f"Page {self._page} of {total_pages}")
        self.prev_btn.setEnabled(self._page > 1)
        self.next_btn.setEnabled(self._page < total_pages)

        if not self._products:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        self.table.setRowCount(len(self._products))

        can_manage = self._user.has_permission("can_manage_inventory")
        can_adjust = self._user.has_permission("can_adjust_stock")

        for row_idx, item in enumerate(self._products):
            name_disp = f"{item.name} (Demo)" if item.is_demo else item.name
            self.table.setItem(row_idx, 0, QTableWidgetItem(name_disp))
            self.table.setItem(row_idx, 1, QTableWidgetItem(item.sku))
            self.table.setItem(row_idx, 2, QTableWidgetItem(item.brand_name))
            self.table.setItem(row_idx, 3, QTableWidgetItem(item.category_name))
            self.table.setItem(row_idx, 4, QTableWidgetItem(item.variant or "—"))
            self.table.setItem(
                row_idx,
                5,
                QTableWidgetItem(
                    format_currency(item.purchase_price, self._currency)
                    if can_manage
                    else "Restricted"
                ),
            )
            self.table.setItem(
                row_idx,
                6,
                QTableWidgetItem(format_currency(item.selling_price, self._currency)),
            )

            qty_item = QTableWidgetItem(format_number(item.quantity))
            qty_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row_idx, 7, qty_item)

            self.table.setItem(
                row_idx,
                8,
                QTableWidgetItem(
                    format_currency(item.stock_valuation, self._currency)
                    if can_manage
                    else "Restricted"
                ),
            )

            if not item.is_active:
                badge = make_badge("Archived", "neutral")
            elif item.stock_status == "Out of Stock":
                badge = make_badge("Out of Stock", "red")
            elif item.stock_status == "Low Stock":
                badge = make_badge("Low Stock", "amber")
            else:
                badge = make_badge("In Stock", "sage")
            self.table.setCellWidget(row_idx, 9, badge)

            actions_widget = QWidget()
            act_layout = QHBoxLayout(actions_widget)
            act_layout.setContentsMargins(4, 2, 4, 2)
            act_layout.setSpacing(5)

            view_btn = QPushButton("View")
            view_btn.setProperty("tableAction", True)
            view_btn.clicked.connect(lambda _c=False, p=item: self._open_detail_dialog(p.id))
            act_layout.addWidget(view_btn)

            stock_btn = QPushButton("Stock")
            stock_btn.setProperty("tableAction", True)
            stock_btn.setEnabled(can_adjust)
            stock_btn.setToolTip("Adjust stock with audit reason")
            stock_btn.clicked.connect(lambda _c=False, p=item: self._open_stock_dialog(p))
            act_layout.addWidget(stock_btn)

            edit_btn = QPushButton("Edit")
            edit_btn.setProperty("tableAction", True)
            edit_btn.setEnabled(can_manage)
            edit_btn.clicked.connect(lambda _c=False, p=item: self._open_edit_dialog(p.id))
            act_layout.addWidget(edit_btn)

            arch_btn = QPushButton("Archive" if item.is_active else "Restore")
            arch_btn.setProperty("tableAction", True)
            arch_btn.setEnabled(can_manage)
            arch_btn.clicked.connect(lambda _c=False, p=item: self._toggle_archive(p))
            act_layout.addWidget(arch_btn)

            self.table.setCellWidget(row_idx, 10, actions_widget)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._products):
            self._open_detail_dialog(self._products[row].id)

    def _open_add_dialog(self) -> None:
        brands = self._brand_service.list_brand_choices(user=self._user)
        categories = self._category_service.list_category_choices()
        if not brands:
            self.banner.show_error(
                "Please add at least one active brand in the Brands section before creating a product."
            )
            return
        if not categories:
            self.banner.show_error(
                "Please ensure at least one active category exists before creating a product."
            )
            return

        suppliers = self._service.list_supplier_choices(user=self._user)
        dlg = ProductFormDialog(
            brands=brands,
            categories=categories,
            suppliers=suppliers,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == ProductFormDialog.DialogCode.Accepted:
            try:
                created = self._service.create_product(self._user, dlg.to_product_input())
                self.banner.show_success(
                    f"Product '{created.name}' ({created.sku}) created with {created.quantity} opening unit(s)."
                )
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, product_id: int) -> None:
        detail = self._service.get_product_detail(product_id, user=self._user)
        brands = self._brand_service.list_brand_choices(
            include_brand_id=detail.brand_id, user=self._user
        )
        categories = self._category_service.list_category_choices(
            include_category_id=detail.category_id
        )
        suppliers = self._service.list_supplier_choices(
            include_supplier_id=detail.supplier_id, user=self._user
        )

        dlg = ProductFormDialog(
            brands=brands,
            categories=categories,
            suppliers=suppliers,
            product=detail,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == ProductFormDialog.DialogCode.Accepted:
            try:
                updated = self._service.update_product(
                    self._user, product_id, dlg.to_product_input()
                )
                self.banner.show_success(f"Product '{updated.name}' updated.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_stock_dialog(self, item: ProductListItem) -> None:
        dlg = StockAdjustmentDialog(
            product_name=item.name,
            sku=item.sku,
            current_quantity=item.quantity,
            min_threshold=item.min_stock_threshold,
            parent=self,
        )
        while dlg.exec() == StockAdjustmentDialog.DialogCode.Accepted:
            try:
                mv = self._service.adjust_stock(
                    self._user,
                    item.id,
                    quantity_change=dlg.quantity_change(),
                    reason=dlg.reason(),
                )
                self.banner.show_success(
                    f"Stock updated for '{item.sku}': {mv.quantity_before} -> {mv.quantity_after} unit(s)."
                )
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_detail_dialog(self, product_id: int) -> None:
        dlg = ProductDetailDialog(
            inventory_service=self._service,
            current_user=self._user,
            product_id=product_id,
            currency_code=self._currency,
            parent=self,
        )
        dlg.exec()
        if dlg.stock_updated:
            self.refresh_data()
            self.data_changed.emit()

    def _toggle_archive(self, item: ProductListItem) -> None:
        target_active = not item.is_active
        verb = "Reactivate" if target_active else "Archive"
        note = (
            f"Reactivate '{item.name}' ({item.sku})?"
            if target_active
            else (
                f"Archive '{item.name}' ({item.sku})? Historical sales and stock movements will be preserved."
            )
        )
        if not confirm_action(self, f"{verb} Product", note, confirm_label=verb):
            return

        try:
            self._service.set_product_active(self._user, item.id, target_active)
            self.banner.show_success(
                f"Product '{item.sku}' {'reactivated' if target_active else 'archived'}."
            )
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))
