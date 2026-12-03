"""Dashboard aggregation queries over real database tables."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from database.models import (
    Brand,
    Category,
    Product,
    Purchase,
    Refund,
    RefundItem,
    Sale,
    SaleItem,
    Supplier,
)
from repositories.supplier_repository import SupplierRepository
from utils.datetime_utils import local_day_bounds_utc, local_range_bounds_utc, utc_naive_to_local


class DashboardRepository:
    """Read-only analytical queries backing the main dashboard."""

    def get_inventory_summary(self, session: Session) -> dict:
        product_stats = session.execute(
            select(
                func.count(Product.id).label("total_products"),
                func.coalesce(func.sum(Product.quantity), 0).label("total_units"),
                func.coalesce(
                    func.sum(Product.quantity * Product.purchase_price),
                    Decimal("0.00"),
                ).label("inventory_valuation"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                and_(
                                    Product.quantity > 0,
                                    Product.quantity <= Product.min_stock_threshold,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("low_stock_count"),
                func.coalesce(
                    func.sum(case((Product.quantity == 0, 1), else_=0)),
                    0,
                ).label("out_of_stock_count"),
                func.coalesce(
                    func.sum(
                        case(
                            (Product.quantity > Product.min_stock_threshold, 1),
                            else_=0,
                        )
                    ),
                    0,
                ).label("healthy_stock_count"),
            ).where(Product.is_active.is_(True))
        ).one()

        total_brands = (
            session.scalar(select(func.count(Brand.id)).where(Brand.is_active.is_(True))) or 0
        )

        return {
            "total_products": int(product_stats.total_products or 0),
            "total_brands": int(total_brands),
            "total_units": int(product_stats.total_units or 0),
            "inventory_valuation": Decimal(
                str(product_stats.inventory_valuation or "0.00")
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "healthy_stock_count": int(product_stats.healthy_stock_count or 0),
            "low_stock_count": int(product_stats.low_stock_count or 0),
            "out_of_stock_count": int(product_stats.out_of_stock_count or 0),
        }

    def get_today_sales_summary(self, session: Session, target_date: date | None = None) -> dict:
        start_utc, end_utc = local_day_bounds_utc(target_date)
        sales_row = session.execute(
            select(
                func.count(Sale.id).label("total_tx"),
                func.coalesce(
                    func.sum(case((Sale.status != "refunded", 1), else_=0)), 0
                ).label("retained_tx"),
                func.coalesce(func.sum(Sale.total_amount), Decimal("0.00")).label("revenue"),
                func.coalesce(func.sum(Sale.total_cost), Decimal("0.00")).label("cogs"),
            ).where(
                and_(
                    Sale.created_at >= start_utc,
                    Sale.created_at < end_utc,
                )
            )
        ).one()

        refund_row = session.execute(
            select(
                func.coalesce(func.sum(Refund.total_refund_amount), Decimal("0.00")).label(
                    "refund_rev"
                ),
                func.coalesce(func.sum(Refund.total_cogs_reversed), Decimal("0.00")).label(
                    "refund_cogs"
                ),
            ).where(
                and_(
                    Refund.created_at >= start_utc,
                    Refund.created_at < end_utc,
                )
            )
        ).one()

        net_revenue = (
            Decimal(str(sales_row.revenue or "0.00"))
            - Decimal(str(refund_row.refund_rev or "0.00"))
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        net_cogs = (
            Decimal(str(sales_row.cogs or "0.00"))
            - Decimal(str(refund_row.refund_cogs or "0.00"))
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return {
            "sale_count": int(sales_row.retained_tx or 0),
            "total_transactions": int(sales_row.total_tx or 0),
            "today_sales": net_revenue,
            "today_gross_profit": (net_revenue - net_cogs).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
        }

    def get_sales_series(self, session: Session, days: int = 7) -> list[tuple[date, Decimal, Decimal]]:
        today = datetime.now().astimezone().date()
        start_date = today - timedelta(days=days - 1)
        start_utc, end_utc = local_range_bounds_utc(start_date, today)

        sale_rows = session.execute(
            select(Sale.created_at, Sale.total_amount, Sale.total_cost).where(
                and_(
                    Sale.created_at >= start_utc,
                    Sale.created_at < end_utc,
                )
            )
        ).all()

        refund_rows = session.execute(
            select(
                Refund.created_at,
                Refund.total_refund_amount,
                Refund.total_cogs_reversed,
            ).where(
                and_(
                    Refund.created_at >= start_utc,
                    Refund.created_at < end_utc,
                )
            )
        ).all()

        buckets: dict[date, list[Decimal]] = {
            start_date + timedelta(days=offset): [Decimal("0.00"), Decimal("0.00")]
            for offset in range(days)
        }
        for created_at, total_amount, total_cost in sale_rows:
            local_day = utc_naive_to_local(created_at).date()
            if local_day in buckets:
                rev = Decimal(str(total_amount or "0.00"))
                cost = Decimal(str(total_cost or "0.00"))
                buckets[local_day][0] += rev
                buckets[local_day][1] += rev - cost

        for created_at, refund_amt, cogs_rev in refund_rows:
            local_day = utc_naive_to_local(created_at).date()
            if local_day in buckets:
                r_rev = Decimal(str(refund_amt or "0.00"))
                r_cost = Decimal(str(cogs_rev or "0.00"))
                buckets[local_day][0] -= r_rev
                buckets[local_day][1] -= r_rev - r_cost

        return [(day, vals[0], vals[1]) for day, vals in sorted(buckets.items())]

    def get_low_stock_products(self, session: Session, limit: int = 10) -> list[dict]:
        rows = session.execute(
            select(
                Product.id,
                Product.name,
                Product.sku,
                Brand.name.label("brand_name"),
                Category.name.label("category_name"),
                Product.quantity,
                Product.min_stock_threshold,
            )
            .join(Brand, Product.brand_id == Brand.id)
            .join(Category, Product.category_id == Category.id)
            .where(
                and_(
                    Product.is_active.is_(True),
                    Product.quantity <= Product.min_stock_threshold,
                )
            )
            .order_by(Product.quantity.asc(), Product.name.asc())
            .limit(limit)
        ).all()

        return [
            {
                "id": r.id,
                "name": r.name,
                "sku": r.sku,
                "brand_name": r.brand_name,
                "category_name": r.category_name,
                "quantity": int(r.quantity),
                "min_stock_threshold": int(r.min_stock_threshold),
            }
            for r in rows
        ]

    def get_top_selling_products(
        self, session: Session, days: int = 30, limit: int = 8
    ) -> list[dict]:
        today = datetime.now().astimezone().date()
        start_date = today - timedelta(days=days - 1)
        start_utc, end_utc = local_range_bounds_utc(start_date, today)

        refund_sub = (
            select(
                RefundItem.sale_item_id.label("sale_item_id"),
                func.coalesce(func.sum(RefundItem.refund_amount), Decimal("0.00")).label(
                    "refunded_rev"
                ),
            )
            .group_by(RefundItem.sale_item_id)
            .subquery()
        )

        net_qty = func.sum(SaleItem.quantity - SaleItem.refunded_quantity)
        net_rev = func.coalesce(
            func.sum(SaleItem.line_total - func.coalesce(refund_sub.c.refunded_rev, Decimal("0.00"))),
            Decimal("0.00"),
        )
        rows = session.execute(
            select(
                SaleItem.product_id,
                SaleItem.product_name_snapshot,
                SaleItem.sku_snapshot,
                net_qty.label("units_sold"),
                net_rev.label("revenue"),
            )
            .join(Sale, SaleItem.sale_id == Sale.id)
            .outerjoin(refund_sub, SaleItem.id == refund_sub.c.sale_item_id)
            .where(
                and_(
                    Sale.created_at >= start_utc,
                    Sale.created_at < end_utc,
                )
            )
            .group_by(SaleItem.product_id, SaleItem.product_name_snapshot, SaleItem.sku_snapshot)
            .having(net_qty > 0)
            .order_by(net_qty.desc(), net_rev.desc())
            .limit(limit)
        ).all()

        return [
            {
                "product_id": r.product_id,
                "name": r.product_name_snapshot,
                "sku": r.sku_snapshot,
                "units_sold": int(r.units_sold or 0),
                "revenue": Decimal(str(r.revenue or "0.00")),
            }
            for r in rows
        ]

    def get_recent_transactions(self, session: Session, limit: int = 8) -> list[dict]:
        refund_sub = (
            select(
                Refund.original_sale_id.label("sale_id"),
                func.coalesce(func.sum(Refund.total_refund_amount), Decimal("0.00")).label(
                    "refunded_amount"
                ),
            )
            .group_by(Refund.original_sale_id)
            .subquery()
        )

        rows = session.execute(
            select(
                Sale.id,
                Sale.transaction_id,
                Sale.payment_method,
                Sale.total_amount,
                Sale.status,
                Sale.created_at,
                func.count(SaleItem.id).label("item_lines"),
                func.coalesce(refund_sub.c.refunded_amount, Decimal("0.00")).label(
                    "refunded_amount"
                ),
            )
            .outerjoin(SaleItem, Sale.id == SaleItem.sale_id)
            .outerjoin(refund_sub, Sale.id == refund_sub.c.sale_id)
            .group_by(Sale.id, refund_sub.c.refunded_amount)
            .order_by(Sale.created_at.desc(), Sale.id.desc())
            .limit(limit)
        ).all()

        return [
            {
                "id": r.id,
                "transaction_id": r.transaction_id,
                "payment_method": r.payment_method,
                "total_amount": (
                    Decimal(str(r.total_amount or "0.00"))
                    - Decimal(str(r.refunded_amount or "0.00"))
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                "status": r.status,
                "created_at": utc_naive_to_local(r.created_at),
                "item_lines": int(r.item_lines or 0),
            }
            for r in rows
        ]

    def get_supplier_and_purchase_summary(self, session: Session, days: int = 7) -> dict:
        total_suppliers = (
            session.scalar(select(func.count(Supplier.id)).where(Supplier.is_active.is_(True)))
            or 0
        )

        today = datetime.now().astimezone().date()
        start_date = today - timedelta(days=days - 1)

        period_row = session.execute(
            select(
                func.count(Purchase.id).label("purchase_count"),
                func.coalesce(func.sum(Purchase.total_amount), Decimal("0.00")).label(
                    "period_purchase_value"
                ),
            ).where(
                and_(
                    Purchase.status == "received",
                    Purchase.purchase_date >= start_date,
                    Purchase.purchase_date <= today,
                )
            )
        ).one()

        outstanding, pending_drafts = SupplierRepository().get_total_payables_and_commitments(
            session
        )

        return {
            "total_suppliers": int(total_suppliers),
            "period_purchase_count": int(period_row.purchase_count or 0),
            "period_purchase_value": Decimal(str(period_row.period_purchase_value or "0.00")),
            "outstanding_payables": outstanding,
            "pending_draft_commitments": pending_drafts,
        }

    def get_recent_purchases(self, session: Session, limit: int = 8) -> list[dict]:
        rows = session.execute(
            select(
                Purchase.id,
                Purchase.purchase_number,
                Supplier.name.label("supplier_name"),
                Purchase.purchase_date,
                Purchase.status,
                Purchase.payment_status,
                Purchase.total_amount,
                Purchase.paid_amount,
            )
            .join(Supplier, Purchase.supplier_id == Supplier.id)
            .order_by(Purchase.purchase_date.desc(), Purchase.id.desc())
            .limit(limit)
        ).all()

        return [
            {
                "id": r.id,
                "purchase_number": r.purchase_number,
                "supplier_name": r.supplier_name,
                "purchase_date": r.purchase_date,
                "status": r.status,
                "payment_status": r.payment_status,
                "total_amount": Decimal(str(r.total_amount or "0.00")),
                "paid_amount": Decimal(str(r.paid_amount or "0.00")),
            }
            for r in rows
        ]
