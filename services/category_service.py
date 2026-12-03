"""Category management business logic and validation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from database.connection import DatabaseManager
from database.models import Category
from repositories.category_repository import CategoryRepository
from repositories.user_repository import UserRepository
from services.auth_service import AuthenticatedUser, require_active_permission
from services.exceptions import DuplicateError, NotFoundError, PermissionDeniedError, ValidationError
from utils.datetime_utils import utc_naive_to_local


ATTRIBUTE_TEMPLATE_LABELS: dict[str, str] = {
    "eliquid": "E-liquids (Flavor, Size ml, Nicotine)",
    "disposable": "Disposable Devices (Model, Puffs, Variant)",
    "pod_system": "Pod Systems / Devices (Model, Compatibility, Color)",
    "coil": "Coils / Pods (Resistance, Compatibility)",
    "accessory": "Accessories / Batteries (Type, Specifications)",
    "general": "General (No extra attributes)",
}


@dataclass(frozen=True)
class CategorySummary:
    id: int
    name: str
    description: str
    attribute_type: str
    is_active: bool
    created_at: datetime
    product_count: int
    total_units: int


@dataclass(frozen=True)
class CategoryChoice:
    id: int
    name: str
    attribute_type: str
    is_active: bool


@dataclass(frozen=True)
class CategoryProductRow:
    id: int
    name: str
    sku: str
    brand_name: str
    variant: str
    quantity: int
    selling_price: Decimal
    is_active: bool


class CategoryService:
    """Manages product categories, attribute templates, and archival rules."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._categories = CategoryRepository()
        self._users = UserRepository()

    def list_categories(
        self, *, search: str = "", status_filter: str = "active"
    ) -> list[CategorySummary]:
        with self._db.session_scope() as session:
            rows = self._categories.list_categories(
                session, search=search, status_filter=status_filter
            )
            return [
                CategorySummary(
                    id=r["id"],
                    name=r["name"],
                    description=r["description"],
                    attribute_type=r["attribute_type"],
                    is_active=r["is_active"],
                    created_at=utc_naive_to_local(r["created_at"]),
                    product_count=r["product_count"],
                    total_units=r["total_units"],
                )
                for r in rows
            ]

    def list_category_choices(
        self, include_category_id: int | None = None
    ) -> list[CategoryChoice]:
        with self._db.session_scope() as session:
            rows = self._categories.list_active_choices(
                session, include_category_id=include_category_id
            )
            return [
                CategoryChoice(
                    id=c.id,
                    name=c.name,
                    attribute_type=c.attribute_type,
                    is_active=c.is_active,
                )
                for c in rows
            ]

    def get_category_products(self, category_id: int) -> list[CategoryProductRow]:
        with self._db.session_scope() as session:
            rows = self._categories.list_category_products(session, category_id)
            return [CategoryProductRow(**r) for r in rows]

    def create_category(
        self,
        user: AuthenticatedUser,
        *,
        name: str,
        description: str = "",
        attribute_type: str = "general",
    ) -> CategorySummary:
        require_active_permission(
            self._db,
            user,
            "can_manage_categories",
            "You do not have permission to manage categories.",
        )

        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Category name is required.")
        if len(clean_name) > 120:
            raise ValidationError("Category name must be 120 characters or fewer.")
        if attribute_type not in ATTRIBUTE_TEMPLATE_LABELS:
            raise ValidationError("Invalid attribute template selected.")

        with self._db.session_scope() as session:
            if self._categories.get_by_name_ci(session, clean_name) is not None:
                raise DuplicateError(f"A category named '{clean_name}' already exists.")

            cat = Category(
                name=clean_name,
                description=description.strip(),
                attribute_type=attribute_type,
                is_active=True,
            )
            session.add(cat)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="category_created",
                entity_type="category",
                entity_id=str(cat.id),
                details=f"Created category '{cat.name}' ({cat.attribute_type})",
            )

            return CategorySummary(
                id=cat.id,
                name=cat.name,
                description=cat.description,
                attribute_type=cat.attribute_type,
                is_active=cat.is_active,
                created_at=utc_naive_to_local(cat.created_at),
                product_count=0,
                total_units=0,
            )

    def update_category(
        self,
        user: AuthenticatedUser,
        category_id: int,
        *,
        name: str,
        description: str = "",
        attribute_type: str = "general",
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_categories",
            "You do not have permission to manage categories.",
        )

        clean_name = name.strip()
        if not clean_name:
            raise ValidationError("Category name is required.")
        if len(clean_name) > 120:
            raise ValidationError("Category name must be 120 characters or fewer.")
        if attribute_type not in ATTRIBUTE_TEMPLATE_LABELS:
            raise ValidationError("Invalid attribute template selected.")

        with self._db.session_scope() as session:
            cat = self._categories.get_by_id(session, category_id)
            if cat is None:
                raise NotFoundError("Category not found.")

            if (
                self._categories.get_by_name_ci(session, clean_name, exclude_id=category_id)
                is not None
            ):
                raise DuplicateError(f"Another category named '{clean_name}' already exists.")

            old_name = cat.name
            cat.name = clean_name
            cat.description = description.strip()
            cat.attribute_type = attribute_type
            session.add(cat)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="category_updated",
                entity_type="category",
                entity_id=str(cat.id),
                details=f"Updated category '{old_name}' -> '{cat.name}'",
            )

    def set_category_active(
        self, user: AuthenticatedUser, category_id: int, is_active: bool
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_categories",
            "You do not have permission to archive/reactivate categories.",
        )

        with self._db.session_scope() as session:
            cat = self._categories.get_by_id(session, category_id)
            if cat is None:
                raise NotFoundError("Category not found.")

            cat.is_active = bool(is_active)
            session.add(cat)

            action = "category_reactivated" if is_active else "category_archived"
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action=action,
                entity_type="category",
                entity_id=str(cat.id),
                details=f"{'Reactivated' if is_active else 'Archived'} category '{cat.name}'",
            )
