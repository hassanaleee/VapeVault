"""Milestone 2 verification tests: brands, categories, inventory, stock ledger, demo data, and UI."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select, text

from database.connection import DatabaseManager
from database.migrations import (
    CASHIER_DEFAULT_PERMISSIONS,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    hash_password,
    initialize_database,
)
from database.models import AuditLog, Brand, Category, Product, Sale, SaleItem, StockMovement, User
from services.auth_service import AuthService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.dashboard_service import DashboardService
from services.demo_data_service import DemoDataService
from services.exceptions import (
    DuplicateError,
    PermissionDeniedError,
    StockConstraintError,
    ValidationError,
)
from services.inventory_service import InventoryService, ProductInput


@pytest.fixture()
def db_ctx(tmp_path: Path):
    db_path = tmp_path / "m2_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)
    auth = AuthService(manager)
    admin = auth.authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None
    yield manager, db_path, admin
    manager.dispose()


def test_brand_crud_duplicate_and_archival(db_ctx) -> None:
    manager, _, admin = db_ctx
    brands = BrandService(manager)
    categories = CategoryService(manager)
    inv = InventoryService(manager)

    # 1. Brand creation
    created = brands.create_brand(
        admin, name="Vaporesso", country_of_origin="China", description="Pod & mod hardware"
    )
    assert created.name == "Vaporesso"
    assert created.is_active is True

    # 2. Duplicate brand prevention (case-insensitive)
    with pytest.raises(DuplicateError):
        brands.create_brand(admin, name="vaporesso")

    # 3. Brand editing
    brands.update_brand(
        admin,
        created.id,
        name="Vaporesso Global",
        country_of_origin="China",
        description="Updated description",
    )
    active_list = brands.list_brands(status_filter="active")
    assert any(b.name == "Vaporesso Global" for b in active_list)

    # Link a product so we verify product association stays intact on archive
    cat = categories.list_categories(status_filter="active")[0]
    product = inv.create_product(
        admin,
        ProductInput(
            name="XROS 4",
            sku="VAP-X4-01",
            brand_id=created.id,
            category_id=cat.id,
            purchase_price=Decimal("4000.00"),
            selling_price=Decimal("5500.00"),
            initial_quantity=5,
            min_stock_threshold=2,
            attributes={"model": "XROS 4", "puff_rating": 1000}
            if cat.attribute_type == "disposable"
            else {"model": "XROS 4", "compatibility": "XROS Pods"}
            if cat.attribute_type == "pod_system"
            else {"flavor": "Mint", "bottle_size_ml": 30, "nicotine_strength": 25}
            if cat.attribute_type == "eliquid"
            else {"resistance": "0.6 ohm", "compatibility": "XROS"}
            if cat.attribute_type == "coil"
            else {"product_type": "Kit", "specifications": "USB-C"}
            if cat.attribute_type == "accessory"
            else {},
        ),
    )

    # 4. Brand archival
    brands.set_brand_active(admin, created.id, False)
    assert all(b.id != created.id for b in brands.list_brand_choices())
    # Product still retains brand association and appears in edit choices when included
    assert inv.get_product_detail(product.id).brand_name == "Vaporesso Global"
    assert any(
        b.id == created.id for b in brands.list_brand_choices(include_brand_id=created.id)
    )
    assert len(brands.get_brand_products(created.id)) == 1


def test_category_creation_duplicate_and_archival(db_ctx) -> None:
    manager, _, admin = db_ctx
    categories = CategoryService(manager)

    # 5. Category creation
    cat = categories.create_category(
        admin,
        name="Nicotine Pouches",
        description="Tobacco-free oral pouches",
        attribute_type="general",
    )
    assert cat.name == "Nicotine Pouches"

    with pytest.raises(DuplicateError):
        categories.create_category(admin, name="nicotine pouches", attribute_type="general")

    categories.update_category(
        admin,
        cat.id,
        name="Oral Pouches",
        description="Updated",
        attribute_type="accessory",
    )

    # 6. Category archival & reactivation
    categories.set_category_active(admin, cat.id, False)
    assert all(c.id != cat.id for c in categories.list_category_choices())
    categories.set_category_active(admin, cat.id, True)
    assert any(c.id == cat.id and c.name == "Oral Pouches" for c in categories.list_category_choices())


def test_product_crud_sku_uniqueness_and_category_attributes(db_ctx) -> None:
    manager, _, admin = db_ctx
    brands = BrandService(manager)
    categories = CategoryService(manager)
    inv = InventoryService(manager)

    brand = brands.create_brand(admin, name="Northstar Labs")
    cats_by_name = {c.name: c for c in categories.list_categories()}

    # 10. Invalid category-specific attributes rejected
    with pytest.raises(ValidationError):
        inv.create_product(
            admin,
            ProductInput(
                name="Bad E-Liquid",
                sku="NS-BAD-01",
                brand_id=brand.id,
                category_id=cats_by_name["E-liquids"].id,
                purchase_price=Decimal("1000.00"),
                selling_price=Decimal("1800.00"),
                initial_quantity=5,
                attributes={"flavor": "", "bottle_size_ml": 30, "nicotine_strength": 25},
            ),
        )

    # Negative price rejected
    with pytest.raises(ValidationError):
        inv.create_product(
            admin,
            ProductInput(
                name="Neg Price",
                sku="NS-NEG-01",
                brand_id=brand.id,
                category_id=cats_by_name["E-liquids"].id,
                purchase_price=Decimal("-10.00"),
                selling_price=Decimal("1800.00"),
                initial_quantity=5,
                attributes={"flavor": "Mint", "bottle_size_ml": 30, "nicotine_strength": 25},
            ),
        )

    # 7 & 10. Valid product creation across category-specific attributes
    eliquid = inv.create_product(
        admin,
        ProductInput(
            name="Northstar Mango Salt",
            sku="ns-mng-30",
            brand_id=brand.id,
            category_id=cats_by_name["E-liquids"].id,
            variant="30ml / 25mg",
            purchase_price=Decimal("1400.00"),
            selling_price=Decimal("2200.00"),
            initial_quantity=10,
            min_stock_threshold=4,
            attributes={"flavor": "Mango", "bottle_size_ml": 30, "nicotine_strength": 25},
        ),
    )
    assert eliquid.sku == "NS-MNG-30"
    assert eliquid.attributes == {"flavor": "Mango", "bottle_size_ml": 30, "nicotine_strength": 25}

    disposable = inv.create_product(
        admin,
        ProductInput(
            name="Pulse 9000",
            sku="EW-9000-MNT",
            brand_id=brand.id,
            category_id=cats_by_name["Disposable Vapes"].id,
            purchase_price=Decimal("2000.00"),
            selling_price=Decimal("3100.00"),
            initial_quantity=6,
            attributes={"model": "Pulse 9000", "puff_rating": 9000, "color_variant": "Mint"},
        ),
    )
    assert disposable.attributes["puff_rating"] == 9000

    coil = inv.create_product(
        admin,
        ProductInput(
            name="Mesh Coil",
            sku="CL-06-COIL",
            brand_id=brand.id,
            category_id=cats_by_name["Coils"].id,
            purchase_price=Decimal("400.00"),
            selling_price=Decimal("700.00"),
            initial_quantity=12,
            attributes={"resistance": "0.6 ohm", "compatibility": "Kestrel Pro"},
        ),
    )
    assert coil.attributes["resistance"] == "0.6 ohm"

    # 8. Duplicate SKU prevention (case-insensitive)
    with pytest.raises(DuplicateError):
        inv.create_product(
            admin,
            ProductInput(
                name="Duplicate SKU",
                sku="NS-MNG-30",
                brand_id=brand.id,
                category_id=cats_by_name["E-liquids"].id,
                purchase_price=Decimal("1000.00"),
                selling_price=Decimal("1500.00"),
                initial_quantity=2,
                attributes={"flavor": "Berry", "bottle_size_ml": 30, "nicotine_strength": 20},
            ),
        )

    # 9. Product editing preserves stock quantity (cannot mutate quantity via edit)
    updated = inv.update_product(
        admin,
        eliquid.id,
        ProductInput(
            name="Northstar Mango Salt Ice",
            sku="NS-MNG-30",
            brand_id=brand.id,
            category_id=cats_by_name["E-liquids"].id,
            variant="30ml / 35mg",
            purchase_price=Decimal("1450.00"),
            selling_price=Decimal("2350.00"),
            initial_quantity=999,  # ignored on update
            min_stock_threshold=5,
            attributes={"flavor": "Mango Ice", "bottle_size_ml": 30, "nicotine_strength": 35},
        ),
    )
    assert updated.name == "Northstar Mango Salt Ice"
    assert updated.quantity == 10
    assert updated.attributes["nicotine_strength"] == 35


def test_stock_movements_adjustments_and_negative_prevention(db_ctx) -> None:
    manager, _, admin = db_ctx
    brands = BrandService(manager)
    categories = CategoryService(manager)
    inv = InventoryService(manager)

    brand = brands.create_brand(admin, name="Cloudline")
    coil_cat = next(c for c in categories.list_categories() if c.name == "Coils")

    # 13. Negative initial stock prevented
    with pytest.raises(StockConstraintError):
        inv.create_product(
            admin,
            ProductInput(
                name="Negative Stock",
                sku="NEG-001",
                brand_id=brand.id,
                category_id=coil_cat.id,
                purchase_price=Decimal("300.00"),
                selling_price=Decimal("500.00"),
                initial_quantity=-3,
                attributes={"resistance": "0.8 ohm", "compatibility": "Kestrel"},
            ),
        )

    product = inv.create_product(
        admin,
        ProductInput(
            name="Kestrel Coil 0.8",
            sku="CL-08",
            brand_id=brand.id,
            category_id=coil_cat.id,
            purchase_price=Decimal("400.00"),
            selling_price=Decimal("700.00"),
            initial_quantity=10,
            min_stock_threshold=4,
            attributes={"resistance": "0.8 ohm", "compatibility": "Kestrel"},
        ),
    )

    # 11. Initial opening stock movement
    movements = inv.get_stock_movements(product.id)
    assert len(movements) == 1
    assert movements[0].movement_type == "opening_stock"
    assert movements[0].quantity_before == 0
    assert movements[0].quantity_change == 10
    assert movements[0].quantity_after == 10
    assert movements[0].username == "admin"

    # 12. Manual adjustment requires reason and cannot be zero
    with pytest.raises(ValidationError):
        inv.adjust_stock(admin, product.id, quantity_change=-2, reason="   ")
    with pytest.raises(ValidationError):
        inv.adjust_stock(admin, product.id, quantity_change=0, reason="No change")

    # 13. Negative stock prevented on adjustment
    with pytest.raises(StockConstraintError):
        inv.adjust_stock(admin, product.id, quantity_change=-15, reason="Over deduction")

    # Valid adjustments
    mv1 = inv.adjust_stock(admin, product.id, quantity_change=-3, reason="Damaged blister pack")
    assert mv1.quantity_before == 10
    assert mv1.quantity_after == 7

    mv2 = inv.adjust_stock(admin, product.id, quantity_change=5, reason="Found extra box in store")
    assert mv2.quantity_before == 7
    assert mv2.quantity_after == 12

    # Cashier permission blocked from manual stock adjustment
    with manager.session_scope() as session:
        session.add(
            User(
                username="cashier_m2",
                full_name="Cashier Staff",
                password_hash=hash_password("pass123"),
                role="cashier",
                is_active=True,
                permissions=dict(CASHIER_DEFAULT_PERMISSIONS),
            )
        )
    cashier = AuthService(manager).authenticate("cashier_m2", "pass123")
    assert cashier is not None
    with pytest.raises(PermissionDeniedError):
        inv.adjust_stock(cashier, product.id, quantity_change=-1, reason="Unauthorized")

    # 14. Stock history accuracy
    history = inv.get_stock_movements(product.id)
    assert len(history) == 3
    assert [h.quantity_after for h in history] == [12, 7, 10]
    assert history[0].notes == "Found extra box in store"
    assert history[1].notes == "Damaged blister pack"
    assert inv.get_product_detail(product.id).quantity == 12

    with manager.session_scope() as session:
        actions = session.scalars(select(AuditLog.action)).all()
        assert "stock_adjusted" in actions


def test_dashboard_compatibility_and_demo_seed_reset(db_ctx) -> None:
    manager, _, admin = db_ctx
    dash = DashboardService(manager)
    demo = DemoDataService(manager)
    brands = BrandService(manager)
    categories = CategoryService(manager)
    inv = InventoryService(manager)

    # Seed demo data safely once; second run skips duplicates
    r1 = demo.seed_demo_data()
    assert r1.brands_added == 4
    assert r1.products_added == 10
    r2 = demo.seed_demo_data()
    assert r2.brands_added == 0
    assert r2.products_added == 0
    assert r2.skipped_existing == 10

    # Add a real non-demo brand & product
    real_brand = brands.create_brand(admin, name="Real Client Brand")
    acc_cat = next(c for c in categories.list_categories() if c.name == "Accessories")
    real_prod = inv.create_product(
        admin,
        ProductInput(
            name="Real Glass Tube",
            sku="REAL-GLS-01",
            brand_id=real_brand.id,
            category_id=acc_cat.id,
            purchase_price=Decimal("500.00"),
            selling_price=Decimal("900.00"),
            initial_quantity=2,
            min_stock_threshold=5,
            attributes={"product_type": "Glass", "specifications": "Pyrex 2ml"},
        ),
    )

    # 15. Dashboard reflects combined real + demo DB state accurately
    snap = dash.get_snapshot()
    assert snap.total_brands == 5
    assert snap.total_products == 11
    assert snap.low_stock_count >= 1
    assert snap.out_of_stock_count == 1
    assert snap.inventory_valuation > Decimal("0.00")

    # Safe demo reset removes only demo items and preserves real client items & users
    reset_res = demo.reset_demo_data()
    assert reset_res.products_removed == 10
    assert reset_res.brands_removed == 4

    snap_after = dash.get_snapshot()
    assert snap_after.total_brands == 1
    assert snap_after.total_products == 1
    assert inv.get_product_detail(real_prod.id).sku == "REAL-GLS-01"


def test_persistence_across_restart_and_incremental_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"

    # Simulate an existing Milestone 1 schema without is_demo column
    legacy_engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE brands (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name VARCHAR(120) UNIQUE NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    country_of_origin VARCHAR(100),
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO brands (name, description, country_of_origin, is_active, created_at, updated_at)
                VALUES ('Legacy Brand', 'Preserved brand', 'UK', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """
            )
        )
    legacy_engine.dispose()

    # Session 1: run initialize_database (must migrate safely without wiping Legacy Brand)
    m1 = DatabaseManager(db_path=db_path)
    initialize_database(m1)
    cols = {c["name"] for c in inspect(m1.engine).get_columns("brands")}
    assert "is_demo" in cols

    admin = AuthService(m1).authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None
    brand_list = BrandService(m1).list_brands()
    assert any(b.name == "Legacy Brand" for b in brand_list)

    cat = next(c for c in CategoryService(m1).list_categories() if c.name == "Disposable Vapes")
    created_prod = InventoryService(m1).create_product(
        admin,
        ProductInput(
            name="Persisted Pod",
            sku="PER-POD-01",
            brand_id=brand_list[0].id,
            category_id=cat.id,
            purchase_price=Decimal("2500.00"),
            selling_price=Decimal("3800.00"),
            initial_quantity=7,
            attributes={"model": "Persisted", "puff_rating": 3000},
        ),
    )
    m1.dispose()

    # Session 2: reopen DB from disk and confirm full persistence
    m2 = DatabaseManager(db_path=db_path)
    detail = InventoryService(m2).get_product_detail(created_prod.id)
    assert detail.sku == "PER-POD-01"
    assert detail.quantity == 7
    assert len(InventoryService(m2).get_stock_movements(created_prod.id)) == 1
    m2.dispose()


def test_ui_milestone2_workflows_and_navigation(db_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager, _, _ = db_ctx
    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    window = MainWindow(manager)
    window._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    window._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    window._login_view._attempt_login()

    # Navigate to Brands, Categories, Inventory
    window._navigate_to("brands")
    assert window._header_title.text() == "Brands"
    window._navigate_to("categories")
    assert window._header_title.text() == "Categories"
    assert window._categories_view.table.rowCount() == 8

    # Create brand & product via services, verify UI refreshes cleanly
    admin = window._current_user
    b = window._brand_service.create_brand(admin, name="UI Test Brand", country_of_origin="UAE")
    window._brands_view.refresh_data()
    assert window._brands_view.table.rowCount() == 1

    cat = next(
        c for c in window._category_service.list_categories() if c.name == "Disposable Vapes"
    )
    p = window._inventory_service.create_product(
        admin,
        ProductInput(
            name="UI Test Device",
            sku="UI-DEV-01",
            brand_id=b.id,
            category_id=cat.id,
            purchase_price=Decimal("3000.00"),
            selling_price=Decimal("4500.00"),
            initial_quantity=8,
            attributes={"model": "UI-1", "puff_rating": 5000},
        ),
    )
    window._inventory_service.adjust_stock(admin, p.id, quantity_change=-2, reason="UI test check")

    # Verify ProductFormDialog dynamic category attribute switching & ProductDetailDialog
    from modules.inventory.product_detail_dialog import ProductDetailDialog
    from modules.inventory.product_dialog import ProductFormDialog
    from modules.inventory.stock_adjustment_dialog import StockAdjustmentDialog

    form_dlg = ProductFormDialog(
        brands=window._brand_service.list_brand_choices(),
        categories=window._category_service.list_category_choices(),
        suppliers=window._inventory_service.list_supplier_choices(),
        parent=window,
    )
    el_idx = next(
        i
        for i in range(form_dlg.category_combo.count())
        if "E-liquids" in form_dlg.category_combo.itemText(i)
    )
    form_dlg.category_combo.setCurrentIndex(el_idx)
    assert form_dlg.attr_stack.currentIndex() == 0  # eliquid attributes panel
    coil_idx = next(
        i
        for i in range(form_dlg.category_combo.count())
        if form_dlg.category_combo.itemText(i) == "Coils"
    )
    form_dlg.category_combo.setCurrentIndex(coil_idx)
    assert form_dlg.attr_stack.currentIndex() == 3  # coil attributes panel
    form_dlg.close()

    adj_dlg = StockAdjustmentDialog(
        product_name=p.name,
        sku=p.sku,
        current_quantity=6,
        min_threshold=5,
        parent=window,
    )
    adj_dlg.value_spin.setValue(-1)
    assert adj_dlg.quantity_change() == -1
    adj_dlg.close()

    detail_dlg = ProductDetailDialog(
        inventory_service=window._inventory_service,
        current_user=admin,
        product_id=p.id,
        parent=window,
    )
    assert detail_dlg.history_table.rowCount() == 2
    detail_dlg.close()

    window._navigate_to("inventory")
    window._inventory_view.refresh_filters()
    window._inventory_view.refresh_data()
    assert window._inventory_view.table.rowCount() == 1

    # Search filter in header bar filters inventory view
    window._search_input.setText("UI-DEV-01")
    assert window._inventory_view.table.rowCount() == 1
    window._search_input.setText("NONEXISTENT-SKU")
    assert window._inventory_view.stack.currentWidget() is window._inventory_view.empty_state
    window._search_input.clear()

    # Dashboard reflects live product & stock count
    window._navigate_to("dashboard")
    assert window._dashboard_view.kpi_products.value_label.text() == "1"
    assert window._dashboard_view.kpi_units.value_label.text() == "6"

    window._handle_logout()
    window.close()
