"""Repository for operating expenses and configurable expense categories."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, aliased, joinedload

from database.models import Expense, ExpenseCategory, Supplier, User


class ExpenseRepository:
    """Data-access operations for Expense and ExpenseCategory records."""

    def list_categories(
        self,
        session: Session,
        *,
        search: str = "",
        status_filter: str = "active",
    ) -> list[dict]:
        exp_sub = (
            select(
                func.lower(Expense.category).label("cat_key"),
                func.count(Expense.id).label("expense_count"),
                func.coalesce(func.sum(Expense.amount), Decimal("0.00")).label("total_amount"),
            )
            .where(Expense.is_voided.is_(False))
            .group_by(func.lower(Expense.category))
            .subquery()
        )

        stmt = select(
            ExpenseCategory.id,
            ExpenseCategory.name,
            ExpenseCategory.description,
            ExpenseCategory.is_active,
            ExpenseCategory.created_at,
            func.coalesce(exp_sub.c.expense_count, 0).label("expense_count"),
            func.coalesce(exp_sub.c.total_amount, Decimal("0.00")).label("total_amount"),
        ).outerjoin(exp_sub, func.lower(ExpenseCategory.name) == exp_sub.c.cat_key)

        if status_filter == "active":
            stmt = stmt.where(ExpenseCategory.is_active.is_(True))
        elif status_filter == "archived":
            stmt = stmt.where(ExpenseCategory.is_active.is_(False))

        if search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                ExpenseCategory.name.ilike(term) | ExpenseCategory.description.ilike(term)
            )

        rows = session.execute(
            stmt.order_by(ExpenseCategory.is_active.desc(), ExpenseCategory.name.asc())
        ).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "is_active": bool(r.is_active),
                "created_at": r.created_at,
                "expense_count": int(r.expense_count or 0),
                "total_amount": Decimal(str(r.total_amount or "0.00")),
            }
            for r in rows
        ]

    def list_active_category_names(
        self, session: Session, include_name: str | None = None
    ) -> list[str]:
        rows = list(
            session.scalars(
                select(ExpenseCategory.name)
                .where(ExpenseCategory.is_active.is_(True))
                .order_by(ExpenseCategory.name.asc())
            ).all()
        )
        if include_name and include_name not in rows:
            rows.append(include_name)
        return rows

    def get_category_by_id(self, session: Session, category_id: int) -> ExpenseCategory | None:
        return session.get(ExpenseCategory, category_id)

    def get_category_by_name_ci(
        self, session: Session, name: str, exclude_id: int | None = None
    ) -> ExpenseCategory | None:
        stmt = select(ExpenseCategory).where(
            func.lower(ExpenseCategory.name) == name.strip().lower()
        )
        if exclude_id is not None:
            stmt = stmt.where(ExpenseCategory.id != exclude_id)
        return session.scalar(stmt)

    def get_by_id(self, session: Session, expense_id: int) -> Expense | None:
        stmt = (
            select(Expense)
            .options(
                joinedload(Expense.supplier),
                joinedload(Expense.created_by),
                joinedload(Expense.voided_by),
            )
            .where(Expense.id == expense_id)
        )
        return session.scalar(stmt)

    def list_expenses(
        self,
        session: Session,
        *,
        search: str = "",
        category: str = "all",
        start_date: date | None = None,
        end_date: date | None = None,
        active_filter: str = "active",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict], int, Decimal]:
        void_user = aliased(User)
        base = (
            select(
                Expense.id,
                Expense.title,
                Expense.category,
                Expense.amount,
                Expense.expense_date,
                Expense.payment_method,
                Expense.description,
                Expense.notes,
                Expense.supplier_id,
                Supplier.name.label("supplier_name"),
                Expense.is_active,
                Expense.is_voided,
                Expense.void_reason,
                Expense.voided_at,
                User.full_name.label("created_by_name"),
                void_user.full_name.label("voided_by_name"),
                Expense.created_at,
                Expense.updated_at,
            )
            .outerjoin(Supplier, Expense.supplier_id == Supplier.id)
            .outerjoin(User, Expense.created_by_id == User.id)
            .outerjoin(void_user, Expense.voided_by_id == void_user.id)
        )

        conditions = []
        if active_filter == "active":
            conditions.append(Expense.is_active.is_(True))
            conditions.append(Expense.is_voided.is_(False))
        elif active_filter == "archived":
            conditions.append(Expense.is_active.is_(False))
            conditions.append(Expense.is_voided.is_(False))
        elif active_filter == "voided":
            conditions.append(Expense.is_voided.is_(True))

        if category and category != "all":
            conditions.append(func.lower(Expense.category) == category.strip().lower())

        if start_date is not None:
            conditions.append(Expense.expense_date >= start_date)
        if end_date is not None:
            conditions.append(Expense.expense_date <= end_date)

        if search.strip():
            term = f"%{search.strip()}%"
            conditions.append(
                or_(
                    Expense.title.ilike(term),
                    Expense.category.ilike(term),
                    Expense.description.ilike(term),
                    Expense.notes.ilike(term),
                    Supplier.name.ilike(term),
                )
            )

        if conditions:
            base = base.where(*conditions)

        sub = base.subquery()
        sum_expr = (
            func.coalesce(func.sum(sub.c.amount), Decimal("0.00"))
            if active_filter == "voided"
            else func.coalesce(
                func.sum(case((sub.c.is_voided.is_(False), sub.c.amount), else_=Decimal("0.00"))),
                Decimal("0.00"),
            )
        )
        agg = session.execute(
            select(
                func.count(sub.c.id).label("cnt"),
                sum_expr.label("total_amt"),
            )
        ).one()

        total_count = int(agg.cnt or 0)
        filtered_total = Decimal(str(agg.total_amt or "0.00"))

        rows = session.execute(
            base.order_by(Expense.expense_date.desc(), Expense.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()

        items = [
            {
                "id": r.id,
                "title": r.title,
                "category": r.category,
                "amount": Decimal(str(r.amount)),
                "expense_date": r.expense_date,
                "payment_method": r.payment_method,
                "description": r.description,
                "notes": r.notes,
                "supplier_id": r.supplier_id,
                "supplier_name": r.supplier_name or "—",
                "is_active": bool(r.is_active),
                "is_voided": bool(r.is_voided),
                "void_reason": r.void_reason or "",
                "voided_by_name": r.voided_by_name or "",
                "voided_at": r.voided_at,
                "created_by_name": r.created_by_name or "System",
                "created_at": r.created_at,
                "updated_at": r.updated_at,
            }
            for r in rows
        ]
        return items, total_count, filtered_total
