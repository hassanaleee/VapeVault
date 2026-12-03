"""Expense and expense-category management service with audit logging."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from database.connection import DatabaseManager
from database.models import Expense, ExpenseCategory, Supplier, utc_now
from repositories.expense_repository import ExpenseRepository
from repositories.user_repository import UserRepository
from services.auth_service import (
    AuthenticatedUser,
    require_active_permission,
    require_any_active_permission,
)
from services.exceptions import DuplicateError, NotFoundError, PermissionDeniedError, ValidationError
from utils.datetime_utils import utc_naive_to_local


TWO_PLACES = Decimal("0.01")


def _parse_amount(raw: Decimal | str | float | int) -> Decimal:
    try:
        val = Decimal(str(raw)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("Expense amount must be a valid monetary value.") from exc
    if val <= Decimal("0.00"):
        raise ValidationError("Expense amount must be greater than zero.")
    return val


@dataclass(frozen=True)
class ExpenseCategorySummary:
    id: int
    name: str
    description: str
    is_active: bool
    expense_count: int
    total_amount: Decimal
    created_at: datetime


@dataclass(frozen=True)
class ExpenseItem:
    id: int
    title: str
    category: str
    amount: Decimal
    expense_date: date
    payment_method: str
    description: str
    notes: str
    supplier_id: int | None
    supplier_name: str
    is_active: bool
    is_voided: bool
    void_reason: str
    voided_by_name: str
    voided_at: datetime | None
    created_by_name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PaginatedExpenses:
    items: list[ExpenseItem]
    total_count: int
    filtered_total: Decimal


@dataclass(frozen=True)
class ExpenseInput:
    title: str
    category: str
    amount: Decimal | str | float
    expense_date: date
    payment_method: str = "Cash"
    description: str = ""
    notes: str = ""
    supplier_id: int | None = None


class ExpenseService:
    """Manages operating expenses and expense categories without touching inventory."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._repo = ExpenseRepository()
        self._users = UserRepository()

    def list_categories(
        self,
        *,
        search: str = "",
        status_filter: str = "active",
        user: AuthenticatedUser | None = None,
    ) -> list[ExpenseCategorySummary]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_expenses", "can_view_reports"),
                    "You do not have permission to view expense categories.",
                )
            rows = self._repo.list_categories(
                session, search=search, status_filter=status_filter
            )
            return [
                ExpenseCategorySummary(
                    id=r["id"],
                    name=r["name"],
                    description=r["description"],
                    is_active=r["is_active"],
                    expense_count=r["expense_count"],
                    total_amount=r["total_amount"],
                    created_at=utc_naive_to_local(r["created_at"]),
                )
                for r in rows
            ]

    def list_category_choices(
        self, include_name: str | None = None, *, user: AuthenticatedUser | None = None
    ) -> list[str]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_expenses", "can_view_reports"),
                    "You do not have permission to view expense categories.",
                )
            return self._repo.list_active_category_names(session, include_name=include_name)

    def create_category(
        self, user: AuthenticatedUser, *, name: str, description: str = ""
    ) -> ExpenseCategorySummary:
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to manage expense categories.",
        )
        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Category name is required.")
        if len(clean_name) > 80:
            raise ValidationError("Category name must be 80 characters or fewer.")

        with self._db.session_scope() as session:
            if self._repo.get_category_by_name_ci(session, clean_name) is not None:
                raise DuplicateError(f"Expense category '{clean_name}' already exists.")

            cat = ExpenseCategory(
                name=clean_name,
                description=description.strip(),
                is_active=True,
            )
            session.add(cat)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="expense_category_created",
                entity_type="expense_category",
                entity_id=str(cat.id),
                details=f"Created expense category '{cat.name}'",
            )
            return ExpenseCategorySummary(
                id=cat.id,
                name=cat.name,
                description=cat.description,
                is_active=cat.is_active,
                expense_count=0,
                total_amount=Decimal("0.00"),
                created_at=utc_naive_to_local(cat.created_at),
            )

    def update_category(
        self, user: AuthenticatedUser, category_id: int, *, name: str, description: str = ""
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to manage expense categories.",
        )
        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Category name is required.")

        with self._db.session_scope() as session:
            cat = self._repo.get_category_by_id(session, category_id)
            if cat is None:
                raise NotFoundError("Expense category not found.")
            if (
                self._repo.get_category_by_name_ci(session, clean_name, exclude_id=category_id)
                is not None
            ):
                raise DuplicateError(f"Another expense category named '{clean_name}' exists.")

            old_name = cat.name
            cat.name = clean_name
            cat.description = description.strip()
            session.add(cat)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="expense_category_updated",
                entity_type="expense_category",
                entity_id=str(cat.id),
                details=f"Updated expense category '{old_name}' -> '{cat.name}'",
            )

    def set_category_active(
        self, user: AuthenticatedUser, category_id: int, is_active: bool
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to manage expense categories.",
        )

        with self._db.session_scope() as session:
            cat = self._repo.get_category_by_id(session, category_id)
            if cat is None:
                raise NotFoundError("Expense category not found.")
            cat.is_active = bool(is_active)
            session.add(cat)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="expense_category_reactivated" if is_active else "expense_category_archived",
                entity_type="expense_category",
                entity_id=str(cat.id),
                details=f"{'Reactivated' if is_active else 'Archived'} expense category '{cat.name}'",
            )

    def list_expenses(
        self,
        *,
        search: str = "",
        category: str = "all",
        start_date: date | None = None,
        end_date: date | None = None,
        active_filter: str = "active",
        limit: int = 50,
        offset: int = 0,
        user: AuthenticatedUser | None = None,
    ) -> PaginatedExpenses:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_expenses", "can_view_reports"),
                    "You do not have permission to view operating expenses.",
                )
            rows, total, filtered_total = self._repo.list_expenses(
                session,
                search=search,
                category=category,
                start_date=start_date,
                end_date=end_date,
                active_filter=active_filter,
                limit=limit,
                offset=offset,
            )
            items = [
                ExpenseItem(
                    id=r["id"],
                    title=r["title"],
                    category=r["category"],
                    amount=r["amount"],
                    expense_date=r["expense_date"],
                    payment_method=r["payment_method"],
                    description=r["description"],
                    notes=r["notes"],
                    supplier_id=r["supplier_id"],
                    supplier_name=r["supplier_name"],
                    is_active=r["is_active"],
                    is_voided=r["is_voided"],
                    void_reason=r["void_reason"],
                    voided_by_name=r["voided_by_name"],
                    voided_at=(
                        utc_naive_to_local(r["voided_at"]) if r["voided_at"] else None
                    ),
                    created_by_name=r["created_by_name"],
                    created_at=utc_naive_to_local(r["created_at"]),
                    updated_at=utc_naive_to_local(r["updated_at"]),
                )
                for r in rows
            ]
            return PaginatedExpenses(
                items=items, total_count=total, filtered_total=filtered_total
            )

    def get_expense_detail(
        self, expense_id: int, *, user: AuthenticatedUser | None = None
    ) -> ExpenseItem:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_expenses", "can_view_reports"),
                    "You do not have permission to view expense details.",
                )
            e = self._repo.get_by_id(session, expense_id)
            if e is None:
                raise NotFoundError("Expense record not found.")
            return ExpenseItem(
                id=e.id,
                title=e.title,
                category=e.category,
                amount=Decimal(str(e.amount)),
                expense_date=e.expense_date,
                payment_method=e.payment_method,
                description=e.description,
                notes=e.notes,
                supplier_id=e.supplier_id,
                supplier_name=e.supplier.name if e.supplier else "—",
                is_active=e.is_active,
                is_voided=bool(e.is_voided),
                void_reason=e.void_reason or "",
                voided_by_name=e.voided_by.full_name if e.voided_by else "",
                voided_at=utc_naive_to_local(e.voided_at) if e.voided_at else None,
                created_by_name=e.created_by.full_name if e.created_by else "System",
                created_at=utc_naive_to_local(e.created_at),
                updated_at=utc_naive_to_local(e.updated_at),
            )

    def create_expense(self, user: AuthenticatedUser, data: ExpenseInput) -> ExpenseItem:
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to record expenses.",
        )

        clean_title = data.title.strip()
        clean_cat = data.category.strip()
        if not clean_title:
            raise ValidationError("Expense title is required.")
        if not clean_cat:
            raise ValidationError("Expense category is required.")
        amount = _parse_amount(data.amount)

        with self._db.session_scope() as session:
            if data.supplier_id is not None and session.get(Supplier, data.supplier_id) is None:
                raise ValidationError("Selected supplier does not exist.")

            expense = Expense(
                title=clean_title,
                category=clean_cat,
                amount=amount,
                expense_date=data.expense_date,
                payment_method=data.payment_method.strip() or "Cash",
                description=data.description.strip(),
                notes=data.notes.strip(),
                supplier_id=data.supplier_id,
                is_active=True,
                created_by_id=user.id,
            )
            session.add(expense)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="expense_created",
                entity_type="expense",
                entity_id=str(expense.id),
                details=f"Recorded expense '{expense.title}' ({expense.category}) amount={amount}",
            )
            expense_id = expense.id

        return self.get_expense_detail(expense_id)

    def update_expense(
        self, user: AuthenticatedUser, expense_id: int, data: ExpenseInput
    ) -> ExpenseItem:
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to edit expenses.",
        )

        clean_title = data.title.strip()
        clean_cat = data.category.strip()
        if not clean_title:
            raise ValidationError("Expense title is required.")
        if not clean_cat:
            raise ValidationError("Expense category is required.")
        amount = _parse_amount(data.amount)

        with self._db.session_scope() as session:
            expense = self._repo.get_by_id(session, expense_id)
            if expense is None:
                raise NotFoundError("Expense record not found.")
            if expense.is_voided:
                raise ValidationError("Voided expenses cannot be edited.")
            if data.supplier_id is not None and session.get(Supplier, data.supplier_id) is None:
                raise ValidationError("Selected supplier does not exist.")

            old_amt = Decimal(str(expense.amount))
            expense.title = clean_title
            expense.category = clean_cat
            expense.amount = amount
            expense.expense_date = data.expense_date
            expense.payment_method = data.payment_method.strip() or "Cash"
            expense.description = data.description.strip()
            expense.notes = data.notes.strip()
            expense.supplier_id = data.supplier_id
            session.add(expense)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="expense_updated",
                entity_type="expense",
                entity_id=str(expense.id),
                details=f"Updated expense '{expense.title}' amount {old_amt} -> {amount}",
            )

        return self.get_expense_detail(expense_id)

    def set_expense_active(
        self, user: AuthenticatedUser, expense_id: int, is_active: bool
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to archive expenses.",
        )

        with self._db.session_scope() as session:
            expense = self._repo.get_by_id(session, expense_id)
            if expense is None:
                raise NotFoundError("Expense record not found.")
            if expense.is_voided:
                raise ValidationError("Voided expenses cannot be archived or restored.")

            expense.is_active = bool(is_active)
            session.add(expense)

            action = "expense_reactivated" if is_active else "expense_archived"
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action=action,
                entity_type="expense",
                entity_id=str(expense.id),
                details=(
                    f"{'Reactivated' if is_active else 'Archived'} expense "
                    f"'{expense.title}' ({expense.amount})"
                ),
            )

    def void_expense(
        self, user: AuthenticatedUser, expense_id: int, reason: str
    ) -> ExpenseItem:
        """Explicitly void/reverse an expense with a mandatory reason and audit log."""
        require_active_permission(
            self._db,
            user,
            "can_manage_expenses",
            "You do not have permission to void expenses.",
        )

        clean_reason = reason.strip()
        if not clean_reason:
            raise ValidationError("A void reason is required to reverse an expense.")

        with self._db.session_scope() as session:
            expense = self._repo.get_by_id(session, expense_id)
            if expense is None:
                raise NotFoundError("Expense record not found.")
            if expense.is_voided:
                raise ValidationError("This expense has already been voided.")

            expense.is_voided = True
            expense.void_reason = clean_reason
            expense.voided_by_id = user.id
            expense.voided_at = utc_now()
            session.add(expense)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="expense_voided",
                entity_type="expense",
                entity_id=str(expense.id),
                details=(
                    f"Voided expense '{expense.title}' amount={expense.amount} "
                    f"reason='{clean_reason}'"
                ),
            )

        return self.get_expense_detail(expense_id)
