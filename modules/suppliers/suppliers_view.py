"""Suppliers management screen with search, filtering, payable tracking, and archival."""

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

from modules.suppliers.supplier_dialogs import SupplierDetailDialog, SupplierFormDialog
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.supplier_service import SupplierService, SupplierSummary
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_number


class SuppliersView(QWidget):
    """Wholesale supplier directory and payable summary view."""

    data_changed = Signal()

    def __init__(
        self,
        supplier_service: SupplierService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
    ) -> None:
        super().__init__()
        self._service = supplier_service
        self._user = current_user
        self._currency = currency_code
        self._suppliers: list[SupplierSummary] = []

        self._build_ui()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(14)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search suppliers by name, contact, phone, or city...")
        self.search_input.setMinimumWidth(280)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self.refresh_data)
        toolbar.addWidget(self.search_input)

        self.status_combo = QComboBox()
        self.status_combo.addItem("Active Suppliers", "active")
        self.status_combo.addItem("Archived Suppliers", "archived")
        self.status_combo.addItem("All Suppliers", "all")
        self.status_combo.currentIndexChanged.connect(self.refresh_data)
        toolbar.addWidget(self.status_combo)

        toolbar.addStretch(1)

        self.count_label = QLabel("0 suppliers")
        self.count_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        toolbar.addWidget(self.count_label)

        self.add_btn = QPushButton(" Add Supplier")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setEnabled(self._user.has_permission("can_manage_suppliers"))
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            [
                "Supplier Name",
                "Contact",
                "Phone",
                "City",
                "Orders",
                "Total Purchased",
                "Total Paid",
                "Outstanding",
                "Pending Drafts",
                "Status",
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
        header.setSectionResizeMode(10, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(10, 220)

        self.empty_state = EmptyStateWidget(
            icon_name="suppliers",
            title="No suppliers found",
            message="Add wholesale suppliers to create purchase orders and track supplier payables.",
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
        self._suppliers = self._service.list_suppliers(
            search=self.search_input.text(),
            status_filter=status_filter,
            user=self._user,
        )
        self.count_label.setText(f"{len(self._suppliers)} supplier(s)")

        if not self._suppliers:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._suppliers))

        can_edit = self._user.has_permission("can_manage_suppliers")

        for row_idx, sup in enumerate(self._suppliers):
            self.table.setItem(row_idx, 0, QTableWidgetItem(sup.name))
            self.table.setItem(row_idx, 1, QTableWidgetItem(sup.contact_person or "—"))
            self.table.setItem(row_idx, 2, QTableWidgetItem(sup.phone or "—"))
            self.table.setItem(row_idx, 3, QTableWidgetItem(sup.city or "—"))
            self.table.setItem(row_idx, 4, QTableWidgetItem(format_number(sup.purchase_count)))
            self.table.setItem(
                row_idx,
                5,
                QTableWidgetItem(format_currency(sup.total_purchase_value, self._currency)),
            )
            self.table.setItem(
                row_idx,
                6,
                QTableWidgetItem(format_currency(sup.total_paid, self._currency)),
            )
            self.table.setItem(
                row_idx,
                7,
                QTableWidgetItem(format_currency(sup.outstanding_balance, self._currency)),
            )
            self.table.setItem(
                row_idx,
                8,
                QTableWidgetItem(format_currency(sup.pending_commitments, self._currency)),
            )
            self.table.setCellWidget(
                row_idx,
                9,
                make_badge(
                    "Active" if sup.is_active else "Archived",
                    "sage" if sup.is_active else "neutral",
                ),
            )

            actions_widget = QWidget()
            act_layout = QHBoxLayout(actions_widget)
            act_layout.setContentsMargins(4, 2, 4, 2)
            act_layout.setSpacing(6)

            det_btn = QPushButton("History")
            det_btn.setProperty("tableAction", True)
            det_btn.clicked.connect(lambda _c=False, s=sup: self._open_detail_dialog(s))
            act_layout.addWidget(det_btn)

            edit_btn = QPushButton("Edit")
            edit_btn.setProperty("tableAction", True)
            edit_btn.setEnabled(can_edit)
            edit_btn.clicked.connect(lambda _c=False, s=sup: self._open_edit_dialog(s))
            act_layout.addWidget(edit_btn)

            arch_btn = QPushButton("Archive" if sup.is_active else "Restore")
            arch_btn.setProperty("tableAction", True)
            arch_btn.setEnabled(can_edit)
            arch_btn.clicked.connect(lambda _c=False, s=sup: self._toggle_archive(s))
            act_layout.addWidget(arch_btn)

            self.table.setCellWidget(row_idx, 10, actions_widget)

        self.table.setSortingEnabled(was_sorting)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._suppliers):
            self._open_detail_dialog(self._suppliers[row])

    def _open_add_dialog(self) -> None:
        dlg = SupplierFormDialog(parent=self)
        while dlg.exec() == SupplierFormDialog.DialogCode.Accepted:
            try:
                created = self._service.create_supplier(self._user, dlg.to_supplier_input())
                self.banner.show_success(f"Supplier '{created.name}' created.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, sup: SupplierSummary) -> None:
        dlg = SupplierFormDialog(supplier=sup, parent=self)
        while dlg.exec() == SupplierFormDialog.DialogCode.Accepted:
            try:
                data = dlg.to_supplier_input()
                self._service.update_supplier(self._user, sup.id, data)
                self.banner.show_success(f"Supplier '{data.name}' updated.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _toggle_archive(self, sup: SupplierSummary) -> None:
        target_active = not sup.is_active
        verb = "Reactivate" if target_active else "Archive"
        note = (
            f"Reactivate '{sup.name}' so it can be selected for new purchases?"
            if target_active
            else (
                f"Archive '{sup.name}'? Historical purchase records will be preserved, "
                "and this supplier will be hidden from new purchase orders."
            )
        )
        if not confirm_action(self, f"{verb} Supplier", note, confirm_label=verb):
            return

        try:
            self._service.set_supplier_active(self._user, sup.id, target_active)
            self.banner.show_success(
                f"Supplier '{sup.name}' {'reactivated' if target_active else 'archived'}."
            )
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _open_detail_dialog(self, sup: SupplierSummary) -> None:
        purchases = self._service.get_supplier_purchases(sup.id, user=self._user)
        dlg = SupplierDetailDialog(sup, purchases, self._currency, parent=self)
        dlg.exec()
