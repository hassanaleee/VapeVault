"""Milestone 1 verification tests: database, auth, dashboard metrics, and UI smoke."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from database.connection import DatabaseManager
from database.migrations import (
    CASHIER_DEFAULT_PERMISSIONS,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    hash_password,
    initialize_database,
)
from database.models import AuditLog, Brand, Category, Product, Sale, SaleItem, User


@pytest.fixture()
def db_manager(tmp_path: Path) -> DatabaseManager:
    db_path = tmp_path / "test_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)
    yield manager
    manager.dispose()


def test_schema_and_initial_seed(db_manager: DatabaseManager) -> None:
    inspector = inspect(db_manager.engine)
    tables = set(inspector.get_table_names())
    expected = {
        "users",
        "brands",
        "categories",
        "suppliers",
        "products",
        "purchases",
        "purchase_items",
        "sales",
        "sale_items",
        "expenses",
        "stock_movements",
        "audit_logs",
        "settings",
    }
    assert expected.issubset(tables)

    with db_manager.session_scope() as session:
        fk_on = session.execute(text("PRAGMA foreign_keys;")).scalar()
        assert fk_on == 1

        categories = session.scalars(select(Category)).all()
        assert len(categories) == 8

        admin = session.scalar(select(User).where(User.username == DEFAULT_ADMIN_USERNAME))
        assert admin is not None
        assert admin.role == "admin"
        assert admin.password_hash != DEFAULT_ADMIN_PASSWORD
        assert admin.password_hash.startswith("$2")


def test_unique_sku_and_foreign_key_constraints(db_manager: DatabaseManager) -> None:
    with db_manager.session_scope() as session:
        brand = Brand(name="Vaporesso", country_of_origin="China")
        session.add(brand)
        session.flush()
        cat = session.scalar(select(Category).limit(1))
        assert cat is not None

        session.add(
            Product(
                name="XROS 4 Kit",
                sku="VAP-XROS4-BLK",
                brand_id=brand.id,
                category_id=cat.id,
                purchase_price=Decimal("4200.00"),
                selling_price=Decimal("5800.00"),
                quantity=10,
            )
        )

    with pytest.raises(IntegrityError):
        with db_manager.session_scope() as session:
            brand = session.scalar(select(Brand).where(Brand.name == "Vaporesso"))
            cat = session.scalar(select(Category).limit(1))
            session.add(
                Product(
                    name="Duplicate SKU Product",
                    sku="VAP-XROS4-BLK",
                    brand_id=brand.id,
                    category_id=cat.id,
                )
            )

    with pytest.raises(IntegrityError):
        with db_manager.session_scope() as session:
            session.add(
                Product(
                    name="Orphan Product",
                    sku="ORPHAN-001",
                    brand_id=99999,
                    category_id=99999,
                )
            )


def test_authentication_permissions_and_audit_log(db_manager: DatabaseManager) -> None:
    from services.auth_service import AuthService

    auth = AuthService(db_manager)

    assert auth.authenticate("admin", "wrong-password") is None
    assert auth.authenticate("unknown", "admin123") is None

    admin_user = auth.authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin_user is not None
    assert admin_user.role == "admin"
    assert admin_user.has_permission("can_manage_users") is True
    assert admin_user.has_permission("can_refund") is True

    # Create cashier user and verify restricted permissions
    with db_manager.session_scope() as session:
        session.add(
            User(
                username="cashier1",
                full_name="Ali Raza",
                password_hash=hash_password("cashierpass"),
                role="cashier",
                is_active=True,
                permissions=dict(CASHIER_DEFAULT_PERMISSIONS),
            )
        )

    cashier = auth.authenticate("cashier1", "cashierpass")
    assert cashier is not None
    assert cashier.has_permission("can_sell") is True
    assert cashier.has_permission("can_manage_users") is False
    assert cashier.has_permission("can_refund") is False
    assert cashier.has_permission("can_manage_settings") is False

    auth.record_logout(cashier)

    with db_manager.session_scope() as session:
        actions = session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
        assert "login_failed" in actions
        assert "login_success" in actions
        assert "logout" in actions


def test_dashboard_empty_and_populated_metrics(db_manager: DatabaseManager) -> None:
    from services.dashboard_service import DashboardService

    dash = DashboardService(db_manager)
    empty = dash.get_snapshot(chart_days=7)
    assert empty.total_products == 0
    assert empty.total_brands == 0
    assert empty.total_units == 0
    assert empty.inventory_valuation == Decimal("0.00")
    assert empty.today_sales == Decimal("0.00")
    assert empty.today_gross_profit == Decimal("0.00")
    assert empty.low_stock_items == []
    assert empty.top_selling_products == []
    assert empty.recent_transactions == []

    # Insert real brands, products, and a sale
    with db_manager.session_scope() as session:
        admin = session.scalar(select(User).where(User.username == "admin"))
        cat = session.scalar(select(Category).limit(1))
        brand = Brand(name="Uwell")
        session.add(brand)
        session.flush()

        p_healthy = Product(
            name="Caliburn G3",
            sku="UWL-G3-SLV",
            brand_id=brand.id,
            category_id=cat.id,
            purchase_price=Decimal("3500.00"),
            selling_price=Decimal("4900.00"),
            quantity=12,
            min_stock_threshold=5,
        )
        p_low = Product(
            name="Caliburn G3 Pods 0.6ohm",
            sku="UWL-G3P-06",
            brand_id=brand.id,
            category_id=cat.id,
            purchase_price=Decimal("800.00"),
            selling_price=Decimal("1200.00"),
            quantity=3,
            min_stock_threshold=5,
        )
        p_out = Product(
            name="Caliburn A3S",
            sku="UWL-A3S-BLK",
            brand_id=brand.id,
            category_id=cat.id,
            purchase_price=Decimal("3000.00"),
            selling_price=Decimal("4200.00"),
            quantity=0,
            min_stock_threshold=4,
        )
        session.add_all([p_healthy, p_low, p_out])
        session.flush()

        sale = Sale(
            transaction_id="VV-TEST-0001",
            cashier_id=admin.id,
            status="completed",
            payment_method="Cash",
            subtotal=Decimal("4900.00"),
            discount_amount=Decimal("200.00"),
            total_amount=Decimal("4700.00"),
            amount_tendered=Decimal("5000.00"),
            change_due=Decimal("300.00"),
            total_cost=Decimal("3500.00"),
            age_verified=True,
        )
        session.add(sale)
        session.flush()
        session.add(
            SaleItem(
                sale_id=sale.id,
                product_id=p_healthy.id,
                product_name_snapshot=p_healthy.name,
                sku_snapshot=p_healthy.sku,
                quantity=1,
                unit_selling_price=Decimal("4900.00"),
                unit_cost_snapshot=Decimal("3500.00"),
                discount_amount=Decimal("200.00"),
                line_total=Decimal("4700.00"),
            )
        )

    snap = dash.get_snapshot(chart_days=7)
    assert snap.total_products == 3
    assert snap.total_brands == 1
    assert snap.total_units == 15
    # Valuation: 12 * 3500 + 3 * 800 + 0 * 3000 = 42000 + 2400 = 44400
    assert snap.inventory_valuation == Decimal("44400.00")
    assert snap.today_sales == Decimal("4700.00")
    assert snap.today_sale_count == 1
    assert snap.today_gross_profit == Decimal("1200.00")
    assert snap.healthy_stock_count == 1
    assert snap.low_stock_count == 1
    assert snap.out_of_stock_count == 1
    assert len(snap.low_stock_items) == 2
    assert len(snap.top_selling_products) == 1
    assert snap.top_selling_products[0].sku == "UWL-G3-SLV"
    assert len(snap.recent_transactions) == 1
    assert snap.recent_transactions[0].transaction_id == "VV-TEST-0001"


def test_ui_login_navigation_and_logout_smoke(db_manager: DatabaseManager) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow, NAV_SPECS
    from ui.styles.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    window = MainWindow(db_manager)
    assert window._root_stack.currentWidget() is window._login_view

    # Attempt login via UI inputs
    window._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    window._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    window._login_view._attempt_login()

    assert window._current_user is not None
    assert window._workspace_widget is not None
    assert window._root_stack.currentWidget() is window._workspace_widget

    # Navigate through all 11 sidebar destinations
    for spec in NAV_SPECS:
        window._navigate_to(spec.key)
        assert window._header_title.text() == spec.label

    # Return to dashboard and test search filter
    window._navigate_to("dashboard")
    window._search_input.setText("caliburn")
    window._search_input.clear()

    # Logout returns to login screen cleanly
    window._handle_logout()
    assert window._current_user is None
    assert window._root_stack.currentWidget() is window._login_view

    window.close()
