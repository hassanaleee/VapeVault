"""Milestone 6.2 verification tests: User Management, Roles (Admin/Manager/Cashier), Live Session Revocation, Passwords, and Audit Safety."""

from __future__ import annotations

import os
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from database.connection import DatabaseManager
from database.migrations import (
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    initialize_database,
    resolve_role_permissions,
)
from database.models import AuditLog, User
from services.auth_service import AuthService
from services.backup_service import BackupService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.dashboard_service import DashboardService
from services.exceptions import (
    DuplicateError,
    PermissionDeniedError,
    ValidationError,
)
from services.expense_service import ExpenseInput, ExpenseService
from services.inventory_service import InventoryService, ProductInput
from services.purchase_service import PurchaseInput, PurchaseItemInput, PurchaseService
from services.report_service import ReportService
from services.sales_service import CheckoutInput, CheckoutItemInput, SalesService
from services.supplier_service import SupplierInput, SupplierService
from services.user_service import (
    UserCreateInput,
    UserService,
    UserUpdateInput,
)


@pytest.fixture()
def m62_ctx(tmp_path: Path):
    db_path = tmp_path / "m62_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)

    auth = AuthService(manager)
    admin = auth.authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None

    user_svc = UserService(manager)
    brand_svc = BrandService(manager)
    cat_svc = CategoryService(manager)
    inv_svc = InventoryService(manager)
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    sales_svc = SalesService(manager)
    exp_svc = ExpenseService(manager)
    rep_svc = ReportService(manager)
    backup_svc = BackupService(manager)

    mgr_sum = user_svc.create_user(
        admin,
        UserCreateInput(
            username="ali.manager",
            full_name="Ali Manager",
            password="Manager@123",
            role="manager",
        ),
    )
    cashier_sum = user_svc.create_user(
        admin,
        UserCreateInput(
            username="sara.cashier",
            full_name="Sara Cashier",
            password="Cashier@123",
            role="cashier",
        ),
    )

    mgr_auth = auth.authenticate("ali.manager", "Manager@123")
    cashier_auth = auth.authenticate("sara.cashier", "Cashier@123")
    assert mgr_auth is not None and cashier_auth is not None

    brand = brand_svc.create_brand(admin, name="Uwell")
    pod_cat = next(c for c in cat_svc.list_categories() if c.name == "Pod Systems")
    prod = inv_svc.create_product(
        admin,
        ProductInput(
            name="Caliburn GK3",
            sku="UWL-GK3-01",
            brand_id=brand.id,
            category_id=pod_cat.id,
            purchase_price=Decimal("3200.00"),
            selling_price=Decimal("4800.00"),
            initial_quantity=20,
            attributes={"model": "GK3", "compatibility": "G3 Pods", "color": "Black"},
        ),
    )
    sup = sup_svc.create_supplier(admin, SupplierInput(name="Lahore Wholesale"))

    yield {
        "manager": manager,
        "tmp_path": tmp_path,
        "auth": auth,
        "admin": admin,
        "mgr_sum": mgr_sum,
        "mgr_auth": mgr_auth,
        "cashier_sum": cashier_sum,
        "cashier_auth": cashier_auth,
        "user_svc": user_svc,
        "brand_svc": brand_svc,
        "inv_svc": inv_svc,
        "sup_svc": sup_svc,
        "purch_svc": purch_svc,
        "sales_svc": sales_svc,
        "exp_svc": exp_svc,
        "rep_svc": rep_svc,
        "backup_svc": backup_svc,
        "brand": brand,
        "pod_cat": pod_cat,
        "prod": prod,
        "sup": sup,
    }
    manager.dispose()


# 1 & 2
def test_admin_can_create_user_search_and_reject_duplicate_username(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    user_svc: UserService = m62_ctx["user_svc"]

    created = user_svc.create_user(
        admin,
        UserCreateInput(
            username="Bilal.Staff",
            full_name="Bilal Ahmed",
            password="StaffPass@99",
            role="cashier",
        ),
    )
    assert created.username == "bilal.staff"
    assert created.role == "cashier"
    assert created.role_label == "Cashier"
    assert created.is_active is True
    assert created.created_at is not None

    # Search by display name or username
    found = user_svc.list_users(admin, search="Bilal")
    assert [u.username for u in found] == ["bilal.staff"]

    # Duplicate rejected (case-insensitive)
    with pytest.raises(DuplicateError):
        user_svc.create_user(
            admin,
            UserCreateInput(
                username="BILAL.STAFF",
                full_name="Duplicate",
                password="Another@123",
                role="cashier",
            ),
        )


# 3, 4, 5, 6, 7, 8, 9
def test_roles_and_service_permissions_enforced_across_all_modules(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    mgr = m62_ctx["mgr_auth"]
    cashier = m62_ctx["cashier_auth"]
    tmp_path: Path = m62_ctx["tmp_path"]
    today = date.today()

    user_svc: UserService = m62_ctx["user_svc"]
    inv_svc: InventoryService = m62_ctx["inv_svc"]
    purch_svc: PurchaseService = m62_ctx["purch_svc"]
    sales_svc: SalesService = m62_ctx["sales_svc"]
    exp_svc: ExpenseService = m62_ctx["exp_svc"]
    rep_svc: ReportService = m62_ctx["rep_svc"]
    backup_svc: BackupService = m62_ctx["backup_svc"]
    sup = m62_ctx["sup"]
    prod = m62_ctx["prod"]

    # Cashier restrictions (4, 5, 6): POS allowed; inventory, purchases, expenses, reports, users, backup/restore denied
    c_sale = sales_svc.complete_checkout(
        cashier,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod.id, quantity=1)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("4800.00"),
            age_verified=True,
        ),
    )
    assert c_sale.total_amount == Decimal("4800.00")

    with pytest.raises(PermissionDeniedError):
        rep_svc.get_profit_loss_report(today, today, user=cashier)
    with pytest.raises(PermissionDeniedError):
        inv_svc.create_product(
            cashier,
            ProductInput(
                name="Blocked",
                sku="BLK-1",
                brand_id=m62_ctx["brand"].id,
                category_id=m62_ctx["pod_cat"].id,
                purchase_price=Decimal("100"),
                selling_price=Decimal("200"),
            ),
        )
    with pytest.raises(PermissionDeniedError):
        purch_svc.create_purchase_draft(
            cashier,
            PurchaseInput(
                supplier_id=sup.id,
                items=[PurchaseItemInput(product_id=prod.id, quantity=1, unit_cost=Decimal("100.00"))],
            ),
        )
    with pytest.raises(PermissionDeniedError):
        exp_svc.create_expense(
            cashier,
            ExpenseInput(title="Blocked", category="Other", amount=Decimal("100.00"), expense_date=today),
        )
    with pytest.raises(PermissionDeniedError):
        backup_svc.create_backup(cashier, destination_path=tmp_path / "c_fail.db")
    with pytest.raises(PermissionDeniedError):
        user_svc.list_users(cashier)

    # Manager restrictions (7, 8): inventory, purchases, sales, expenses, reports allowed; user mgmt & restore denied by default
    po = purch_svc.create_purchase_draft(
        mgr,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod.id, quantity=2, unit_cost=Decimal("3200.00"))],
        ),
    )
    assert po.status == "draft"
    assert rep_svc.get_profit_loss_report(today, today, user=mgr).net_sales_revenue == Decimal("4800.00")
    exp_svc.create_expense(
        mgr,
        ExpenseInput(title="Manager Expense", category="Other", amount=Decimal("250.00"), expense_date=today),
    )

    with pytest.raises(PermissionDeniedError):
        user_svc.list_users(mgr)
    with pytest.raises(PermissionDeniedError):
        user_svc.create_user(
            mgr,
            UserCreateInput(username="x.user", full_name="X", password="Password@1", role="cashier"),
        )
    with pytest.raises(PermissionDeniedError):
        backup_svc.restore_backup(mgr, tmp_path / "nonexistent.db", confirm=True)

    # Admin retains full permissions (9): can backup, restore, manage users, and explicitly grant backup permission to Manager
    snap = tmp_path / "admin_snap.db"
    backup_svc.create_backup(admin, destination_path=snap)
    user_svc.update_user(
        admin,
        m62_ctx["mgr_sum"].id,
        UserUpdateInput(
            full_name="Ali Manager",
            role="manager",
            permissions={**m62_ctx["mgr_sum"].permissions, "can_backup_restore": True},
        ),
    )
    mgr_updated = m62_ctx["auth"].authenticate("ali.manager", "Manager@123")
    assert mgr_updated is not None and mgr_updated.has_permission("can_backup_restore")
    backup_svc.restore_backup(mgr_updated, snap, confirm=True)


# 10 & 11
def test_inactive_login_blocked_and_existing_session_revoked_immediately(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    mgr_live_session = m62_ctx["mgr_auth"]
    cashier_live_session = m62_ctx["cashier_auth"]
    user_svc: UserService = m62_ctx["user_svc"]
    auth: AuthService = m62_ctx["auth"]
    today = date.today()

    # Deactivate both accounts in DB while callers still hold previously authenticated sessions
    user_svc.set_user_active(admin, m62_ctx["mgr_sum"].id, False)
    user_svc.set_user_active(admin, m62_ctx["cashier_sum"].id, False)

    # 10. Inactive users cannot log in (returns None cleanly without field leak)
    assert auth.authenticate("ali.manager", "Manager@123") is None
    assert auth.authenticate("sara.cashier", "Cashier@123") is None

    # 11. Existing sessions reject privileged operations after deactivation
    with pytest.raises(PermissionDeniedError, match="deactivated"):
        m62_ctx["inv_svc"].create_product(
            mgr_live_session,
            ProductInput(
                name="Stale Session Prod",
                sku="STL-001",
                brand_id=m62_ctx["brand"].id,
                category_id=m62_ctx["pod_cat"].id,
                purchase_price=Decimal("100"),
                selling_price=Decimal("200"),
            ),
        )
    with pytest.raises(PermissionDeniedError, match="deactivated"):
        m62_ctx["purch_svc"].create_purchase_draft(
            mgr_live_session,
            PurchaseInput(
                supplier_id=m62_ctx["sup"].id,
                items=[PurchaseItemInput(product_id=m62_ctx["prod"].id, quantity=1, unit_cost=Decimal("100.00"))],
            ),
        )
    with pytest.raises(PermissionDeniedError, match="deactivated"):
        m62_ctx["exp_svc"].create_expense(
            mgr_live_session,
            ExpenseInput(title="Stale", category="Other", amount=Decimal("50.00"), expense_date=today),
        )
    with pytest.raises(PermissionDeniedError, match="deactivated"):
        m62_ctx["rep_svc"].get_profit_loss_report(today, today, user=mgr_live_session)
    with pytest.raises(PermissionDeniedError, match="deactivated"):
        m62_ctx["sales_svc"].complete_checkout(
            cashier_live_session,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=m62_ctx["prod"].id, quantity=1)],
                amount_tendered=Decimal("4800.00"),
                age_verified=True,
            ),
        )


# 12, 13, 14
def test_password_hashing_strength_admin_reset_and_self_change(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    user_svc: UserService = m62_ctx["user_svc"]
    auth: AuthService = m62_ctx["auth"]
    manager: DatabaseManager = m62_ctx["manager"]

    # Weak password rejected
    with pytest.raises(ValidationError):
        user_svc.create_user(
            admin,
            UserCreateInput(username="weak.user", full_name="Weak", password="short", role="cashier"),
        )

    # 12. Stored strictly as bcrypt hash
    with manager.session_scope() as session:
        db_cashier = session.get(User, m62_ctx["cashier_sum"].id)
        assert db_cashier is not None
        assert db_cashier.password_hash != "Cashier@123"
        assert db_cashier.password_hash.startswith("$2")

    # 13. Admin resets user's password -> must_change_password set to True on next login
    reset_summary = user_svc.reset_user_password(admin, m62_ctx["cashier_sum"].id, "TempReset#9")
    assert reset_summary.must_change_password is True
    assert auth.authenticate("sara.cashier", "Cashier@123") is None
    logged_in = auth.authenticate("sara.cashier", "TempReset#9")
    assert logged_in is not None and logged_in.must_change_password is True

    # 14. User changes own password -> wrong current rejected; valid new password clears must_change_password
    with pytest.raises(ValidationError):
        user_svc.change_own_password(logged_in, "WrongOld1", "BrandNew@123")

    updated_auth = user_svc.change_own_password(logged_in, "TempReset#9", "PersonalNew@2026")
    assert updated_auth.must_change_password is False
    assert auth.authenticate("sara.cashier", "TempReset#9") is None
    final_auth = auth.authenticate("sara.cashier", "PersonalNew@2026")
    assert final_auth is not None and final_auth.must_change_password is False


# 15 & 16
def test_last_admin_protection_and_sanitized_audit_logs(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    user_svc: UserService = m62_ctx["user_svc"]
    manager: DatabaseManager = m62_ctx["manager"]

    # 15. Cannot deactivate or demote the sole active administrator
    with pytest.raises(ValidationError, match="last active administrator"):
        user_svc.set_user_active(admin, admin.id, False)
    with pytest.raises(ValidationError, match="last active administrator"):
        user_svc.update_user(
            admin, admin.id, UserUpdateInput(full_name="Demoted", role="manager")
        )

    # Create a second active admin -> now role change / deactivation of second admin succeeds while one remains
    admin2 = user_svc.create_user(
        admin,
        UserCreateInput(
            username="second.admin",
            full_name="Second Admin",
            password="Admin2@Pass",
            role="admin",
        ),
    )
    user_svc.update_user(
        admin, admin2.id, UserUpdateInput(full_name="Second Manager", role="manager")
    )
    user_svc.set_user_active(admin, admin2.id, False)
    user_svc.set_user_active(admin, admin2.id, True)
    user_svc.reset_user_password(admin, admin2.id, "TempAdmin@99")

    # 16. Audit logs capture user actions without ever exposing passwords or hashes
    with manager.session_scope() as session:
        logs = session.scalars(
            select(AuditLog).where(AuditLog.entity_type == "user").order_by(AuditLog.id.asc())
        ).all()
        actions = {l.action for l in logs}
        assert {
            "user_created",
            "user_role_changed",
            "user_updated",
            "user_deactivated",
            "user_activated",
            "user_password_reset",
        }.issubset(actions)
        for l in logs:
            assert "TempAdmin@99" not in l.details
            assert "Admin2@Pass" not in l.details
            assert DEFAULT_ADMIN_PASSWORD not in l.details
            assert "$2b$" not in l.details


# 17
def test_ui_milestone6_2_users_roles_forced_reset_and_backup_compatibility(m62_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from modules.users.user_dialogs import ChangePasswordDialog, ResetPasswordDialog, UserFormDialog
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager: DatabaseManager = m62_ctx["manager"]
    tmp_path: Path = m62_ctx["tmp_path"]
    admin = m62_ctx["admin"]
    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(manager)
    win.show()

    # Admin login & Users screen management
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()
    assert win._root_stack.currentWidget() is win._workspace_widget

    win._navigate_to("users")
    assert win._header_title.text() == "Users & Permissions"
    uv = win._users_view
    assert uv.table.rowCount() == 3  # admin, ali.manager, sara.cashier

    # Create a new user via UserFormDialog
    add_dlg = UserFormDialog(parent=uv)
    add_dlg.username_input.setText("zain.staff")
    add_dlg.full_name_input.setText("Zain Cashier")
    add_dlg.role_combo.setCurrentIndex(add_dlg.role_combo.findData("cashier"))
    add_dlg.password_input.setText("ZainPass@1")
    add_dlg.confirm_pw_input.setText("ZainPass@1")
    add_dlg._on_submit()
    assert add_dlg.result() == UserFormDialog.DialogCode.Accepted
    zain_sum = win._user_service.create_user(admin, add_dlg.to_create_input())
    add_dlg.close()
    uv.refresh_data()
    assert uv.table.rowCount() == 4

    # Admin resets Zain's password via ResetPasswordDialog -> forced reset on next UI login
    reset_dlg = ResetPasswordDialog(zain_sum, parent=uv)
    reset_dlg.new_password_input.setText("ResetZain@7")
    reset_dlg.confirm_password_input.setText("ResetZain@7")
    reset_dlg._on_submit()
    assert reset_dlg.result() == ResetPasswordDialog.DialogCode.Accepted
    win._user_service.reset_user_password(admin, zain_sum.id, reset_dlg.new_password())
    reset_dlg.close()

    # Backup DB including users before switching roles
    backup_file = tmp_path / "m62_backup_with_users.db"
    win._navigate_to("settings")
    assert win._settings_view.create_backup_to_path(backup_file) is not None
    assert win._settings_view.validate_and_restore_from_path(backup_file, skip_prompt=True) is not None

    # Zain logs in -> routed cleanly to ForcePasswordChangeView -> updates password -> enters workspace
    win._handle_logout()
    win._login_view.username_input.setText("zain.staff")
    win._login_view.password_input.setText("ResetZain@7")
    win._login_view._attempt_login()
    assert win._root_stack.currentWidget() is win._force_pw_view

    win._force_pw_view.current_pw_input.setText("ResetZain@7")
    win._force_pw_view.new_pw_input.setText("ZainFinal@88")
    win._force_pw_view.confirm_pw_input.setText("ZainFinal@88")
    win._force_pw_view._on_submit()
    assert win._root_stack.currentWidget() is win._workspace_widget

    # Verify Cashier sidebar access & hidden Dashboard sensitive cards
    assert win._nav_buttons["sales"].isEnabled()
    assert not win._nav_buttons["inventory"].isEnabled()
    assert not win._nav_buttons["purchases"].isEnabled()
    assert not win._nav_buttons["reports"].isEnabled()
    assert not win._nav_buttons["users"].isEnabled()
    assert not win._nav_buttons["settings"].isEnabled()
    assert win._dashboard_view.kpi_valuation.isHidden()
    assert win._dashboard_view.kpi_purchases.isHidden()
    assert win._dashboard_view.kpi_today_profit.isHidden()

    # Cashier can change own password via ChangePasswordDialog
    cp_dlg = ChangePasswordDialog("zain.staff", parent=win)
    cp_dlg.current_pw_input.setText("ZainFinal@88")
    cp_dlg.new_pw_input.setText("ZainSelf@99")
    cp_dlg.confirm_pw_input.setText("ZainSelf@99")
    cp_dlg._on_submit()
    assert cp_dlg.result() == ChangePasswordDialog.DialogCode.Accepted
    c_pw, n_pw = cp_dlg.values()
    win._user_service.change_own_password(win._current_user, c_pw, n_pw)
    cp_dlg.close()

    # Manager login -> operational modules enabled; Users & Settings disabled by default
    win._handle_logout()
    win._login_view.username_input.setText("ali.manager")
    win._login_view.password_input.setText("Manager@123")
    win._login_view._attempt_login()
    assert win._root_stack.currentWidget() is win._workspace_widget
    assert win._nav_buttons["inventory"].isEnabled()
    assert win._nav_buttons["purchases"].isEnabled()
    assert win._nav_buttons["reports"].isEnabled()
    assert not win._nav_buttons["users"].isEnabled()
    assert not win._nav_buttons["settings"].isEnabled()

    win.close()


# 18
def test_audit_backend_read_and_redaction_enforcement(m62_ctx) -> None:
    manager: DatabaseManager = m62_ctx["manager"]
    admin = m62_ctx["admin"]
    cashier = m62_ctx["cashier_auth"]
    inv_svc: InventoryService = m62_ctx["inv_svc"]
    brand_svc: BrandService = m62_ctx["brand_svc"]
    sup_svc: SupplierService = m62_ctx["sup_svc"]
    purch_svc: PurchaseService = m62_ctx["purch_svc"]
    sales_svc: SalesService = m62_ctx["sales_svc"]
    exp_svc: ExpenseService = m62_ctx["exp_svc"]
    dash_svc = DashboardService(manager)
    prod = m62_ctx["prod"]

    sup = sup_svc.create_supplier(admin, SupplierInput(name="Wholesale Cloud", phone="03001112233"))
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            purchase_date=date.today(),
            items=[PurchaseItemInput(product_id=prod.id, quantity=5, unit_cost=Decimal("3200.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po.id)
    exp_svc.create_expense(
        admin,
        ExpenseInput(
            title="Shop Electricity",
            category="Electricity",
            amount=Decimal("2500.00"),
            expense_date=date.today(),
        ),
    )
    sale = sales_svc.complete_checkout(
        cashier,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod.id, quantity=2)],
            payment_method="Cash",
            amount_tendered=Decimal("10000.00"),
            age_verified=True,
        ),
    )

    # Cashier must be blocked on all sensitive backend read endpoints
    for fn in (
        lambda: inv_svc.list_products(user=cashier),
        lambda: inv_svc.get_product_detail(prod.id, user=cashier),
        lambda: inv_svc.get_stock_movements(prod.id, user=cashier),
        lambda: inv_svc.list_supplier_choices(user=cashier),
        lambda: brand_svc.list_brands(user=cashier),
        lambda: brand_svc.get_brand_products(prod.brand_id, user=cashier),
        lambda: purch_svc.list_product_choices(user=cashier),
        lambda: purch_svc.list_purchases(user=cashier),
        lambda: purch_svc.get_purchase_detail(po.id, user=cashier),
        lambda: sup_svc.list_suppliers(user=cashier),
        lambda: sup_svc.get_supplier_purchases(sup.id, user=cashier),
        lambda: sup_svc.list_active_choices(user=cashier),
        lambda: exp_svc.list_categories(user=cashier),
        lambda: exp_svc.list_category_choices(user=cashier),
        lambda: exp_svc.list_expenses(user=cashier),
    ):
        with pytest.raises(PermissionDeniedError):
            fn()

    # Cashier POS product lookup must succeed without cost/valuation attributes
    pos_items = sales_svc.search_sellable_products(user=cashier)
    assert pos_items and not hasattr(pos_items[0], "purchase_price")

    # Cashier sales history & detail must redact COGS and gross profit
    cashier_sales = sales_svc.list_sales(user=cashier)
    assert cashier_sales.total_count == 1
    assert cashier_sales.items[0].total_amount == Decimal("9600.00")
    assert cashier_sales.items[0].total_cost == Decimal("0.00")
    assert cashier_sales.items[0].gross_profit == Decimal("0.00")

    cashier_detail = sales_svc.get_sale_detail(sale.id, user=cashier)
    assert cashier_detail.total_amount == Decimal("9600.00")
    assert cashier_detail.total_cost == Decimal("0.00")
    assert cashier_detail.gross_profit == Decimal("0.00")
    assert cashier_detail.items[0].unit_cost_snapshot == Decimal("0.00")

    # Admin sees unredacted COGS and gross profit
    admin_detail = sales_svc.get_sale_detail(sale.id, user=admin)
    assert admin_detail.total_cost == Decimal("6400.00")
    assert admin_detail.gross_profit == Decimal("3200.00")
    assert admin_detail.items[0].unit_cost_snapshot == Decimal("3200.00")

    # DashboardService must redact valuation, payables, expenses, and profits for Cashier
    cashier_dash = dash_svc.get_snapshot(user=cashier)
    assert cashier_dash.today_sales == Decimal("9600.00")
    assert cashier_dash.inventory_valuation == Decimal("0.00")
    assert cashier_dash.total_suppliers == 0
    assert cashier_dash.period_purchase_value == Decimal("0.00")
    assert cashier_dash.outstanding_payables == Decimal("0.00")
    assert cashier_dash.today_gross_profit == Decimal("0.00")
    assert cashier_dash.today_expenses == Decimal("0.00")
    assert cashier_dash.today_net_profit == Decimal("0.00")
    assert cashier_dash.sales_series == []
    assert cashier_dash.recent_purchases == []

    admin_dash = dash_svc.get_snapshot(user=admin)
    assert admin_dash.inventory_valuation > Decimal("0.00")
    assert admin_dash.total_suppliers == 2
    assert admin_dash.outstanding_payables == Decimal("16000.00")
    assert admin_dash.today_gross_profit == Decimal("3200.00")
    assert admin_dash.today_expenses == Decimal("2500.00")
    assert len(admin_dash.sales_series) == 7


# 19
def test_audit_role_escalation_guard_and_override_transitions(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    auth: AuthService = m62_ctx["auth"]
    user_svc: UserService = m62_ctx["user_svc"]
    purch_svc: PurchaseService = m62_ctx["purch_svc"]
    rep_svc: ReportService = m62_ctx["rep_svc"]
    exp_svc: ExpenseService = m62_ctx["exp_svc"]

    # Non-admin roles can never receive can_manage_users via stale or crafted overrides
    assert resolve_role_permissions("manager", {"can_manage_users": True})["can_manage_users"] is False
    assert resolve_role_permissions("cashier", {"can_manage_users": True})["can_manage_users"] is False
    assert resolve_role_permissions("admin", {"can_manage_users": False})["can_manage_users"] is True

    # Crafted UserUpdateInput attempting to inject can_manage_users on Manager is stripped
    mgr_sum = m62_ctx["mgr_sum"]
    crafted_mgr_perms = dict(resolve_role_permissions("manager"))
    crafted_mgr_perms["can_manage_users"] = True
    crafted_mgr_perms["can_backup_restore"] = True
    updated_mgr = user_svc.update_user(
        admin,
        mgr_sum.id,
        UserUpdateInput(full_name="Ali Manager", role="manager", permissions=crafted_mgr_perms),
    )
    assert updated_mgr.permissions["can_manage_users"] is False
    assert updated_mgr.permissions["can_backup_restore"] is True

    mgr_token = auth.authenticate("ali.manager", "Manager@123")
    assert mgr_token is not None
    assert not mgr_token.has_permission("can_manage_users")
    assert mgr_token.has_permission("can_backup_restore")

    # Demote Manager -> Cashier and reset overrides cleanly to Cashier defaults
    cashier_defaults = resolve_role_permissions("cashier")
    demoted = user_svc.update_user(
        admin,
        mgr_sum.id,
        UserUpdateInput(full_name="Ali Demoted", role="cashier", permissions=cashier_defaults),
    )
    assert demoted.role == "cashier"
    assert demoted.permissions["can_backup_restore"] is False
    assert demoted.permissions["can_manage_users"] is False

    # Stale cached mgr_token must immediately fail privileged reads and writes
    with pytest.raises(PermissionDeniedError):
        purch_svc.list_purchases(user=mgr_token)
    with pytest.raises(PermissionDeniedError):
        rep_svc.get_profit_loss_report(date.today(), date.today(), user=mgr_token)
    with pytest.raises(PermissionDeniedError):
        exp_svc.list_expenses(user=mgr_token)

    relogged = auth.authenticate("ali.manager", "Manager@123")
    assert relogged is not None and relogged.role == "cashier"
    assert not relogged.has_permission("can_backup_restore")
    assert not relogged.has_permission("can_view_reports")


# 20
def test_audit_concurrent_last_admin_safeguard(m62_ctx) -> None:
    admin = m62_ctx["admin"]
    auth: AuthService = m62_ctx["auth"]
    user_svc: UserService = m62_ctx["user_svc"]
    manager: DatabaseManager = m62_ctx["manager"]

    admin2_sum = user_svc.create_user(
        admin,
        UserCreateInput(
            username="concurrent.admin",
            full_name="Concurrent Admin",
            password="AdminConcurrent@1",
            role="admin",
        ),
    )
    admin2 = auth.authenticate("concurrent.admin", "AdminConcurrent@1")
    assert admin2 is not None

    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def worker(actor, target_id: int) -> None:
        barrier.wait(timeout=5)
        try:
            user_svc.set_user_active(actor, target_id, False)
            with lock:
                results.append("ok")
        except (ValidationError, PermissionDeniedError) as exc:
            with lock:
                results.append(f"blocked:{exc}")

    t1 = threading.Thread(target=worker, args=(admin, admin2.id))
    t2 = threading.Thread(target=worker, args=(admin2, admin.id))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert len(results) == 2
    assert results.count("ok") == 1
    assert sum(1 for r in results if r.startswith("blocked:")) == 1

    with manager.session_scope() as session:
        assert user_svc._users.count_active_admins(session) == 1


# 21
def test_audit_ui_cost_profit_hiding_for_cashier(m62_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel

    from modules.sales.sale_dialogs import SaleDetailDialog
    from modules.users.user_dialogs import UserFormDialog
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager: DatabaseManager = m62_ctx["manager"]
    sales_svc: SalesService = m62_ctx["sales_svc"]
    cashier = m62_ctx["cashier_auth"]
    prod = m62_ctx["prod"]

    sale = sales_svc.complete_checkout(
        cashier,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod.id, quantity=1)],
            payment_method="Cash",
            amount_tendered=Decimal("5000.00"),
            age_verified=True,
        ),
    )

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(manager)
    win.show()
    win._login_view.username_input.setText("sara.cashier")
    win._login_view.password_input.setText("Cashier@123")
    win._login_view._attempt_login()
    assert win._root_stack.currentWidget() is win._workspace_widget

    win._navigate_to("sales")
    win._sales_view._switch_tab(1)
    hist = win._sales_view.history_view
    hist.refresh_data()
    assert hist.table.isColumnHidden(8)
    assert hist.table.isColumnHidden(9)
    assert hist.table.item(0, 8).text() == "Restricted"
    assert hist.table.item(0, 9).text() == "Restricted"

    dlg = SaleDetailDialog(
        sales_service=win._sales_service,
        receipt_service=win._receipt_service,
        shop_profile=win._shop_profile,
        current_user=win._current_user,
        sale_id=sale.id,
        parent=hist,
    )
    assert dlg.items_table.isColumnHidden(7)
    assert dlg.refunds_table.isColumnHidden(5)
    assert dlg.items_table.item(0, 7).text() == "Restricted"
    label_texts = {lbl.text() for lbl in dlg.findChildren(QLabel)}
    assert "Original COGS" not in label_texts
    assert "Original Gross Profit" not in label_texts
    assert "Retained Gross Profit" not in label_texts
    dlg.close()

    # Non-admin role checkbox for can_manage_users must always stay disabled & unchecked in UserFormDialog
    u_dlg = UserFormDialog(parent=win)
    u_dlg.role_combo.setCurrentIndex(u_dlg.role_combo.findData("manager"))
    assert not u_dlg._perm_checks["can_manage_users"].isEnabled()
    assert not u_dlg._perm_checks["can_manage_users"].isChecked()
    u_dlg.close()

    win.close()
