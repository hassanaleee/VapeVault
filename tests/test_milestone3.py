"""Milestone 3 verification tests: suppliers, purchases, weighted-average costing, payments, rollback, and UI."""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select, text

from database.connection import DatabaseManager
from database.migrations import (
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    initialize_database,
)
from database.models import AuditLog, Product, Purchase, StockMovement, SupplierPayment
from services.auth_service import AuthService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.dashboard_service import DashboardService
from services.exceptions import DuplicateError, ValidationError
from services.inventory_service import InventoryService, ProductInput
from services.purchase_service import (
    PurchaseInput,
    PurchaseItemInput,
    PurchaseService,
    calculate_weighted_average_cost,
)
from services.supplier_service import SupplierInput, SupplierService


@pytest.fixture()
def m3_ctx(tmp_path: Path):
    db_path = tmp_path / "m3_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)
    admin = AuthService(manager).authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None

    brands = BrandService(manager)
    categories = CategoryService(manager)
    inv = InventoryService(manager)

    brand = brands.create_brand(admin, name="Northstar Labs")
    eliquid_cat = next(c for c in categories.list_categories() if c.name == "E-liquids")

    prod_a = inv.create_product(
        admin,
        ProductInput(
            name="Northstar Mint 30ml",
            sku="NS-MNT-30",
            brand_id=brand.id,
            category_id=eliquid_cat.id,
            variant="30ml / 25mg",
            purchase_price=Decimal("500.00"),
            selling_price=Decimal("900.00"),
            initial_quantity=10,
            min_stock_threshold=4,
            attributes={"flavor": "Mint", "bottle_size_ml": 30, "nicotine_strength": 25},
        ),
    )
    prod_zero = inv.create_product(
        admin,
        ProductInput(
            name="Northstar Berry 30ml",
            sku="NS-BRY-30",
            brand_id=brand.id,
            category_id=eliquid_cat.id,
            variant="30ml / 25mg",
            purchase_price=Decimal("0.00"),
            selling_price=Decimal("950.00"),
            initial_quantity=0,
            min_stock_threshold=4,
            attributes={"flavor": "Berry", "bottle_size_ml": 30, "nicotine_strength": 25},
        ),
    )
    yield manager, db_path, admin, prod_a, prod_zero
    manager.dispose()


def test_supplier_crud_validation_duplicate_and_archival(m3_ctx) -> None:
    manager, _, admin, prod_a, _ = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)

    # 1. Supplier creation
    sup = sup_svc.create_supplier(
        admin,
        SupplierInput(
            name="Northstar Wholesale",
            contact_person="Bilal Ahmed",
            phone="+92 300 5551234",
            email="orders@northstar.pk",
            city="Lahore",
            address="Hall Road Plaza",
            notes="Net 15 terms",
        ),
    )
    assert sup.name == "Northstar Wholesale"
    assert sup.city == "Lahore"

    # 2. Duplicate supplier prevention (case-insensitive)
    with pytest.raises(DuplicateError):
        sup_svc.create_supplier(admin, SupplierInput(name="northstar wholesale"))

    # Invalid email and phone formats rejected
    with pytest.raises(ValidationError):
        sup_svc.create_supplier(admin, SupplierInput(name="Bad Email", email="not-an-email"))
    with pytest.raises(ValidationError):
        sup_svc.create_supplier(admin, SupplierInput(name="Bad Phone", phone="123"))

    # 3. Supplier editing
    sup_svc.update_supplier(
        admin,
        sup.id,
        SupplierInput(
            name="Northstar Wholesale PK",
            contact_person="Bilal A.",
            phone="+92 300 5551234",
            email="supply@northstar.pk",
            city="Karachi",
        ),
    )
    listed = sup_svc.list_suppliers(search="Karachi")
    assert len(listed) == 1
    assert listed[0].name == "Northstar Wholesale PK"

    # Create a historical draft purchase before archiving
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod_a.id, quantity=2, unit_cost=Decimal("500.00"))],
        ),
    )

    # 4. Supplier archiving hides from active choices & blocks new purchases, preserves history
    sup_svc.set_supplier_active(admin, sup.id, False)
    assert all(s.id != sup.id for s in sup_svc.list_active_choices())

    with pytest.raises(ValidationError):
        purch_svc.create_purchase_draft(
            admin,
            PurchaseInput(
                supplier_id=sup.id,
                items=[PurchaseItemInput(product_id=prod_a.id, quantity=1, unit_cost=Decimal("500.00"))],
            ),
        )

    history = sup_svc.get_supplier_purchases(sup.id)
    assert len(history) == 1
    assert history[0].purchase_number == po.purchase_number


def test_purchase_draft_calculations_and_no_stock_change(m3_ctx) -> None:
    manager, _, admin, prod_a, prod_zero = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    inv = InventoryService(manager)

    sup = sup_svc.create_supplier(admin, SupplierInput(name="Cloudline Dist"))

    # 5, 7, 8. Draft with multiple lines, line discount, order discount, and additional charges
    draft = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            purchase_date=date(2026, 12, 1),
            invoice_number="INV-9001",
            discount_amount=Decimal("200.00"),
            additional_charges=Decimal("350.00"),
            items=[
                PurchaseItemInput(
                    product_id=prod_a.id,
                    quantity=5,
                    unit_cost=Decimal("600.00"),
                    line_discount=Decimal("100.00"),
                ),
                PurchaseItemInput(
                    product_id=prod_zero.id,
                    quantity=4,
                    unit_cost=Decimal("450.00"),
                    line_discount=Decimal("0.00"),
                ),
            ],
        ),
    )
    # Line 1: 5*600 - 100 = 2900; Line 2: 4*450 = 1800 -> Subtotal = 4700
    assert draft.subtotal == Decimal("4700.00")
    # Grand total = 4700 - 200 + 350 = 4850
    assert draft.total_amount == Decimal("4850.00")
    assert draft.outstanding_balance == Decimal("4850.00")
    assert draft.status == "draft"

    # 6. Draft must NOT change inventory or average cost
    assert inv.get_product_detail(prod_a.id).quantity == 10
    assert inv.get_product_detail(prod_a.id).purchase_price == Decimal("500.00")
    assert inv.get_product_detail(prod_zero.id).quantity == 0

    # Excessive discount rejected
    with pytest.raises(ValidationError):
        purch_svc.create_purchase_draft(
            admin,
            PurchaseInput(
                supplier_id=sup.id,
                discount_amount=Decimal("5000.00"),
                items=[PurchaseItemInput(product_id=prod_a.id, quantity=1, unit_cost=Decimal("500.00"))],
            ),
        )


def test_final_acceptance_scenario_and_weighted_average_costing(m3_ctx) -> None:
    """Exact acceptance scenario verification against database records."""
    manager, _, admin, prod_a, prod_zero = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    inv = InventoryService(manager)
    dash = DashboardService(manager)

    # Pre-check: existing stock 10 units @ PKR 500
    assert inv.get_product_detail(prod_a.id).quantity == 10
    assert inv.get_product_detail(prod_a.id).purchase_price == Decimal("500.00")

    # Create supplier: Northstar Wholesale
    supplier = sup_svc.create_supplier(admin, SupplierInput(name="Northstar Wholesale"))

    # Create purchase for 20 additional units @ PKR 600 = PKR 12,000 + record payment PKR 5,000
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=supplier.id,
            items=[
                PurchaseItemInput(
                    product_id=prod_a.id,
                    quantity=20,
                    unit_cost=Decimal("600.00"),
                )
            ],
        ),
    )
    assert po.subtotal == Decimal("12000.00")
    assert po.total_amount == Decimal("12000.00")

    po_paid = purch_svc.record_payment(
        admin,
        po.id,
        amount=Decimal("5000.00"),
        payment_method="Bank Transfer",
        reference_number="BT-101",
    )
    assert po_paid.paid_amount == Decimal("5000.00")
    assert po_paid.outstanding_balance == Decimal("7000.00")
    assert po_paid.payment_status == "partial"

    # Receive purchase
    received_po = purch_svc.receive_purchase(admin, po.id)
    assert received_po.status == "received"

    # Verify directly against SQLite database records
    from utils.formatters import format_currency

    with manager.session_scope() as session:
        db_prod = session.get(Product, prod_a.id)
        assert db_prod is not None
        assert db_prod.quantity == 30
        assert Decimal(str(db_prod.purchase_price)) == Decimal("566.66666667")
        assert format_currency(db_prod.purchase_price) == "PKR 566.67"
        raw_valuation = Decimal(db_prod.quantity) * Decimal(str(db_prod.purchase_price))
        assert format_currency(raw_valuation) == "PKR 17,000.00"

        db_po = session.get(Purchase, po.id)
        assert db_po is not None
        assert Decimal(str(db_po.total_amount)) == Decimal("12000.00")
        assert Decimal(str(db_po.paid_amount)) == Decimal("5000.00")
        assert Decimal(str(db_po.total_amount)) - Decimal(str(db_po.paid_amount)) == Decimal("7000.00")

        mvs = session.scalars(
            select(StockMovement)
            .where(StockMovement.product_id == prod_a.id, StockMovement.movement_type == "stock_received")
        ).all()
        assert len(mvs) == 1
        assert mvs[0].quantity_before == 10
        assert mvs[0].quantity_change == 20
        assert mvs[0].quantity_after == 30
        assert mvs[0].reference_type == "purchase"
        assert mvs[0].reference_id == po.id

    # 11. Duplicate receiving prevented
    with pytest.raises(ValidationError):
        purch_svc.receive_purchase(admin, po.id)

    # Dashboard & Supplier summary check
    snap = dash.get_snapshot()
    assert snap.total_suppliers == 1
    assert snap.outstanding_payables == Decimal("7000.00")
    assert snap.period_purchase_value == Decimal("12000.00")
    assert len(snap.recent_purchases) == 1


def test_multiple_purchases_zero_opening_and_stock_adjustment_cost_preservation(m3_ctx) -> None:
    manager, _, admin, prod_a, prod_zero = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    inv = InventoryService(manager)

    sup = sup_svc.create_supplier(admin, SupplierInput(name="Ember Supply"))

    # 14. Zero-opening-stock costing: 0 -> receive 10 @ PKR 450 -> avg cost = 450.00
    po1 = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod_zero.id, quantity=10, unit_cost=Decimal("450.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po1.id)
    assert inv.get_product_detail(prod_zero.id).quantity == 10
    assert inv.get_product_detail(prod_zero.id).purchase_price == Decimal("450.00")

    # 13. Second purchase at different cost: 10 @ 450 + 10 @ 550 = 20 @ 500.00
    po2 = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod_zero.id, quantity=10, unit_cost=Decimal("550.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po2.id)
    assert inv.get_product_detail(prod_zero.id).quantity == 20
    assert inv.get_product_detail(prod_zero.id).purchase_price == Decimal("500.00")

    # Stock adjustment must NOT change historical weighted-average cost
    inv.adjust_stock(admin, prod_zero.id, quantity_change=-2, reason="Damaged sample")
    assert inv.get_product_detail(prod_zero.id).quantity == 18
    assert inv.get_product_detail(prod_zero.id).purchase_price == Decimal("500.00")

    # Pure helper precision verification (8 decimal places internal precision)
    assert calculate_weighted_average_cost(
        existing_quantity=10,
        existing_avg_cost=Decimal("500.00"),
        received_quantity=20,
        received_total_cost=Decimal("12000.00"),
    ) == Decimal("566.66666667")


def test_costing_precision_scenarios_a_b_c_d(m3_ctx) -> None:
    """Explicit verification of Costing Precision Correction Scenarios A, B, C, and D."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from modules.inventory.product_detail_dialog import ProductDetailDialog
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme
    from utils.formatters import format_currency

    manager, _, admin, prod_a, prod_zero = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    inv = InventoryService(manager)
    dash = DashboardService(manager)
    brands = BrandService(manager)

    sup = sup_svc.create_supplier(admin, SupplierInput(name="Precision Wholesale"))

    # --- Scenario A ---
    # 10 units @ PKR 500 + receive 20 units @ PKR 600
    po_a = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod_a.id, quantity=20, unit_cost=Decimal("600.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po_a.id)

    detail_a = inv.get_product_detail(prod_a.id)
    assert detail_a.quantity == 30
    assert detail_a.purchase_price == Decimal("566.66666667")
    assert format_currency(detail_a.purchase_price) == "PKR 566.67"
    assert detail_a.stock_valuation == Decimal("17000.00")
    assert format_currency(detail_a.stock_valuation) == "PKR 17,000.00"

    # --- Scenario B ---
    # Multiple purchases at fractional average costs on prod_zero (starts at 0 units)
    # 1) 3 @ 100.00 = 300.00
    # 2) 4 @ 105.00 = 420.00 -> 7 units, total 720.00 (avg 102.85714286)
    # 3) 5 @ 111.50 = 557.50 -> 12 units, total 1,277.50 (avg 106.45833333)
    # 4) 7 @ 123.33 = 863.31 -> 19 units, total 2,140.81 (avg 112.67421053)
    for qty, cost in [
        (3, Decimal("100.00")),
        (4, Decimal("105.00")),
        (5, Decimal("111.50")),
        (7, Decimal("123.33")),
    ]:
        po_b = purch_svc.create_purchase_draft(
            admin,
            PurchaseInput(
                supplier_id=sup.id,
                items=[PurchaseItemInput(product_id=prod_zero.id, quantity=qty, unit_cost=cost)],
            ),
        )
        purch_svc.receive_purchase(admin, po_b.id)

    detail_b = inv.get_product_detail(prod_zero.id)
    assert detail_b.quantity == 19
    assert detail_b.stock_valuation == Decimal("2140.81")
    assert format_currency(detail_b.stock_valuation) == "PKR 2,140.81"

    # --- Scenario C ---
    # Consistent valuation across Dashboard, Inventory list, Brand summary, and Product Detail UI
    snap = dash.get_snapshot()
    # Combined valuation: 17000.00 + 2140.81 = 19140.81
    assert snap.inventory_valuation == Decimal("19140.81")
    brand_summary = brands.list_brands()[0]
    assert brand_summary.stock_valuation == Decimal("19140.81")

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow(manager)
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()

    win._navigate_to("dashboard")
    assert win._dashboard_view.kpi_valuation.value_label.text() == "PKR 19,140.81"

    win._navigate_to("inventory")
    inv_rows = {
        win._inventory_view.table.item(r, 1).text(): (
            win._inventory_view.table.item(r, 5).text(),
            win._inventory_view.table.item(r, 8).text(),
        )
        for r in range(win._inventory_view.table.rowCount())
    }
    assert inv_rows["NS-MNT-30"] == ("PKR 566.67", "PKR 17,000.00")
    assert inv_rows["NS-BRY-30"] == ("PKR 112.67", "PKR 2,140.81")

    det_dlg = ProductDetailDialog(
        inventory_service=win._inventory_service,
        current_user=win._current_user,
        product_id=prod_a.id,
        parent=win,
    )
    # Verify ProductDetailDialog shows consistent PKR 566.67 and PKR 17,000.00
    grid_texts = []
    for idx in range(det_dlg._info_grid.count()):
        w = det_dlg._info_grid.itemAt(idx).widget()
        if w is not None:
            grid_texts.append(w.text())
    assert "PKR 566.67" in grid_texts
    assert "PKR 17,000.00" in grid_texts
    det_dlg.close()

    # --- Scenario D ---
    # Stock adjustments must NOT alter internal weighted-average cost
    inv.adjust_stock(admin, prod_a.id, quantity_change=-3, reason="Damaged bottles")
    after_adj = inv.get_product_detail(prod_a.id)
    assert after_adj.quantity == 27
    assert after_adj.purchase_price == Decimal("566.66666667")
    assert format_currency(after_adj.purchase_price) == "PKR 566.67"
    assert after_adj.stock_valuation == Decimal("15300.00")

    win._handle_logout()
    win.close()


def test_payments_full_partial_and_invalid_rejections(m3_ctx) -> None:
    manager, _, admin, prod_a, _ = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)

    sup = sup_svc.create_supplier(admin, SupplierInput(name="MistHouse Dist"))
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod_a.id, quantity=10, unit_cost=Decimal("500.00"))],
        ),
    )
    assert po.total_amount == Decimal("5000.00")

    # 18. Reject zero / negative / overpayment
    with pytest.raises(ValidationError):
        purch_svc.record_payment(admin, po.id, amount=Decimal("0.00"))
    with pytest.raises(ValidationError):
        purch_svc.record_payment(admin, po.id, amount=Decimal("-100.00"))
    with pytest.raises(ValidationError):
        purch_svc.record_payment(admin, po.id, amount=Decimal("5001.00"))

    # 15. Partial payment with idempotency key
    p1 = purch_svc.record_payment(
        admin, po.id, amount=Decimal("2000.00"), idempotency_key="pay-key-1"
    )
    assert p1.paid_amount == Decimal("2000.00")
    assert p1.outstanding_balance == Decimal("3000.00")
    assert p1.payment_status == "partial"

    # Duplicate idempotency key prevented
    with pytest.raises(DuplicateError):
        purch_svc.record_payment(
            admin, po.id, amount=Decimal("1000.00"), idempotency_key="pay-key-1"
        )

    # 16 & 17. Full payment clears outstanding balance
    p2 = purch_svc.record_payment(admin, po.id, amount=Decimal("3000.00"))
    assert p2.paid_amount == Decimal("5000.00")
    assert p2.outstanding_balance == Decimal("0.00")
    assert p2.payment_status == "paid"
    assert len(p2.payments) == 2

    # Additional payment after full settlement rejected
    with pytest.raises(ValidationError):
        purch_svc.record_payment(admin, po.id, amount=Decimal("1.00"))


def test_transaction_rollback_on_receive_failure(m3_ctx, monkeypatch) -> None:
    """19. Failure mid-receive rolls back status, product qty, avg cost, and movements."""
    manager, _, admin, prod_a, prod_zero = m3_ctx
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    inv = InventoryService(manager)

    sup = sup_svc.create_supplier(admin, SupplierInput(name="Rollback Supplier"))
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[
                PurchaseItemInput(product_id=prod_a.id, quantity=5, unit_cost=Decimal("700.00")),
                PurchaseItemInput(product_id=prod_zero.id, quantity=5, unit_cost=Decimal("400.00")),
            ],
        ),
    )

    calls = {"count": 0}
    real_calc = calculate_weighted_average_cost

    def failing_on_second(**kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("Simulated database/power failure on second line")
        return real_calc(**kwargs)

    monkeypatch.setattr("services.purchase_service.calculate_weighted_average_cost", failing_on_second)

    with pytest.raises(RuntimeError):
        purch_svc.receive_purchase(admin, po.id)

    # Everything must be rolled back completely
    assert purch_svc.get_purchase_detail(po.id).status == "draft"
    assert inv.get_product_detail(prod_a.id).quantity == 10
    assert inv.get_product_detail(prod_a.id).purchase_price == Decimal("500.00")
    assert inv.get_product_detail(prod_zero.id).quantity == 0
    with manager.session_scope() as session:
        received_mvs = session.scalars(
            select(StockMovement).where(StockMovement.movement_type == "stock_received")
        ).all()
        assert received_mvs == []


def test_incremental_migration_preserves_pre_m3_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_m2.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE suppliers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name VARCHAR(160) UNIQUE NOT NULL,
                    contact_person VARCHAR(120) NOT NULL DEFAULT '',
                    phone VARCHAR(50) NOT NULL DEFAULT '',
                    email VARCHAR(120) NOT NULL DEFAULT '',
                    address TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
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
                INSERT INTO suppliers (name, created_at, updated_at)
                VALUES ('Legacy Supplier', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """
            )
        )
    eng.dispose()

    m = DatabaseManager(db_path=db_path)
    initialize_database(m)
    insp = inspect(m.engine)
    assert "city" in {c["name"] for c in insp.get_columns("suppliers")}
    assert "supplier_payments" in set(insp.get_table_names())
    sups = SupplierService(m).list_suppliers()
    assert any(s.name == "Legacy Supplier" for s in sups)
    m.dispose()


def test_ui_milestone3_suppliers_purchases_and_dashboard(m3_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from modules.purchases.purchase_dialogs import (
        PurchaseDetailDialog,
        PurchaseFormDialog,
        SupplierPaymentDialog,
    )
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager, _, _, prod_a, _ = m3_ctx
    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(manager)
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()
    user = win._current_user

    # Navigate to Suppliers & create supplier
    win._navigate_to("suppliers")
    assert win._header_title.text() == "Suppliers"
    sup = win._supplier_service.create_supplier(user, SupplierInput(name="UI Wholesale", city="Lahore"))
    win._suppliers_view.refresh_data()
    assert win._suppliers_view.table.rowCount() == 1

    # Navigate to Purchases & test PurchaseFormDialog calculation
    win._navigate_to("purchases")
    assert win._header_title.text() == "Purchases"

    form_dlg = PurchaseFormDialog(
        suppliers=win._supplier_service.list_active_choices(),
        products=win._purchase_service.list_product_choices(),
        parent=win,
    )
    prod_a_idx = form_dlg.product_combo.findData(prod_a.id)
    assert prod_a_idx >= 0
    form_dlg.product_combo.setCurrentIndex(prod_a_idx)
    form_dlg.line_qty_spin.setValue(20)
    form_dlg.line_cost_spin.setValue(600.0)
    form_dlg._add_line_item()
    assert form_dlg.items_table.rowCount() == 1
    assert "12,000" in form_dlg.grand_total_label.text()
    po = win._purchase_service.create_purchase_draft(user, form_dlg.to_purchase_input())
    form_dlg.close()

    # Record payment & receive stock
    pay_dlg = SupplierPaymentDialog(
        purchase_number=po.purchase_number,
        supplier_name=sup.name,
        total_amount=po.total_amount,
        paid_amount=po.paid_amount,
        outstanding_balance=po.outstanding_balance,
        parent=win,
    )
    pay_dlg.amount_spin.setValue(5000.0)
    win._purchase_service.record_payment(user, po.id, **pay_dlg.values())
    pay_dlg.close()

    win._purchase_service.receive_purchase(user, po.id)

    det_dlg = PurchaseDetailDialog(
        purchase_service=win._purchase_service,
        current_user=user,
        purchase_id=po.id,
        parent=win,
    )
    assert det_dlg.items_table.rowCount() == 1
    assert det_dlg.payments_table.rowCount() == 1
    det_dlg.close()

    # Inventory shows updated qty, avg cost, and exact valuation for prod_a (row 1 alphabetically)
    win._navigate_to("inventory")
    assert win._inventory_view.table.columnCount() == 11
    mint_row = next(
        r
        for r in range(win._inventory_view.table.rowCount())
        if win._inventory_view.table.item(r, 1).text() == "NS-MNT-30"
    )
    assert win._inventory_view.table.item(mint_row, 5).text() == "PKR 566.67"
    assert win._inventory_view.table.item(mint_row, 8).text() == "PKR 17,000.00"

    # Dashboard shows active suppliers, period purchases, exact valuation, and recent purchases table
    win._navigate_to("dashboard")
    assert win._dashboard_view.kpi_suppliers.value_label.text() == "1"
    assert win._dashboard_view.kpi_valuation.value_label.text() == "PKR 17,000.00"
    assert win._dashboard_view.recent_purch_table.rowCount() == 1

    win._handle_logout()
    win.close()
