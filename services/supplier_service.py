"""Supplier management business logic, validation, and financial summaries."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from database.connection import DatabaseManager
from database.models import Supplier
from repositories.supplier_repository import SupplierRepository
from repositories.user_repository import UserRepository
from services.auth_service import (
    AuthenticatedUser,
    require_active_permission,
    require_any_active_permission,
)
from services.exceptions import DuplicateError, NotFoundError, PermissionDeniedError, ValidationError
from utils.datetime_utils import utc_naive_to_local


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_RE = re.compile(r"^[0-9+\-\s().]+$")


@dataclass(frozen=True)
class SupplierSummary:
    id: int
    name: str
    contact_person: str
    phone: str
    email: str
    address: str
    city: str
    notes: str
    is_active: bool
    created_at: datetime
    purchase_count: int
    total_purchase_value: Decimal
    total_paid: Decimal
    outstanding_balance: Decimal
    pending_commitments: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class SupplierPurchaseRow:
    id: int
    purchase_number: str
    purchase_date: date
    invoice_number: str
    status: str
    payment_status: str
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_balance: Decimal
    created_at: datetime


@dataclass(frozen=True)
class SupplierChoice:
    id: int
    name: str


@dataclass(frozen=True)
class SupplierInput:
    name: str
    contact_person: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    city: str = ""
    notes: str = ""


def _validate_supplier_input(data: SupplierInput) -> SupplierInput:
    clean_name = data.name.strip()
    if not clean_name:
        raise ValidationError("Supplier name is required.")
    if len(clean_name) > 160:
        raise ValidationError("Supplier name must be 160 characters or fewer.")

    clean_phone = data.phone.strip()
    if clean_phone:
        if not _PHONE_ALLOWED_RE.match(clean_phone) or sum(c.isdigit() for c in clean_phone) < 7:
            raise ValidationError(
                "Phone number must contain at least 7 digits and valid phone characters."
            )

    clean_email = data.email.strip()
    if clean_email and not _EMAIL_RE.match(clean_email):
        raise ValidationError("Please enter a valid email address.")

    return SupplierInput(
        name=clean_name,
        contact_person=data.contact_person.strip(),
        phone=clean_phone,
        email=clean_email,
        address=data.address.strip(),
        city=data.city.strip(),
        notes=data.notes.strip(),
    )


class SupplierService:
    """Manages wholesale suppliers, contact details, and payable summaries."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._suppliers = SupplierRepository()
        self._users = UserRepository()

    def list_suppliers(
        self,
        *,
        search: str = "",
        status_filter: str = "active",
        user: AuthenticatedUser | None = None,
    ) -> list[SupplierSummary]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_suppliers", "can_manage_purchases", "can_view_reports"),
                    "You do not have permission to view supplier accounts and payables.",
                )
            rows = self._suppliers.list_suppliers(
                session, search=search, status_filter=status_filter
            )
            return [
                SupplierSummary(
                    id=r["id"],
                    name=r["name"],
                    contact_person=r["contact_person"],
                    phone=r["phone"],
                    email=r["email"],
                    address=r["address"],
                    city=r["city"],
                    notes=r["notes"],
                    is_active=r["is_active"],
                    created_at=utc_naive_to_local(r["created_at"]),
                    purchase_count=r["purchase_count"],
                    total_purchase_value=r["total_purchase_value"],
                    total_paid=r["total_paid"],
                    outstanding_balance=r["outstanding_balance"],
                    pending_commitments=r["pending_commitments"],
                )
                for r in rows
            ]

    def list_active_choices(
        self, *, user: AuthenticatedUser | None = None
    ) -> list[SupplierChoice]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    (
                        "can_manage_suppliers",
                        "can_manage_purchases",
                        "can_manage_inventory",
                        "can_manage_expenses",
                    ),
                    "You do not have permission to list wholesale suppliers.",
                )
            rows = self._suppliers.list_active_choices(session)
            return [SupplierChoice(id=s.id, name=s.name) for s in rows]

    def get_supplier_purchases(
        self, supplier_id: int, *, user: AuthenticatedUser | None = None
    ) -> list[SupplierPurchaseRow]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_suppliers", "can_manage_purchases", "can_view_reports"),
                    "You do not have permission to view supplier purchase history.",
                )
            rows = self._suppliers.get_supplier_purchases(session, supplier_id)
            return [
                SupplierPurchaseRow(
                    id=r["id"],
                    purchase_number=r["purchase_number"],
                    purchase_date=r["purchase_date"],
                    invoice_number=r["invoice_number"],
                    status=r["status"],
                    payment_status=r["payment_status"],
                    total_amount=r["total_amount"],
                    paid_amount=r["paid_amount"],
                    outstanding_balance=r["outstanding_balance"],
                    created_at=utc_naive_to_local(r["created_at"]),
                )
                for r in rows
            ]

    def create_supplier(
        self, user: AuthenticatedUser, data: SupplierInput
    ) -> SupplierSummary:
        require_active_permission(
            self._db, user, "can_manage_suppliers", "You do not have permission to manage suppliers."
        )

        clean = _validate_supplier_input(data)
        with self._db.session_scope() as session:
            if self._suppliers.get_by_name_ci(session, clean.name) is not None:
                raise DuplicateError(f"A supplier named '{clean.name}' already exists.")

            supplier = Supplier(
                name=clean.name,
                contact_person=clean.contact_person,
                phone=clean.phone,
                email=clean.email,
                address=clean.address,
                city=clean.city,
                notes=clean.notes,
                is_active=True,
            )
            session.add(supplier)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="supplier_created",
                entity_type="supplier",
                entity_id=str(supplier.id),
                details=f"Created supplier '{supplier.name}'",
            )

            return SupplierSummary(
                id=supplier.id,
                name=supplier.name,
                contact_person=supplier.contact_person,
                phone=supplier.phone,
                email=supplier.email,
                address=supplier.address,
                city=supplier.city,
                notes=supplier.notes,
                is_active=supplier.is_active,
                created_at=utc_naive_to_local(supplier.created_at),
                purchase_count=0,
                total_purchase_value=Decimal("0.00"),
                total_paid=Decimal("0.00"),
                outstanding_balance=Decimal("0.00"),
                pending_commitments=Decimal("0.00"),
            )

    def update_supplier(
        self, user: AuthenticatedUser, supplier_id: int, data: SupplierInput
    ) -> None:
        require_active_permission(
            self._db, user, "can_manage_suppliers", "You do not have permission to edit suppliers."
        )

        clean = _validate_supplier_input(data)
        with self._db.session_scope() as session:
            supplier = self._suppliers.get_by_id(session, supplier_id)
            if supplier is None:
                raise NotFoundError("Supplier not found.")

            if (
                self._suppliers.get_by_name_ci(session, clean.name, exclude_id=supplier_id)
                is not None
            ):
                raise DuplicateError(f"Another supplier named '{clean.name}' already exists.")

            old_name = supplier.name
            supplier.name = clean.name
            supplier.contact_person = clean.contact_person
            supplier.phone = clean.phone
            supplier.email = clean.email
            supplier.address = clean.address
            supplier.city = clean.city
            supplier.notes = clean.notes
            session.add(supplier)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="supplier_updated",
                entity_type="supplier",
                entity_id=str(supplier.id),
                details=f"Updated supplier '{old_name}' -> '{supplier.name}'",
            )

    def set_supplier_active(
        self, user: AuthenticatedUser, supplier_id: int, is_active: bool
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_suppliers",
            "You do not have permission to archive suppliers.",
        )

        with self._db.session_scope() as session:
            supplier = self._suppliers.get_by_id(session, supplier_id)
            if supplier is None:
                raise NotFoundError("Supplier not found.")

            supplier.is_active = bool(is_active)
            session.add(supplier)

            action = "supplier_reactivated" if is_active else "supplier_archived"
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action=action,
                entity_type="supplier",
                entity_id=str(supplier.id),
                details=f"{'Reactivated' if is_active else 'Archived'} supplier '{supplier.name}'",
            )
