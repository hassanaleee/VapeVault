"""Supplier repository for CRUD, search, and purchase/payable aggregations."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from database.models import Purchase, Supplier


TWO_PLACES = Decimal("0.01")


class SupplierRepository:
    """Data-access operations for Supplier records and canonical payable aggregations."""

    def get_supplier_payable_aggregates(self, session: Session) -> dict[int, dict]:
        """Compute canonical per-supplier purchase totals, payables (received POs only), and draft commitments.

        Only received purchases count toward actual outstanding debt and purchase value.
        Cancelled purchases are excluded completely, and draft purchases are reported separately
        as pending_commitments.
        """
        rows = session.execute(
            select(
                Purchase.supplier_id,
                func.coalesce(
                    func.sum(case((Purchase.status == "received", 1), else_=0)), 0
                ).label("received_count"),
                func.coalesce(
                    func.sum(
                        case(
                            (Purchase.status == "received", Purchase.total_amount),
                            else_=Decimal("0.00"),
                        )
                    ),
                    Decimal("0.00"),
                ).label("received_value"),
                func.coalesce(
                    func.sum(
                        case(
                            (Purchase.status == "received", Purchase.paid_amount),
                            else_=Decimal("0.00"),
                        )
                    ),
                    Decimal("0.00"),
                ).label("received_paid"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                Purchase.status == "received",
                                Purchase.total_amount - Purchase.paid_amount,
                            ),
                            else_=Decimal("0.00"),
                        )
                    ),
                    Decimal("0.00"),
                ).label("outstanding_balance"),
                func.coalesce(
                    func.sum(
                        case(
                            (Purchase.status == "draft", Purchase.total_amount),
                            else_=Decimal("0.00"),
                        )
                    ),
                    Decimal("0.00"),
                ).label("pending_commitments"),
            ).group_by(Purchase.supplier_id)
        ).all()

        agg: dict[int, dict] = {}
        for r in rows:
            agg[int(r.supplier_id)] = {
                "received_count": int(r.received_count or 0),
                "received_value": Decimal(str(r.received_value or "0.00")).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                ),
                "received_paid": Decimal(str(r.received_paid or "0.00")).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                ),
                "outstanding_balance": max(
                    Decimal("0.00"),
                    Decimal(str(r.outstanding_balance or "0.00")).quantize(
                        TWO_PLACES, rounding=ROUND_HALF_UP
                    ),
                ),
                "pending_commitments": Decimal(str(r.pending_commitments or "0.00")).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                ),
            }
        return agg

    def get_total_payables_and_commitments(
        self, session: Session
    ) -> tuple[Decimal, Decimal]:
        """Return system-wide (actual_outstanding_payables, pending_draft_commitments)."""
        aggs = self.get_supplier_payable_aggregates(session)
        total_out = sum(
            (v["outstanding_balance"] for v in aggs.values()), Decimal("0.00")
        ).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        total_drafts = sum(
            (v["pending_commitments"] for v in aggs.values()), Decimal("0.00")
        ).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        return total_out, total_drafts

    def list_suppliers(
        self,
        session: Session,
        *,
        search: str = "",
        status_filter: str = "active",
    ) -> list[dict]:
        aggs = self.get_supplier_payable_aggregates(session)

        stmt = select(Supplier)

        if status_filter == "active":
            stmt = stmt.where(Supplier.is_active.is_(True))
        elif status_filter == "archived":
            stmt = stmt.where(Supplier.is_active.is_(False))

        if search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    Supplier.name.ilike(term),
                    Supplier.contact_person.ilike(term),
                    Supplier.phone.ilike(term),
                    Supplier.city.ilike(term),
                )
            )

        stmt = stmt.order_by(Supplier.is_active.desc(), Supplier.name.asc())
        suppliers = list(session.scalars(stmt).all())
        result: list[dict] = []
        for s in suppliers:
            metrics = aggs.get(s.id)
            result.append(
                {
                    "id": s.id,
                    "name": s.name,
                    "contact_person": s.contact_person,
                    "phone": s.phone,
                    "email": s.email,
                    "address": s.address,
                    "city": s.city,
                    "notes": s.notes,
                    "is_active": bool(s.is_active),
                    "created_at": s.created_at,
                    "purchase_count": metrics["received_count"] if metrics else 0,
                    "total_purchase_value": (
                        metrics["received_value"] if metrics else Decimal("0.00")
                    ),
                    "total_paid": metrics["received_paid"] if metrics else Decimal("0.00"),
                    "outstanding_balance": (
                        metrics["outstanding_balance"] if metrics else Decimal("0.00")
                    ),
                    "pending_commitments": (
                        metrics["pending_commitments"] if metrics else Decimal("0.00")
                    ),
                }
            )
        return result

    def list_active_choices(self, session: Session) -> list[Supplier]:
        stmt = (
            select(Supplier)
            .where(Supplier.is_active.is_(True))
            .order_by(Supplier.name.asc())
        )
        return list(session.scalars(stmt).all())

    def get_by_id(self, session: Session, supplier_id: int) -> Supplier | None:
        return session.get(Supplier, supplier_id)

    def get_by_name_ci(
        self, session: Session, name: str, exclude_id: int | None = None
    ) -> Supplier | None:
        stmt = select(Supplier).where(func.lower(Supplier.name) == name.strip().lower())
        if exclude_id is not None:
            stmt = stmt.where(Supplier.id != exclude_id)
        return session.scalar(stmt)

    def get_supplier_purchases(self, session: Session, supplier_id: int) -> list[dict]:
        rows = session.execute(
            select(
                Purchase.id,
                Purchase.purchase_number,
                Purchase.purchase_date,
                Purchase.invoice_number,
                Purchase.status,
                Purchase.payment_status,
                Purchase.total_amount,
                Purchase.paid_amount,
                Purchase.created_at,
            )
            .where(Purchase.supplier_id == supplier_id)
            .order_by(Purchase.purchase_date.desc(), Purchase.id.desc())
        ).all()
        return [
            {
                "id": r.id,
                "purchase_number": r.purchase_number,
                "purchase_date": r.purchase_date,
                "invoice_number": r.invoice_number,
                "status": r.status,
                "payment_status": r.payment_status,
                "total_amount": Decimal(str(r.total_amount)),
                "paid_amount": Decimal(str(r.paid_amount)),
                "outstanding_balance": (
                    max(
                        Decimal("0.00"),
                        Decimal(str(r.total_amount)) - Decimal(str(r.paid_amount)),
                    )
                    if r.status == "received"
                    else Decimal("0.00")
                ),
                "created_at": r.created_at,
            }
            for r in rows
        ]
