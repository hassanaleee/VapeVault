"""Product details and immutable stock movement history dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.inventory.stock_adjustment_dialog import StockAdjustmentDialog
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.inventory_service import InventoryService, ProductDetail
from ui.assets.icons import get_icon
from ui.components.cards import Card
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_datetime_short


class ProductDetailDialog(QDialog):
    """Displays complete product specifications and its tracked stock movement ledger."""

    def __init__(
        self,
        *,
        inventory_service: InventoryService,
        current_user: AuthenticatedUser,
        product_id: int,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = inventory_service
        self._user = current_user
        self._product_id = product_id
        self._currency = currency_code
        self.stock_updated = False

        self.setWindowTitle("Product Details & Stock History")
        self.resize(860, 620)
        self.setModal(True)

        self._build_ui()
        self._load_data()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)

        self.banner = FeedbackBanner()
        layout.addWidget(self.banner)

        # Header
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

        self.status_badge_slot = QHBoxLayout()
        self.status_badge_slot.setSpacing(8)
        hdr.addLayout(self.status_badge_slot)

        self.adjust_btn = QPushButton(" Adjust Stock")
        self.adjust_btn.setProperty("variant", "primary")
        self.adjust_btn.setIcon(get_icon("sliders", color=Colors.TEXT_MAIN, size=14))
        self.adjust_btn.setEnabled(self._user.has_permission("can_adjust_stock"))
        self.adjust_btn.clicked.connect(self._open_adjustment)
        hdr.addWidget(self.adjust_btn)

        layout.addLayout(hdr)

        # Info card
        info_card = Card()
        info_layout = QGridLayout(info_card)
        info_layout.setContentsMargins(16, 14, 16, 14)
        info_layout.setHorizontalSpacing(20)
        info_layout.setVerticalSpacing(8)
        self._info_grid = info_layout
        layout.addWidget(info_card)

        # Movement history section
        hist_hdr = QLabel("Stock Movement History")
        hist_hdr.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(hist_hdr)

        self.history_table = QTableWidget(0, 7)
        self.history_table.setHorizontalHeaderLabels(
            [
                "Date & Time",
                "Movement Type",
                "Change",
                "Prev Qty",
                "New Qty",
                "Reason / Reference",
                "User",
            ]
        )
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.verticalHeader().setDefaultSectionSize(38)
        self.history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.setShowGrid(False)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.history_table, stretch=1)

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
        detail: ProductDetail = self._service.get_product_detail(
            self._product_id, user=self._user
        )
        self._detail = detail

        self.title_label.setText(detail.name)
        self.subtitle_label.setText(
            f"SKU: {detail.sku} • {detail.brand_name} • {detail.category_name}"
        )

        self._clear_layout(self.status_badge_slot)
        stock_tone = (
            "red"
            if detail.stock_status == "Out of Stock"
            else ("amber" if detail.stock_status == "Low Stock" else "sage")
        )
        self.status_badge_slot.addWidget(make_badge(detail.stock_status, stock_tone))
        self.status_badge_slot.addWidget(
            make_badge(
                "Active" if detail.is_active else "Archived",
                "sage" if detail.is_active else "neutral",
            )
        )

        self._clear_layout(self._info_grid)
        attrs_summary = (
            ", ".join(
                f"{k.replace('_', ' ').title()}: {v}"
                for k, v in detail.attributes.items()
                if str(v).strip() != ""
            )
            or "—"
        )
        allow_cost = (
            self._user.has_permission("can_manage_inventory")
            or self._user.has_permission("can_view_reports")
        )
        margin = detail.selling_price - detail.purchase_price
        pairs = [("Available Stock", f"{detail.quantity} unit(s)")]
        if allow_cost:
            pairs.extend(
                [
                    ("Stock Valuation", format_currency(detail.stock_valuation, self._currency)),
                    ("Avg Purchase Cost", format_currency(detail.purchase_price, self._currency)),
                ]
            )
        pairs.append(("Selling Price", format_currency(detail.selling_price, self._currency)))
        if allow_cost:
            pairs.append(("Unit Margin", format_currency(margin, self._currency)))
        pairs.extend(
            [
                ("Min Threshold", f"{detail.min_stock_threshold} unit(s)"),
                ("Variant", detail.variant or "—"),
                ("Supplier", detail.supplier_name),
                ("Created", format_datetime_short(detail.created_at)),
                ("Specifications", attrs_summary),
                ("Description", detail.description or "—"),
            ]
        )

        for idx, (label, val) in enumerate(pairs):
            row = idx // 2
            col_offset = (idx % 2) * 2
            k_lbl = QLabel(label)
            k_lbl.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
            v_lbl = QLabel(val)
            v_lbl.setWordWrap(True)
            v_lbl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {Colors.TEXT_MAIN};")
            self._info_grid.addWidget(k_lbl, row, col_offset)
            self._info_grid.addWidget(v_lbl, row, col_offset + 1)

        movements = self._service.get_stock_movements(self._product_id, user=self._user)
        self.history_table.setRowCount(len(movements))
        for idx, m in enumerate(movements):
            self.history_table.setItem(
                idx, 0, QTableWidgetItem(format_datetime_short(m.created_at))
            )
            tone = (
                "sage"
                if m.quantity_change > 0
                else ("red" if m.quantity_change < 0 else "neutral")
            )
            self.history_table.setCellWidget(idx, 1, make_badge(m.movement_label, tone))
            change_txt = f"{m.quantity_change:+d}"
            change_item = QTableWidgetItem(change_txt)
            change_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.history_table.setItem(idx, 2, change_item)
            self.history_table.setItem(idx, 3, QTableWidgetItem(str(m.quantity_before)))
            self.history_table.setItem(idx, 4, QTableWidgetItem(str(m.quantity_after)))
            self.history_table.setItem(idx, 5, QTableWidgetItem(m.notes or "—"))
            self.history_table.setItem(idx, 6, QTableWidgetItem(m.user_full_name))

    def _open_adjustment(self) -> None:
        dlg = StockAdjustmentDialog(
            product_name=self._detail.name,
            sku=self._detail.sku,
            current_quantity=self._detail.quantity,
            min_threshold=self._detail.min_stock_threshold,
            parent=self,
        )
        while dlg.exec() == StockAdjustmentDialog.DialogCode.Accepted:
            try:
                self._service.adjust_stock(
                    self._user,
                    self._detail.id,
                    quantity_change=dlg.quantity_change(),
                    reason=dlg.reason(),
                )
                self.stock_updated = True
                self.banner.show_success("Stock adjusted and movement recorded.")
                self._load_data()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))
