"""Primary maximized desktop application window managing auth and workspace navigation."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from database.connection import DatabaseManager
from database.migrations import DEFAULT_ADMIN_USERNAME
from modules.authentication.login_window import FirstRunSetupView, LoginView
from modules.brands.brands_view import BrandsView
from modules.categories.categories_view import CategoriesView
from modules.dashboard.dashboard_view import DashboardView
from modules.expenses.expenses_view import ExpensesView
from modules.inventory.inventory_view import InventoryView
from modules.purchases.purchases_view import PurchasesView
from modules.reports.reports_view import ReportsView
from modules.sales.sales_view import SalesView
from modules.settings.settings_view import SettingsView
from modules.suppliers.suppliers_view import SuppliersView
from modules.users.user_dialogs import ChangePasswordDialog, ForcePasswordChangeView
from modules.users.users_view import UsersView
from services.auth_service import AuthService, AuthenticatedUser
from services.backup_service import BackupService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.dashboard_service import DashboardService
from services.exceptions import ServiceError
from services.expense_service import ExpenseService
from services.inventory_service import InventoryService
from services.purchase_service import PurchaseService
from services.receipt_service import ReceiptService
from services.report_export_service import ReportExportService
from services.report_service import ReportService
from services.sales_service import SalesService
from services.settings_service import SettingsService, ShopProfile
from services.supplier_service import SupplierService
from services.user_service import ROLE_LABELS, UserService
from ui.assets.icons import get_app_icon, get_icon, get_pixmap
from ui.components.dialogs import FeedbackBanner
from ui.components.cards import MilestonePlaceholderView
from ui.styles.theme import Colors


@dataclass(frozen=True)
class NavItemSpec:
    key: str
    label: str
    subtitle: str
    icon: str
    permission: str
    milestone_note: str


NAV_SPECS: list[NavItemSpec] = [
    NavItemSpec(
        "dashboard",
        "Dashboard",
        "Store overview, inventory health, and daily sales performance",
        "dashboard",
        "can_view_dashboard",
        "",
    ),
    NavItemSpec(
        "inventory",
        "Inventory",
        "Product catalog, variants, stock thresholds, and movement history",
        "inventory",
        "can_manage_inventory",
        "Milestone 2: Product CRUD, category-specific attributes, stock alerts, and filtering.",
    ),
    NavItemSpec(
        "brands",
        "Brands",
        "Independent vape brands, valuations, and brand sales metrics",
        "brands",
        "can_manage_brands",
        "Milestone 2: Brand management, product linking, and brand valuation.",
    ),
    NavItemSpec(
        "categories",
        "Categories",
        "Editable product categories and attribute templates",
        "categories",
        "can_manage_categories",
        "Milestone 2: Category creation, editing, and archiving.",
    ),
    NavItemSpec(
        "sales",
        "Sales",
        "Point-of-sale checkout, cart, discounts, age check, and receipts",
        "sales",
        "can_sell",
        "Milestone 4: POS checkout, atomic stock deduction, refunds, and PDF receipts.",
    ),
    NavItemSpec(
        "purchases",
        "Purchases",
        "Supplier purchase orders, stock receiving, and weighted average cost",
        "purchases",
        "can_manage_purchases",
        "Milestone 3: Draft/Received/Cancelled purchase orders and weighted-average costing.",
    ),
    NavItemSpec(
        "suppliers",
        "Suppliers",
        "Wholesale distributors, contacts, and supplier purchase histories",
        "suppliers",
        "can_manage_suppliers",
        "Milestone 3: Supplier directory, archiving, and purchase summaries.",
    ),
    NavItemSpec(
        "expenses",
        "Expenses",
        "Operating expenses for accurate net profit reporting",
        "expenses",
        "can_manage_expenses",
        "Milestone 5: Expense tracking by category and date.",
    ),
    NavItemSpec(
        "reports",
        "Reports",
        "Sales, COGS, gross/net profit analytics, and PDF exports",
        "reports",
        "can_view_reports",
        "Milestone 5: Financial reporting, profit analytics, and PDF export.",
    ),
    NavItemSpec(
        "users",
        "Users & Permissions",
        "Staff accounts, role permissions, and security audit log",
        "users",
        "can_manage_users",
        "Milestone 6: Staff management, permission overrides, and audit trail.",
    ),
    NavItemSpec(
        "settings",
        "Settings",
        "Shop profile, checkout policies, and database backup & restore",
        "settings",
        "can_manage_settings",
        "Milestone 6: Store configuration, manual/auto backups, and validated restore.",
    ),
]


class MainWindow(QMainWindow):
    """Top-level maximized window switching between Login and authenticated Workspace."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        enforce_default_admin_reset: bool | None = None,
    ) -> None:
        super().__init__()
        self._db = db_manager
        if enforce_default_admin_reset is None:
            self._enforce_default_admin_reset = bool(getattr(sys, "frozen", False))
        else:
            self._enforce_default_admin_reset = bool(enforce_default_admin_reset)
        self._auth_service = AuthService(db_manager)
        self._dashboard_service = DashboardService(db_manager)
        self._brand_service = BrandService(db_manager)
        self._category_service = CategoryService(db_manager)
        self._inventory_service = InventoryService(db_manager)
        self._supplier_service = SupplierService(db_manager)
        self._purchase_service = PurchaseService(db_manager)
        self._sales_service = SalesService(db_manager)
        self._receipt_service = ReceiptService()
        self._expense_service = ExpenseService(db_manager)
        self._report_service = ReportService(db_manager)
        self._report_export_service = ReportExportService()
        self._backup_service = BackupService(db_manager)
        self._user_service = UserService(db_manager)
        self._settings_service = SettingsService(db_manager)
        self._shop_profile: ShopProfile = self._settings_service.get_shop_profile()
        self._current_user: AuthenticatedUser | None = None

        self.setWindowTitle(f"VapeVault — {self._shop_profile.shop_name}")
        self.setWindowIcon(get_app_icon())
        self.setMinimumSize(1120, 700)

        self._root_stack = QStackedWidget()
        self._root_stack.setObjectName("AppRoot")
        self.setCentralWidget(self._root_stack)

        self._setup_view = FirstRunSetupView(self._user_service, self._shop_profile.shop_name)
        self._setup_view.setup_completed.connect(self._on_initial_setup_completed)
        self._root_stack.addWidget(self._setup_view)

        self._login_view = LoginView(self._auth_service, self._shop_profile.shop_name)
        self._login_view.login_succeeded.connect(self._on_login_succeeded)
        self._root_stack.addWidget(self._login_view)

        self._force_pw_view = ForcePasswordChangeView(self._user_service)
        self._force_pw_view.password_updated.connect(self._enter_workspace)
        self._force_pw_view.cancelled_logout.connect(self._handle_logout)
        self._root_stack.addWidget(self._force_pw_view)

        self._workspace_widget: QWidget | None = None
        self._nav_buttons: dict[str, QPushButton] = {}
        self._page_map: dict[str, QWidget] = {}
        self._active_nav_key: str = "dashboard"

        if self._auth_service.needs_initial_setup():
            self._root_stack.setCurrentWidget(self._setup_view)
        else:
            self._root_stack.setCurrentWidget(self._login_view)

    def _on_initial_setup_completed(self, user: AuthenticatedUser) -> None:
        self._login_view.refresh_state()
        self._enter_workspace(user)

    def _on_login_succeeded(self, user: AuthenticatedUser) -> None:
        self._current_user = user
        self._shop_profile = self._settings_service.get_shop_profile()

        # In production/packaged builds enforce password reset even for legacy admin/admin123.
        is_initial_default_admin = (
            user.username == DEFAULT_ADMIN_USERNAME
            and self._auth_service.is_default_admin_credentials_active()
        )
        must_reset = user.must_change_password and (
            self._enforce_default_admin_reset or not is_initial_default_admin
        )
        if must_reset or (self._enforce_default_admin_reset and is_initial_default_admin):
            self._force_pw_view.load_user(user)
            self._root_stack.setCurrentWidget(self._force_pw_view)
            return

        self._enter_workspace(user)

    def _enter_workspace(self, user: AuthenticatedUser) -> None:
        self._current_user = user
        if self._workspace_widget is not None:
            self._root_stack.removeWidget(self._workspace_widget)
            self._workspace_widget.deleteLater()
            self._workspace_widget = None

        self._workspace_widget = self._build_workspace(user)
        self._root_stack.addWidget(self._workspace_widget)
        self._root_stack.setCurrentWidget(self._workspace_widget)
        self._navigate_to("dashboard" if user.has_permission("can_view_dashboard") else "sales")

    def _build_workspace(self, user: AuthenticatedUser) -> QWidget:
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Left Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(238)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 16, 14, 14)
        sb_layout.setSpacing(12)

        # Brand block
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo_box = QFrame()
        logo_box.setFixedSize(36, 36)
        logo_box.setStyleSheet(
            f"background-color: {Colors.PRIMARY}; "
            f"border: 1px solid {Colors.BORDER_STRONG}; border-radius: 8px;"
        )
        lb_layout = QVBoxLayout(logo_box)
        lb_layout.setContentsMargins(0, 0, 0, 0)
        lb_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lb_icon = QLabel()
        lb_icon.setPixmap(get_pixmap("vault", color=Colors.ACCENT_SAGE, size=18))
        lb_layout.addWidget(lb_icon)
        brand_row.addWidget(logo_box)

        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        b_title = QLabel("VapeVault")
        b_title.setObjectName("SidebarBrandTitle")
        b_sub = QLabel(self._shop_profile.shop_name)
        b_sub.setObjectName("SidebarBrandSubtitle")
        brand_text.addWidget(b_title)
        brand_text.addWidget(b_sub)
        brand_row.addLayout(brand_text)
        brand_row.addStretch(1)
        sb_layout.addLayout(brand_row)

        sb_divider = QFrame()
        sb_divider.setFixedHeight(1)
        sb_divider.setStyleSheet(f"background-color: {Colors.BORDER_SUBTLE};")
        sb_layout.addWidget(sb_divider)

        # Scrollable nav list
        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        nav_container = QWidget()
        nav_container.setStyleSheet("background-color: transparent;")
        nav_list = QVBoxLayout(nav_container)
        nav_list.setContentsMargins(0, 2, 0, 2)
        nav_list.setSpacing(4)

        self._nav_buttons.clear()
        self._page_map.clear()

        for spec in NAV_SPECS:
            permitted = self._has_nav_permission(user, spec.key)
            btn = QPushButton(f"  {spec.label}")
            btn.setProperty("navItem", True)
            btn.setProperty("active", False)
            btn.setCursor(
                Qt.CursorShape.PointingHandCursor
                if permitted
                else Qt.CursorShape.ForbiddenCursor
            )
            btn.setEnabled(permitted)
            if not permitted:
                btn.setToolTip("Requires administrator permission")
            icon_color = Colors.TEXT_SECONDARY if permitted else Colors.TEXT_MUTED
            btn.setIcon(get_icon(spec.icon, color=icon_color, size=16))
            btn.clicked.connect(lambda _checked=False, k=spec.key: self._navigate_to(k))
            nav_list.addWidget(btn)
            self._nav_buttons[spec.key] = btn

        nav_list.addStretch(1)
        nav_scroll.setWidget(nav_container)
        sb_layout.addWidget(nav_scroll, stretch=1)

        # Sidebar bottom status
        sb_footer = QFrame()
        sb_footer.setStyleSheet(
            f"background-color: {Colors.BG_MAIN}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 7px;"
        )
        sf_layout = QVBoxLayout(sb_footer)
        sf_layout.setContentsMargins(10, 8, 10, 8)
        sf_layout.setSpacing(2)
        sf_mode = QLabel("Offline Local Database")
        sf_mode.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {Colors.ACCENT_SAGE};"
        )
        sf_ver = QLabel("Milestone 6.2 • Users & Permissions")
        sf_ver.setStyleSheet(f"font-size: 10px; color: {Colors.TEXT_MUTED};")
        sf_layout.addWidget(sf_mode)
        sf_layout.addWidget(sf_ver)
        sb_layout.addWidget(sb_footer)

        layout.addWidget(sidebar)

        # Right Main Content Column
        right_col = QWidget()
        right_layout = QVBoxLayout(right_col)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        # Top Header Bar
        header = QFrame()
        header.setObjectName("TopHeader")
        header.setFixedHeight(64)
        hdr_layout = QHBoxLayout(header)
        hdr_layout.setContentsMargins(24, 10, 24, 10)
        hdr_layout.setSpacing(14)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self._header_title = QLabel("Dashboard")
        self._header_title.setObjectName("HeaderPageTitle")
        self._header_subtitle = QLabel("")
        self._header_subtitle.setObjectName("HeaderPageSubtitle")
        title_col.addWidget(self._header_title)
        title_col.addWidget(self._header_subtitle)
        hdr_layout.addLayout(title_col)

        hdr_layout.addStretch(1)

        # Search bar
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Search current view...")
        self._search_input.setFixedWidth(240)
        self._search_input.setClearButtonEnabled(True)
        self._search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._search_input.textChanged.connect(self._on_search_changed)
        hdr_layout.addWidget(self._search_input)

        # Current date badge
        date_pill = QFrame()
        date_pill.setStyleSheet(
            f"background-color: {Colors.BG_SURFACE}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 7px;"
        )
        dp_layout = QHBoxLayout(date_pill)
        dp_layout.setContentsMargins(10, 6, 10, 6)
        dp_layout.setSpacing(6)
        cal_lbl = QLabel()
        cal_lbl.setPixmap(get_pixmap("calendar", color=Colors.TEXT_SECONDARY, size=14))
        date_text = QLabel(datetime.now().strftime("%d %b %Y"))
        date_text.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        dp_layout.addWidget(cal_lbl)
        dp_layout.addWidget(date_text)
        hdr_layout.addWidget(date_pill)

        # Notifications button
        self._notif_btn = QPushButton(" Alerts")
        self._notif_btn.setProperty("variant", "secondary")
        self._notif_btn.setIcon(get_icon("bell", color=Colors.TEXT_SECONDARY, size=15))
        self._notif_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._notif_btn.clicked.connect(self._show_notifications_menu)
        hdr_layout.addWidget(self._notif_btn)

        # User Pill
        user_pill = QFrame()
        user_pill.setStyleSheet(
            f"background-color: {Colors.BG_SURFACE}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 7px;"
        )
        up_layout = QHBoxLayout(user_pill)
        up_layout.setContentsMargins(10, 5, 10, 5)
        up_layout.setSpacing(8)
        u_name = QLabel(user.full_name)
        u_name.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        role_lbl = ROLE_LABELS.get(user.role, user.role.capitalize())
        u_role = QLabel(role_lbl)
        u_role.setProperty(
            "badge",
            "sage" if user.role == "admin" else ("amber" if user.role == "manager" else "neutral"),
        )
        up_layout.addWidget(u_name)
        up_layout.addWidget(u_role)
        hdr_layout.addWidget(user_pill)

        # Self-service Change Password Button
        self._change_pw_btn = QPushButton("Password")
        self._change_pw_btn.setProperty("variant", "secondary")
        self._change_pw_btn.setIcon(get_icon("shield_check", color=Colors.TEXT_SECONDARY, size=14))
        self._change_pw_btn.setToolTip("Change your own account password")
        self._change_pw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._change_pw_btn.clicked.connect(self._open_change_own_password)
        hdr_layout.addWidget(self._change_pw_btn)

        # Logout Button
        logout_btn = QPushButton("Logout")
        logout_btn.setProperty("variant", "ghost")
        logout_btn.setIcon(get_icon("logout", color=Colors.TEXT_SECONDARY, size=15))
        logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        logout_btn.clicked.connect(self._handle_logout)
        hdr_layout.addWidget(logout_btn)

        right_layout.addWidget(header)

        # Content Stack — instantiate only modules the active user is permitted to open
        self._content_stack = QStackedWidget()
        self._dashboard_view: DashboardView | None = None
        self._inventory_view: InventoryView | None = None
        self._brands_view: BrandsView | None = None
        self._categories_view: CategoriesView | None = None
        self._purchases_view: PurchasesView | None = None
        self._suppliers_view: SuppliersView | None = None
        self._sales_view: SalesView | None = None
        self._expenses_view: ExpensesView | None = None
        self._reports_view: ReportsView | None = None
        self._settings_view: SettingsView | None = None
        self._users_view: UsersView | None = None

        if self._has_nav_permission(user, "dashboard"):
            self._dashboard_view = DashboardView(
                self._dashboard_service,
                self._shop_profile.currency_code,
                current_user=user,
            )
            self._page_map["dashboard"] = self._dashboard_view
            self._content_stack.addWidget(self._dashboard_view)

        if self._has_nav_permission(user, "inventory"):
            self._inventory_view = InventoryView(
                inventory_service=self._inventory_service,
                brand_service=self._brand_service,
                category_service=self._category_service,
                current_user=user,
                currency_code=self._shop_profile.currency_code,
            )
            self._page_map["inventory"] = self._inventory_view
            self._content_stack.addWidget(self._inventory_view)
            self._inventory_view.data_changed.connect(self._on_inventory_data_changed)

        if self._has_nav_permission(user, "brands"):
            self._brands_view = BrandsView(
                self._brand_service, user, self._shop_profile.currency_code
            )
            self._page_map["brands"] = self._brands_view
            self._content_stack.addWidget(self._brands_view)
            self._brands_view.data_changed.connect(self._on_catalog_data_changed)

        if self._has_nav_permission(user, "categories"):
            self._categories_view = CategoriesView(
                self._category_service, user, self._shop_profile.currency_code
            )
            self._page_map["categories"] = self._categories_view
            self._content_stack.addWidget(self._categories_view)
            self._categories_view.data_changed.connect(self._on_catalog_data_changed)

        if self._has_nav_permission(user, "purchases"):
            self._purchases_view = PurchasesView(
                purchase_service=self._purchase_service,
                supplier_service=self._supplier_service,
                current_user=user,
                currency_code=self._shop_profile.currency_code,
            )
            self._page_map["purchases"] = self._purchases_view
            self._content_stack.addWidget(self._purchases_view)
            self._purchases_view.data_changed.connect(self._on_purchase_data_changed)

        if self._has_nav_permission(user, "suppliers"):
            self._suppliers_view = SuppliersView(
                self._supplier_service, user, self._shop_profile.currency_code
            )
            self._page_map["suppliers"] = self._suppliers_view
            self._content_stack.addWidget(self._suppliers_view)
            self._suppliers_view.data_changed.connect(self._on_supplier_data_changed)

        if self._has_nav_permission(user, "sales"):
            self._sales_view = SalesView(
                sales_service=self._sales_service,
                category_service=self._category_service,
                settings_service=self._settings_service,
                receipt_service=self._receipt_service,
                current_user=user,
            )
            self._page_map["sales"] = self._sales_view
            self._content_stack.addWidget(self._sales_view)
            self._sales_view.data_changed.connect(self._on_sales_data_changed)

        if self._has_nav_permission(user, "expenses"):
            self._expenses_view = ExpensesView(
                expense_service=self._expense_service,
                supplier_service=self._supplier_service,
                current_user=user,
                currency_code=self._shop_profile.currency_code,
            )
            self._page_map["expenses"] = self._expenses_view
            self._content_stack.addWidget(self._expenses_view)
            self._expenses_view.data_changed.connect(self._on_expense_data_changed)

        if self._has_nav_permission(user, "reports"):
            self._reports_view = ReportsView(
                report_service=self._report_service,
                export_service=self._report_export_service,
                settings_service=self._settings_service,
                current_user=user,
            )
            self._page_map["reports"] = self._reports_view
            self._content_stack.addWidget(self._reports_view)

        if self._has_nav_permission(user, "settings"):
            self._settings_view = SettingsView(
                backup_service=self._backup_service,
                current_user=user,
                db_path_display=str(self._db.db_path or self._db.database_url),
            )
            self._page_map["settings"] = self._settings_view
            self._content_stack.addWidget(self._settings_view)
            self._settings_view.database_restored.connect(self._on_database_restored)

        if self._has_nav_permission(user, "users"):
            self._users_view = UsersView(
                user_service=self._user_service,
                current_user=user,
            )
            self._page_map["users"] = self._users_view
            self._content_stack.addWidget(self._users_view)
            self._users_view.current_user_updated.connect(self._on_current_user_updated)

        for spec in NAV_SPECS:
            if spec.key in self._page_map:
                continue
            placeholder = MilestonePlaceholderView(
                module_name=spec.label,
                milestone_label="Restricted Module",
                description="Your current role does not include permission to access this module.",
                icon_name=spec.icon,
            )
            self._page_map[spec.key] = placeholder
            self._content_stack.addWidget(placeholder)

        right_layout.addWidget(self._content_stack, stretch=1)
        layout.addWidget(right_col, stretch=1)

        self._update_notification_badge()
        return root

    def _has_nav_permission(self, user: AuthenticatedUser | None, key: str) -> bool:
        if user is None:
            return False
        spec = next((s for s in NAV_SPECS if s.key == key), None)
        if spec is None:
            return False
        if key == "settings":
            return user.has_permission("can_manage_settings") or user.has_permission(
                "can_backup_restore"
            )
        if key == "sales":
            return user.has_permission("can_sell") or user.has_permission("can_refund")
        return user.has_permission(spec.permission)

    def _navigate_to(self, key: str) -> None:
        if key not in self._page_map:
            return
        if self._current_user is not None and not self._has_nav_permission(self._current_user, key):
            return
        spec = next(s for s in NAV_SPECS if s.key == key)
        self._active_nav_key = key

        for nav_key, btn in self._nav_buttons.items():
            is_active = nav_key == key
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            nav_spec = next(s for s in NAV_SPECS if s.key == nav_key)
            if btn.isEnabled():
                color = Colors.ACCENT_SAGE if is_active else Colors.TEXT_SECONDARY
            else:
                color = Colors.TEXT_MUTED
            btn.setIcon(get_icon(nav_spec.icon, color=color, size=16))

        self._header_title.setText(spec.label)
        self._header_subtitle.setText(spec.subtitle)
        self._content_stack.setCurrentWidget(self._page_map[key])

        if self._search_input.text():
            self._search_input.blockSignals(True)
            self._search_input.clear()
            self._search_input.blockSignals(False)

        if key == "dashboard" and self._dashboard_view is not None:
            self._dashboard_view.set_search_filter("")
            self._dashboard_view.refresh_data()
            self._update_notification_badge()
        elif key == "inventory" and self._inventory_view is not None:
            self._inventory_view.refresh_filters()
            self._inventory_view.set_search_filter("")
            self._inventory_view.refresh_data()
        elif key == "brands" and self._brands_view is not None:
            self._brands_view.set_search_filter("")
            self._brands_view.refresh_data()
        elif key == "categories" and self._categories_view is not None:
            self._categories_view.set_search_filter("")
            self._categories_view.refresh_data()
        elif key == "purchases" and self._purchases_view is not None:
            self._purchases_view.refresh_filters()
            self._purchases_view.set_search_filter("")
            self._purchases_view.refresh_data()
        elif key == "suppliers" and self._suppliers_view is not None:
            self._suppliers_view.set_search_filter("")
            self._suppliers_view.refresh_data()
        elif key == "sales" and self._sales_view is not None:
            self._sales_view.refresh_all()
        elif key == "expenses" and self._expenses_view is not None:
            self._expenses_view.refresh_categories()
            self._expenses_view.set_search_filter("")
            self._expenses_view.refresh_data()
        elif key == "reports" and self._reports_view is not None:
            self._reports_view.refresh_data()
        elif key == "settings" and self._settings_view is not None:
            self._settings_view.refresh_data()
        elif key == "users" and self._users_view is not None:
            self._users_view.set_search_filter("")
            self._users_view.refresh_data()

    def _on_catalog_data_changed(self) -> None:
        if self._inventory_view is not None:
            self._inventory_view.refresh_filters()
            self._inventory_view.refresh_data()
        if self._sales_view is not None:
            self._sales_view.refresh_all()
        if self._reports_view is not None:
            self._reports_view.refresh_data()
        if self._dashboard_view is not None:
            self._dashboard_view.refresh_data()
        self._update_notification_badge()

    def _on_inventory_data_changed(self) -> None:
        if self._brands_view is not None:
            self._brands_view.refresh_data()
        if self._categories_view is not None:
            self._categories_view.refresh_data()
        if self._sales_view is not None:
            self._sales_view.refresh_all()
        if self._reports_view is not None:
            self._reports_view.refresh_data()
        if self._dashboard_view is not None:
            self._dashboard_view.refresh_data()
        self._update_notification_badge()

    def _on_supplier_data_changed(self) -> None:
        if self._purchases_view is not None:
            self._purchases_view.refresh_filters()
            self._purchases_view.refresh_data()
        if self._reports_view is not None:
            self._reports_view.refresh_data()
        if self._dashboard_view is not None:
            self._dashboard_view.refresh_data()

    def _on_purchase_data_changed(self) -> None:
        if self._inventory_view is not None:
            self._inventory_view.refresh_data()
        if self._suppliers_view is not None:
            self._suppliers_view.refresh_data()
        if self._brands_view is not None:
            self._brands_view.refresh_data()
        if self._sales_view is not None:
            self._sales_view.refresh_all()
        if self._reports_view is not None:
            self._reports_view.refresh_data()
        if self._dashboard_view is not None:
            self._dashboard_view.refresh_data()
        self._update_notification_badge()

    def _on_sales_data_changed(self) -> None:
        if self._inventory_view is not None:
            self._inventory_view.refresh_data()
        if self._brands_view is not None:
            self._brands_view.refresh_data()
        if self._reports_view is not None:
            self._reports_view.refresh_data()
        if self._dashboard_view is not None:
            self._dashboard_view.refresh_data()
        self._update_notification_badge()

    def _on_expense_data_changed(self) -> None:
        if self._reports_view is not None:
            self._reports_view.refresh_data()
        if self._dashboard_view is not None:
            self._dashboard_view.refresh_data()

    def _on_database_restored(self) -> None:
        """Re-sync shop profile, active user state, and all workspace views after DB restore."""
        self._shop_profile = self._settings_service.get_shop_profile()
        self.setWindowTitle(f"VapeVault — {self._shop_profile.shop_name}")
        if self._current_user is not None:
            reloaded = self._auth_service.get_active_user_by_username(self._current_user.username)
            if reloaded is None:
                self._current_user = None
                self._login_view.refresh_state()
                self._root_stack.setCurrentWidget(self._login_view)
                return
            self._enter_workspace(reloaded)
            return

        self._update_notification_badge()

    def _on_current_user_updated(self) -> None:
        if self._current_user is None:
            return
        reloaded = self._auth_service.get_active_user_by_username(self._current_user.username)
        if reloaded is None:
            self._handle_logout()
            return
        self._enter_workspace(reloaded)

    def _open_change_own_password(self) -> None:
        if self._current_user is None:
            return
        dlg = ChangePasswordDialog(self._current_user.username, parent=self)
        while dlg.exec() == ChangePasswordDialog.DialogCode.Accepted:
            cur_pw, new_pw = dlg.values()
            try:
                updated = self._user_service.change_own_password(
                    self._current_user, cur_pw, new_pw
                )
                self._current_user = updated
                self._login_view.refresh_state()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _on_search_changed(self, text: str) -> None:
        current_page = self._page_map.get(self._active_nav_key)
        if current_page is not None and hasattr(current_page, "set_search_filter"):
            current_page.set_search_filter(text)

    def _update_notification_badge(self) -> None:
        if self._current_user is not None and not self._current_user.has_permission(
            "can_view_dashboard"
        ):
            self._notif_btn.setText(" Alerts")
            self._notif_btn.setIcon(
                get_icon("bell", color=Colors.TEXT_SECONDARY, size=15)
            )
            return
        snapshot = self._dashboard_service.get_snapshot(chart_days=7, user=self._current_user)
        alert_count = snapshot.low_stock_count + snapshot.out_of_stock_count
        if alert_count > 0:
            self._notif_btn.setText(f" Alerts ({alert_count})")
            self._notif_btn.setIcon(
                get_icon("bell", color=Colors.WARNING_AMBER, size=15)
            )
        else:
            self._notif_btn.setText(" Alerts")
            self._notif_btn.setIcon(
                get_icon("bell", color=Colors.TEXT_SECONDARY, size=15)
            )

    def _show_notifications_menu(self) -> None:
        if self._current_user is not None and not self._current_user.has_permission(
            "can_view_dashboard"
        ):
            return
        snapshot = self._dashboard_service.get_snapshot(chart_days=7, user=self._current_user)
        menu = QMenu(self)
        if not snapshot.low_stock_items:
            action = menu.addAction("All inventory stock levels are healthy")
            action.setEnabled(False)
        else:
            header_act = menu.addAction(
                f"Stock Alerts ({snapshot.low_stock_count} low, {snapshot.out_of_stock_count} out)"
            )
            header_act.setEnabled(False)
            menu.addSeparator()
            can_open_inv = self._has_nav_permission(self._current_user, "inventory")
            for item in snapshot.low_stock_items:
                label = (
                    f"{item.name} ({item.sku}) — {item.quantity} left "
                    f"(min {item.min_stock_threshold})"
                )
                act = menu.addAction(label)
                if can_open_inv:
                    act.triggered.connect(lambda _c=False: self._navigate_to("inventory"))
                else:
                    act.setEnabled(False)

        pos = self._notif_btn.mapToGlobal(self._notif_btn.rect().bottomLeft())
        menu.exec(pos)

    def _handle_logout(self) -> None:
        if self._current_user is not None:
            self._auth_service.record_logout(self._current_user)
            self._current_user = None
        self._login_view.refresh_state()
        self._root_stack.setCurrentWidget(self._login_view)
