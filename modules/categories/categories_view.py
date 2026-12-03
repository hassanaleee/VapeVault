"""Category management screen supporting CRUD, search, and archival."""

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

from modules.categories.category_dialogs import CategoryFormDialog, CategoryProductsDialog
from services.auth_service import AuthenticatedUser
from services.category_service import (
    ATTRIBUTE_TEMPLATE_LABELS,
    CategoryService,
    CategorySummary,
)
from services.exceptions import ServiceError
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_number


class CategoriesView(QWidget):
    """Category management screen backed by CategoryService."""

    data_changed = Signal()

    def __init__(
        self,
        category_service: CategoryService,
        current_user: AuthenticatedUser,
        currency_code: str = "PKR",
    ) -> None:
        super().__init__()
        self._service = category_service
        self._user = current_user
        self._currency = currency_code
        self._categories: list[CategorySummary] = []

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
        self.search_input.setPlaceholderText("Search categories...")
        self.search_input.setMinimumWidth(260)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self.refresh_data)
        toolbar.addWidget(self.search_input)

        self.status_combo = QComboBox()
        self.status_combo.addItem("Active Categories", "active")
        self.status_combo.addItem("Archived Categories", "archived")
        self.status_combo.addItem("All Categories", "all")
        self.status_combo.currentIndexChanged.connect(self.refresh_data)
        toolbar.addWidget(self.status_combo)

        toolbar.addStretch(1)

        self.count_label = QLabel("0 categories")
        self.count_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        toolbar.addWidget(self.count_label)

        self.add_btn = QPushButton(" Add Category")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setEnabled(self._user.has_permission("can_manage_categories"))
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        card = Card()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            [
                "Category",
                "Attribute Template",
                "Description",
                "Products",
                "Units",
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
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(6, 220)

        self.empty_state = EmptyStateWidget(
            icon_name="categories",
            title="No categories found",
            message="Create or restore categories to classify products and attribute fields.",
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
        self._categories = self._service.list_categories(
            search=search, status_filter=status_filter
        )
        self.count_label.setText(f"{len(self._categories)} category(ies)")

        if not self._categories:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._categories))

        can_edit = self._user.has_permission("can_manage_categories")

        for row_idx, cat in enumerate(self._categories):
            self.table.setItem(row_idx, 0, QTableWidgetItem(cat.name))
            tpl_label = ATTRIBUTE_TEMPLATE_LABELS.get(cat.attribute_type, cat.attribute_type)
            self.table.setItem(row_idx, 1, QTableWidgetItem(tpl_label.split(" (")[0]))
            self.table.setItem(row_idx, 2, QTableWidgetItem(cat.description or "—"))
            self.table.setItem(row_idx, 3, QTableWidgetItem(format_number(cat.product_count)))
            self.table.setItem(row_idx, 4, QTableWidgetItem(format_number(cat.total_units)))

            badge = make_badge(
                "Active" if cat.is_active else "Archived",
                "sage" if cat.is_active else "neutral",
            )
            self.table.setCellWidget(row_idx, 5, badge)

            actions_widget = QWidget()
            act_layout = QHBoxLayout(actions_widget)
            act_layout.setContentsMargins(4, 2, 4, 2)
            act_layout.setSpacing(6)

            view_btn = QPushButton("Products")
            view_btn.setProperty("tableAction", True)
            view_btn.clicked.connect(lambda _c=False, c=cat: self._open_products_dialog(c))
            act_layout.addWidget(view_btn)

            edit_btn = QPushButton("Edit")
            edit_btn.setProperty("tableAction", True)
            edit_btn.setEnabled(can_edit)
            edit_btn.clicked.connect(lambda _c=False, c=cat: self._open_edit_dialog(c))
            act_layout.addWidget(edit_btn)

            arch_btn = QPushButton("Archive" if cat.is_active else "Restore")
            arch_btn.setProperty("tableAction", True)
            arch_btn.setEnabled(can_edit)
            arch_btn.clicked.connect(lambda _c=False, c=cat: self._toggle_archive(c))
            act_layout.addWidget(arch_btn)

            self.table.setCellWidget(row_idx, 6, actions_widget)

        self.table.setSortingEnabled(was_sorting)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._categories):
            self._open_products_dialog(self._categories[row])

    def _open_add_dialog(self) -> None:
        dlg = CategoryFormDialog(parent=self)
        while dlg.exec() == CategoryFormDialog.DialogCode.Accepted:
            vals = dlg.values()
            try:
                created = self._service.create_category(self._user, **vals)
                self.banner.show_success(f"Category '{created.name}' created.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, cat: CategorySummary) -> None:
        dlg = CategoryFormDialog(category=cat, parent=self)
        while dlg.exec() == CategoryFormDialog.DialogCode.Accepted:
            vals = dlg.values()
            try:
                self._service.update_category(self._user, cat.id, **vals)
                self.banner.show_success(f"Category '{vals['name']}' updated.")
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _toggle_archive(self, cat: CategorySummary) -> None:
        target_active = not cat.is_active
        verb = "Reactivate" if target_active else "Archive"
        note = (
            f"Reactivate category '{cat.name}'?"
            if target_active
            else (
                f"Archive category '{cat.name}'? Existing products keep their category, "
                "and it will be excluded from new product creation."
            )
        )
        if not confirm_action(self, f"{verb} Category", note, confirm_label=verb):
            return

        try:
            self._service.set_category_active(self._user, cat.id, target_active)
            self.banner.show_success(
                f"Category '{cat.name}' {'reactivated' if target_active else 'archived'}."
            )
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))

    def _open_products_dialog(self, cat: CategorySummary) -> None:
        products = self._service.get_category_products(cat.id)
        dlg = CategoryProductsDialog(cat, products, self._currency, parent=self)
        dlg.exec()
