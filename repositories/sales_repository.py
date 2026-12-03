"""Sales, POS product lookup, and refund persistence repository."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from database.models import (
    Brand,
    Category,
    Product,
    Refund,
    RefundItem,
    Sale,
    SaleItem,
    User,
)
from utils.datetime_utils import local_range_bounds_utc


class SalesRepository:
    """Data-access operations for POS sales, sales history, and linked refunds."""

    def search_sellable_products(
        self,
        session: Session,
        *,
        search: str = "",
        category_id: int | None = None,
        limit: int = 100,
    ) -> list[dict]:
        stmt = (
            select(
                Product.id,
                Product.name,
                Product.sku,
                Brand.name.label("brand_name"),
                Category.name.label("category_name"),
                Product.variant,
                Product.selling_price,
                Product.quantity,
                Product.min_stock_threshold,
            )
            .join(Brand, Product.brand_id == Brand.id)
            .join(Category, Product.category_id == Category.id)
            .where(Product.is_active.is_(True), Product.quantity > 0)
        )

        if category_id is not None:
            stmt = stmt.where(Product.category_id == category_id)

        if search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    Product.name.ilike(term),
                    Product.sku.ilike(term),
                    Product.variant.ilike(term),
                    Brand.name.ilike(term),
                )
            )

        rows = session.execute(stmt.order_by(Product.name.asc()).limit(limit)).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "sku": r.sku,
                "brand_name": r.brand_name,
                "category_name": r.category_name,
                "variant": r.variant,
                "selling_price": Decimal(str(r.selling_price)),
                "quantity": int(r.quantity),
                "min_stock_threshold": int(r.min_stock_threshold),
            }
            for r in rows
        ]

    def generate_next_transaction_id(self, session: Session, now_local: datetime) -> str:
        prefix = f"VV-{now_local.strftime('%Y%m%d')}-"
        existing = session.scalars(
            select(Sale.transaction_id).where(Sale.transaction_id.like(f"{prefix}%"))
        ).all()
        max_seq = 0
        for tx in existing:
            suffix = tx[len(prefix) :]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
        return f"{prefix}{max_seq + 1:04d}"

    def generate_next_refund_number(self, session: Session, now_local: datetime) -> str:
        prefix = f"RF-{now_local.strftime('%Y%m%d')}-"
        existing = session.scalars(
            select(Refund.refund_number).where(Refund.refund_number.like(f"{prefix}%"))
        ).all()
        max_seq = 0
        for num in existing:
            suffix = num[len(prefix) :]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
        return f"{prefix}{max_seq + 1:04d}"

    def get_sale_by_idempotency_key(self, session: Session, key: str) -> Sale | None:
        return session.scalar(select(Sale).where(Sale.idempotency_key == key))

    def get_refund_by_idempotency_key(self, session: Session, key: str) -> Refund | None:
        return session.scalar(select(Refund).where(Refund.idempotency_key == key))

    def get_sale_by_id(self, session: Session, sale_id: int) -> Sale | None:
        stmt = (
            select(Sale)
            .options(
                joinedload(Sale.cashier),
                joinedload(Sale.age_verified_by),
                joinedload(Sale.items),
                joinedload(Sale.refunds).joinedload(Refund.items),
                joinedload(Sale.refunds).joinedload(Refund.processed_by),
            )
            .where(Sale.id == sale_id)
        )
        return session.scalar(stmt)

    def get_previously_refunded_amount(self, session: Session, sale_item_id: int) -> Decimal:
        val = session.scalar(
            select(func.coalesce(func.sum(RefundItem.refund_amount), Decimal("0.00"))).where(
                RefundItem.sale_item_id == sale_item_id
            )
        )
        return Decimal(str(val or "0.00"))

    def list_sales(
        self,
        session: Session,
        *,
        search: str = "",
        start_date: date | None = None,
        end_date: date | None = None,
        payment_method: str = "all",
        status_filter: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        items_sub = (
            select(
                SaleItem.sale_id.label("sale_id"),
                func.count(SaleItem.id).label("line_count"),
                func.coalesce(func.sum(SaleItem.quantity), 0).label("total_units"),
                func.coalesce(func.sum(SaleItem.refunded_quantity), 0).label("refunded_units"),
            )
            .group_by(SaleItem.sale_id)
            .subquery()
        )

        refunds_sub = (
            select(
                Refund.original_sale_id.label("sale_id"),
                func.coalesce(func.sum(Refund.total_refund_amount), Decimal("0.00")).label(
                    "refunded_amount"
                ),
                func.coalesce(func.sum(Refund.total_cogs_reversed), Decimal("0.00")).label(
                    "cogs_reversed"
                ),
            )
            .group_by(Refund.original_sale_id)
            .subquery()
        )

        base = (
            select(
                Sale.id,
                Sale.transaction_id,
                Sale.created_at,
                User.full_name.label("cashier_name"),
                Sale.payment_method,
                Sale.subtotal,
                Sale.discount_amount,
                Sale.total_amount,
                Sale.total_cost,
                Sale.gross_profit,
                Sale.status,
                Sale.age_verified,
                Sale.customer_name,
                func.coalesce(items_sub.c.line_count, 0).label("line_count"),
                func.coalesce(items_sub.c.total_units, 0).label("total_units"),
                func.coalesce(items_sub.c.refunded_units, 0).label("refunded_units"),
                func.coalesce(refunds_sub.c.refunded_amount, Decimal("0.00")).label(
                    "refunded_amount"
                ),
                func.coalesce(refunds_sub.c.cogs_reversed, Decimal("0.00")).label("cogs_reversed"),
            )
            .join(User, Sale.cashier_id == User.id)
            .outerjoin(items_sub, Sale.id == items_sub.c.sale_id)
            .outerjoin(refunds_sub, Sale.id == refunds_sub.c.sale_id)
        )

        conditions = []
        if start_date is not None and end_date is not None:
            start_utc, end_utc = local_range_bounds_utc(start_date, end_date)
            conditions.append(and_(Sale.created_at >= start_utc, Sale.created_at < end_utc))
        if payment_method != "all":
            conditions.append(Sale.payment_method == payment_method)
        if status_filter != "all":
            conditions.append(Sale.status == status_filter)
        if search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    Sale.transaction_id.ilike(term),
                    Sale.customer_name.ilike(term),
                    Sale.payment_reference.ilike(term),
                    User.full_name.ilike(term),
                )
            )

        if conditions:
            base = base.where(*conditions)

        total_count = int(session.scalar(select(func.count()).select_from(base.subquery())) or 0)
        rows = session.execute(
            base.order_by(Sale.created_at.desc(), Sale.id.desc()).limit(limit).offset(offset)
        ).all()

        result = [
            {
                "id": r.id,
                "transaction_id": r.transaction_id,
                "created_at": r.created_at,
                "cashier_name": r.cashier_name,
                "payment_method": r.payment_method,
                "subtotal": Decimal(str(r.subtotal)),
                "discount_amount": Decimal(str(r.discount_amount)),
                "total_amount": Decimal(str(r.total_amount)),
                "total_cost": Decimal(str(r.total_cost)),
                "gross_profit": Decimal(str(r.gross_profit)),
                "status": r.status,
                "age_verified": bool(r.age_verified),
                "customer_name": r.customer_name,
                "line_count": int(r.line_count or 0),
                "total_units": int(r.total_units or 0),
                "refunded_units": int(r.refunded_units or 0),
                "refunded_amount": Decimal(str(r.refunded_amount or "0.00")),
                "cogs_reversed": Decimal(str(r.cogs_reversed or "0.00")),
            }
            for r in rows
        ]
        return result, total_count
