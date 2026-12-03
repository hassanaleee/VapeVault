"""Category repository for CRUD, product counts, and associated item lookup."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.models import Brand, Category, Product


class CategoryRepository:
    """Data-access operations for Category records."""

    def list_categories(
        self,
        session: Session,
        *,
        search: str = "",
        status_filter: str = "active",
    ) -> list[dict]:
        prod_sub = (
            select(
                Product.category_id.label("category_id"),
                func.count(Product.id).label("product_count"),
                func.coalesce(func.sum(Product.quantity), 0).label("total_units"),
            )
            .where(Product.is_active.is_(True))
            .group_by(Product.category_id)
            .subquery()
        )

        stmt = (
            select(
                Category.id,
                Category.name,
                Category.description,
                Category.attribute_type,
                Category.is_active,
                Category.created_at,
                func.coalesce(prod_sub.c.product_count, 0).label("product_count"),
                func.coalesce(prod_sub.c.total_units, 0).label("total_units"),
            )
            .outerjoin(prod_sub, Category.id == prod_sub.c.category_id)
        )

        if status_filter == "active":
            stmt = stmt.where(Category.is_active.is_(True))
        elif status_filter == "archived":
            stmt = stmt.where(Category.is_active.is_(False))

        if search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(Category.name.ilike(term) | Category.description.ilike(term))

        stmt = stmt.order_by(Category.is_active.desc(), Category.name.asc())
        rows = session.execute(stmt).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "attribute_type": r.attribute_type,
                "is_active": bool(r.is_active),
                "created_at": r.created_at,
                "product_count": int(r.product_count or 0),
                "total_units": int(r.total_units or 0),
            }
            for r in rows
        ]

    def list_active_choices(
        self, session: Session, include_category_id: int | None = None
    ) -> list[Category]:
        stmt = select(Category)
        if include_category_id is not None:
            stmt = stmt.where(Category.is_active.is_(True) | (Category.id == include_category_id))
        else:
            stmt = stmt.where(Category.is_active.is_(True))
        return list(session.scalars(stmt.order_by(Category.name.asc())).all())

    def get_by_id(self, session: Session, category_id: int) -> Category | None:
        return session.get(Category, category_id)

    def get_by_name_ci(
        self, session: Session, name: str, exclude_id: int | None = None
    ) -> Category | None:
        stmt = select(Category).where(func.lower(Category.name) == name.strip().lower())
        if exclude_id is not None:
            stmt = stmt.where(Category.id != exclude_id)
        return session.scalar(stmt)

    def list_category_products(self, session: Session, category_id: int) -> list[dict]:
        rows = session.execute(
            select(
                Product.id,
                Product.name,
                Product.sku,
                Brand.name.label("brand_name"),
                Product.variant,
                Product.quantity,
                Product.selling_price,
                Product.is_active,
            )
            .join(Brand, Product.brand_id == Brand.id)
            .where(Product.category_id == category_id)
            .order_by(Product.is_active.desc(), Product.name.asc())
        ).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "sku": r.sku,
                "brand_name": r.brand_name,
                "variant": r.variant,
                "quantity": int(r.quantity),
                "selling_price": Decimal(str(r.selling_price)),
                "is_active": bool(r.is_active),
            }
            for r in rows
        ]
