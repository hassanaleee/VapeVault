"""Operating Expenses management screen with category, date-range, and archival controls."""

from __future__ import annotations

import math
from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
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

from modules.expenses.expense_dialogs import (
    ExpenseCategoriesDialog,
    ExpenseDetailDialog,
    ExpenseFormDialog,
    VoidExpenseDialog,
)
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.expense_service import ExpenseItem, ExpenseService
from services.supplier_service import SupplierService
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_number


class ExpensesView(QWidget):
    """Full operating expenses tracking view backed by ExpenseService."""

    data_changed = Signal()
    PAGE_SIZE = 25

    def __init__(
        self,
        *,
        expense_service: ExpenseService,
        supplier_service: SupplierService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
    ) -> None:
        super().__init__()
        self._service = expense_service
        self._supplier_service = supplier_service
        self._user = current_user
        self._currency = currency_code

        self._page = 1
        self._total_count = 0
        self._expenses: list[ExpenseItem] = []

        self._build_ui()
        self.refresh_categories()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(12)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search expenses by title, category, or notes...")
        self.search_input.setMinimumWidth(210)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.search_input, stretch=1)

        self.category_filter = QComboBox()
        self.category_filter.setMinimumWidth(145)
        self.category_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.category_filter)

        self.date_check = QCheckBox("Date:")
        self.date_check.stateChanged.connect(self._on_date_toggle)
        toolbar.addWidget(self.date_check)

        self.start_date = QDateEdit(QDate.currentDate().addDays(-30))
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("dd MMM yy")
        self.start_date.setEnabled(False)
        self.start_date.dateChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.start_date)

        self.end_date = QDateEdit(QDate.currentDate())
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("dd MMM yy")
        self.end_date.setEnabled(False)
        self.end_date.dateChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.end_date)

        self.status_filter = QComboBox()
        self.status_filter.addItem("Active Expenses", "active")
        self.status_filter.addItem("Archived Expenses", "archived")
        self.status_filter.addItem("Voided Expenses", "voided")
        self.status_filter.addItem("All Expenses", "all")
        self.status_filter.currentIndexChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.status_filter)

        self.cat_btn = QPushButton("Categories")
        self.cat_btn.setProperty("variant", "secondary")
        self.cat_btn.clicked.connect(self._open_categories_dialog)
        toolbar.addWidget(self.cat_btn)

        self.add_btn = QPushButton(" Add Expense")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setEnabled(self._user.has_permission("can_manage_expenses"))
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 12)
        card_layout.setSpacing(10)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            [
                "Date",
                "Title",
                "Category",
                "Amount",
                "Payment Method",
                "Supplier",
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
        self.table.doubleClicked.connect(self._on_row_double_clicked)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(7, 255)

        self.empty_state = EmptyStateWidget(
            icon_name="expenses",
            title="No operating expenses recorded",
            message="Track rent, electricity, salaries, and transport expenses here for accurate net profit reporting.",
        )

        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        card_layout.addWidget(stack_host, stretch=1)

        pager = QHBoxLayout()
        self.summary_label = QLabel("0 expenses • Total: PKR 0.00")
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

    def refresh_categories(self) -> None:
        cur = self.category_filter.currentData()
        self.category_filter.blockSignals(True)
        self.category_filter.clear()
        self.category_filter.addItem("All Categories", "all")
        for c in self._service.list_categories(status_filter="all", user=self._user):
            label = c.name if c.is_active else f"{c.name} (Archived)"
            self.category_filter.addItem(label, c.name)
        if cur is not None:
            idx = self.category_filter.findData(cur)
            if idx >= 0:
                self.category_filter.setCurrentIndex(idx)
        self.category_filter.blockSignals(False)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

    def _on_date_toggle(self) -> None:
        enabled = self.date_check.isChecked()
        self.start_date.setEnabled(enabled)
        self.end_date.setEnabled(enabled)
        self._on_filter_changed()

    def _on_filter_changed(self) -> None:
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
        sd: date | None = None
        ed: date | None = None
        if self.date_check.isChecked():
            qs = self.start_date.date()
            qe = self.end_date.date()
            sd = date(qs.year(), qs.month(), qs.day())
            ed = date(qe.year(), qe.month(), qe.day())

        offset = (self._page - 1) * self.PAGE_SIZE
        result = self._service.list_expenses(
            search=self.search_input.text(),
            category=self.category_filter.currentData() or "all",
            start_date=sd,
            end_date=ed,
            active_filter=self.status_filter.currentData() or "active",
            limit=self.PAGE_SIZE,
            offset=offset,
            user=self._user,
        )
        self._expenses = result.items
        self._total_count = result.total_count

        total_pages = max(1, math.ceil(self._total_count / self.PAGE_SIZE))
        self.summary_label.setText(
            f"{format_number(self._total_count)} expense(s) • "
            f"Filtered Total: {format_currency(result.filtered_total, self._currency)}"
        )
        self.page_label.setText(f"Page {self._page} of {total_pages}")
        self.prev_btn.setEnabled(self._page > 1)
        self.next_btn.setEnabled(self._page < total_pages)

        if not self._expenses:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        self.table.setRowCount(len(self._expenses))
        can_manage = self._user.has_permission("can_manage_expenses")

        for idx, exp in enumerate(self._expenses):
            self.table.setItem(idx, 0, QTableWidgetItem(exp.expense_date.strftime("%d %b %Y")))
            self.table.setItem(idx, 1, QTableWidgetItem(exp.title))
            self.table.setItem(idx, 2, QTableWidgetItem(exp.category))
            self.table.setItem(
                idx, 3, QTableWidgetItem(format_currency(exp.amount, self._currency))
            )
            self.table.setItem(idx, 4, QTableWidgetItem(exp.payment_method))
            self.table.setItem(idx, 5, QTableWidgetItem(exp.supplier_name))
            self.table.setCellWidget(
                idx,
                6,
                make_badge(
                    "Voided"
                    if exp.is_voided
                    else ("Active" if exp.is_active else "Archived"),
                    "red"
                    if exp.is_voided
                    else ("sage" if exp.is_active else "neutral"),
                ),
            )

            act_w = QWidget()
            al = QHBoxLayout(act_w)
            al.setContentsMargins(4, 2, 4, 2)
            al.setSpacing(5)

            view_btn = QPushButton("View")
            view_btn.setProperty("tableAction", True)
            view_btn.clicked.connect(lambda _c=False, e=exp: self._open_detail(e))
            al.addWidget(view_btn)

            edit_btn = QPushButton("Edit")
            edit_btn.setProperty("tableAction", True)
            edit_btn.setEnabled(can_manage and not exp.is_voided)
            edit_btn.clicked.connect(lambda _c=False, e=exp: self._open_edit_dialog(e))
            al.addWidget(edit_btn)

            arch_btn = QPushButton("Archive" if exp.is_active else "Restore")
            arch_btn.setProperty("tableAction", True)
            arch_btn.setEnabled(can_manage and not exp.is_voided)
            arch_btn.clicked.connect(lambda _c=False, e=exp: self._toggle_archive(e))
            al.addWidget(arch_btn)

            void_btn = QPushButton("Void")
            void_btn.setProperty("tableAction", True)
            void_btn.setEnabled(can_manage and not exp.is_voided)
            void_btn.clicked.connect(lambda _c=False, e=exp: self._open_void_dialog(e))
            al.addWidget(void_btn)

            self.table.setCellWidget(idx, 7, act_w)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._expenses):
            self._open_detail(self._expenses[row])

    def _open_add_dialog(self) -> None:
        categories = self._service.list_category_choices(user=self._user)
        suppliers = self._supplier_service.list_active_choices(user=self._user)
        dlg = ExpenseFormDialog(
            categories=categories,
            suppliers=suppliers,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == ExpenseFormDialog.DialogCode.Accepted:
            try:
                created = self._service.create_expense(self._user, dlg.to_expense_input())
                self.banner.show_success(f"Expense '{created.title}' recorded.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, exp: ExpenseItem) -> None:
        categories = self._service.list_category_choices(
            include_name=exp.category, user=self._user
        )
        suppliers = self._supplier_service.list_active_choices(user=self._user)
        dlg = ExpenseFormDialog(
            categories=categories,
            suppliers=suppliers,
            expense=exp,
            currency_code=self._currency,
            parent=self,
        )
        while dlg.exec() == ExpenseFormDialog.DialogCode.Accepted:
            try:
                updated = self._service.update_expense(self._user, exp.id, dlg.to_expense_input())
                self.banner.show_success(f"Expense '{updated.title}' updated.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _toggle_archive(self, exp: ExpenseItem) -> None:
        target = not exp.is_active
        verb = "Restore" if target else "Archive"
        note = (
            f"Restore expense '{exp.title}' back to the active expense list?"
            if target
            else (
                f"Archive expense '{exp.title}'? It will be hidden from the active list while "
                "historical P&L totals remain unchanged. Use Void to reverse an error."
            )
        )
        if not confirm_action(self, f"{verb} Expense", note, confirm_label=verb):
            return
        try:
            self._service.set_expense_active(self._user, exp.id, target)
            self.banner.show_success(f"Expense '{exp.title}' {'restored' if target else 'archived'}.")
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _open_void_dialog(self, exp: ExpenseItem) -> None:
        dlg = VoidExpenseDialog(exp, self._currency, parent=self)
        if dlg.exec() == VoidExpenseDialog.DialogCode.Accepted:
            try:
                self._service.void_expense(self._user, exp.id, dlg.reason())
                self.banner.show_success(f"Expense '{exp.title}' voided and excluded from P&L.")
                self.refresh_data()
                self.data_changed.emit()
            except ServiceError as exc:
                self.banner.show_error(str(exc))

    def _open_detail(self, exp: ExpenseItem) -> None:
        dlg = ExpenseDetailDialog(exp, self._currency, parent=self)
        dlg.exec()

    def _open_categories_dialog(self) -> None:
        dlg = ExpenseCategoriesDialog(
            expense_service=self._service,
            current_user=self._user,
            currency_code=self._currency,
            parent=self,
        )
        dlg.exec()
        if dlg.changed:
            self.refresh_categories()
            self.refresh_data()
