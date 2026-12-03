"""Purchase order, purchase line-item, and supplier payment repository."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from database.models import Brand, Product, Purchase, PurchaseItem, Supplier, SupplierPayment


class PurchaseRepository:
    """Data-access operations for Purchase, PurchaseItem, and SupplierPayment."""

    def list_purchases(
        self,
        session: Session,
        *,
        search: str = "",
        status_filter: str = "all",
        payment_filter: str = "all",
        supplier_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        item_count_sub = (
            select(
                PurchaseItem.purchase_id.label("purchase_id"),
                func.count(PurchaseItem.id).label("line_count"),
                func.coalesce(func.sum(PurchaseItem.quantity), 0).label("total_units"),
            )
            .group_by(PurchaseItem.purchase_id)
            .subquery()
        )

        base = (
            select(
                Purchase.id,
                Purchase.purchase_number,
                Purchase.supplier_id,
                Supplier.name.label("supplier_name"),
                Purchase.purchase_date,
                Purchase.invoice_number,
                Purchase.status,
                Purchase.payment_status,
                Purchase.payment_method,
                Purchase.subtotal,
                Purchase.discount_amount,
                Purchase.additional_charges,
                Purchase.total_amount,
                Purchase.paid_amount,
                Purchase.received_at,
                Purchase.created_at,
                func.coalesce(item_count_sub.c.line_count, 0).label("line_count"),
                func.coalesce(item_count_sub.c.total_units, 0).label("total_units"),
            )
            .join(Supplier, Purchase.supplier_id == Supplier.id)
            .outerjoin(item_count_sub, Purchase.id == item_count_sub.c.purchase_id)
        )

        conditions = []
        if status_filter != "all":
            conditions.append(Purchase.status == status_filter)
        if payment_filter != "all":
            conditions.append(Purchase.payment_status == payment_filter)
        if supplier_id is not None:
            conditions.append(Purchase.supplier_id == supplier_id)
        if search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    Purchase.purchase_number.ilike(term),
                    Purchase.invoice_number.ilike(term),
                    Supplier.name.ilike(term),
                )
            )

        if conditions:
            base = base.where(*conditions)

        total_count = int(session.scalar(select(func.count()).select_from(base.subquery())) or 0)
        stmt = (
            base.order_by(Purchase.purchase_date.desc(), Purchase.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = session.execute(stmt).all()

        items: list[dict] = []
        for r in rows:
            total_amt = Decimal(str(r.total_amount))
            paid_amt = Decimal(str(r.paid_amount))
            items.append(
                {
                    "id": r.id,
                    "purchase_number": r.purchase_number,
                    "supplier_id": r.supplier_id,
                    "supplier_name": r.supplier_name,
                    "purchase_date": r.purchase_date,
                    "invoice_number": r.invoice_number,
                    "status": r.status,
                    "payment_status": r.payment_status,
                    "payment_method": r.payment_method,
                    "subtotal": Decimal(str(r.subtotal)),
                    "discount_amount": Decimal(str(r.discount_amount)),
                    "additional_charges": Decimal(str(r.additional_charges)),
                    "total_amount": total_amt,
                    "paid_amount": paid_amt,
                    "outstanding_balance": max(Decimal("0.00"), total_amt - paid_amt),
                    "line_count": int(r.line_count or 0),
                    "total_units": int(r.total_units or 0),
                    "received_at": r.received_at,
                    "created_at": r.created_at,
                }
            )
        return items, total_count

    def get_by_id(self, session: Session, purchase_id: int) -> Purchase | None:
        stmt = (
            select(Purchase)
            .options(
                joinedload(Purchase.supplier),
                joinedload(Purchase.items),
                joinedload(Purchase.payments).joinedload(SupplierPayment.created_by),
                joinedload(Purchase.created_by),
                joinedload(Purchase.received_by),
            )
            .where(Purchase.id == purchase_id)
        )
        return session.scalar(stmt)

    def generate_next_purchase_number(self, session: Session, purchase_date: date) -> str:
        prefix = f"PO-{purchase_date.strftime('%Y%m%d')}-"
        existing = session.scalars(
            select(Purchase.purchase_number).where(Purchase.purchase_number.like(f"{prefix}%"))
        ).all()
        max_seq = 0
        for num in existing:
            suffix = num[len(prefix) :]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
        return f"{prefix}{max_seq + 1:04d}"

    def get_payment_by_idempotency_key(
        self, session: Session, idempotency_key: str
    ) -> SupplierPayment | None:
        return session.scalar(
            select(SupplierPayment).where(SupplierPayment.idempotency_key == idempotency_key)
        )

    def list_product_choices(self, session: Session) -> list[dict]:
        rows = session.execute(
            select(
                Product.id,
                Product.name,
                Product.sku,
                Brand.name.label("brand_name"),
                Product.variant,
                Product.quantity,
                Product.purchase_price,
            )
            .join(Brand, Product.brand_id == Brand.id)
            .where(Product.is_active.is_(True))
            .order_by(Product.name.asc())
        ).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "sku": r.sku,
                "brand_name": r.brand_name,
                "variant": r.variant,
                "quantity": int(r.quantity),
                "purchase_price": Decimal(str(r.purchase_price)),
            }
            for r in rows
        ]
