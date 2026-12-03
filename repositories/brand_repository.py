"""Brand repository for CRUD, valuation, and sales performance queries."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from database.models import Brand, Category, Product, RefundItem, Sale, SaleItem


class BrandRepository:
    """Data-access operations for Brand records and associated metrics."""

    def list_brands(
        self,
        session: Session,
        *,
        search: str = "",
        status_filter: str = "active",
    ) -> list[dict]:
        inv_sub = (
            select(
                Product.brand_id.label("brand_id"),
                func.count(Product.id).label("product_count"),
                func.coalesce(func.sum(Product.quantity), 0).label("total_units"),
                func.coalesce(
                    func.sum(Product.quantity * Product.purchase_price),
                    Decimal("0.00"),
                ).label("stock_valuation"),
            )
            .where(Product.is_active.is_(True))
            .group_by(Product.brand_id)
            .subquery()
        )

        refund_item_sub = (
            select(
                RefundItem.sale_item_id.label("sale_item_id"),
                func.coalesce(func.sum(RefundItem.refund_amount), Decimal("0.00")).label(
                    "refunded_rev"
                ),
            )
            .group_by(RefundItem.sale_item_id)
            .subquery()
        )

        sales_sub = (
            select(
                Product.brand_id.label("brand_id"),
                func.coalesce(
                    func.sum(SaleItem.quantity - SaleItem.refunded_quantity), 0
                ).label("units_sold"),
                func.coalesce(
                    func.sum(
                        SaleItem.line_total
                        - func.coalesce(refund_item_sub.c.refunded_rev, Decimal("0.00"))
                    ),
                    Decimal("0.00"),
                ).label("sales_revenue"),
            )
            .join(SaleItem, SaleItem.product_id == Product.id)
            .join(Sale, SaleItem.sale_id == Sale.id)
            .outerjoin(refund_item_sub, SaleItem.id == refund_item_sub.c.sale_item_id)
            .group_by(Product.brand_id)
            .subquery()
        )

        stmt = (
            select(
                Brand.id,
                Brand.name,
                Brand.description,
                Brand.country_of_origin,
                Brand.is_active,
                Brand.is_demo,
                Brand.created_at,
                func.coalesce(inv_sub.c.product_count, 0).label("product_count"),
                func.coalesce(inv_sub.c.total_units, 0).label("total_units"),
                func.coalesce(inv_sub.c.stock_valuation, Decimal("0.00")).label("stock_valuation"),
                func.coalesce(sales_sub.c.units_sold, 0).label("units_sold"),
                func.coalesce(sales_sub.c.sales_revenue, Decimal("0.00")).label("sales_revenue"),
            )
            .outerjoin(inv_sub, Brand.id == inv_sub.c.brand_id)
            .outerjoin(sales_sub, Brand.id == sales_sub.c.brand_id)
        )

        if status_filter == "active":
            stmt = stmt.where(Brand.is_active.is_(True))
        elif status_filter == "archived":
            stmt = stmt.where(Brand.is_active.is_(False))

        if search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                Brand.name.ilike(term) | Brand.country_of_origin.ilike(term)
            )

        stmt = stmt.order_by(Brand.is_active.desc(), Brand.name.asc())
        rows = session.execute(stmt).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "country_of_origin": r.country_of_origin or "",
                "is_active": bool(r.is_active),
                "is_demo": bool(r.is_demo),
                "created_at": r.created_at,
                "product_count": int(r.product_count or 0),
                "total_units": int(r.total_units or 0),
                "stock_valuation": Decimal(str(r.stock_valuation or "0.00")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                "units_sold": int(r.units_sold or 0),
                "sales_revenue": Decimal(str(r.sales_revenue or "0.00")),
            }
            for r in rows
        ]

    def list_active_choices(self, session: Session, include_brand_id: int | None = None) -> list[Brand]:
        stmt = select(Brand)
        if include_brand_id is not None:
            stmt = stmt.where(Brand.is_active.is_(True) | (Brand.id == include_brand_id))
        else:
            stmt = stmt.where(Brand.is_active.is_(True))
        return list(session.scalars(stmt.order_by(Brand.name.asc())).all())

    def get_by_id(self, session: Session, brand_id: int) -> Brand | None:
        return session.get(Brand, brand_id)

    def get_by_name_ci(self, session: Session, name: str, exclude_id: int | None = None) -> Brand | None:
        stmt = select(Brand).where(func.lower(Brand.name) == name.strip().lower())
        if exclude_id is not None:
            stmt = stmt.where(Brand.id != exclude_id)
        return session.scalar(stmt)

    def list_brand_products(self, session: Session, brand_id: int) -> list[dict]:
        rows = session.execute(
            select(
                Product.id,
                Product.name,
                Product.sku,
                Category.name.label("category_name"),
                Product.variant,
                Product.quantity,
                Product.purchase_price,
                Product.selling_price,
                Product.is_active,
            )
            .join(Category, Product.category_id == Category.id)
            .where(Product.brand_id == brand_id)
            .order_by(Product.is_active.desc(), Product.name.asc())
        ).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "sku": r.sku,
                "category_name": r.category_name,
                "variant": r.variant,
                "quantity": int(r.quantity),
                "purchase_price": Decimal(str(r.purchase_price)),
                "selling_price": Decimal(str(r.selling_price)),
                "is_active": bool(r.is_active),
            }
            for r in rows
        ]
