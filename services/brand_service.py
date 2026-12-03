"""Brand management business logic and audit logging."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from database.connection import DatabaseManager
from database.models import Brand
from repositories.brand_repository import BrandRepository
from repositories.user_repository import UserRepository
from services.auth_service import (
    AuthenticatedUser,
    require_active_permission,
    require_any_active_permission,
)
from services.exceptions import DuplicateError, NotFoundError, PermissionDeniedError, ValidationError
from utils.datetime_utils import utc_naive_to_local


@dataclass(frozen=True)
class BrandSummary:
    id: int
    name: str
    description: str
    country_of_origin: str
    is_active: bool
    is_demo: bool
    created_at: datetime
    product_count: int
    total_units: int
    stock_valuation: Decimal
    units_sold: int
    sales_revenue: Decimal


@dataclass(frozen=True)
class BrandProductRow:
    id: int
    name: str
    sku: str
    category_name: str
    variant: str
    quantity: int
    purchase_price: Decimal
    selling_price: Decimal
    is_active: bool


@dataclass(frozen=True)
class BrandChoice:
    id: int
    name: str
    is_active: bool


class BrandService:
    """Manages retail vape brands, valuations, and archival rules."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._brands = BrandRepository()
        self._users = UserRepository()

    def list_brands(
        self,
        *,
        search: str = "",
        status_filter: str = "active",
        user: AuthenticatedUser | None = None,
    ) -> list[BrandSummary]:
        with self._db.session_scope() as session:
            allow_valuation = True
            if user is not None:
                live = require_any_active_permission(
                    session,
                    user,
                    ("can_manage_brands", "can_manage_inventory", "can_view_reports"),
                    "You do not have permission to view brand analytics.",
                )
                allow_valuation = live.has_permission("can_manage_inventory") or live.has_permission(
                    "can_view_reports"
                )
            rows = self._brands.list_brands(
                session, search=search, status_filter=status_filter
            )
            return [
                BrandSummary(
                    id=r["id"],
                    name=r["name"],
                    description=r["description"],
                    country_of_origin=r["country_of_origin"],
                    is_active=r["is_active"],
                    is_demo=r["is_demo"],
                    created_at=utc_naive_to_local(r["created_at"]),
                    product_count=r["product_count"],
                    total_units=r["total_units"],
                    stock_valuation=(
                        r["stock_valuation"] if allow_valuation else Decimal("0.00")
                    ),
                    units_sold=r["units_sold"],
                    sales_revenue=r["sales_revenue"],
                )
                for r in rows
            ]

    def list_brand_choices(
        self,
        include_brand_id: int | None = None,
        *,
        user: AuthenticatedUser | None = None,
    ) -> list[BrandChoice]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_brands", "can_manage_inventory", "can_manage_purchases"),
                    "You do not have permission to view brand choices.",
                )
            rows = self._brands.list_active_choices(session, include_brand_id=include_brand_id)
            return [BrandChoice(id=b.id, name=b.name, is_active=b.is_active) for b in rows]

    def get_brand_products(
        self, brand_id: int, *, user: AuthenticatedUser | None = None
    ) -> list[BrandProductRow]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_brands", "can_manage_inventory", "can_view_reports"),
                    "You do not have permission to inspect brand product stock.",
                )
            rows = self._brands.list_brand_products(session, brand_id)
            return [BrandProductRow(**r) for r in rows]

    def create_brand(
        self,
        user: AuthenticatedUser,
        *,
        name: str,
        description: str = "",
        country_of_origin: str = "",
    ) -> BrandSummary:
        require_active_permission(
            self._db, user, "can_manage_brands", "You do not have permission to manage brands."
        )

        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Brand name is required.")
        if len(clean_name) > 120:
            raise ValidationError("Brand name must be 120 characters or fewer.")

        with self._db.session_scope() as session:
            if self._brands.get_by_name_ci(session, clean_name) is not None:
                raise DuplicateError(f"A brand named '{clean_name}' already exists.")

            brand = Brand(
                name=clean_name,
                description=description.strip(),
                country_of_origin=country_of_origin.strip() or None,
                is_active=True,
                is_demo=False,
            )
            session.add(brand)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="brand_created",
                entity_type="brand",
                entity_id=str(brand.id),
                details=f"Created brand '{brand.name}'",
            )

            return BrandSummary(
                id=brand.id,
                name=brand.name,
                description=brand.description,
                country_of_origin=brand.country_of_origin or "",
                is_active=brand.is_active,
                is_demo=brand.is_demo,
                created_at=utc_naive_to_local(brand.created_at),
                product_count=0,
                total_units=0,
                stock_valuation=Decimal("0.00"),
                units_sold=0,
                sales_revenue=Decimal("0.00"),
            )

    def update_brand(
        self,
        user: AuthenticatedUser,
        brand_id: int,
        *,
        name: str,
        description: str = "",
        country_of_origin: str = "",
    ) -> None:
        require_active_permission(
            self._db, user, "can_manage_brands", "You do not have permission to manage brands."
        )

        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Brand name is required.")
        if len(clean_name) > 120:
            raise ValidationError("Brand name must be 120 characters or fewer.")

        with self._db.session_scope() as session:
            brand = self._brands.get_by_id(session, brand_id)
            if brand is None:
                raise NotFoundError("Brand not found.")

            if self._brands.get_by_name_ci(session, clean_name, exclude_id=brand_id) is not None:
                raise DuplicateError(f"Another brand named '{clean_name}' already exists.")

            old_name = brand.name
            brand.name = clean_name
            brand.description = description.strip()
            brand.country_of_origin = country_of_origin.strip() or None
            session.add(brand)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="brand_updated",
                entity_type="brand",
                entity_id=str(brand.id),
                details=f"Updated brand '{old_name}' -> '{brand.name}'",
            )

    def set_brand_active(
        self, user: AuthenticatedUser, brand_id: int, is_active: bool
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_brands",
            "You do not have permission to archive/reactivate brands.",
        )

        with self._db.session_scope() as session:
            brand = self._brands.get_by_id(session, brand_id)
            if brand is None:
                raise NotFoundError("Brand not found.")

            brand.is_active = bool(is_active)
            session.add(brand)

            action = "brand_reactivated" if is_active else "brand_archived"
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action=action,
                entity_type="brand",
                entity_id=str(brand.id),
                details=f"{'Reactivated' if is_active else 'Archived'} brand '{brand.name}'",
            )
