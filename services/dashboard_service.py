"""Dashboard business service assembling real-time metrics from repositories."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from database.connection import DatabaseManager
from repositories.dashboard_repository import DashboardRepository
from repositories.report_repository import ReportRepository
from services.auth_service import AuthenticatedUser, require_active_permission
from services.report_service import resolve_date_preset


@dataclass(frozen=True)
class DailySalesPoint:
    day: date
    revenue: Decimal
    gross_profit: Decimal


@dataclass(frozen=True)
class LowStockItem:
    product_id: int
    name: str
    sku: str
    brand_name: str
    category_name: str
    quantity: int
    min_stock_threshold: int


@dataclass(frozen=True)
class TopSellingProduct:
    product_id: int
    name: str
    sku: str
    units_sold: int
    revenue: Decimal


@dataclass(frozen=True)
class RecentTransaction:
    sale_id: int
    transaction_id: str
    payment_method: str
    total_amount: Decimal
    status: str
    created_at: datetime
    item_lines: int


@dataclass(frozen=True)
class RecentPurchase:
    purchase_id: int
    purchase_number: str
    supplier_name: str
    purchase_date: date
    status: str
    payment_status: str
    total_amount: Decimal
    paid_amount: Decimal


@dataclass(frozen=True)
class DashboardSnapshot:
    total_products: int
    total_brands: int
    total_units: int
    inventory_valuation: Decimal
    today_sales: Decimal
    today_sale_count: int
    today_total_transactions: int
    today_gross_profit: Decimal
    today_expenses: Decimal
    today_net_profit: Decimal
    month_sales: Decimal
    month_gross_profit: Decimal
    month_expenses: Decimal
    month_net_profit: Decimal
    total_suppliers: int
    period_purchase_value: Decimal
    period_purchase_count: int
    outstanding_payables: Decimal
    pending_draft_commitments: Decimal
    healthy_stock_count: int
    low_stock_count: int
    out_of_stock_count: int
    sales_series: list[DailySalesPoint]
    low_stock_items: list[LowStockItem]
    top_selling_products: list[TopSellingProduct]
    recent_transactions: list[RecentTransaction]
    recent_purchases: list[RecentPurchase]


class DashboardService:
    """Computes live dashboard KPIs, alerts, and chart data from database records."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._repo = DashboardRepository()
        self._report_repo = ReportRepository()

    def get_snapshot(
        self, chart_days: int = 7, *, user: AuthenticatedUser | None = None
    ) -> DashboardSnapshot:
        today_start, today_end = resolve_date_preset("today")
        month_start, month_end = resolve_date_preset("this_month")
        with self._db.session_scope() as session:
            allow_inv_val = True
            allow_purch = True
            allow_profit = True
            allow_exp = True
            if user is not None:
                live_user = require_active_permission(
                    session,
                    user,
                    "can_view_dashboard",
                    "You do not have permission to view the dashboard.",
                )
                has_perm = lambda perm: live_user.has_permission(perm)
                allow_inv_val = has_perm("can_manage_inventory") or has_perm("can_view_reports")
                allow_purch = has_perm("can_manage_purchases") or has_perm("can_manage_suppliers")
                allow_profit = has_perm("can_view_reports")
                allow_exp = has_perm("can_view_reports") or has_perm("can_manage_expenses")

            inv = self._repo.get_inventory_summary(session)
            today_sales = self._repo.get_today_sales_summary(session)
            today_pl = self._report_repo.get_profit_loss_summary(
                session, today_start, today_end
            )
            month_pl = self._report_repo.get_profit_loss_summary(
                session, month_start, month_end
            )
            sp = (
                self._repo.get_supplier_and_purchase_summary(session, days=chart_days)
                if allow_purch
                else {
                    "total_suppliers": 0,
                    "period_purchase_value": Decimal("0.00"),
                    "period_purchase_count": 0,
                    "outstanding_payables": Decimal("0.00"),
                    "pending_draft_commitments": Decimal("0.00"),
                }
            )
            series_raw = (
                self._repo.get_sales_series(session, days=chart_days) if allow_profit else []
            )
            low_stock_raw = self._repo.get_low_stock_products(session, limit=10)
            top_raw = self._repo.get_top_selling_products(session, days=30, limit=8)
            recent_raw = self._repo.get_recent_transactions(session, limit=8)
            recent_purch_raw = (
                self._repo.get_recent_purchases(session, limit=8) if allow_purch else []
            )

            return DashboardSnapshot(
                total_products=inv["total_products"],
                total_brands=inv["total_brands"],
                total_units=inv["total_units"],
                inventory_valuation=(
                    inv["inventory_valuation"] if allow_inv_val else Decimal("0.00")
                ),
                today_sales=today_pl["net_sales_revenue"],
                today_sale_count=today_sales["sale_count"],
                today_total_transactions=today_sales.get(
                    "total_transactions", today_sales["sale_count"]
                ),
                today_gross_profit=(
                    today_pl["gross_profit"] if allow_profit else Decimal("0.00")
                ),
                today_expenses=(
                    today_pl["operating_expenses"] if allow_exp else Decimal("0.00")
                ),
                today_net_profit=(
                    today_pl["net_profit"] if allow_profit else Decimal("0.00")
                ),
                month_sales=month_pl["net_sales_revenue"],
                month_gross_profit=(
                    month_pl["gross_profit"] if allow_profit else Decimal("0.00")
                ),
                month_expenses=(
                    month_pl["operating_expenses"] if allow_exp else Decimal("0.00")
                ),
                month_net_profit=(
                    month_pl["net_profit"] if allow_profit else Decimal("0.00")
                ),
                total_suppliers=sp["total_suppliers"],
                period_purchase_value=sp["period_purchase_value"],
                period_purchase_count=sp["period_purchase_count"],
                outstanding_payables=sp["outstanding_payables"],
                pending_draft_commitments=sp["pending_draft_commitments"],
                healthy_stock_count=inv["healthy_stock_count"],
                low_stock_count=inv["low_stock_count"],
                out_of_stock_count=inv["out_of_stock_count"],
                sales_series=[
                    DailySalesPoint(day=d, revenue=rev, gross_profit=gp)
                    for d, rev, gp in series_raw
                ],
                low_stock_items=[
                    LowStockItem(
                        product_id=item["id"],
                        name=item["name"],
                        sku=item["sku"],
                        brand_name=item["brand_name"],
                        category_name=item["category_name"],
                        quantity=item["quantity"],
                        min_stock_threshold=item["min_stock_threshold"],
                    )
                    for item in low_stock_raw
                ],
                top_selling_products=[
                    TopSellingProduct(
                        product_id=item["product_id"],
                        name=item["name"],
                        sku=item["sku"],
                        units_sold=item["units_sold"],
                        revenue=item["revenue"],
                    )
                    for item in top_raw
                ],
                recent_transactions=[
                    RecentTransaction(
                        sale_id=item["id"],
                        transaction_id=item["transaction_id"],
                        payment_method=item["payment_method"],
                        total_amount=item["total_amount"],
                        status=item["status"],
                        created_at=item["created_at"],
                        item_lines=item["item_lines"],
                    )
                    for item in recent_raw
                ],
                recent_purchases=[
                    RecentPurchase(
                        purchase_id=item["id"],
                        purchase_number=item["purchase_number"],
                        supplier_name=item["supplier_name"],
                        purchase_date=item["purchase_date"],
                        status=item["status"],
                        payment_status=item["payment_status"],
                        total_amount=item["total_amount"],
                        paid_amount=item["paid_amount"],
                    )
                    for item in recent_purch_raw
                ],
            )
