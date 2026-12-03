"""Product and stock-movement repository for Inventory Management."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session, joinedload

from database.models import Brand, Category, Product, StockMovement, Supplier, User


class ProductRepository:
    """Data-access operations for products, suppliers, and stock movement history."""

    SORT_COLUMNS = {
        "name": Product.name,
        "sku": Product.sku,
        "brand": Brand.name,
        "category": Category.name,
        "variant": Product.variant,
        "purchase_price": Product.purchase_price,
        "selling_price": Product.selling_price,
        "quantity": Product.quantity,
        "created_at": Product.created_at,
    }

    def list_products(
        self,
        session: Session,
        *,
        search: str = "",
        brand_id: int | None = None,
        category_id: int | None = None,
        stock_status: str = "all",
        active_filter: str = "active",
        sort_by: str = "name",
        sort_dir: str = "asc",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        base = (
            select(
                Product.id,
                Product.name,
                Product.sku,
                Product.brand_id,
                Brand.name.label("brand_name"),
                Product.category_id,
                Category.name.label("category_name"),
                Category.attribute_type.label("attribute_type"),
                Product.supplier_id,
                Product.variant,
                Product.purchase_price,
                Product.selling_price,
                Product.quantity,
                Product.min_stock_threshold,
                Product.is_active,
                Product.is_demo,
                Product.created_at,
                Product.updated_at,
            )
            .join(Brand, Product.brand_id == Brand.id)
            .join(Category, Product.category_id == Category.id)
        )

        conditions = []
        if active_filter == "active":
            conditions.append(Product.is_active.is_(True))
        elif active_filter == "archived":
            conditions.append(Product.is_active.is_(False))

        if brand_id is not None:
            conditions.append(Product.brand_id == brand_id)

        if category_id is not None:
            conditions.append(Product.category_id == category_id)

        if stock_status == "in_stock":
            conditions.append(Product.quantity > Product.min_stock_threshold)
        elif stock_status == "low_stock":
            conditions.append(Product.quantity > 0)
            conditions.append(Product.quantity <= Product.min_stock_threshold)
        elif stock_status == "out_of_stock":
            conditions.append(Product.quantity == 0)

        if search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    Product.name.ilike(term),
                    Product.sku.ilike(term),
                    Product.variant.ilike(term),
                    Brand.name.ilike(term),
                )
            )

        if conditions:
            base = base.where(*conditions)

        count_stmt = select(func.count()).select_from(base.subquery())
        total_count = int(session.scalar(count_stmt) or 0)

        sort_col = self.SORT_COLUMNS.get(sort_by, Product.name)
        order_expr = desc(sort_col) if sort_dir == "desc" else asc(sort_col)
        stmt = base.order_by(order_expr, Product.id.asc()).limit(limit).offset(offset)

        rows = session.execute(stmt).all()
        items = [
            {
                "id": r.id,
                "name": r.name,
                "sku": r.sku,
                "brand_id": r.brand_id,
                "brand_name": r.brand_name,
                "category_id": r.category_id,
                "category_name": r.category_name,
                "attribute_type": r.attribute_type,
                "supplier_id": r.supplier_id,
                "variant": r.variant,
                "purchase_price": Decimal(str(r.purchase_price)),
                "selling_price": Decimal(str(r.selling_price)),
                "quantity": int(r.quantity),
                "min_stock_threshold": int(r.min_stock_threshold),
                "is_active": bool(r.is_active),
                "is_demo": bool(r.is_demo),
                "created_at": r.created_at,
                "updated_at": r.updated_at,
            }
            for r in rows
        ]
        return items, total_count

    def get_by_id(self, session: Session, product_id: int) -> Product | None:
        stmt = (
            select(Product)
            .options(
                joinedload(Product.brand),
                joinedload(Product.category),
                joinedload(Product.supplier),
            )
            .where(Product.id == product_id)
        )
        return session.scalar(stmt)

    def get_by_sku_ci(
        self, session: Session, sku: str, exclude_id: int | None = None
    ) -> Product | None:
        stmt = select(Product).where(func.lower(Product.sku) == sku.strip().lower())
        if exclude_id is not None:
            stmt = stmt.where(Product.id != exclude_id)
        return session.scalar(stmt)

    def list_stock_movements(
        self, session: Session, product_id: int, limit: int = 100
    ) -> list[dict]:
        rows = session.execute(
            select(
                StockMovement.id,
                StockMovement.product_id,
                StockMovement.movement_type,
                StockMovement.quantity_change,
                StockMovement.quantity_before,
                StockMovement.quantity_after,
                StockMovement.unit_cost,
                StockMovement.reference_type,
                StockMovement.reference_id,
                StockMovement.notes,
                StockMovement.created_at,
                User.username.label("username"),
                User.full_name.label("user_full_name"),
            )
            .outerjoin(User, StockMovement.created_by_id == User.id)
            .where(StockMovement.product_id == product_id)
            .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
            .limit(limit)
        ).all()
        return [
            {
                "id": r.id,
                "product_id": r.product_id,
                "movement_type": r.movement_type,
                "quantity_change": int(r.quantity_change),
                "quantity_before": int(r.quantity_before),
                "quantity_after": int(r.quantity_after),
                "unit_cost": Decimal(str(r.unit_cost)) if r.unit_cost is not None else None,
                "reference_type": r.reference_type,
                "reference_id": r.reference_id,
                "notes": r.notes,
                "created_at": r.created_at,
                "username": r.username or "system",
                "user_full_name": r.user_full_name or "System",
            }
            for r in rows
        ]

    def list_active_suppliers(
        self, session: Session, include_supplier_id: int | None = None
    ) -> list[Supplier]:
        stmt = select(Supplier)
        if include_supplier_id is not None:
            stmt = stmt.where(
                Supplier.is_active.is_(True) | (Supplier.id == include_supplier_id)
            )
        else:
            stmt = stmt.where(Supplier.is_active.is_(True))
        return list(session.scalars(stmt.order_by(Supplier.name.asc())).all())
