"""Point-of-sale checkout screen with live product search, cart, and atomic checkout."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from services.auth_service import AuthenticatedUser
from services.category_service import CategoryService
from services.exceptions import ServiceError
from services.receipt_service import ReceiptService
from services.sales_service import (
    CheckoutInput,
    CheckoutItemInput,
    PosProductItem,
    SaleDetail,
    SalesService,
)
from services.settings_service import SettingsService, ShopProfile
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency


@dataclass
class CartEntry:
    product: PosProductItem
    quantity: int


class PosView(QWidget):
    """Fast retail POS interface with stock-validated cart and atomic checkout."""

    sale_completed = Signal(object)

    def __init__(
        self,
        *,
        sales_service: SalesService,
        category_service: CategoryService,
        settings_service: SettingsService,
        receipt_service: ReceiptService,
        current_user: AuthenticatedUser,
    ) -> None:
        super().__init__()
        self._sales_service = sales_service
        self._category_service = category_service
        self._settings_service = settings_service
        self._receipt_service = receipt_service
        self._user = current_user
        self._shop: ShopProfile = self._settings_service.get_shop_profile()

        self._catalog: list[PosProductItem] = []
        self._cart: dict[int, CartEntry] = {}
        self._checkout_key: str = str(uuid.uuid4())
        self._last_sale: SaleDetail | None = None

        self._build_ui()
        self.refresh_categories()
        self.refresh_catalog()
        self._recalculate_summary()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        # LEFT PANEL: Product Search & Catalog
        left_card = Card()
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(16, 14, 16, 14)
        left_layout.setSpacing(10)

        left_hdr = QHBoxLayout()
        l_title = QLabel("Available Products")
        l_title.setProperty("cardTitle", True)
        left_hdr.addWidget(l_title)
        left_hdr.addStretch(1)

        refresh_btn = QPushButton(" Refresh Stock")
        refresh_btn.setProperty("variant", "secondary")
        refresh_btn.setIcon(get_icon("refresh", color=Colors.TEXT_MAIN, size=14))
        refresh_btn.clicked.connect(self.refresh_catalog)
        left_hdr.addWidget(refresh_btn)
        left_layout.addLayout(left_hdr)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search product name or SKU (Enter to quick-add)...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self.refresh_catalog)
        self.search_input.returnPressed.connect(self._quick_add_on_enter)
        search_row.addWidget(self.search_input, stretch=1)

        self.category_filter = QComboBox()
        self.category_filter.setMinimumWidth(155)
        self.category_filter.currentIndexChanged.connect(self.refresh_catalog)
        search_row.addWidget(self.category_filter)
        left_layout.addLayout(search_row)

        cat_stack_host = QWidget()
        self.catalog_stack = QStackedLayout(cat_stack_host)
        self.catalog_stack.setContentsMargins(0, 0, 0, 0)

        self.catalog_table = QTableWidget(0, 8)
        self.catalog_table.setHorizontalHeaderLabels(
            ["SKU", "Product", "Brand", "Category", "Variant", "Price", "Stock", "Add"]
        )
        self.catalog_table.verticalHeader().setVisible(False)
        self.catalog_table.verticalHeader().setDefaultSectionSize(40)
        self.catalog_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.catalog_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.catalog_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.catalog_table.setAlternatingRowColors(True)
        self.catalog_table.setShowGrid(False)
        self.catalog_table.doubleClicked.connect(self._on_catalog_double_clicked)

        c_hdr = self.catalog_table.horizontalHeader()
        c_hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        c_hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        c_hdr.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.catalog_table.setColumnWidth(7, 74)

        self.catalog_empty = EmptyStateWidget(
            icon_name="inventory",
            title="No sellable products found",
            message="Only active products with stock greater than 0 are available for checkout.",
        )
        self.catalog_stack.addWidget(self.catalog_table)
        self.catalog_stack.addWidget(self.catalog_empty)
        left_layout.addWidget(cat_stack_host, stretch=1)

        add_bar = QHBoxLayout()
        add_bar.setSpacing(8)
        add_bar.addWidget(QLabel("Quantity:"))
        self.add_qty_spin = QSpinBox()
        self.add_qty_spin.setRange(1, 10_000)
        self.add_qty_spin.setValue(1)
        self.add_qty_spin.setFixedWidth(90)
        add_bar.addWidget(self.add_qty_spin)

        self.add_selected_btn = QPushButton(" Add Selected to Cart")
        self.add_selected_btn.setProperty("variant", "primary")
        self.add_selected_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=14))
        self.add_selected_btn.clicked.connect(self._add_selected_product)
        add_bar.addWidget(self.add_selected_btn)
        add_bar.addStretch(1)
        left_layout.addLayout(add_bar)

        root.addWidget(left_card, stretch=3)

        # RIGHT PANEL: Cart + Payment & Checkout
        right_card = Card()
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(16, 14, 16, 14)
        right_layout.setSpacing(10)

        cart_hdr = QHBoxLayout()
        c_title = QLabel("Shopping Cart")
        c_title.setProperty("cardTitle", True)
        cart_hdr.addWidget(c_title)
        cart_hdr.addStretch(1)

        self.clear_cart_btn = QPushButton("Clear Cart")
        self.clear_cart_btn.setProperty("variant", "ghost")
        self.clear_cart_btn.clicked.connect(self.clear_cart)
        cart_hdr.addWidget(self.clear_cart_btn)
        right_layout.addLayout(cart_hdr)

        self.banner = FeedbackBanner()
        right_layout.addWidget(self.banner)

        cart_stack_host = QWidget()
        self.cart_stack = QStackedLayout(cart_stack_host)
        self.cart_stack.setContentsMargins(0, 0, 0, 0)

        self.cart_table = QTableWidget(0, 5)
        self.cart_table.setHorizontalHeaderLabels(["Item", "Price", "Qty", "Total", "Remove"])
        self.cart_table.verticalHeader().setVisible(False)
        self.cart_table.verticalHeader().setDefaultSectionSize(42)
        self.cart_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cart_table.setAlternatingRowColors(True)
        self.cart_table.setShowGrid(False)
        ct_hdr = self.cart_table.horizontalHeader()
        ct_hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        ct_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.cart_table.setColumnWidth(2, 118)
        ct_hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.cart_table.setColumnWidth(4, 70)

        self.cart_empty = EmptyStateWidget(
            icon_name="sales",
            title="Cart is empty",
            message="Select products on the left or search by SKU to add items.",
        )
        self.cart_stack.addWidget(self.cart_table)
        self.cart_stack.addWidget(self.cart_empty)
        right_layout.addWidget(cart_stack_host, stretch=1)

        # Totals & Payment Panel
        pay_box = QFrame()
        pay_box.setStyleSheet(
            f"background-color: {Colors.BG_SURFACE_ALT}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 8px;"
        )
        pay_grid = QGridLayout(pay_box)
        pay_grid.setContentsMargins(14, 12, 14, 12)
        pay_grid.setHorizontalSpacing(10)
        pay_grid.setVerticalSpacing(8)

        self.subtotal_label = QLabel("PKR 0.00")
        self.subtotal_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.subtotal_label.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};")

        self.discount_spin = QDoubleSpinBox()
        self.discount_spin.setRange(0.0, 9_999_999.99)
        self.discount_spin.setDecimals(2)
        self.discount_spin.setPrefix(f"{self._shop.currency_code} ")
        can_discount = self._user.has_permission("can_apply_discount")
        self.discount_spin.setEnabled(can_discount)
        if not can_discount:
            self.discount_spin.setToolTip("Requires discount authorization permission")
        self.discount_spin.valueChanged.connect(self._recalculate_summary)

        self.grand_total_label = QLabel("PKR 0.00")
        self.grand_total_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.grand_total_label.setStyleSheet(
            f"font-size: 18px; font-weight: 700; color: {Colors.ACCENT_SAGE};"
        )

        self.payment_method_combo = QComboBox()
        self.payment_method_combo.addItems(self._shop.payment_methods)
        self.payment_method_combo.currentTextChanged.connect(self._on_payment_method_changed)

        self.payment_ref_input = QLineEdit()
        self.payment_ref_input.setPlaceholderText("Optional ref # (card/bank)")

        self.cash_received_spin = QDoubleSpinBox()
        self.cash_received_spin.setRange(0.0, 9_999_999.99)
        self.cash_received_spin.setDecimals(2)
        self.cash_received_spin.setPrefix(f"{self._shop.currency_code} ")
        self.cash_received_spin.valueChanged.connect(self._recalculate_change_only)

        self.change_due_label = QLabel("PKR 0.00")
        self.change_due_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.change_due_label.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};"
        )

        self.customer_name_input = QLineEdit()
        self.customer_name_input.setPlaceholderText("Customer name (optional)")
        self.customer_phone_input = QLineEdit()
        self.customer_phone_input.setPlaceholderText("Customer phone (optional)")

        pay_grid.addWidget(QLabel("Subtotal:"), 0, 0)
        pay_grid.addWidget(self.subtotal_label, 0, 1)

        pay_grid.addWidget(QLabel("Discount:"), 1, 0)
        pay_grid.addWidget(self.discount_spin, 1, 1)

        pay_grid.addWidget(QLabel("Grand Total:"), 2, 0)
        pay_grid.addWidget(self.grand_total_label, 2, 1)

        pay_grid.addWidget(QLabel("Payment Method:"), 3, 0)
        pay_grid.addWidget(self.payment_method_combo, 3, 1)

        pay_grid.addWidget(QLabel("Payment Ref:"), 4, 0)
        pay_grid.addWidget(self.payment_ref_input, 4, 1)

        self.tendered_label = QLabel("Cash Received:")
        pay_grid.addWidget(self.tendered_label, 5, 0)
        pay_grid.addWidget(self.cash_received_spin, 5, 1)

        self.change_title_label = QLabel("Change Due:")
        pay_grid.addWidget(self.change_title_label, 6, 0)
        pay_grid.addWidget(self.change_due_label, 6, 1)

        pay_grid.addWidget(self.customer_name_input, 7, 0)
        pay_grid.addWidget(self.customer_phone_input, 7, 1)

        right_layout.addWidget(pay_box)

        # Age Verification Checkbox
        self.age_check = QCheckBox(
            f"Customer confirmed to meet minimum legal age ({self._shop.minimum_legal_age}+)"
        )
        self.age_check.setVisible(self._shop.require_age_verification)
        right_layout.addWidget(self.age_check)

        # Complete Checkout Button
        self.checkout_btn = QPushButton(" Complete Checkout")
        self.checkout_btn.setProperty("variant", "primary")
        self.checkout_btn.setMinimumHeight(42)
        self.checkout_btn.setIcon(get_icon("check", color=Colors.TEXT_MAIN, size=16))
        self.checkout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.checkout_btn.setEnabled(self._user.has_permission("can_sell"))
        self.checkout_btn.clicked.connect(self._complete_checkout)
        right_layout.addWidget(self.checkout_btn)

        # Post-Checkout Receipt Quick Bar
        self.receipt_bar = QFrame()
        self.receipt_bar.setVisible(False)
        self.receipt_bar.setStyleSheet(
            f"background-color: {Colors.BADGE_SAGE_BG}; "
            f"border: 1px solid #2A4D3D; border-radius: 7px;"
        )
        rb_layout = QHBoxLayout(self.receipt_bar)
        rb_layout.setContentsMargins(10, 8, 10, 8)
        rb_layout.setSpacing(6)
        self.receipt_bar_label = QLabel("")
        self.receipt_bar_label.setStyleSheet(
            f"font-size: 12px; font-weight: 600; color: {Colors.ACCENT_SAGE};"
        )
        rb_layout.addWidget(self.receipt_bar_label, stretch=1)

        open_a4_btn = QPushButton("Open A4 PDF")
        open_a4_btn.setProperty("tableAction", True)
        open_a4_btn.clicked.connect(lambda: self._export_last_receipt("A4", open_file=True))
        rb_layout.addWidget(open_a4_btn)

        open_80_btn = QPushButton("80mm Receipt")
        open_80_btn.setProperty("tableAction", True)
        open_80_btn.clicked.connect(lambda: self._export_last_receipt("80mm", open_file=True))
        rb_layout.addWidget(open_80_btn)

        save_as_btn = QPushButton("Save As...")
        save_as_btn.setProperty("tableAction", True)
        save_as_btn.clicked.connect(self._save_last_receipt_as)
        rb_layout.addWidget(save_as_btn)

        right_layout.addWidget(self.receipt_bar)
        root.addWidget(right_card, stretch=2)

    def refresh_settings(self) -> None:
        self._shop = self._settings_service.get_shop_profile()
        cur_method = self.payment_method_combo.currentText()
        self.payment_method_combo.blockSignals(True)
        self.payment_method_combo.clear()
        self.payment_method_combo.addItems(self._shop.payment_methods)
        idx = self.payment_method_combo.findText(cur_method)
        if idx >= 0:
            self.payment_method_combo.setCurrentIndex(idx)
        self.payment_method_combo.blockSignals(False)

        self.age_check.setText(
            f"Customer confirmed to meet minimum legal age ({self._shop.minimum_legal_age}+)"
        )
        self.age_check.setVisible(self._shop.require_age_verification)
        self._on_payment_method_changed(self.payment_method_combo.currentText())

    def refresh_categories(self) -> None:
        cur = self.category_filter.currentData()
        self.category_filter.blockSignals(True)
        self.category_filter.clear()
        self.category_filter.addItem("All Categories", None)
        for c in self._category_service.list_category_choices():
            self.category_filter.addItem(c.name, c.id)
        if cur is not None:
            idx = self.category_filter.findData(cur)
            if idx >= 0:
                self.category_filter.setCurrentIndex(idx)
        self.category_filter.blockSignals(False)

    def refresh_catalog(self) -> None:
        self._catalog = self._sales_service.search_sellable_products(
            search=self.search_input.text(),
            category_id=self.category_filter.currentData(),
            user=self._user,
        )

        # Keep cart product metadata synchronized with latest DB quantities/prices
        catalog_by_id = {p.id: p for p in self._catalog}
        if not self.search_input.text().strip() and self.category_filter.currentData() is None:
            for pid in list(self._cart.keys()):
                if pid in catalog_by_id:
                    self._cart[pid].product = catalog_by_id[pid]

        if not self._catalog:
            self.catalog_stack.setCurrentWidget(self.catalog_empty)
            return

        self.catalog_stack.setCurrentWidget(self.catalog_table)
        self.catalog_table.setRowCount(len(self._catalog))
        cur = self._shop.currency_code

        for idx, p in enumerate(self._catalog):
            self.catalog_table.setItem(idx, 0, QTableWidgetItem(p.sku))
            self.catalog_table.setItem(idx, 1, QTableWidgetItem(p.name))
            self.catalog_table.setItem(idx, 2, QTableWidgetItem(p.brand_name))
            self.catalog_table.setItem(idx, 3, QTableWidgetItem(p.category_name))
            self.catalog_table.setItem(idx, 4, QTableWidgetItem(p.variant or "—"))
            self.catalog_table.setItem(
                idx, 5, QTableWidgetItem(format_currency(p.selling_price, cur))
            )
            qty_item = QTableWidgetItem(str(p.quantity))
            qty_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.catalog_table.setItem(idx, 6, qty_item)

            add_btn = QPushButton("+ Add")
            add_btn.setProperty("tableAction", True)
            add_btn.clicked.connect(lambda _c=False, prod=p: self.add_to_cart(prod, 1))
            self.catalog_table.setCellWidget(idx, 7, add_btn)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

    def _quick_add_on_enter(self) -> None:
        q = self.search_input.text().strip().lower()
        if not q or not self._catalog:
            return
        exact = [p for p in self._catalog if p.sku.lower() == q]
        if len(exact) == 1:
            self.add_to_cart(exact[0], self.add_qty_spin.value())
        elif len(self._catalog) == 1:
            self.add_to_cart(self._catalog[0], self.add_qty_spin.value())

    def _on_catalog_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._catalog):
            self.add_to_cart(self._catalog[row], 1)

    def _add_selected_product(self) -> None:
        row = self.catalog_table.currentRow()
        if row < 0 or row >= len(self._catalog):
            self.banner.show_error("Select a product from the catalog first.")
            return
        self.add_to_cart(self._catalog[row], self.add_qty_spin.value())

    def add_to_cart(self, product: PosProductItem, quantity: int = 1) -> bool:
        if quantity <= 0:
            self.banner.show_error("Quantity must be greater than zero.")
            return False

        existing_qty = self._cart[product.id].quantity if product.id in self._cart else 0
        target_qty = existing_qty + quantity
        if not self._shop.allow_negative_stock and target_qty > product.quantity:
            self.banner.show_error(
                f"Cannot add {target_qty} unit(s) of '{product.name}'; only {product.quantity} in stock."
            )
            return False

        if product.id in self._cart:
            self._cart[product.id].quantity = target_qty
            self._cart[product.id].product = product
        else:
            self._cart[product.id] = CartEntry(product=product, quantity=quantity)

        self.banner.hide()
        self._render_cart()
        self._recalculate_summary()
        return True

    def update_cart_quantity(self, product_id: int, new_quantity: int) -> bool:
        entry = self._cart.get(product_id)
        if entry is None:
            return False
        if new_quantity <= 0:
            self.remove_from_cart(product_id)
            return True
        if not self._shop.allow_negative_stock and new_quantity > entry.product.quantity:
            self.banner.show_error(
                f"Only {entry.product.quantity} unit(s) available for '{entry.product.name}'."
            )
            return False
        entry.quantity = new_quantity
        self.banner.hide()
        self._render_cart()
        self._recalculate_summary()
        return True

    def remove_from_cart(self, product_id: int) -> None:
        if product_id in self._cart:
            del self._cart[product_id]
            self._render_cart()
            self._recalculate_summary()

    def clear_cart(self) -> None:
        self._cart.clear()
        self.discount_spin.setValue(0.0)
        self.cash_received_spin.setValue(0.0)
        self.payment_ref_input.clear()
        self.customer_name_input.clear()
        self.customer_phone_input.clear()
        self.age_check.setChecked(False)
        self._checkout_key = str(uuid.uuid4())
        self._render_cart()
        self._recalculate_summary()

    def _render_cart(self) -> None:
        entries = list(self._cart.values())
        if not entries:
            self.cart_stack.setCurrentWidget(self.cart_empty)
            return

        self.cart_stack.setCurrentWidget(self.cart_table)
        self.cart_table.setRowCount(len(entries))
        cur = self._shop.currency_code

        for idx, entry in enumerate(entries):
            p = entry.product
            self.cart_table.setItem(idx, 0, QTableWidgetItem(f"{p.name}\n({p.sku})"))
            self.cart_table.setItem(
                idx, 1, QTableWidgetItem(format_currency(p.selling_price, cur))
            )

            qty_widget = QWidget()
            ql = QHBoxLayout(qty_widget)
            ql.setContentsMargins(2, 2, 2, 2)
            ql.setSpacing(4)

            minus_btn = QPushButton("-")
            minus_btn.setProperty("tableAction", True)
            minus_btn.setFixedWidth(26)
            minus_btn.clicked.connect(
                lambda _c=False, pid=p.id, q=entry.quantity - 1: self.update_cart_quantity(pid, q)
            )
            qty_lbl = QLabel(str(entry.quantity))
            qty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            qty_lbl.setMinimumWidth(24)
            plus_btn = QPushButton("+")
            plus_btn.setProperty("tableAction", True)
            plus_btn.setFixedWidth(26)
            plus_btn.clicked.connect(
                lambda _c=False, pid=p.id, q=entry.quantity + 1: self.update_cart_quantity(pid, q)
            )
            ql.addWidget(minus_btn)
            ql.addWidget(qty_lbl)
            ql.addWidget(plus_btn)
            self.cart_table.setCellWidget(idx, 2, qty_widget)

            line_total = (Decimal(entry.quantity) * p.selling_price).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            self.cart_table.setItem(idx, 3, QTableWidgetItem(format_currency(line_total, cur)))

            rm_btn = QPushButton()
            rm_btn.setProperty("tableAction", True)
            rm_btn.setIcon(get_icon("trash", color=Colors.CRITICAL_RED, size=13))
            rm_btn.clicked.connect(lambda _c=False, pid=p.id: self.remove_from_cart(pid))
            self.cart_table.setCellWidget(idx, 4, rm_btn)

    def _current_subtotal(self) -> Decimal:
        total = Decimal("0.00")
        for entry in self._cart.values():
            total += Decimal(entry.quantity) * entry.product.selling_price
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def _on_payment_method_changed(self, method: str) -> None:
        is_cash = method.strip().lower() == "cash"
        self.cash_received_spin.setEnabled(is_cash)
        self.tendered_label.setEnabled(is_cash)
        self.change_title_label.setEnabled(is_cash)
        if not is_cash:
            subtotal = self._current_subtotal()
            disc = Decimal(f"{self.discount_spin.value():.2f}")
            grand = max(Decimal("0.00"), subtotal - disc)
            self.cash_received_spin.blockSignals(True)
            self.cash_received_spin.setValue(float(grand))
            self.cash_received_spin.blockSignals(False)
        self._recalculate_change_only()

    def _recalculate_summary(self) -> None:
        subtotal = self._current_subtotal()
        disc = Decimal(f"{self.discount_spin.value():.2f}")
        grand = max(Decimal("0.00"), subtotal - disc)
        cur = self._shop.currency_code

        self.subtotal_label.setText(format_currency(subtotal, cur))
        self.grand_total_label.setText(format_currency(grand, cur))

        is_cash = self.payment_method_combo.currentText().strip().lower() == "cash"
        if not is_cash or self.cash_received_spin.value() == 0.0:
            self.cash_received_spin.blockSignals(True)
            self.cash_received_spin.setValue(float(grand))
            self.cash_received_spin.blockSignals(False)
        self._recalculate_change_only()

    def _recalculate_change_only(self) -> None:
        subtotal = self._current_subtotal()
        disc = Decimal(f"{self.discount_spin.value():.2f}")
        grand = max(Decimal("0.00"), subtotal - disc)
        tendered = Decimal(f"{self.cash_received_spin.value():.2f}")
        is_cash = self.payment_method_combo.currentText().strip().lower() == "cash"
        change = max(Decimal("0.00"), tendered - grand) if is_cash else Decimal("0.00")
        self.change_due_label.setText(format_currency(change, self._shop.currency_code))

    def _complete_checkout(self) -> None:
        if not self._cart:
            self.banner.show_error("Add at least one item to the cart before checkout.")
            return

        payload = CheckoutInput(
            items=[
                CheckoutItemInput(product_id=e.product.id, quantity=e.quantity)
                for e in self._cart.values()
            ],
            discount_amount=Decimal(f"{self.discount_spin.value():.2f}"),
            payment_method=self.payment_method_combo.currentText(),
            payment_reference=self.payment_ref_input.text().strip(),
            amount_tendered=Decimal(f"{self.cash_received_spin.value():.2f}"),
            customer_name=self.customer_name_input.text().strip(),
            customer_phone=self.customer_phone_input.text().strip(),
            age_verified=self.age_check.isChecked() if self._shop.require_age_verification else False,
            idempotency_key=self._checkout_key,
        )

        try:
            sale = self._sales_service.complete_checkout(self._user, payload)
        except ServiceError as exc:
            self.banner.show_error(str(exc))
            return

        self._last_sale = sale
        self.clear_cart()
        self.refresh_catalog()
        self.banner.show_success(
            f"Checkout complete: {sale.transaction_id} • "
            f"Total: {format_currency(sale.total_amount, self._shop.currency_code)}"
        )
        self.receipt_bar_label.setText(f"Receipt Ready: {sale.transaction_id}")
        self.receipt_bar.setVisible(True)
        self.sale_completed.emit(sale)

    def _export_last_receipt(self, page_format: str, *, open_file: bool = True) -> Path | None:
        if self._last_sale is None:
            return None
        path = self._receipt_service.generate_receipt_pdf(
            self._last_sale,
            self._shop,
            page_format=page_format,
        )
        self.banner.show_success(f"Receipt saved: {path}")
        if open_file:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        return path

    def _save_last_receipt_as(self) -> None:
        if self._last_sale is None:
            return
        default_dir = self._shop.resolved_receipt_dir()
        suggested = str(default_dir / f"Receipt_{self._last_sale.transaction_id}.pdf")
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save PDF Receipt",
            suggested,
            "PDF Files (*.pdf)",
        )
        if not chosen:
            return
        path = self._receipt_service.generate_receipt_pdf(
            self._last_sale,
            self._shop,
            explicit_path=chosen,
        )
        self.banner.show_success(f"Receipt saved to: {path}")
