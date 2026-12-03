"""Milestone 4 verification tests: POS cart, checkout, historical COGS, age check, refunds, PDF receipts, and dashboard."""

from __future__ import annotations

import os
from datetime import date, timedelta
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
from database.models import (
    AuditLog,
    Product,
    Refund,
    Sale,
    SaleItem,
    Setting,
    StockMovement,
    User,
)
from services.auth_service import AuthService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.dashboard_service import DashboardService
from services.exceptions import (
    DuplicateError,
    PermissionDeniedError,
    StockConstraintError,
    ValidationError,
)
from services.inventory_service import InventoryService, ProductInput
from services.purchase_service import PurchaseInput, PurchaseItemInput, PurchaseService
from services.receipt_service import ReceiptService
from services.sales_service import (
    CheckoutInput,
    CheckoutItemInput,
    RefundInput,
    RefundItemInput,
    SalesService,
)
from services.settings_service import SettingsService
from services.supplier_service import SupplierInput, SupplierService


@pytest.fixture()
def m4_ctx(tmp_path: Path):
    db_path = tmp_path / "m4_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)
    admin = AuthService(manager).authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None

    with manager.session_scope() as session:
        session.add(
            User(
                username="cashier_pos",
                full_name="Sara Khan",
                password_hash=hash_password("cashier123"),
                role="cashier",
                is_active=True,
                permissions=dict(CASHIER_DEFAULT_PERMISSIONS),
            )
        )
    cashier = AuthService(manager).authenticate("cashier_pos", "cashier123")
    assert cashier is not None

    brands = BrandService(manager)
    cats = CategoryService(manager)
    inv = InventoryService(manager)

    brand = brands.create_brand(admin, name="Cloudline")
    pod_cat = next(c for c in cats.list_categories() if c.name == "Pod Systems")
    el_cat = next(c for c in cats.list_categories() if c.name == "E-liquids")

    # Product matching Final Acceptance Scenario: 30 units @ 566.66666667, selling price 800
    prod_main = inv.create_product(
        admin,
        ProductInput(
            name="Cloudline Salt 30ml",
            sku="CL-SLT-30",
            brand_id=brand.id,
            category_id=el_cat.id,
            variant="30ml / 25mg",
            purchase_price=Decimal("566.66666667"),
            selling_price=Decimal("800.00"),
            initial_quantity=30,
            min_stock_threshold=5,
            attributes={"flavor": "Mint", "bottle_size_ml": 30, "nicotine_strength": 25},
        ),
    )

    prod_secondary = inv.create_product(
        admin,
        ProductInput(
            name="Cloudline Pod Kit",
            sku="CL-POD-01",
            brand_id=brand.id,
            category_id=pod_cat.id,
            variant="Matte Black",
            purchase_price=Decimal("3000.00"),
            selling_price=Decimal("4500.00"),
            initial_quantity=5,
            min_stock_threshold=2,
            attributes={"model": "Kestrel", "compatibility": "K-Pods", "color": "Black"},
        ),
    )

    # Zero-stock & archived products must NOT appear in sellable POS search
    inv.create_product(
        admin,
        ProductInput(
            name="Out of Stock Pod",
            sku="CL-OOS-01",
            brand_id=brand.id,
            category_id=pod_cat.id,
            purchase_price=Decimal("1000.00"),
            selling_price=Decimal("1500.00"),
            initial_quantity=0,
            attributes={"model": "Zero", "compatibility": "Z-Pods"},
        ),
    )
    archived = inv.create_product(
        admin,
        ProductInput(
            name="Archived Pod",
            sku="CL-ARC-01",
            brand_id=brand.id,
            category_id=pod_cat.id,
            purchase_price=Decimal("1000.00"),
            selling_price=Decimal("1500.00"),
            initial_quantity=5,
            is_active=False,
            attributes={"model": "Old", "compatibility": "Old-Pods"},
        ),
    )

    yield manager, tmp_path, admin, cashier, prod_main, prod_secondary, archived
    manager.dispose()


def test_pos_product_search_and_cart_operations(m4_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from modules.sales.pos_view import PosView
    from ui.styles.theme import apply_theme

    manager, _, admin, _, prod_main, prod_sec, _ = m4_ctx
    sales_svc = SalesService(manager)
    cat_svc = CategoryService(manager)
    settings_svc = SettingsService(manager)
    receipt_svc = ReceiptService()

    # 1. Search excludes archived and zero-stock products
    found = sales_svc.search_sellable_products(search="CL-")
    skus = {p.sku for p in found}
    assert skus == {"CL-SLT-30", "CL-POD-01"}

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    pos = PosView(
        sales_service=sales_svc,
        category_service=cat_svc,
        settings_service=settings_svc,
        receipt_service=receipt_svc,
        current_user=admin,
    )
    assert pos.catalog_table.rowCount() == 2

    # 2, 3, 4, 5. Cart add, update, stock cap, remove
    item_sec = next(p for p in pos._catalog if p.sku == "CL-POD-01")
    assert pos.add_to_cart(item_sec, 2) is True
    assert pos.update_cart_quantity(item_sec.id, 4) is True
    # Stock limit is 5 -> requesting 6 fails
    assert pos.update_cart_quantity(item_sec.id, 6) is False
    assert pos._cart[item_sec.id].quantity == 4
    assert pos._current_subtotal() == Decimal("18000.00")

    pos.remove_from_cart(item_sec.id)
    assert item_sec.id not in pos._cart
    assert pos._current_subtotal() == Decimal("0.00")
    pos.close()


def test_final_acceptance_scenario_checkout_costing_and_partial_refund(m4_ctx) -> None:
    """Exact Milestone 4 Final Acceptance Scenario verified against SQLite database."""
    manager, tmp_path, admin, _, prod_main, _, _ = m4_ctx
    sales_svc = SalesService(manager)
    inv_svc = InventoryService(manager)
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    dash_svc = DashboardService(manager)
    settings_svc = SettingsService(manager)
    receipt_svc = ReceiptService()

    # Sell 2 units @ PKR 800, discount PKR 100, Cash tendered PKR 1,600
    sale = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_main.id, quantity=2)],
            discount_amount=Decimal("100.00"),
            payment_method="Cash",
            amount_tendered=Decimal("1600.00"),
            age_verified=True,
            idempotency_key="acc-checkout-1",
        ),
    )

    # Verify sale numbers & snapshots
    assert sale.subtotal == Decimal("1600.00")
    assert sale.discount_amount == Decimal("100.00")
    assert sale.total_amount == Decimal("1500.00")
    assert sale.total_cost == Decimal("1133.33")
    assert sale.gross_profit == Decimal("366.67")
    assert sale.amount_tendered == Decimal("1600.00")
    assert sale.change_due == Decimal("100.00")
    assert sale.age_verified is True

    # Verify exact 0 change when paying exact net PKR 1,500
    # Wait: let's check DB stock & movement for the sale above first:
    assert inv_svc.get_product_detail(prod_main.id).quantity == 28
    mvs = inv_svc.get_stock_movements(prod_main.id)
    assert mvs[0].movement_type == "sale"
    assert mvs[0].quantity_before == 30
    assert mvs[0].quantity_change == -2
    assert mvs[0].quantity_after == 28

    # 13. Future purchase at different cost MUST NOT alter historical sale COGS or gross profit
    sup = sup_svc.create_supplier(admin, SupplierInput(name="Cost Change Supplier"))
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            items=[PurchaseItemInput(product_id=prod_main.id, quantity=10, unit_cost=Decimal("900.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po.id)
    historical_sale = sales_svc.get_sale_detail(sale.id)
    assert historical_sale.total_cost == Decimal("1133.33")
    assert historical_sale.gross_profit == Decimal("366.67")

    # Adjust stock back to 28 for clean acceptance assertion, OR verify refund directly on sale:
    # Let's refund 1 unit (resalable) -> stock increases by 1 (from 38 to 39)
    # Wait: let's also test the exact 28 -> 29 & cash_received=1500 zero-change in a dedicated clean check!
    after_refund = sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale.id,
            reason="Customer returned 1 bottle unopened",
            refund_method="Cash",
            items=[RefundItemInput(sale_item_id=sale.items[0].id, quantity_returned=1, is_resalable=True)],
            idempotency_key="acc-refund-1",
        ),
    )
    assert after_refund.status == "partially_refunded"
    assert after_refund.items[0].refunded_quantity == 1
    assert after_refund.items[0].remaining_refundable == 1
    assert len(after_refund.refunds) == 1
    assert after_refund.refunds[0].total_refund_amount == Decimal("750.00")
    assert after_refund.refunds[0].total_cogs_reversed == Decimal("566.67")
    assert after_refund.refunds[0].gross_profit_reversed == Decimal("183.33")
    # Original sale record snapshots remain unchanged
    assert after_refund.total_amount == Decimal("1500.00")
    assert after_refund.total_cost == Decimal("1133.33")
    assert after_refund.retained_revenue == Decimal("750.00")
    assert after_refund.retained_gross_profit == Decimal("183.34")
    assert inv_svc.get_product_detail(prod_main.id).quantity == 39  # 28 + 10 purchase + 1 return

    # 27. PDF Receipt generation (A4 & 80mm) + non-overwrite safety
    shop = settings_svc.get_shop_profile()
    pdf_a4 = receipt_svc.generate_receipt_pdf(
        after_refund, shop, output_dir=tmp_path / "receipts", page_format="A4"
    )
    pdf_80 = receipt_svc.generate_receipt_pdf(
        after_refund, shop, output_dir=tmp_path / "receipts", page_format="80mm"
    )
    pdf_a4_second = receipt_svc.generate_receipt_pdf(
        after_refund, shop, output_dir=tmp_path / "receipts", page_format="A4"
    )
    assert pdf_a4.exists() and pdf_a4.read_bytes().startswith(b"%PDF-")
    assert pdf_80.exists() and pdf_80.read_bytes().startswith(b"%PDF-")
    assert pdf_a4_second.exists() and pdf_a4_second != pdf_a4

    # 28. Dashboard figures reflect refund-adjusted today's sales & profit
    snap = dash_svc.get_snapshot()
    assert snap.today_sales == Decimal("750.00")
    assert snap.today_gross_profit == Decimal("183.34")


def test_acceptance_exact_cash_zero_change_and_stock_28_to_29(m4_ctx) -> None:
    """Verify exact 30 -> 28 -> 29 stock path and PKR 0.00 change when tendering exact PKR 1,500."""
    manager, _, admin, _, prod_main, _, _ = m4_ctx
    sales_svc = SalesService(manager)
    inv_svc = InventoryService(manager)

    sale = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_main.id, quantity=2)],
            discount_amount=Decimal("100.00"),
            payment_method="Cash",
            amount_tendered=Decimal("1500.00"),
            age_verified=True,
        ),
    )
    assert sale.subtotal == Decimal("1600.00")
    assert sale.discount_amount == Decimal("100.00")
    assert sale.total_amount == Decimal("1500.00")
    assert sale.total_cost == Decimal("1133.33")
    assert sale.gross_profit == Decimal("366.67")
    assert sale.change_due == Decimal("0.00")
    assert inv_svc.get_product_detail(prod_main.id).quantity == 28

    res = sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale.id,
            reason="1 unit returned resalable",
            items=[RefundItemInput(sale_item_id=sale.items[0].id, quantity_returned=1, is_resalable=True)],
        ),
    )
    assert inv_svc.get_product_detail(prod_main.id).quantity == 29
    assert res.refunds[0].total_refund_amount == Decimal("750.00")
    assert res.refunds[0].total_cogs_reversed == Decimal("566.67")


def test_cash_tender_1600_with_discount_100_change_100_and_pdf_receipt(m4_ctx) -> None:
    """Regression test: PKR 1,600 subtotal - PKR 100 discount = PKR 1,500 due, PKR 1,600 cash -> PKR 100 change + PDF."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtWidgets import QApplication
    from modules.sales.pos_view import PosView
    from ui.styles.theme import apply_theme

    manager, tmp_path, admin, _, prod_main, _, _ = m4_ctx
    sales_svc = SalesService(manager)
    cat_svc = CategoryService(manager)
    settings_svc = SettingsService(manager)
    receipt_svc = ReceiptService()

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    pos = PosView(
        sales_service=sales_svc,
        category_service=cat_svc,
        settings_service=settings_svc,
        receipt_service=receipt_svc,
        current_user=admin,
    )
    pos.set_search_filter("CL-SLT-30")
    assert pos.catalog_table.rowCount() == 1
    pos.add_to_cart(pos._catalog[0], 2)
    pos.discount_spin.setValue(100.0)
    pos.cash_received_spin.setValue(1600.0)
    pos.age_check.setChecked(True)

    assert pos.subtotal_label.text() == "PKR 1,600.00"
    assert pos.grand_total_label.text() == "PKR 1,500.00"
    assert pos.change_due_label.text() == "PKR 100.00"

    pos._complete_checkout()
    sale = pos._last_sale
    assert sale is not None
    assert sale.subtotal == Decimal("1600.00")
    assert sale.discount_amount == Decimal("100.00")
    assert sale.total_amount == Decimal("1500.00")
    assert sale.amount_tendered == Decimal("1600.00")
    assert sale.change_due == Decimal("100.00")

    # Verify stored SQLite payment record directly
    with manager.session_scope() as session:
        db_sale = session.get(Sale, sale.id)
        assert db_sale is not None
        assert db_sale.payment_method == "Cash"
        assert Decimal(str(db_sale.subtotal)) == Decimal("1600.00")
        assert Decimal(str(db_sale.discount_amount)) == Decimal("100.00")
        assert Decimal(str(db_sale.total_amount)) == Decimal("1500.00")
        assert Decimal(str(db_sale.amount_tendered)) == Decimal("1600.00")
        assert Decimal(str(db_sale.change_due)) == Decimal("100.00")
        db_prod = session.get(Product, prod_main.id)
        assert db_prod is not None and db_prod.quantity == 28

    # Verify generated A4 and 80mm PDF receipts explicitly show PKR 1,600.00 received and PKR 100.00 change
    shop = settings_svc.get_shop_profile()
    for fmt in ("A4", "80mm"):
        pdf_path = receipt_svc.generate_receipt_pdf(
            sale, shop, output_dir=tmp_path / f"receipts_{fmt}", page_format=fmt
        )
        assert pdf_path.exists()
        doc = QPdfDocument()
        err = doc.load(str(pdf_path))
        assert err == QPdfDocument.Error.None_
        extracted = "\n".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
        doc.close()

        assert sale.transaction_id in extracted
        assert "Grand Total:" in extracted and "PKR 1,500.00" in extracted
        assert "Amount Paid:" in extracted and "PKR 1,600.00" in extracted
        assert "Change Due:" in extracted and "PKR 100.00" in extracted

    pos.close()


def test_permissions_age_verification_duplicate_checkout_and_rollback(m4_ctx, monkeypatch) -> None:
    manager, _, admin, cashier, prod_main, prod_sec, archived = m4_ctx
    sales_svc = SalesService(manager)
    inv_svc = InventoryService(manager)

    # 17. Age verification blocks checkout when enabled and unchecked
    with pytest.raises(ValidationError, match="Age verification"):
        sales_svc.complete_checkout(
            cashier,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=prod_main.id, quantity=1)],
                age_verified=False,
            ),
        )

    # Configurable age threshold (e.g. 21+) recorded on Sale
    with manager.session_scope() as session:
        setting = session.get(Setting, "minimum_legal_age")
        assert setting is not None
        setting.value = "21"
        session.add(setting)

    # Cashier without discount permission cannot apply discount
    with pytest.raises(PermissionDeniedError):
        sales_svc.complete_checkout(
            cashier,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=prod_main.id, quantity=1)],
                discount_amount=Decimal("50.00"),
                age_verified=True,
            ),
        )

    # Insufficient cash tendered rejected
    with pytest.raises(ValidationError, match="less than grand total"):
        sales_svc.complete_checkout(
            cashier,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=prod_main.id, quantity=1)],
                payment_method="Cash",
                amount_tendered=Decimal("500.00"),
                age_verified=True,
            ),
        )

    # Archived product rejected at checkout
    with pytest.raises(ValidationError, match="archived"):
        sales_svc.complete_checkout(
            cashier,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=archived.id, quantity=1)],
                age_verified=True,
            ),
        )

    # Stale cart / overselling rejected
    with pytest.raises(StockConstraintError):
        sales_svc.complete_checkout(
            cashier,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=prod_sec.id, quantity=99)],
                age_verified=True,
            ),
        )

    # 14 & 18. Valid cashier checkout with duplicate idempotency protection and age snapshot
    c_sale = sales_svc.complete_checkout(
        cashier,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_main.id, quantity=1)],
            payment_method="Card",
            payment_reference="POS-CARD-88",
            age_verified=True,
            idempotency_key="dup-key-1",
        ),
    )
    assert c_sale.age_verified is True
    assert c_sale.age_threshold_snapshot == 21
    assert c_sale.age_verified_by_name == cashier.full_name

    with pytest.raises(DuplicateError):
        sales_svc.complete_checkout(
            cashier,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=prod_main.id, quantity=1)],
                age_verified=True,
                idempotency_key="dup-key-1",
            ),
        )

    # 15. Transaction rollback on checkout failure
    qty_before = inv_svc.get_product_detail(prod_sec.id).quantity
    with manager.session_scope() as session:
        sales_count_before = len(session.scalars(select(Sale)).all())

    def fail_audit(*args, **kwargs):
        raise RuntimeError("Simulated mid-checkout failure")

    monkeypatch.setattr(sales_svc._users, "record_audit_log", fail_audit)
    with pytest.raises(RuntimeError):
        sales_svc.complete_checkout(
            admin,
            CheckoutInput(
                items=[CheckoutItemInput(product_id=prod_sec.id, quantity=2)],
                age_verified=True,
            ),
        )

    assert inv_svc.get_product_detail(prod_sec.id).quantity == qty_before
    with manager.session_scope() as session:
        assert len(session.scalars(select(Sale)).all()) == sales_count_before


def test_refund_validations_non_resalable_full_refund_and_history_filters(m4_ctx) -> None:
    manager, _, admin, cashier, prod_main, prod_sec, _ = m4_ctx
    sales_svc = SalesService(manager)
    inv_svc = InventoryService(manager)

    # Multi-item sale with proportional order discount
    sale = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[
                CheckoutItemInput(product_id=prod_main.id, quantity=2),   # 1600
                CheckoutItemInput(product_id=prod_sec.id, quantity=1),    # 4500
            ],
            discount_amount=Decimal("610.00"),  # 10% across 6100 -> 5490 net
            payment_method="Bank Transfer",
            payment_reference="IBFT-77",
            age_verified=True,
        ),
    )
    assert sale.total_amount == Decimal("5490.00")
    assert sum(it.line_total for it in sale.items) == Decimal("5490.00")
    assert inv_svc.get_product_detail(prod_main.id).quantity == 28
    assert inv_svc.get_product_detail(prod_sec.id).quantity == 4

    # Cashier without can_refund blocked
    with pytest.raises(PermissionDeniedError):
        sales_svc.process_refund(
            cashier,
            RefundInput(
                sale_id=sale.id,
                reason="Unauthorized",
                items=[RefundItemInput(sale_item_id=sale.items[0].id, quantity_returned=1)],
            ),
        )

    # Over-refunding quantity rejected
    with pytest.raises(ValidationError):
        sales_svc.process_refund(
            admin,
            RefundInput(
                sale_id=sale.id,
                reason="Too many",
                items=[RefundItemInput(sale_item_id=sale.items[0].id, quantity_returned=3)],
            ),
        )

    # 23. Non-resalable (damaged) return MUST NOT increase sellable stock
    item_sec = next(it for it in sale.items if it.sku == "CL-POD-01")
    item_main = next(it for it in sale.items if it.sku == "CL-SLT-30")
    after_damaged = sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale.id,
            reason="Leaking tank - damaged",
            items=[RefundItemInput(sale_item_id=item_sec.id, quantity_returned=1, is_resalable=False)],
            idempotency_key="rf-key-1",
        ),
    )
    assert inv_svc.get_product_detail(prod_sec.id).quantity == 4  # NOT restocked!
    assert after_damaged.status == "partially_refunded"

    # 26. Duplicate refund idempotency rejected
    with pytest.raises(DuplicateError):
        sales_svc.process_refund(
            admin,
            RefundInput(
                sale_id=sale.id,
                reason="Duplicate click",
                items=[RefundItemInput(sale_item_id=item_main.id, quantity_returned=1)],
                idempotency_key="rf-key-1",
            ),
        )

    # 20. Full remaining refund (resalable) -> status becomes 'refunded'
    fully_refunded = sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale.id,
            reason="Remaining items returned unopened",
            items=[RefundItemInput(sale_item_id=item_main.id, quantity_returned=2, is_resalable=True)],
        ),
    )
    assert fully_refunded.status == "refunded"
    assert fully_refunded.retained_revenue == Decimal("0.00")
    assert inv_svc.get_product_detail(prod_main.id).quantity == 30

    # Further refund on fully refunded sale rejected
    with pytest.raises(ValidationError):
        sales_svc.process_refund(
            admin,
            RefundInput(
                sale_id=sale.id,
                reason="Already refunded",
                items=[RefundItemInput(sale_item_id=item_main.id, quantity_returned=1)],
            ),
        )

    # 19. Sales history search and filters
    today = date.today()
    hist_all = sales_svc.list_sales(
        search=sale.transaction_id,
        start_date=today - timedelta(days=1),
        end_date=today + timedelta(days=1),
        payment_method="Bank Transfer",
        status_filter="refunded",
    )
    assert hist_all.total_count == 1
    assert hist_all.items[0].transaction_id == sale.transaction_id


def test_incremental_migration_preserves_pre_m4_sales_table(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_m3.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE sales (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transaction_id VARCHAR(40) UNIQUE NOT NULL,
                    cashier_id INTEGER NOT NULL,
                    status VARCHAR(30) NOT NULL DEFAULT 'completed',
                    payment_method VARCHAR(40) NOT NULL DEFAULT 'Cash',
                    subtotal NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    discount_amount NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    total_amount NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    amount_tendered NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    change_due NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    total_cost NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    age_verified BOOLEAN NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    parent_sale_id INTEGER,
                    created_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO sales (transaction_id, cashier_id, total_amount, created_at)
                VALUES ('VV-LEGACY-0001', 1, 1200.00, CURRENT_TIMESTAMP)
                """
            )
        )
    eng.dispose()

    m = DatabaseManager(db_path=db_path)
    initialize_database(m)
    insp = inspect(m.engine)
    assert {"refunds", "refund_items"}.issubset(set(insp.get_table_names()))
    sale_cols = {c["name"] for c in insp.get_columns("sales")}
    assert {"gross_profit", "age_threshold_snapshot", "idempotency_key"}.issubset(sale_cols)

    with m.session_scope() as s:
        legacy = s.scalar(select(Sale).where(Sale.transaction_id == "VV-LEGACY-0001"))
        assert legacy is not None
        assert Decimal(str(legacy.total_amount)) == Decimal("1200.00")
    m.dispose()


def test_ui_milestone4_pos_history_refund_and_dashboard(m4_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from modules.sales.sale_dialogs import RefundDialog, SaleDetailDialog
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager, tmp_path, _, _, prod_main, _, _ = m4_ctx
    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(manager)
    win.show()
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()

    win._navigate_to("sales")
    assert win._header_title.text() == "Sales"

    pos = win._sales_view.pos_view
    pos.set_search_filter("CL-SLT-30")
    assert pos.catalog_table.rowCount() == 1
    item_main = pos._catalog[0]
    pos.add_to_cart(item_main, 2)
    pos.discount_spin.setValue(100.0)
    pos.cash_received_spin.setValue(1500.0)
    pos.age_check.setChecked(True)
    pos._complete_checkout()

    assert pos._last_sale is not None
    assert pos.receipt_bar.isVisible() is True
    assert win._sales_view.history_view.table.rowCount() == 1

    # Generate PDF receipt via UI service
    pdf_path = win._receipt_service.generate_receipt_pdf(
        pos._last_sale,
        pos._shop,
        output_dir=tmp_path / "ui_receipts",
    )
    assert pdf_path.exists()

    # Open SaleDetailDialog and RefundDialog
    det = SaleDetailDialog(
        sales_service=win._sales_service,
        receipt_service=win._receipt_service,
        shop_profile=pos._shop,
        current_user=win._current_user,
        sale_id=pos._last_sale.id,
        parent=win,
    )
    assert det.items_table.rowCount() == 1

    rf_dlg = RefundDialog(
        sales_service=win._sales_service,
        sale=det._detail,
        payment_methods=pos._shop.payment_methods,
        parent=det,
    )
    rf_dlg._row_controls[0][1].setValue(1)
    rf_dlg._update_preview()
    assert "750.00" in rf_dlg.refund_amt_lbl.text()
    rf_dlg.reason_input.setText("UI test partial return")
    win._sales_service.process_refund(win._current_user, rf_dlg.to_refund_input())
    rf_dlg.close()
    det._load_data()
    assert det.refunds_table.rowCount() == 1
    det.close()

    # Dashboard reflects refund-adjusted metrics
    win._navigate_to("dashboard")
    assert win._dashboard_view.kpi_today_sales.value_label.text() == "PKR 750.00"
    assert win._dashboard_view.kpi_today_profit.value_label.text() == "PKR 183.34"

    win._handle_logout()
    win.close()
