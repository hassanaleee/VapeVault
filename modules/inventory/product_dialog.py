"""Product creation and editing modal with dynamic category-specific attributes."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from services.brand_service import BrandChoice
from services.category_service import CategoryChoice
from services.inventory_service import ProductDetail, ProductInput, SupplierChoice
from ui.components.dialogs import FeedbackBanner
from ui.styles.theme import Colors


class ProductFormDialog(QDialog):
    """Add or edit a retail product with validated category-specific attributes."""

    def __init__(
        self,
        *,
        brands: list[BrandChoice],
        categories: list[CategoryChoice],
        suppliers: list[SupplierChoice],
        product: ProductDetail | None = None,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._brands = brands
        self._categories = categories
        self._suppliers = suppliers
        self._product = product
        self._currency = currency_code
        self._is_edit = product is not None

        self.setWindowTitle("Edit Product" if self._is_edit else "Add New Product")
        self.resize(680, 640)
        self.setModal(True)

        self._build_ui()
        if product is not None:
            self._populate_product(product)
        self._on_category_changed()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        title = QLabel("Edit Product Details" if self._is_edit else "Create New Product")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        outer.addWidget(title)

        self.error_banner = FeedbackBanner()
        outer.addWidget(self.error_banner)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_body = QWidget()
        scroll.setWidget(scroll_body)
        body = QVBoxLayout(scroll_body)
        body.setContentsMargins(2, 2, 8, 2)
        body.setSpacing(14)

        # Core fields group
        core_group = QGroupBox("Core Product Information")
        core_form = QFormLayout(core_group)
        core_form.setSpacing(10)

        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Vaporesso XROS 4 Pod Kit")
        core_form.addRow("Product Name *", self.name_input)

        self.sku_input = QLineEdit()
        self.sku_input.setPlaceholderText("Unique SKU (e.g. VAP-XROS4-BLK)")
        core_form.addRow("SKU *", self.sku_input)

        self.brand_combo = QComboBox()
        for b in self._brands:
            label = b.name if b.is_active else f"{b.name} (Archived)"
            self.brand_combo.addItem(label, b.id)
        core_form.addRow("Brand *", self.brand_combo)

        self.category_combo = QComboBox()
        for c in self._categories:
            label = c.name if c.is_active else f"{c.name} (Archived)"
            self.category_combo.addItem(label, c.id)
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        core_form.addRow("Category *", self.category_combo)

        self.variant_input = QLineEdit()
        self.variant_input.setPlaceholderText("Optional (e.g. 30ml / 25mg, Matte Black)")
        core_form.addRow("Variant", self.variant_input)

        self.supplier_combo = QComboBox()
        self.supplier_combo.addItem("None (Optional)", None)
        for s in self._suppliers:
            self.supplier_combo.addItem(s.name, s.id)
        core_form.addRow("Default Supplier", self.supplier_combo)

        self.description_input = QTextEdit()
        self.description_input.setPlaceholderText("Optional product description or notes")
        self.description_input.setFixedHeight(68)
        core_form.addRow("Description", self.description_input)

        body.addWidget(core_group)

        # Pricing & Stock group
        stock_group = QGroupBox(f"Pricing ({self._currency}) & Stock Thresholds")
        stock_form = QFormLayout(stock_group)
        stock_form.setSpacing(10)

        self.purchase_price_spin = QDoubleSpinBox()
        self.purchase_price_spin.setRange(0.0, 9_999_999.99)
        self.purchase_price_spin.setDecimals(2)
        self.purchase_price_spin.setPrefix(f"{self._currency} ")
        stock_form.addRow("Purchase Cost *", self.purchase_price_spin)

        self.selling_price_spin = QDoubleSpinBox()
        self.selling_price_spin.setRange(0.0, 9_999_999.99)
        self.selling_price_spin.setDecimals(2)
        self.selling_price_spin.setPrefix(f"{self._currency} ")
        stock_form.addRow("Selling Price *", self.selling_price_spin)

        self.initial_qty_spin = QSpinBox()
        self.initial_qty_spin.setRange(0, 1_000_000)
        if self._is_edit:
            self.initial_qty_spin.setEnabled(False)
            self.initial_qty_spin.setToolTip(
                "Stock quantity cannot be edited directly. Use Adjust Stock for traceable adjustments."
            )
        qty_label = "Current Stock (Locked)" if self._is_edit else "Initial Stock Quantity *"
        stock_form.addRow(qty_label, self.initial_qty_spin)

        if self._is_edit:
            qty_hint = QLabel("Use 'Adjust Stock' in Inventory to change stock levels with an audit reason.")
            qty_hint.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
            stock_form.addRow("", qty_hint)

        self.min_stock_spin = QSpinBox()
        self.min_stock_spin.setRange(0, 100_000)
        self.min_stock_spin.setValue(5)
        stock_form.addRow("Min Stock Threshold *", self.min_stock_spin)

        self.active_check = QCheckBox("Product is active and available for retail operations")
        self.active_check.setChecked(True)
        stock_form.addRow("Status", self.active_check)

        body.addWidget(stock_group)

        # Dynamic Category-Specific Attributes Group
        self.attr_group = QGroupBox("Category-Specific Attributes")
        attr_outer = QVBoxLayout(self.attr_group)
        attr_outer.setContentsMargins(10, 12, 10, 10)
        self.attr_stack = QStackedWidget()
        attr_outer.addWidget(self.attr_stack)

        # 0: eliquid
        eliquid_page = QWidget()
        el_form = QFormLayout(eliquid_page)
        el_form.setSpacing(8)
        self.el_flavor = QLineEdit()
        self.el_flavor.setPlaceholderText("e.g. Mango Frost")
        self.el_size = QSpinBox()
        self.el_size.setRange(1, 5000)
        self.el_size.setValue(30)
        self.el_size.setSuffix(" ml")
        self.el_nic = QDoubleSpinBox()
        self.el_nic.setRange(0.0, 100.0)
        self.el_nic.setDecimals(1)
        self.el_nic.setValue(25.0)
        self.el_nic.setSuffix(" mg/ml")
        el_form.addRow("Flavor *", self.el_flavor)
        el_form.addRow("Bottle Size *", self.el_size)
        el_form.addRow("Nicotine Strength *", self.el_nic)

        # 1: disposable
        disp_page = QWidget()
        dp_form = QFormLayout(disp_page)
        dp_form.setSpacing(8)
        self.dp_model = QLineEdit()
        self.dp_model.setPlaceholderText("e.g. Pulse 9000")
        self.dp_puffs = QSpinBox()
        self.dp_puffs.setRange(1, 100_000)
        self.dp_puffs.setValue(5000)
        self.dp_puffs.setSuffix(" puffs")
        self.dp_color_variant = QLineEdit()
        self.dp_color_variant.setPlaceholderText("Optional flavor/color edition")
        dp_form.addRow("Model *", self.dp_model)
        dp_form.addRow("Puff Rating *", self.dp_puffs)
        dp_form.addRow("Color / Variant", self.dp_color_variant)

        # 2: pod_system
        pod_page = QWidget()
        ps_form = QFormLayout(pod_page)
        ps_form.setSpacing(8)
        self.ps_model = QLineEdit()
        self.ps_model.setPlaceholderText("e.g. Kestrel Pro 30W")
        self.ps_compat = QLineEdit()
        self.ps_compat.setPlaceholderText("e.g. XROS Series Pods (0.4 - 1.2 ohm)")
        self.ps_color = QLineEdit()
        self.ps_color.setPlaceholderText("Optional device finish/color")
        ps_form.addRow("Model *", self.ps_model)
        ps_form.addRow("Compatibility *", self.ps_compat)
        ps_form.addRow("Color", self.ps_color)

        # 3: coil
        coil_page = QWidget()
        cl_form = QFormLayout(coil_page)
        cl_form.setSpacing(8)
        self.cl_resistance = QLineEdit()
        self.cl_resistance.setPlaceholderText("e.g. 0.6 ohm")
        self.cl_compat = QLineEdit()
        self.cl_compat.setPlaceholderText("e.g. Caliburn G3 / GK3")
        cl_form.addRow("Resistance *", self.cl_resistance)
        cl_form.addRow("Compatibility *", self.cl_compat)

        # 4: accessory
        acc_page = QWidget()
        ac_form = QFormLayout(acc_page)
        ac_form.setSpacing(8)
        self.ac_type = QLineEdit()
        self.ac_type.setPlaceholderText("e.g. 18650 Battery, Replacement Glass, USB-C Cable")
        self.ac_specs = QLineEdit()
        self.ac_specs.setPlaceholderText("Optional specs (e.g. 3000mAh / 20A)")
        ac_form.addRow("Product Type *", self.ac_type)
        ac_form.addRow("Specifications", self.ac_specs)

        # 5: general (empty)
        gen_page = QWidget()

        self._attr_page_indices = {
            "eliquid": 0,
            "disposable": 1,
            "pod_system": 2,
            "coil": 3,
            "accessory": 4,
            "general": 5,
        }
        for page in (eliquid_page, disp_page, pod_page, coil_page, acc_page, gen_page):
            self.attr_stack.addWidget(page)

        body.addWidget(self.attr_group)
        outer.addWidget(scroll, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save Changes" if self._is_edit else "Create Product")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        outer.addLayout(btn_row)

    def _selected_attribute_type(self) -> str:
        cat_id = self.category_combo.currentData()
        for c in self._categories:
            if c.id == cat_id:
                return c.attribute_type
        return "general"

    def _on_category_changed(self) -> None:
        attr_type = self._selected_attribute_type()
        if attr_type == "general" or attr_type not in self._attr_page_indices:
            self.attr_group.setVisible(False)
            self.attr_stack.setCurrentIndex(5)
        else:
            self.attr_group.setVisible(True)
            self.attr_stack.setCurrentIndex(self._attr_page_indices[attr_type])

    def _populate_product(self, p: ProductDetail) -> None:
        self.name_input.setText(p.name)
        self.sku_input.setText(p.sku)

        b_idx = self.brand_combo.findData(p.brand_id)
        if b_idx >= 0:
            self.brand_combo.setCurrentIndex(b_idx)

        c_idx = self.category_combo.findData(p.category_id)
        if c_idx >= 0:
            self.category_combo.setCurrentIndex(c_idx)

        self.variant_input.setText(p.variant)
        if p.supplier_id is not None:
            s_idx = self.supplier_combo.findData(p.supplier_id)
            if s_idx >= 0:
                self.supplier_combo.setCurrentIndex(s_idx)

        self.description_input.setPlainText(p.description)
        self.purchase_price_spin.setValue(float(p.purchase_price))
        self.selling_price_spin.setValue(float(p.selling_price))
        self.initial_qty_spin.setValue(p.quantity)
        self.min_stock_spin.setValue(p.min_stock_threshold)
        self.active_check.setChecked(p.is_active)

        attrs = p.attributes or {}
        if p.attribute_type == "eliquid":
            self.el_flavor.setText(str(attrs.get("flavor", "")))
            self.el_size.setValue(int(attrs.get("bottle_size_ml", 30) or 30))
            self.el_nic.setValue(float(attrs.get("nicotine_strength", 0) or 0))
        elif p.attribute_type == "disposable":
            self.dp_model.setText(str(attrs.get("model", "")))
            self.dp_puffs.setValue(int(attrs.get("puff_rating", 5000) or 5000))
            self.dp_color_variant.setText(str(attrs.get("color_variant", "")))
        elif p.attribute_type == "pod_system":
            self.ps_model.setText(str(attrs.get("model", "")))
            self.ps_compat.setText(str(attrs.get("compatibility", "")))
            self.ps_color.setText(str(attrs.get("color", "")))
        elif p.attribute_type == "coil":
            self.cl_resistance.setText(str(attrs.get("resistance", "")))
            self.cl_compat.setText(str(attrs.get("compatibility", "")))
        elif p.attribute_type == "accessory":
            self.ac_type.setText(str(attrs.get("product_type", "")))
            self.ac_specs.setText(str(attrs.get("specifications", "")))

    def _collect_attributes(self) -> dict:
        attr_type = self._selected_attribute_type()
        if attr_type == "eliquid":
            return {
                "flavor": self.el_flavor.text().strip(),
                "bottle_size_ml": self.el_size.value(),
                "nicotine_strength": self.el_nic.value(),
            }
        if attr_type == "disposable":
            return {
                "model": self.dp_model.text().strip(),
                "puff_rating": self.dp_puffs.value(),
                "color_variant": self.dp_color_variant.text().strip(),
            }
        if attr_type == "pod_system":
            return {
                "model": self.ps_model.text().strip(),
                "compatibility": self.ps_compat.text().strip(),
                "color": self.ps_color.text().strip(),
            }
        if attr_type == "coil":
            return {
                "resistance": self.cl_resistance.text().strip(),
                "compatibility": self.cl_compat.text().strip(),
            }
        if attr_type == "accessory":
            return {
                "product_type": self.ac_type.text().strip(),
                "specifications": self.ac_specs.text().strip(),
            }
        return {}

    def _on_submit(self) -> None:
        if not self.name_input.text().strip():
            self.error_banner.show_error("Product name is required.")
            self.name_input.setFocus()
            return
        if not self.sku_input.text().strip():
            self.error_banner.show_error("SKU is required.")
            self.sku_input.setFocus()
            return
        if self.brand_combo.currentData() is None:
            self.error_banner.show_error("Please create/select an active brand first.")
            return
        if self.category_combo.currentData() is None:
            self.error_banner.show_error("Please select an active category.")
            return
        self.accept()

    def to_product_input(self) -> ProductInput:
        entered_purchase = Decimal(f"{self.purchase_price_spin.value():.2f}")
        purchase_price = entered_purchase
        if self._product is not None:
            orig_display = self._product.purchase_price.quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if entered_purchase == orig_display:
                purchase_price = self._product.purchase_price

        return ProductInput(
            name=self.name_input.text().strip(),
            sku=self.sku_input.text().strip().upper(),
            brand_id=self.brand_combo.currentData(),
            category_id=self.category_combo.currentData(),
            supplier_id=self.supplier_combo.currentData(),
            variant=self.variant_input.text().strip(),
            description=self.description_input.toPlainText().strip(),
            purchase_price=purchase_price,
            selling_price=Decimal(f"{self.selling_price_spin.value():.2f}"),
            initial_quantity=self.initial_qty_spin.value(),
            min_stock_threshold=self.min_stock_spin.value(),
            is_active=self.active_check.isChecked(),
            attributes=self._collect_attributes(),
        )
