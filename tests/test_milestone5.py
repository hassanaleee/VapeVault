"""Milestone 5 verification tests: Expenses, Financial Reports (P&L, Sales, Performance, Valuation, Suppliers), Exports (PDF/CSV/Excel), Dashboard pulse, and incremental migration."""

from __future__ import annotations

import csv
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine, inspect, select, text

from database.connection import DatabaseManager
from database.migrations import (
    CASHIER_DEFAULT_PERMISSIONS,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    INITIAL_EXPENSE_CATEGORIES,
    hash_password,
    initialize_database,
)
from database.models import (
    AuditLog,
    Expense,
    ExpenseCategory,
    Product,
    Sale,
    SaleItem,
    User,
)
from services.auth_service import AuthService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.dashboard_service import DashboardService
from services.exceptions import (
    DuplicateError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from services.expense_service import ExpenseInput, ExpenseService
from services.inventory_service import InventoryService, ProductInput
from services.purchase_service import PurchaseInput, PurchaseItemInput, PurchaseService
from services.report_export_service import (
    ReportExportService,
    build_inventory_valuation_payload,
    build_performance_payload,
    build_profit_loss_payload,
    build_purchase_supplier_payload,
    build_sales_payload,
)
from services.report_service import ReportService, resolve_date_preset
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
def m5_ctx(tmp_path: Path):
    db_path = tmp_path / "m5_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)

    auth = AuthService(manager)
    admin = auth.authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None

    with manager.session_scope() as session:
        session.add(
            User(
                username="cashier_m5",
                full_name="Cashier M5",
                password_hash=hash_password("cashier123"),
                role="cashier",
                permissions=dict(CASHIER_DEFAULT_PERMISSIONS),
                is_active=True,
            )
        )
    cashier = auth.authenticate("cashier_m5", "cashier123")
    assert cashier is not None

    brand_svc = BrandService(manager)
    cat_svc = CategoryService(manager)
    inv_svc = InventoryService(manager)
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    sales_svc = SalesService(manager)
    exp_svc = ExpenseService(manager)
    rep_svc = ReportService(manager)

    brand_a = brand_svc.create_brand(admin, name="Vaporesso", country_of_origin="China")
    brand_b = brand_svc.create_brand(admin, name="Nasty Juice", country_of_origin="Malaysia")
    cats = cat_svc.list_categories(status_filter="active")
    cat_devices = next(c for c in cats if c.name == "Pod Systems")
    cat_liquids = next(c for c in cats if c.name == "E-liquids")

    prod_pod = inv_svc.create_product(
        admin,
        ProductInput(
            name="XROS 4 Kit",
            sku="VAP-XROS4-BLK",
            brand_id=brand_a.id,
            category_id=cat_devices.id,
            purchase_price=Decimal("4000.00"),
            selling_price=Decimal("5500.00"),
            initial_quantity=10,
            min_stock_threshold=4,
            attributes={"model": "XROS 4", "compatibility": "XROS Pods", "color": "Black"},
        ),
    )
    prod_juice = inv_svc.create_product(
        admin,
        ProductInput(
            name="Cush Man Mango 60ml",
            sku="NST-CUSH-60",
            brand_id=brand_b.id,
            category_id=cat_liquids.id,
            purchase_price=Decimal("1000.00"),
            selling_price=Decimal("1600.00"),
            initial_quantity=20,
            min_stock_threshold=8,
            attributes={"flavor": "Mango", "bottle_size_ml": 60, "nicotine_strength": 3},
        ),
    )
    prod_low = inv_svc.create_product(
        admin,
        ProductInput(
            name="Luxe Q Pod",
            sku="VAP-LUXEQ-08",
            brand_id=brand_a.id,
            category_id=cat_devices.id,
            purchase_price=Decimal("500.00"),
            selling_price=Decimal("850.00"),
            initial_quantity=2,
            min_stock_threshold=5,
            attributes={"model": "Luxe Q", "compatibility": "Luxe Q Pods", "color": "Silver"},
        ),
    )

    sup_alpha = sup_svc.create_supplier(
        admin, SupplierInput(name="Karachi Vape Traders", city="Karachi")
    )
    sup_beta = sup_svc.create_supplier(
        admin, SupplierInput(name="Lahore Vapor Supply", city="Lahore")
    )

    yield {
        "manager": manager,
        "tmp_path": tmp_path,
        "admin": admin,
        "cashier": cashier,
        "brand_a": brand_a,
        "brand_b": brand_b,
        "cat_devices": cat_devices,
        "cat_liquids": cat_liquids,
        "prod_pod": prod_pod,
        "prod_juice": prod_juice,
        "prod_low": prod_low,
        "sup_alpha": sup_alpha,
        "sup_beta": sup_beta,
        "inv_svc": inv_svc,
        "purch_svc": purch_svc,
        "sales_svc": sales_svc,
        "exp_svc": exp_svc,
        "rep_svc": rep_svc,
    }
    manager.dispose()


def _local_today() -> date:
    return datetime.now().astimezone().date()


# 1
def test_expense_category_defaults_custom_duplicate_and_archival(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    manager: DatabaseManager = m5_ctx["manager"]

    cats = exp_svc.list_categories(status_filter="active")
    names = [c.name for c in cats]
    for expected_name, _ in INITIAL_EXPENSE_CATEGORIES:
        assert expected_name in names

    custom = exp_svc.create_category(admin, name="Packaging", description="Boxes and bags")
    assert custom.name == "Packaging"
    assert custom.is_active is True

    with pytest.raises(DuplicateError):
        exp_svc.create_category(admin, name="packaging")

    with pytest.raises(ValidationError):
        exp_svc.create_category(admin, name="   ")

    exp_svc.update_category(admin, custom.id, name="Shop Packaging", description="Courier & bags")
    exp_svc.set_category_active(admin, custom.id, False)
    active_names = [c.name for c in exp_svc.list_categories(status_filter="active")]
    assert "Shop Packaging" not in active_names

    archived_names = [c.name for c in exp_svc.list_categories(status_filter="archived")]
    assert "Shop Packaging" in archived_names

    exp_svc.set_category_active(admin, custom.id, True)
    assert "Shop Packaging" in exp_svc.list_category_choices()

    with manager.session_scope() as session:
        actions = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_type == "expense_category")
        ).all()
        assert "expense_category_created" in actions
        assert "expense_category_updated" in actions
        assert "expense_category_archived" in actions
        assert "expense_category_reactivated" in actions


# 2
def test_expense_crud_validation_filters_and_archival(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    manager: DatabaseManager = m5_ctx["manager"]
    sup_alpha = m5_ctx["sup_alpha"]
    today = _local_today()

    for bad_amt in (Decimal("0"), Decimal("-150.00"), "not-a-number"):
        with pytest.raises(ValidationError):
            exp_svc.create_expense(
                admin,
                ExpenseInput(
                    title="Invalid",
                    category="Rent",
                    amount=bad_amt,
                    expense_date=today,
                ),
            )

    e1 = exp_svc.create_expense(
        admin,
        ExpenseInput(
            title="Shop Monthly Rent",
            category="Rent",
            amount=Decimal("45000.00"),
            expense_date=today,
            payment_method="Bank Transfer",
            description="Ground floor outlet",
            notes="Paid to landlord",
        ),
    )
    assert e1.amount == Decimal("45000.00")
    assert e1.created_by_name != ""

    e2 = exp_svc.create_expense(
        admin,
        ExpenseInput(
            title="Rider Delivery Courier",
            category="Transport",
            amount=Decimal("2500.00"),
            expense_date=today - timedelta(days=10),
            payment_method="Cash",
            supplier_id=sup_alpha.id,
        ),
    )
    assert e2.supplier_id == sup_alpha.id

    updated = exp_svc.update_expense(
        admin,
        e1.id,
        ExpenseInput(
            title="Shop Monthly Rent (Updated)",
            category="Rent",
            amount=Decimal("46000.00"),
            expense_date=today,
            payment_method="Bank Transfer",
            notes="Revised lease",
        ),
    )
    assert updated.amount == Decimal("46000.00")
    assert updated.notes == "Revised lease"

    # Search, category, date filters
    by_search = exp_svc.list_expenses(search="courier")
    assert [x.id for x in by_search.items] == [e2.id]

    by_cat = exp_svc.list_expenses(category="Rent")
    assert by_cat.filtered_total == Decimal("46000.00")

    by_date = exp_svc.list_expenses(start_date=today - timedelta(days=2), end_date=today)
    assert [x.id for x in by_date.items] == [e1.id]

    # Archival preserves history without deleting row
    exp_svc.set_expense_active(admin, e2.id, False)
    assert exp_svc.list_expenses(active_filter="active").total_count == 1
    assert exp_svc.list_expenses(active_filter="archived").total_count == 1

    with manager.session_scope() as session:
        assert session.get(Expense, e2.id) is not None
        actions = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_type == "expense")
        ).all()
        assert {"expense_created", "expense_updated", "expense_archived"}.issubset(set(actions))


# 3
def test_expense_does_not_affect_inventory_cost_or_gross_profit(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    inv_svc: InventoryService = m5_ctx["inv_svc"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_pod = m5_ctx["prod_pod"]
    today = _local_today()

    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_pod.id, quantity=2)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("11000.00"),
            age_verified=True,
        ),
    )

    before_prod = inv_svc.get_product_detail(prod_pod.id)
    before_val = rep_svc.get_inventory_valuation_report(user=admin)
    before_pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert before_pl.gross_profit == Decimal("3000.00")

    exp_svc.create_expense(
        admin,
        ExpenseInput(
            title="Electricity Bill",
            category="Electricity",
            amount=Decimal("5000.00"),
            expense_date=today,
        ),
    )

    after_prod = inv_svc.get_product_detail(prod_pod.id)
    after_val = rep_svc.get_inventory_valuation_report(user=admin)
    after_pl = rep_svc.get_profit_loss_report(today, today, user=admin)

    assert after_prod.quantity == before_prod.quantity
    assert after_prod.purchase_price == before_prod.purchase_price
    assert after_val.total_inventory_value == before_val.total_inventory_value
    assert after_pl.gross_profit == before_pl.gross_profit == Decimal("3000.00")
    assert after_pl.operating_expenses == Decimal("5000.00")
    assert after_pl.net_profit == Decimal("-2000.00")


# 4
def test_expense_permissions_enforced(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    cashier = m5_ctx["cashier"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    today = _local_today()

    exp = exp_svc.create_expense(
        admin,
        ExpenseInput(title="Internet", category="Internet", amount=Decimal("3500"), expense_date=today),
    )

    with pytest.raises(PermissionDeniedError):
        exp_svc.create_expense(
            cashier,
            ExpenseInput(title="Blocked", category="Other", amount=Decimal("100"), expense_date=today),
        )
    with pytest.raises(PermissionDeniedError):
        exp_svc.update_expense(
            cashier,
            exp.id,
            ExpenseInput(title="Hack", category="Other", amount=Decimal("100"), expense_date=today),
        )
    with pytest.raises(PermissionDeniedError):
        exp_svc.set_expense_active(cashier, exp.id, False)
    with pytest.raises(PermissionDeniedError):
        exp_svc.create_category(cashier, name="CashierCat")
    with pytest.raises(PermissionDeniedError):
        rep_svc.get_profit_loss_report(today, today, user=cashier)


# 5
def test_profit_and_loss_exact_decimal_with_discounts_and_expenses(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_juice = m5_ctx["prod_juice"]  # cost 1000, price 1600
    today = _local_today()

    # 3 bottles = 4800 gross, 300 discount -> 4500 net revenue, COGS 3000 -> 1500 GP
    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_juice.id, quantity=3)],
            discount_amount=Decimal("300.00"),
            payment_method="Card",
            amount_tendered=Decimal("4500.00"),
            age_verified=True,
        ),
    )
    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Social Media Boost", category="Marketing", amount=Decimal("450.50"), expense_date=today),
    )

    pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert pl.completed_sales_count == 1
    assert pl.gross_sales == Decimal("4800.00")
    assert pl.discounts == Decimal("300.00")
    assert pl.refunds == Decimal("0.00")
    assert pl.net_sales_revenue == Decimal("4500.00")
    assert pl.cogs == Decimal("3000.00")
    assert pl.gross_profit == Decimal("1500.00")
    assert pl.operating_expenses == Decimal("450.50")
    assert pl.net_profit == Decimal("1049.50")


# 6
def test_purchases_and_supplier_payments_excluded_from_operating_expenses(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    purch_svc: PurchaseService = m5_ctx["purch_svc"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    sup_alpha = m5_ctx["sup_alpha"]
    prod_juice = m5_ctx["prod_juice"]
    today = _local_today()

    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            invoice_number="INV-900",
            items=[PurchaseItemInput(product_id=prod_juice.id, quantity=10, unit_cost=Decimal("1000.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po.id)
    purch_svc.record_payment(
        admin,
        po.id,
        amount=Decimal("6000.00"),
        payment_method="Bank Transfer",
        payment_date=today,
    )

    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_juice.id, quantity=1)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("1600.00"),
            age_verified=True,
        ),
    )

    pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert pl.operating_expenses == Decimal("0.00")
    assert pl.net_sales_revenue == Decimal("1600.00")
    assert pl.cogs == Decimal("1000.00")
    assert pl.gross_profit == Decimal("600.00")
    assert pl.net_profit == Decimal("600.00")


# 7
def test_profit_and_loss_with_full_and_partial_refunds(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_juice = m5_ctx["prod_juice"]  # cost 1000, price 1600
    today = _local_today()

    sale1 = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_juice.id, quantity=2)],
            discount_amount=Decimal("200.00"),
            payment_method="Cash",
            amount_tendered=Decimal("3000.00"),
            age_verified=True,
        ),
    )
    # Effective net unit price for 2 units (3200 - 200 = 3000) is 1500.00 each
    sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale1.id,
            reason="Customer returned 1 bottle",
            items=[RefundItemInput(sale_item_id=sale1.items[0].id, quantity_returned=1, is_resalable=True)],
        ),
    )

    # Second sale completely refunded
    sale2 = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_juice.id, quantity=1)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("1600.00"),
            age_verified=True,
        ),
    )
    sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale2.id,
            reason="Wrong flavor",
            items=[RefundItemInput(sale_item_id=sale2.items[0].id, quantity_returned=1, is_resalable=False)],
        ),
    )

    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Cleaning", category="Maintenance", amount=Decimal("200.00"), expense_date=today),
    )

    pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    # Gross sales = 3200 + 1600 = 4800; discounts = 200; refunds = 1500 + 1600 = 3100
    assert pl.gross_sales == Decimal("4800.00")
    assert pl.discounts == Decimal("200.00")
    assert pl.refunds == Decimal("3100.00")
    assert pl.net_sales_revenue == Decimal("1500.00")
    # Gross COGS = 3000; COGS reversed = 2000; net COGS = 1000 -> GP = 500
    assert pl.gross_cogs == Decimal("3000.00")
    assert pl.cogs_reversed == Decimal("2000.00")
    assert pl.cogs == Decimal("1000.00")
    assert pl.gross_profit == Decimal("500.00")
    assert pl.operating_expenses == Decimal("200.00")
    assert pl.net_profit == Decimal("300.00")


# 8
def test_sales_report_averages_daily_and_payment_method_breakdowns(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_pod = m5_ctx["prod_pod"]  # 4000 / 5500
    prod_juice = m5_ctx["prod_juice"]  # 1000 / 1600
    today = _local_today()

    s1 = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_pod.id, quantity=1)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("5500.00"),
            age_verified=True,
        ),
    )
    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_juice.id, quantity=2)],
            discount_amount=Decimal("200.00"),
            payment_method="Card",
            amount_tendered=Decimal("3000.00"),
            age_verified=True,
        ),
    )
    sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=s1.id,
            reason="Full return",
            items=[RefundItemInput(sale_item_id=s1.items[0].id, quantity_returned=1, is_resalable=True)],
        ),
    )

    sr = rep_svc.get_sales_report(today, today, user=admin)
    assert sr.completed_sales_count == 2
    assert sr.net_revenue == Decimal("3000.00")
    assert sr.average_sale_value == Decimal("1500.00")
    assert len(sr.sales_by_day) == 1
    assert sr.sales_by_day[0].net_revenue == Decimal("3000.00")

    by_pm = {r.payment_method: r for r in sr.sales_by_payment_method}
    assert by_pm["Cash"].net_amount == Decimal("0.00")
    assert by_pm["Card"].net_amount == Decimal("3000.00")


# 9
def test_date_presets_and_boundary_filtering(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    manager: DatabaseManager = m5_ctx["manager"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_juice = m5_ctx["prod_juice"]

    ref = date(2026, 5, 20)  # Wednesday
    assert resolve_date_preset("today", ref) == (date(2026, 5, 20), date(2026, 5, 20))
    assert resolve_date_preset("this_week", ref) == (date(2026, 5, 18), date(2026, 5, 20))
    assert resolve_date_preset("this_month", ref) == (date(2026, 5, 1), date(2026, 5, 20))
    assert resolve_date_preset("this_year", ref) == (date(2026, 1, 1), date(2026, 5, 20))
    with pytest.raises(ValidationError):
        resolve_date_preset("bogus")
    with pytest.raises(ValidationError):
        rep_svc.get_profit_loss_report(date(2026, 5, 20), date(2026, 5, 19), user=admin)

    # Insert one sale backdated 20 days ago and one sale inside last 5 days
    today = _local_today()
    old_day = today - timedelta(days=20)
    in_day = today - timedelta(days=2)

    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Old Expense", category="Other", amount=Decimal("999.00"), expense_date=old_day),
    )
    exp_svc.create_expense(
        admin,
        ExpenseInput(title="In Expense", category="Other", amount=Decimal("400.00"), expense_date=in_day),
    )

    with manager.session_scope() as session:
        old_dt_utc = (
            datetime(old_day.year, old_day.month, old_day.day, 12, 0)
            .astimezone()
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )
        in_dt_utc = (
            datetime(in_day.year, in_day.month, in_day.day, 12, 0)
            .astimezone()
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )
        for tx_id, dt_val in [("VV-OLD", old_dt_utc), ("VV-IN", in_dt_utc)]:
            s = Sale(
                transaction_id=tx_id,
                cashier_id=admin.id,
                status="completed",
                payment_method="Cash",
                subtotal=Decimal("1600.00"),
                discount_amount=Decimal("0.00"),
                total_amount=Decimal("1600.00"),
                amount_tendered=Decimal("1600.00"),
                change_due=Decimal("0.00"),
                total_cost=Decimal("1000.00"),
                age_verified=True,
                created_at=dt_val,
            )
            session.add(s)
            session.flush()
            session.add(
                SaleItem(
                    sale_id=s.id,
                    product_id=prod_juice.id,
                    product_name_snapshot=prod_juice.name,
                    sku_snapshot=prod_juice.sku,
                    quantity=1,
                    unit_selling_price=Decimal("1600.00"),
                    unit_cost_snapshot=Decimal("1000.00"),
                    discount_amount=Decimal("0.00"),
                    line_total=Decimal("1600.00"),
                )
            )

    pl_window = rep_svc.get_profit_loss_report(today - timedelta(days=5), today, user=admin)
    assert pl_window.completed_sales_count == 1
    assert pl_window.net_sales_revenue == Decimal("1600.00")
    assert pl_window.operating_expenses == Decimal("400.00")
    assert pl_window.net_profit == Decimal("200.00")


# 10
def test_product_brand_category_performance_uses_historical_snapshots(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    inv_svc: InventoryService = m5_ctx["inv_svc"]
    purch_svc: PurchaseService = m5_ctx["purch_svc"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_juice = m5_ctx["prod_juice"]  # initial cost 1000, price 1600
    prod_pod = m5_ctx["prod_pod"]  # initial cost 4000, price 5500
    sup_alpha = m5_ctx["sup_alpha"]
    today = _local_today()

    # Sell 2 bottles at historical cost 1000 and price 1600
    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[
                CheckoutItemInput(product_id=prod_juice.id, quantity=2),
                CheckoutItemInput(product_id=prod_pod.id, quantity=1),
            ],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("8700.00"),
            age_verified=True,
        ),
    )

    # Now receive expensive restock & raise selling price of prod_juice
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_juice.id, quantity=10, unit_cost=Decimal("2500.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po.id)
    inv_svc.update_product(
        admin,
        prod_juice.id,
        ProductInput(
            name=prod_juice.name,
            sku=prod_juice.sku,
            brand_id=m5_ctx["brand_b"].id,
            category_id=m5_ctx["cat_liquids"].id,
            purchase_price=Decimal("1535.71428571"),
            selling_price=Decimal("2400.00"),
            initial_quantity=28,
            min_stock_threshold=8,
            attributes={"flavor": "Mango", "bottle_size_ml": 60, "nicotine_strength": 3},
        ),
    )

    perf = rep_svc.get_performance_report(today, today, user=admin)
    by_sku = {p.sku: p for p in perf.by_product}
    assert by_sku["NST-CUSH-60"].net_revenue == Decimal("3200.00")
    assert by_sku["NST-CUSH-60"].cogs == Decimal("2000.00")
    assert by_sku["NST-CUSH-60"].gross_profit == Decimal("1200.00")
    assert by_sku["VAP-XROS4-BLK"].gross_profit == Decimal("1500.00")

    by_brand = {b.name: b for b in perf.by_brand}
    assert by_brand["Nasty Juice"].net_revenue == Decimal("3200.00")
    assert by_brand["Vaporesso"].gross_profit == Decimal("1500.00")

    by_cat = {c.name: c for c in perf.by_category}
    assert by_cat[m5_ctx["cat_devices"].name].units_sold == 1
    assert by_cat[m5_ctx["cat_liquids"].name].units_sold == 2


# 11
def test_inventory_valuation_and_low_stock_report(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    inv_svc: InventoryService = m5_ctx["inv_svc"]
    purch_svc: PurchaseService = m5_ctx["purch_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    sup_alpha = m5_ctx["sup_alpha"]
    today = _local_today()

    # Exact fractional average test: 10 units at 500 + 20 units at 600 = 17,000.00 total
    prod_frac = inv_svc.create_product(
        admin,
        ProductInput(
            name="Precision Coil Pack",
            sku="PRC-COIL-01",
            brand_id=m5_ctx["brand_a"].id,
            category_id=m5_ctx["cat_devices"].id,
            purchase_price=Decimal("500.00"),
            selling_price=Decimal("750.00"),
            initial_quantity=10,
            min_stock_threshold=5,
            attributes={"model": "Precision", "compatibility": "Universal", "color": "Black"},
        ),
    )
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_frac.id, quantity=20, unit_cost=Decimal("600.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po.id)

    val_rep = rep_svc.get_inventory_valuation_report(user=admin)
    by_sku = {r.sku: r for r in val_rep.items}
    assert by_sku["PRC-COIL-01"].quantity == 30
    assert by_sku["PRC-COIL-01"].inventory_value == Decimal("17000.00")

    # Initial products valuation: 10*4000 + 20*1000 + 2*500 = 40000 + 20000 + 1000 = 61000
    assert val_rep.total_inventory_value == Decimal("78000.00")
    low_skus = {r.sku for r in val_rep.low_stock_items}
    assert "VAP-LUXEQ-08" in low_skus


# 12
def test_purchase_and_supplier_summary_balances(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    purch_svc: PurchaseService = m5_ctx["purch_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    sup_alpha = m5_ctx["sup_alpha"]
    sup_beta = m5_ctx["sup_beta"]
    prod_pod = m5_ctx["prod_pod"]
    prod_juice = m5_ctx["prod_juice"]
    today = _local_today()

    # Alpha: received PO = 20,000, paid 12,000 -> actual outstanding balance = 8,000
    po1 = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_pod.id, quantity=5, unit_cost=Decimal("4000.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po1.id)
    purch_svc.record_payment(
        admin, po1.id, amount=Decimal("12000.00"), payment_method="Cash", payment_date=today
    )

    # Beta: draft PO (PKR 5,000) must NOT count in received purchases OR actual supplier debt;
    # tracked separately as pending/unreceived draft commitment.
    purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_beta.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_juice.id, quantity=5, unit_cost=Decimal("1000.00"))],
        ),
    )
    # Cancelled PO (PKR 6,000) must NOT count toward received purchases, actual debt, or pending commitments
    po_cancel = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_beta.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_juice.id, quantity=6, unit_cost=Decimal("1000.00"))],
        ),
    )
    purch_svc.cancel_purchase_draft(admin, po_cancel.id)

    rep = rep_svc.get_purchase_supplier_report(today, today, user=admin)
    assert rep.total_purchases_received == 1
    assert rep.total_purchase_value == Decimal("20000.00")
    assert rep.amount_paid_to_suppliers == Decimal("12000.00")
    assert rep.outstanding_supplier_balances == Decimal("8000.00")
    assert rep.total_pending_commitments == Decimal("5000.00")

    by_sup = {r.supplier_name: r for r in rep.supplier_summaries}
    assert by_sup["Karachi Vape Traders"].outstanding_balance == Decimal("8000.00")
    assert by_sup["Karachi Vape Traders"].pending_commitments == Decimal("0.00")
    assert by_sup["Lahore Vapor Supply"].received_purchases == 0
    assert by_sup["Lahore Vapor Supply"].outstanding_balance == Decimal("0.00")
    assert by_sup["Lahore Vapor Supply"].pending_commitments == Decimal("5000.00")

    # Payments against purchases must not appear as operating expenses
    pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert pl.operating_expenses == Decimal("0.00")


# 13
def test_export_pdf_csv_excel_all_reports_and_empty_state(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    manager: DatabaseManager = m5_ctx["manager"]
    tmp_path: Path = m5_ctx["tmp_path"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    shop = SettingsService(manager).get_shop_profile()
    exporter = ReportExportService()
    today = _local_today()

    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=m5_ctx["prod_juice"].id, quantity=1)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("1600.00"),
            age_verified=True,
        ),
    )
    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Supplies", category="Other", amount=Decimal("150.00"), expense_date=today),
    )

    payloads = [
        ("pl", build_profit_loss_payload(rep_svc.get_profit_loss_report(today, today, user=admin), shop.currency_code)),
        ("sales", build_sales_payload(rep_svc.get_sales_report(today, today, user=admin), shop.currency_code)),
        ("perf", build_performance_payload(rep_svc.get_performance_report(today, today, user=admin), shop.currency_code)),
        ("val", build_inventory_valuation_payload(rep_svc.get_inventory_valuation_report(user=admin), shop.currency_code)),
        ("sup", build_purchase_supplier_payload(rep_svc.get_purchase_supplier_report(today, today, user=admin), shop.currency_code)),
        ("empty_sales", build_sales_payload(rep_svc.get_sales_report(date(2020, 1, 1), date(2020, 1, 31), user=admin), shop.currency_code)),
    ]

    for tag, payload in payloads:
        pdf_path = exporter.export_pdf(payload, shop, tmp_path / f"{tag}.pdf")
        csv_path = exporter.export_csv(payload, shop, tmp_path / f"{tag}.csv")
        xlsx_path = exporter.export_excel(payload, shop, tmp_path / f"{tag}.xlsx")

        assert pdf_path.exists() and pdf_path.read_bytes().startswith(b"%PDF-")
        assert csv_path.exists()
        with csv_path.open("r", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        flat = "\n".join(",".join(r) for r in rows)
        assert shop.shop_name in flat
        assert payload.title in flat

        wb = load_workbook(xlsx_path)
        ws = wb.active
        assert shop.shop_name in str(ws["A1"].value)
        wb.close()


# 14
def test_dashboard_today_and_monthly_metrics_match_report_service(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    manager: DatabaseManager = m5_ctx["manager"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    dash_svc = DashboardService(manager)
    today = _local_today()

    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=m5_ctx["prod_pod"].id, quantity=1)],
            discount_amount=Decimal("200.00"),
            payment_method="Cash",
            amount_tendered=Decimal("5300.00"),
            age_verified=True,
        ),
    )
    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Daily Tea & Fuel", category="Transport", amount=Decimal("300.00"), expense_date=today),
    )

    snap = dash_svc.get_snapshot(chart_days=7)
    today_pl = rep_svc.get_profit_loss_report(*resolve_date_preset("today"), user=admin)
    month_pl = rep_svc.get_profit_loss_report(*resolve_date_preset("this_month"), user=admin)

    assert snap.today_sales == today_pl.net_sales_revenue == Decimal("5300.00")
    assert snap.today_gross_profit == today_pl.gross_profit == Decimal("1300.00")
    assert snap.today_expenses == today_pl.operating_expenses == Decimal("300.00")
    assert snap.today_net_profit == today_pl.net_profit == Decimal("1000.00")

    assert snap.month_sales == month_pl.net_sales_revenue
    assert snap.month_gross_profit == month_pl.gross_profit
    assert snap.month_expenses == month_pl.operating_expenses
    assert snap.month_net_profit == month_pl.net_profit


# 15
def test_incremental_migration_preserves_pre_m5_expenses_and_data(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy_pre_m5.db"
    engine = create_engine(f"sqlite:///{legacy_db.as_posix()}")
    today = _local_today()
    now_utc_str = (
        datetime(today.year, today.month, today.day, 12, 0)
        .astimezone()
        .astimezone(timezone.utc)
        .strftime("%Y-%m-%d %H:%M:%S")
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title VARCHAR(160) NOT NULL,
                    category VARCHAR(64) NOT NULL,
                    amount NUMERIC(12, 2) NOT NULL,
                    expense_date DATE NOT NULL,
                    payment_method VARCHAR(32) NOT NULL DEFAULT 'Cash',
                    description VARCHAR(300) NOT NULL DEFAULT '',
                    created_by_id INTEGER,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO expenses (title, category, amount, expense_date, payment_method, description, created_at, updated_at)
                VALUES ('Legacy Rent', 'Rent', 25000.00, '2026-01-05', 'Cash', 'Old record', '2026-01-05 10:00:00', '2026-01-05 10:00:00')
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE sale_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sale_id INTEGER NOT NULL,
                    product_id INTEGER NOT NULL,
                    product_name_snapshot VARCHAR(200) NOT NULL,
                    sku_snapshot VARCHAR(80) NOT NULL,
                    quantity INTEGER NOT NULL,
                    refunded_quantity INTEGER NOT NULL DEFAULT 0,
                    unit_selling_price NUMERIC(12, 2) NOT NULL,
                    unit_cost_snapshot NUMERIC(18, 8) NOT NULL,
                    discount_amount NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
                    line_total NUMERIC(12, 2) NOT NULL
                )
                """
            )
        )
    engine.dispose()

    manager = DatabaseManager(db_path=legacy_db)
    initialize_database(manager)

    insp = inspect(manager.engine)
    assert insp.has_table("expense_categories")
    exp_cols = {c["name"] for c in insp.get_columns("expenses")}
    assert {
        "notes",
        "supplier_id",
        "is_active",
        "is_voided",
        "void_reason",
        "voided_by_id",
        "voided_at",
    }.issubset(exp_cols)
    si_cols = {c["name"] for c in insp.get_columns("sale_items")}
    assert {"brand_name_snapshot", "category_name_snapshot"}.issubset(si_cols)

    # Insert a historical pre-snapshot SaleItem row (null brand/category snapshots) to verify safe fallback
    with manager.session_scope() as session:
        legacy_row = session.scalar(select(Expense).where(Expense.title == "Legacy Rent"))
        assert legacy_row is not None
        assert Decimal(str(legacy_row.amount)) == Decimal("25000.00")
        assert legacy_row.is_active is True
        assert legacy_row.is_voided is False
        cat_count = len(session.scalars(select(ExpenseCategory)).all())
        assert cat_count >= len(INITIAL_EXPENSE_CATEGORIES)

        session.execute(
            text(
                """
                INSERT INTO sales (
                    transaction_id, cashier_id, status, payment_method, payment_reference,
                    customer_name, customer_phone, subtotal,
                    discount_amount, total_amount, amount_tendered, change_due,
                    total_cost, gross_profit, age_verified, notes, created_at
                ) VALUES (
                    'VV-PREM5-1', 1, 'completed', 'Cash', '',
                    '', '', 1000.00,
                    0.00, 1000.00, 1000.00, 0.00,
                    600.00, 400.00, 1, '', :created_at
                )
                """
            ),
            {"created_at": now_utc_str},
        )
        sale_id = session.execute(
            text("SELECT id FROM sales WHERE transaction_id = 'VV-PREM5-1'")
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO sale_items (
                    sale_id, product_id, product_name_snapshot, sku_snapshot,
                    quantity, refunded_quantity, unit_selling_price, unit_cost_snapshot,
                    discount_amount, line_total
                ) VALUES (
                    :sale_id, 999, 'Pre-M5 Bottle', 'OLD-SKU-1',
                    1, 0, 1000.00, 600.00000000, 0.00, 1000.00
                )
                """
            ),
            {"sale_id": sale_id},
        )

    with manager.session_scope() as session:
        si = session.scalar(select(SaleItem).where(SaleItem.sku_snapshot == "OLD-SKU-1"))
        assert si is not None
        assert si.brand_name_snapshot is None
        assert si.category_name_snapshot is None

    rep = ReportService(manager).get_performance_report(today, today)
    assert len(rep.by_product) == 1
    assert rep.by_product[0].brand_name == "Legacy / Unrecorded Brand"
    assert rep.by_product[0].category_name == "Legacy / Unrecorded Category"
    manager.dispose()


# 16
def test_archived_expenses_preserved_in_reports_and_explicit_void_mechanism(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    manager: DatabaseManager = m5_ctx["manager"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    dash_svc = DashboardService(manager)
    today = _local_today()

    # 1 & 2. Create PKR 1,200 expense and confirm P&L + Dashboard + category totals include it
    e = exp_svc.create_expense(
        admin,
        ExpenseInput(title="Temp Stall Fee", category="Other", amount=Decimal("1200.00"), expense_date=today),
    )
    assert rep_svc.get_profit_loss_report(today, today, user=admin).operating_expenses == Decimal("1200.00")
    assert dash_svc.get_snapshot().today_expenses == Decimal("1200.00")
    assert dash_svc.get_snapshot().month_expenses == Decimal("1200.00")

    # 3 & 4. Archive expense: MUST still contribute to P&L, Dashboard, and historical category totals
    exp_svc.set_expense_active(admin, e.id, False)
    pl_arch = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert pl_arch.operating_expenses == Decimal("1200.00")
    assert pl_arch.net_profit == Decimal("-1200.00")
    assert dash_svc.get_snapshot().today_expenses == Decimal("1200.00")
    assert dash_svc.get_snapshot().month_expenses == Decimal("1200.00")
    other_cat = next(c for c in exp_svc.list_categories(status_filter="all") if c.name == "Other")
    assert other_cat.total_amount == Decimal("1200.00")

    # 5 & 6. Normal active list hides it; archived list displays it
    assert exp_svc.list_expenses(active_filter="active").total_count == 0
    archived_page = exp_svc.list_expenses(active_filter="archived")
    assert archived_page.total_count == 1
    assert archived_page.items[0].id == e.id

    # 7. Reactivate expense: MUST NOT double-count (remains 1,200, not 2,400)
    exp_svc.set_expense_active(admin, e.id, True)
    assert rep_svc.get_profit_loss_report(today, today, user=admin).operating_expenses == Decimal("1200.00")
    assert dash_svc.get_snapshot().today_expenses == Decimal("1200.00")

    # 8. Explicit void mechanism reverses expense with reason + audit trail and locks edits
    with pytest.raises(ValidationError):
        exp_svc.void_expense(admin, e.id, "   ")
    voided = exp_svc.void_expense(admin, e.id, "Entered in error — duplicate receipt")
    assert voided.is_voided is True
    assert rep_svc.get_profit_loss_report(today, today, user=admin).operating_expenses == Decimal("0.00")
    assert dash_svc.get_snapshot().today_expenses == Decimal("0.00")
    assert exp_svc.list_expenses(active_filter="active").total_count == 0
    assert exp_svc.list_expenses(active_filter="voided").total_count == 1
    with pytest.raises(ValidationError):
        exp_svc.update_expense(
            admin,
            e.id,
            ExpenseInput(title="Tamper", category="Other", amount=Decimal("10.00"), expense_date=today),
        )
    with pytest.raises(ValidationError):
        exp_svc.set_expense_active(admin, e.id, False)
    with manager.session_scope() as session:
        actions = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_type == "expense")
        ).all()
        assert "expense_voided" in actions


# 17
def test_supplier_linked_expense_keeps_payables_separate(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    sup_alpha = m5_ctx["sup_alpha"]
    today = _local_today()

    exp_svc.create_expense(
        admin,
        ExpenseInput(
            title="Cargo Transport from Karachi",
            category="Transport",
            amount=Decimal("1800.00"),
            expense_date=today,
            supplier_id=sup_alpha.id,
        ),
    )

    sup_rep = rep_svc.get_purchase_supplier_report(today, today, user=admin)
    pl_rep = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert sup_rep.outstanding_supplier_balances == Decimal("0.00")
    assert sup_rep.amount_paid_to_suppliers == Decimal("0.00")
    assert pl_rep.operating_expenses == Decimal("1800.00")


# 18
def test_zero_and_negative_net_profit_handling(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    exp_svc: ExpenseService = m5_ctx["exp_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    today = _local_today()

    empty_pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert empty_pl.net_profit == Decimal("0.00")

    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Rent Overhang", category="Rent", amount=Decimal("10000.00"), expense_date=today),
    )
    loss_pl = rep_svc.get_profit_loss_report(today, today, user=admin)
    assert loss_pl.gross_profit == Decimal("0.00")
    assert loss_pl.net_profit == Decimal("-10000.00")


# 19
def test_ui_milestone5_expenses_reports_and_dashboard_smoke(m5_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from modules.expenses.expense_dialogs import (
        ExpenseCategoriesDialog,
        ExpenseFormDialog,
        VoidExpenseDialog,
    )
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager: DatabaseManager = m5_ctx["manager"]
    tmp_path: Path = m5_ctx["tmp_path"]
    admin = m5_ctx["admin"]
    sales_svc: SalesService = m5_ctx["sales_svc"]

    sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=m5_ctx["prod_pod"].id, quantity=1)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("5500.00"),
            age_verified=True,
        ),
    )

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(manager)
    win.show()
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()

    # Expenses screen + dialog
    win._navigate_to("expenses")
    assert win._header_title.text() == "Expenses"

    form_dlg = ExpenseFormDialog(
        categories=win._expense_service.list_category_choices(),
        suppliers=win._supplier_service.list_active_choices(),
        currency_code="PKR",
        parent=win._expenses_view,
    )
    form_dlg.title_input.setText("UI Electricity Bill")
    form_dlg.amount_spin.setValue(750.00)
    form_dlg._on_submit()
    assert form_dlg.result() == ExpenseFormDialog.DialogCode.Accepted
    win._expense_service.create_expense(admin, form_dlg.to_expense_input())
    win._expenses_view.refresh_data()
    win._on_expense_data_changed()
    assert win._expenses_view.table.rowCount() == 1

    # Expense Categories modal
    cat_dlg = ExpenseCategoriesDialog(
        expense_service=win._expense_service,
        current_user=admin,
        parent=win._expenses_view,
    )
    cat_dlg.name_input.setText("UI Packaging")
    cat_dlg._add_category()
    assert cat_dlg.changed is True
    cat_dlg.close()

    # Reports screen + tabs + presets + exports
    win._navigate_to("reports")
    assert win._header_title.text() == "Reports"
    rep_view = win._reports_view

    for tab_idx in range(5):
        rep_view._switch_tab(tab_idx)
        assert rep_view.tab_stack.currentIndex() == tab_idx
        payload, base_name = rep_view.build_current_export_payload()
        out_pdf = win._report_export_service.export_pdf(
            payload, rep_view._shop, tmp_path / f"{base_name}.pdf"
        )
        out_csv = win._report_export_service.export_csv(
            payload, rep_view._shop, tmp_path / f"{base_name}.csv"
        )
        out_xlsx = win._report_export_service.export_excel(
            payload, rep_view._shop, tmp_path / f"{base_name}.xlsx"
        )
        assert out_pdf.exists() and out_csv.exists() and out_xlsx.exists()

    rep_view.preset_combo.setCurrentIndex(rep_view.preset_combo.findData("today"))
    rep_view.preset_combo.setCurrentIndex(rep_view.preset_combo.findData("this_month"))
    assert "1,500.00" in rep_view.pl_gross_profit.value_label.text()
    assert "750.00" in rep_view.pl_expenses.value_label.text()
    assert "750.00" in rep_view.pl_net_profit.value_label.text()

    # Dashboard financial pulse reflects today's & monthly expenses and net profit
    win._navigate_to("dashboard")
    dash = win._dashboard_view
    assert "5,500.00" in dash.today_net_sales_val.text()
    assert "1,500.00" in dash.today_gross_profit_val.text()
    assert "750.00" in dash.today_expenses_val.text()
    assert "750.00" in dash.today_net_profit_val.text()
    assert "750.00" in dash.month_net_profit_val.text()

    # Archive keeps UI expense in P&L while moving it to Archived filter; Void removes it cleanly
    created_item = win._expense_service.list_expenses(active_filter="active").items[0]
    win._expense_service.set_expense_active(admin, created_item.id, False)
    win._navigate_to("dashboard")
    assert "750.00" in dash.today_expenses_val.text()

    void_dlg = VoidExpenseDialog(created_item, "PKR", parent=win._expenses_view)
    void_dlg.reason_input.setText("UI void verification")
    void_dlg._on_confirm()
    assert void_dlg.result() == VoidExpenseDialog.DialogCode.Accepted
    win._expense_service.void_expense(admin, created_item.id, void_dlg.reason())
    win._navigate_to("dashboard")
    assert "0.00" in dash.today_expenses_val.text()

    win.close()


# 20
def test_ui_cashier_permission_disables_expenses_and_reports(m5_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(m5_ctx["manager"])
    win.show()
    win._login_view.username_input.setText("cashier_m5")
    win._login_view.password_input.setText("cashier123")
    win._login_view._attempt_login()

    assert win._current_user is not None
    assert not win._nav_buttons["expenses"].isEnabled()
    assert not win._nav_buttons["reports"].isEnabled()
    assert win._nav_buttons["sales"].isEnabled()

    win.close()


# 21
def test_historical_brand_and_category_attribution_on_reassigned_product(m5_ctx) -> None:
    admin = m5_ctx["admin"]
    inv_svc: InventoryService = m5_ctx["inv_svc"]
    sales_svc: SalesService = m5_ctx["sales_svc"]
    rep_svc: ReportService = m5_ctx["rep_svc"]
    prod_pod = m5_ctx["prod_pod"]  # initially Brand A (Vaporesso), Category A (Pod Systems)
    brand_b = m5_ctx["brand_b"]  # Nasty Juice
    cat_b = m5_ctx["cat_liquids"]  # E-liquids
    today = _local_today()

    # 1. Sell 2 units under Brand A and Category A
    sale1 = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod_pod.id, quantity=2)],
            discount_amount=Decimal("0.00"),
            payment_method="Cash",
            amount_tendered=Decimal("11000.00"),
            age_verified=True,
        ),
    )

    # 2. Reassign the product to Brand B and Category B
    inv_svc.update_product(
        admin,
        prod_pod.id,
        ProductInput(
            name=prod_pod.name,
            sku=prod_pod.sku,
            brand_id=brand_b.id,
            category_id=cat_b.id,
            purchase_price=prod_pod.purchase_price,
            selling_price=prod_pod.selling_price,
            initial_quantity=8,
            min_stock_threshold=4,
            attributes={"flavor": "Reassigned", "bottle_size_ml": 30, "nicotine_strength": 0},
        ),
    )

    # Partial refund (1 unit) of original sale should also remain under Brand A / Category A
    sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale1.id,
            reason="Returned 1 after category reassignment",
            items=[
                RefundItemInput(
                    sale_item_id=sale1.items[0].id,
                    quantity_returned=1,
                    is_resalable=True,
                )
            ],
        ),
    )

    # 3 & 4. Historical performance report attributes the original sale/refund strictly to Brand A and Category A
    perf = rep_svc.get_performance_report(today, today, user=admin)
    by_brand = {b.name: b for b in perf.by_brand}
    by_cat = {c.name: c for c in perf.by_category}
    assert "Vaporesso" in by_brand
    assert "Nasty Juice" not in by_brand
    assert by_brand["Vaporesso"].units_sold == 2
    assert by_brand["Vaporesso"].units_refunded == 1
    assert by_brand["Vaporesso"].net_units == 1
    assert by_brand["Vaporesso"].net_revenue == Decimal("5500.00")

    assert "Pod Systems" in by_cat
    assert "E-liquids" not in by_cat
    assert by_cat["Pod Systems"].net_revenue == Decimal("5500.00")
    assert perf.by_product[0].brand_name == "Vaporesso"
    assert perf.by_product[0].category_name == "Pod Systems"


# 22
def test_supplier_dashboard_and_reports_payables_consistency_ui_and_services(m5_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from modules.suppliers.supplier_dialogs import SupplierDetailDialog
    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    admin = m5_ctx["admin"]
    manager: DatabaseManager = m5_ctx["manager"]
    purch_svc: PurchaseService = m5_ctx["purch_svc"]
    sup_svc = SupplierService(manager)
    dash_svc = DashboardService(manager)
    rep_svc: ReportService = m5_ctx["rep_svc"]
    sup_alpha = m5_ctx["sup_alpha"]
    prod_pod = m5_ctx["prod_pod"]
    prod_juice = m5_ctx["prod_juice"]
    today = _local_today()

    # Exact scenario: Received 20,000, Paid 12,000, Draft 5,000, Cancelled 6,000 (on same supplier)
    po_recv = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_pod.id, quantity=5, unit_cost=Decimal("4000.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po_recv.id)
    purch_svc.record_payment(
        admin, po_recv.id, amount=Decimal("12000.00"), payment_method="Cash", payment_date=today
    )

    # Draft PO: PKR 5,000 (must NOT count in actual debt)
    purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_juice.id, quantity=5, unit_cost=Decimal("1000.00"))],
        ),
    )

    # Cancelled PO: PKR 6,000 (contribution = 0 everywhere)
    po_cancel = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup_alpha.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod_juice.id, quantity=6, unit_cost=Decimal("1000.00"))],
        ),
    )
    purch_svc.cancel_purchase_draft(admin, po_cancel.id)

    # 1. Service-level agreement across SupplierService, DashboardService, and ReportService
    sup_rows = {s.id: s for s in sup_svc.list_suppliers(status_filter="all")}
    alpha_sum = sup_rows[sup_alpha.id]
    assert alpha_sum.purchase_count == 1
    assert alpha_sum.total_purchase_value == Decimal("20000.00")
    assert alpha_sum.total_paid == Decimal("12000.00")
    assert alpha_sum.outstanding_balance == Decimal("8000.00")
    assert alpha_sum.pending_commitments == Decimal("5000.00")

    po_history = {p.purchase_number: p for p in sup_svc.get_supplier_purchases(sup_alpha.id)}
    assert po_history[po_recv.purchase_number].outstanding_balance == Decimal("8000.00")
    assert po_history[po_cancel.purchase_number].outstanding_balance == Decimal("0.00")
    draft_row = next(p for p in po_history.values() if p.status == "draft")
    assert draft_row.outstanding_balance == Decimal("0.00")

    snap = dash_svc.get_snapshot(chart_days=7)
    assert snap.outstanding_payables == Decimal("8000.00")
    assert snap.pending_draft_commitments == Decimal("5000.00")
    assert snap.period_purchase_value == Decimal("20000.00")
    assert snap.period_purchase_count == 1

    rep = rep_svc.get_purchase_supplier_report(today, today, user=admin)
    assert rep.outstanding_supplier_balances == Decimal("8000.00")
    assert rep.total_pending_commitments == Decimal("5000.00")
    assert rep.total_purchase_value == Decimal("20000.00")
    assert rep.amount_paid_to_suppliers == Decimal("12000.00")

    # 2. UI-level consistency across Supplier screen, Supplier Detail dialog, Dashboard, and Reports
    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    win = MainWindow(manager)
    win.show()
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()

    win._navigate_to("suppliers")
    sup_view = win._suppliers_view
    sup_view.refresh_data()
    alpha_row = next(
        r
        for r in range(sup_view.table.rowCount())
        if sup_view.table.item(r, 0).text() == "Karachi Vape Traders"
    )
    assert sup_view.table.item(alpha_row, 5).text() == "PKR 20,000.00"
    assert sup_view.table.item(alpha_row, 6).text() == "PKR 12,000.00"
    assert sup_view.table.item(alpha_row, 7).text() == "PKR 8,000.00"
    assert sup_view.table.item(alpha_row, 8).text() == "PKR 5,000.00"

    det_dlg = SupplierDetailDialog(
        supplier=alpha_sum,
        purchases=sup_svc.get_supplier_purchases(sup_alpha.id),
        currency_code="PKR",
        parent=sup_view,
    )
    det_dlg.close()

    win._navigate_to("dashboard")
    dash_view = win._dashboard_view
    assert dash_view.kpi_purchases.value_label.text() == "PKR 20,000.00"
    assert "Due: PKR 8,000.00" in dash_view.kpi_purchases.hint_label.text()
    assert "Drafts: PKR 5,000.00" in dash_view.kpi_purchases.hint_label.text()

    win._navigate_to("reports")
    rep_view = win._reports_view
    rep_view._switch_tab(4)
    assert rep_view.ps_due.value_label.text() == "PKR 8,000.00"
    assert "Pending drafts: PKR 5,000.00" in rep_view.ps_due.hint_label.text()
    rep_alpha_row = next(
        r
        for r in range(rep_view.ps_table.rowCount())
        if rep_view.ps_table.item(r, 0).text() == "Karachi Vape Traders"
    )
    assert rep_view.ps_table.item(rep_alpha_row, 5).text() == "PKR 8,000.00"
    assert rep_view.ps_table.item(rep_alpha_row, 6).text() == "PKR 5,000.00"

    win.close()
