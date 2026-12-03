"""Financial reporting service assembling validated Decimal P&L, Sales, Performance, Valuation, and Supplier reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from database.connection import DatabaseManager
from repositories.report_repository import ReportRepository
from services.auth_service import AuthenticatedUser, require_active_permission
from services.exceptions import PermissionDeniedError, ValidationError


TWO_PLACES = Decimal("0.01")


def resolve_date_preset(preset: str, reference_date: date | None = None) -> tuple[date, date]:
    """Return inclusive (start_date, end_date) for standard period presets."""
    today = reference_date or datetime.now().astimezone().date()
    if preset == "today":
        return today, today
    if preset == "this_week":
        return today - timedelta(days=today.weekday()), today
    if preset == "this_month":
        return today.replace(day=1), today
    if preset == "this_year":
        return date(today.year, 1, 1), today
    raise ValidationError(f"Unknown date preset '{preset}'.")


@dataclass(frozen=True)
class ProfitLossReport:
    start_date: date
    end_date: date
    completed_sales_count: int
    gross_sales: Decimal
    discounts: Decimal
    refunds: Decimal
    net_sales_revenue: Decimal
    gross_cogs: Decimal
    cogs_reversed: Decimal
    cogs: Decimal
    gross_profit: Decimal
    operating_expenses: Decimal
    net_profit: Decimal
    expenses_by_category: list[tuple[str, Decimal]]


@dataclass(frozen=True)
class DailySalesRow:
    day: date
    sale_count: int
    gross_sales: Decimal
    discounts: Decimal
    refunds: Decimal
    net_revenue: Decimal
    cogs: Decimal
    gross_profit: Decimal


@dataclass(frozen=True)
class PaymentMethodRow:
    payment_method: str
    sale_count: int
    gross_after_discount: Decimal
    refunds: Decimal
    net_amount: Decimal


@dataclass(frozen=True)
class SalesReport:
    start_date: date
    end_date: date
    completed_sales_count: int
    gross_sales: Decimal
    discounts: Decimal
    refunds: Decimal
    net_revenue: Decimal
    cogs: Decimal
    gross_profit: Decimal
    average_sale_value: Decimal
    sales_by_day: list[DailySalesRow]
    sales_by_payment_method: list[PaymentMethodRow]


@dataclass(frozen=True)
class ProductPerformanceRow:
    product_id: int
    sku: str
    product_name: str
    brand_name: str
    category_name: str
    units_sold: int
    units_refunded: int
    net_units: int
    gross_revenue: Decimal
    refund_value: Decimal
    net_revenue: Decimal
    cogs: Decimal
    gross_profit: Decimal


@dataclass(frozen=True)
class GroupPerformanceRow:
    id: int
    name: str
    units_sold: int
    units_refunded: int
    net_units: int
    gross_revenue: Decimal
    refund_value: Decimal
    net_revenue: Decimal
    cogs: Decimal
    gross_profit: Decimal


@dataclass(frozen=True)
class PerformanceReport:
    start_date: date
    end_date: date
    by_product: list[ProductPerformanceRow]
    by_brand: list[GroupPerformanceRow]
    by_category: list[GroupPerformanceRow]


@dataclass(frozen=True)
class InventoryValuationRow:
    product_id: int
    sku: str
    name: str
    brand_name: str
    category_name: str
    quantity: int
    min_stock_threshold: int
    avg_unit_cost: Decimal
    inventory_value: Decimal
    stock_status: str


@dataclass(frozen=True)
class InventoryValuationReport:
    items: list[InventoryValuationRow]
    low_stock_items: list[InventoryValuationRow]
    total_units: int
    total_inventory_value: Decimal


@dataclass(frozen=True)
class SupplierSummaryRow:
    supplier_id: int
    supplier_name: str
    is_active: bool
    received_purchases: int
    purchase_value: Decimal
    amount_paid: Decimal
    outstanding_balance: Decimal
    pending_commitments: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class PurchaseSupplierReport:
    start_date: date
    end_date: date
    total_purchases_received: int
    total_purchase_value: Decimal
    amount_paid_to_suppliers: Decimal
    outstanding_supplier_balances: Decimal
    supplier_summaries: list[SupplierSummaryRow]
    total_pending_commitments: Decimal = Decimal("0.00")


class ReportService:
    """Provides verified accounting reports using Decimal arithmetic and historical snapshots."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._repo = ReportRepository()

    def _validate_range(self, start_date: date, end_date: date) -> None:
        if start_date > end_date:
            raise ValidationError("Start date cannot be after end date.")

    def _require_report_permission(self, user: AuthenticatedUser | None) -> None:
        if user is not None:
            require_active_permission(
                self._db,
                user,
                "can_view_reports",
                "You do not have permission to view financial reports.",
            )

    def get_profit_loss_report(
        self,
        start_date: date,
        end_date: date,
        *,
        user: AuthenticatedUser | None = None,
    ) -> ProfitLossReport:
        self._require_report_permission(user)
        self._validate_range(start_date, end_date)
        with self._db.session_scope() as session:
            d = self._repo.get_profit_loss_summary(session, start_date, end_date)
            return ProfitLossReport(start_date=start_date, end_date=end_date, **d)

    def get_sales_report(
        self,
        start_date: date,
        end_date: date,
        *,
        user: AuthenticatedUser | None = None,
    ) -> SalesReport:
        self._require_report_permission(user)
        self._validate_range(start_date, end_date)
        with self._db.session_scope() as session:
            pl = self._repo.get_profit_loss_summary(session, start_date, end_date)
            bd = self._repo.get_sales_breakdowns(session, start_date, end_date)
            cnt = pl["completed_sales_count"]
            avg = (
                (pl["net_sales_revenue"] / Decimal(cnt)).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                if cnt > 0
                else Decimal("0.00")
            )
            return SalesReport(
                start_date=start_date,
                end_date=end_date,
                completed_sales_count=cnt,
                gross_sales=pl["gross_sales"],
                discounts=pl["discounts"],
                refunds=pl["refunds"],
                net_revenue=pl["net_sales_revenue"],
                cogs=pl["cogs"],
                gross_profit=pl["gross_profit"],
                average_sale_value=avg,
                sales_by_day=[DailySalesRow(**r) for r in bd["sales_by_day"]],
                sales_by_payment_method=[
                    PaymentMethodRow(**r) for r in bd["sales_by_payment_method"]
                ],
            )

    def get_performance_report(
        self,
        start_date: date,
        end_date: date,
        *,
        user: AuthenticatedUser | None = None,
    ) -> PerformanceReport:
        self._require_report_permission(user)
        self._validate_range(start_date, end_date)
        with self._db.session_scope() as session:
            d = self._repo.get_performance_report(session, start_date, end_date)
            return PerformanceReport(
                start_date=start_date,
                end_date=end_date,
                by_product=[
                    ProductPerformanceRow(
                        product_id=r["product_id"],
                        sku=r["sku"],
                        product_name=r["product_name"],
                        brand_name=r["brand_name"],
                        category_name=r["category_name"],
                        units_sold=r["units_sold"],
                        units_refunded=r["units_refunded"],
                        net_units=r["net_units"],
                        gross_revenue=r["gross_revenue"],
                        refund_value=r["refund_value"],
                        net_revenue=r["net_revenue"],
                        cogs=r["cogs"],
                        gross_profit=r["gross_profit"],
                    )
                    for r in d["products"]
                ],
                by_brand=[
                    GroupPerformanceRow(
                        id=r["id"],
                        name=r["name"],
                        units_sold=r["units_sold"],
                        units_refunded=r["units_refunded"],
                        net_units=r["net_units"],
                        gross_revenue=r["gross_revenue"],
                        refund_value=r["refund_value"],
                        net_revenue=r["net_revenue"],
                        cogs=r["cogs"],
                        gross_profit=r["gross_profit"],
                    )
                    for r in d["brands"]
                ],
                by_category=[
                    GroupPerformanceRow(
                        id=r["id"],
                        name=r["name"],
                        units_sold=r["units_sold"],
                        units_refunded=r["units_refunded"],
                        net_units=r["net_units"],
                        gross_revenue=r["gross_revenue"],
                        refund_value=r["refund_value"],
                        net_revenue=r["net_revenue"],
                        cogs=r["cogs"],
                        gross_profit=r["gross_profit"],
                    )
                    for r in d["categories"]
                ],
            )

    def get_inventory_valuation_report(
        self, *, user: AuthenticatedUser | None = None
    ) -> InventoryValuationReport:
        self._require_report_permission(user)
        with self._db.session_scope() as session:
            d = self._repo.get_inventory_valuation_report(session)
            return InventoryValuationReport(
                items=[InventoryValuationRow(**r) for r in d["items"]],
                low_stock_items=[InventoryValuationRow(**r) for r in d["low_stock_items"]],
                total_units=d["total_units"],
                total_inventory_value=d["total_inventory_value"],
            )

    def get_purchase_supplier_report(
        self,
        start_date: date,
        end_date: date,
        *,
        user: AuthenticatedUser | None = None,
    ) -> PurchaseSupplierReport:
        self._require_report_permission(user)
        self._validate_range(start_date, end_date)
        with self._db.session_scope() as session:
            d = self._repo.get_purchase_supplier_summary(session, start_date, end_date)
            return PurchaseSupplierReport(
                start_date=start_date,
                end_date=end_date,
                total_purchases_received=d["total_purchases_received"],
                total_purchase_value=d["total_purchase_value"],
                amount_paid_to_suppliers=d["amount_paid_to_suppliers"],
                outstanding_supplier_balances=d["outstanding_supplier_balances"],
                total_pending_commitments=d["total_pending_commitments"],
                supplier_summaries=[SupplierSummaryRow(**r) for r in d["supplier_summaries"]],
            )
