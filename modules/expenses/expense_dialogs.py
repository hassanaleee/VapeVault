"""Modal dialogs for creating/editing expenses, inspecting details, and managing expense categories."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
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

from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.expense_service import (
    ExpenseCategorySummary,
    ExpenseInput,
    ExpenseItem,
    ExpenseService,
)
from services.supplier_service import SupplierChoice
from ui.components.cards import Card
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_currency, format_datetime_short


PAYMENT_METHODS = ["Cash", "Bank Transfer", "Card", "Cheque", "JazzCash / Easypaisa", "Other"]


class ExpenseFormDialog(QDialog):
    """Modal for recording or editing a business operating expense."""

    def __init__(
        self,
        *,
        categories: list[str],
        suppliers: list[SupplierChoice],
        expense: ExpenseItem | None = None,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._expense = expense
        self._currency = currency_code

        self.setWindowTitle("Edit Expense" if expense else "Add Operating Expense")
        self.setMinimumWidth(520)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        title = QLabel("Edit Expense Record" if expense else "Record Operating Expense")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(title)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)

        self.title_input = QLineEdit(expense.title if expense else "")
        self.title_input.setPlaceholderText("e.g. December Shop Rent, WAPDA Bill")
        form.addRow("Expense Title *", self.title_input)

        self.category_combo = QComboBox()
        for c in categories:
            self.category_combo.addItem(c, c)
        if expense:
            idx = self.category_combo.findData(expense.category)
            if idx >= 0:
                self.category_combo.setCurrentIndex(idx)
        form.addRow("Category *", self.category_combo)

        self.amount_spin = QDoubleSpinBox()
        self.amount_spin.setRange(0.01, 9_999_999.99)
        self.amount_spin.setDecimals(2)
        self.amount_spin.setPrefix(f"{currency_code} ")
        if expense:
            self.amount_spin.setValue(float(expense.amount))
        form.addRow("Amount *", self.amount_spin)

        self.date_edit = QDateEdit(
            QDate(
                expense.expense_date.year,
                expense.expense_date.month,
                expense.expense_date.day,
            )
            if expense
            else QDate.currentDate()
        )
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd MMM yyyy")
        form.addRow("Expense Date *", self.date_edit)

        self.method_combo = QComboBox()
        self.method_combo.addItems(PAYMENT_METHODS)
        if expense:
            idx = self.method_combo.findText(expense.payment_method)
            if idx >= 0:
                self.method_combo.setCurrentIndex(idx)
        form.addRow("Payment Method", self.method_combo)

        self.supplier_combo = QComboBox()
        self.supplier_combo.addItem("None (General Expense)", None)
        for s in suppliers:
            self.supplier_combo.addItem(s.name, s.id)
        if expense and expense.supplier_id is not None:
            idx = self.supplier_combo.findData(expense.supplier_id)
            if idx >= 0:
                self.supplier_combo.setCurrentIndex(idx)
        form.addRow("Supplier (Optional)", self.supplier_combo)

        self.desc_input = QLineEdit(expense.description if expense else "")
        self.desc_input.setPlaceholderText("Short summary or invoice reference")
        form.addRow("Description", self.desc_input)

        self.notes_input = QTextEdit()
        self.notes_input.setPlaceholderText("Optional internal notes")
        self.notes_input.setFixedHeight(72)
        if expense:
            self.notes_input.setPlainText(expense.notes)
        form.addRow("Notes", self.notes_input)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save Changes" if expense else "Save Expense")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _on_submit(self) -> None:
        if not self.title_input.text().strip():
            self.error_banner.show_error("Expense title is required.")
            self.title_input.setFocus()
            return
        if not self.category_combo.currentData():
            self.error_banner.show_error("Please select an expense category.")
            return
        if self.amount_spin.value() <= 0:
            self.error_banner.show_error("Expense amount must be greater than zero.")
            return
        self.accept()

    def to_expense_input(self) -> ExpenseInput:
        qd = self.date_edit.date()
        return ExpenseInput(
            title=self.title_input.text().strip(),
            category=str(self.category_combo.currentData()),
            amount=Decimal(f"{self.amount_spin.value():.2f}"),
            expense_date=date(qd.year(), qd.month(), qd.day()),
            payment_method=self.method_combo.currentText(),
            description=self.desc_input.text().strip(),
            notes=self.notes_input.toPlainText().strip(),
            supplier_id=self.supplier_combo.currentData(),
        )


class ExpenseDetailDialog(QDialog):
    """Read-only detail modal showing full expense metadata."""

    def __init__(
        self,
        expense: ExpenseItem,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Expense Details — {expense.title}")
        self.setMinimumWidth(520)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        t_lbl = QLabel(expense.title)
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)
        hdr.addWidget(
            make_badge(
                "Voided"
                if expense.is_voided
                else ("Active" if expense.is_active else "Archived"),
                "red"
                if expense.is_voided
                else ("sage" if expense.is_active else "neutral"),
            )
        )
        layout.addLayout(hdr)

        card = Card()
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        rows = [
            ("Category", expense.category),
            ("Amount", format_currency(expense.amount, currency_code)),
            ("Expense Date", expense.expense_date.strftime("%d %b %Y")),
            ("Payment Method", expense.payment_method),
            ("Supplier", expense.supplier_name),
            ("Recorded By", expense.created_by_name),
            ("Created At", format_datetime_short(expense.created_at)),
            ("Last Updated", format_datetime_short(expense.updated_at)),
            ("Description", expense.description or "—"),
            ("Notes", expense.notes or "—"),
        ]
        if expense.is_voided:
            rows.extend(
                [
                    ("Voided By", expense.voided_by_name or "System"),
                    (
                        "Voided At",
                        format_datetime_short(expense.voided_at) if expense.voided_at else "—",
                    ),
                    ("Void Reason", expense.void_reason or "—"),
                ]
            )
        for idx, (k, v) in enumerate(rows):
            kl = QLabel(k)
            kl.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
            vl = QLabel(v)
            vl.setWordWrap(True)
            vl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {Colors.TEXT_MAIN};")
            grid.addWidget(kl, idx, 0)
            grid.addWidget(vl, idx, 1)
        layout.addWidget(card)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)


class ExpenseCategoriesDialog(QDialog):
    """Modal for adding, editing, and archiving expense categories."""

    def __init__(
        self,
        *,
        expense_service: ExpenseService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = expense_service
        self._user = current_user
        self._currency = currency_code
        self.changed = False

        self.setWindowTitle("Expense Categories")
        self.resize(680, 480)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        self.banner = FeedbackBanner()
        layout.addWidget(self.banner)

        add_row = QHBoxLayout()
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("New category name (e.g. Packaging, Security)")
        self.desc_input = QLineEdit()
        self.desc_input.setPlaceholderText("Optional description")
        add_btn = QPushButton("Add Category")
        add_btn.setProperty("variant", "primary")
        add_btn.setEnabled(self._user.has_permission("can_manage_expenses"))
        add_btn.clicked.connect(self._add_category)
        add_row.addWidget(self.name_input, stretch=1)
        add_row.addWidget(self.desc_input, stretch=1)
        add_row.addWidget(add_btn)
        layout.addLayout(add_row)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Category", "Description", "Expenses", "Total", "Status", "Actions"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 150)
        layout.addWidget(self.table, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

        self._refresh()

    def _refresh(self) -> None:
        cats: list[ExpenseCategorySummary] = self._service.list_categories(
            status_filter="all", user=self._user
        )
        self.table.setRowCount(len(cats))
        can_manage = self._user.has_permission("can_manage_expenses")
        for idx, c in enumerate(cats):
            self.table.setItem(idx, 0, QTableWidgetItem(c.name))
            self.table.setItem(idx, 1, QTableWidgetItem(c.description or "—"))
            self.table.setItem(idx, 2, QTableWidgetItem(str(c.expense_count)))
            self.table.setItem(
                idx, 3, QTableWidgetItem(format_currency(c.total_amount, self._currency))
            )
            self.table.setCellWidget(
                idx,
                4,
                make_badge(
                    "Active" if c.is_active else "Archived",
                    "sage" if c.is_active else "neutral",
                ),
            )
            act_w = QWidget()
            al = QHBoxLayout(act_w)
            al.setContentsMargins(4, 2, 4, 2)
            al.setSpacing(5)
            toggle_btn = QPushButton("Archive" if c.is_active else "Restore")
            toggle_btn.setProperty("tableAction", True)
            toggle_btn.setEnabled(can_manage)
            toggle_btn.clicked.connect(lambda _c=False, cat=c: self._toggle(cat))
            al.addWidget(toggle_btn)
            self.table.setCellWidget(idx, 5, act_w)

    def _add_category(self) -> None:
        try:
            created = self._service.create_category(
                self._user,
                name=self.name_input.text(),
                description=self.desc_input.text(),
            )
            self.name_input.clear()
            self.desc_input.clear()
            self.changed = True
            self.banner.show_success(f"Expense category '{created.name}' added.")
            self._refresh()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _toggle(self, cat: ExpenseCategorySummary) -> None:
        target = not cat.is_active
        verb = "Restore" if target else "Archive"
        if not confirm_action(
            self,
            f"{verb} Expense Category",
            f"{verb} '{cat.name}'? Existing expense records retain their historical category.",
            confirm_label=verb,
        ):
            return
        try:
            self._service.set_category_active(self._user, cat.id, target)
            self.changed = True
            self.banner.show_success(f"Category '{cat.name}' updated.")
            self._refresh()
        except ServiceError as exc:
            self.banner.show_error(str(exc))


class VoidExpenseDialog(QDialog):
    """Modal capturing a mandatory reason before explicitly voiding/reversing an expense."""

    def __init__(
        self,
        expense: ExpenseItem,
        currency_code: str = "PKR",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Void Operating Expense")
        self.setMinimumWidth(460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        hdr = QLabel(f"Void '{expense.title}' ({format_currency(expense.amount, currency_code)})")
        hdr.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        hdr.setWordWrap(True)
        layout.addWidget(hdr)

        note = QLabel(
            "Voiding reverses this expense from P&L and Dashboard totals while keeping an "
            "immutable audit record. This action cannot be undone."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        layout.addWidget(note)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        self.reason_input = QLineEdit()
        self.reason_input.setPlaceholderText("Enter mandatory void/correction reason...")
        layout.addWidget(self.reason_input)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        confirm_btn = QPushButton("Void Expense")
        confirm_btn.setProperty("variant", "danger")
        confirm_btn.clicked.connect(self._on_confirm)
        btns.addWidget(confirm_btn)
        layout.addLayout(btns)

    def _on_confirm(self) -> None:
        if not self.reason_input.text().strip():
            self.error_banner.show_error("Please provide a reason for voiding this expense.")
            self.reason_input.setFocus()
            return
        self.accept()

    def reason(self) -> str:
        return self.reason_input.text().strip()
