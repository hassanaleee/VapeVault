"""Unified Sales workspace switching between POS Checkout and Sales History & Refunds."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from modules.sales.pos_view import PosView
from modules.sales.sales_history_view import SalesHistoryView
from services.auth_service import AuthenticatedUser
from services.category_service import CategoryService
from services.receipt_service import ReceiptService
from services.sales_service import SalesService
from services.settings_service import SettingsService


class SalesView(QWidget):
    """Top-level Sales screen hosting POS Checkout and Sales History & Refunds."""

    data_changed = Signal()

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
        self._build_ui(
            sales_service=sales_service,
            category_service=category_service,
            settings_service=settings_service,
            receipt_service=receipt_service,
            current_user=current_user,
        )

    def _build_ui(
        self,
        *,
        sales_service: SalesService,
        category_service: CategoryService,
        settings_service: SettingsService,
        receipt_service: ReceiptService,
        current_user: AuthenticatedUser,
    ) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 24)
        root.setSpacing(12)

        sub_nav = QHBoxLayout()
        sub_nav.setSpacing(8)
        self._tab_group = QButtonGroup(self)

        self.pos_tab_btn = QPushButton("Point of Sale (POS)")
        self.pos_tab_btn.setProperty("segment", True)
        self.pos_tab_btn.setCheckable(True)
        self.pos_tab_btn.setChecked(True)

        self.history_tab_btn = QPushButton("Sales History & Refunds")
        self.history_tab_btn.setProperty("segment", True)
        self.history_tab_btn.setCheckable(True)

        self._tab_group.addButton(self.pos_tab_btn, 0)
        self._tab_group.addButton(self.history_tab_btn, 1)
        self._tab_group.idClicked.connect(self._switch_tab)

        sub_nav.addWidget(self.pos_tab_btn)
        sub_nav.addWidget(self.history_tab_btn)
        sub_nav.addStretch(1)
        root.addLayout(sub_nav)

        self.stack = QStackedWidget()
        self.pos_view = PosView(
            sales_service=sales_service,
            category_service=category_service,
            settings_service=settings_service,
            receipt_service=receipt_service,
            current_user=current_user,
        )
        self.history_view = SalesHistoryView(
            sales_service=sales_service,
            settings_service=settings_service,
            receipt_service=receipt_service,
            current_user=current_user,
        )
        self.stack.addWidget(self.pos_view)
        self.stack.addWidget(self.history_view)
        root.addWidget(self.stack, stretch=1)

        self.pos_view.sale_completed.connect(self._on_sale_completed)
        self.history_view.data_changed.connect(self._on_refund_changed)

    def _switch_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if index == 0:
            self.pos_view.refresh_categories()
            self.pos_view.refresh_catalog()
        else:
            self.history_view.refresh_data()

    def _on_sale_completed(self, _sale) -> None:
        self.history_view.refresh_data()
        self.data_changed.emit()

    def _on_refund_changed(self) -> None:
        self.pos_view.refresh_catalog()
        self.data_changed.emit()

    def refresh_all(self) -> None:
        self.pos_view.refresh_settings()
        self.pos_view.refresh_categories()
        self.pos_view.refresh_catalog()
        self.history_view.refresh_settings()
        self.history_view.refresh_data()

    def set_search_filter(self, query: str) -> None:
        if self.stack.currentIndex() == 0:
            self.pos_view.set_search_filter(query)
        else:
            self.history_view.set_search_filter(query)
