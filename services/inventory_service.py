"""Inventory management service: product lifecycle, attribute schemas, and stock ledger.

Design note on category-specific attributes:
Product-specific attributes (e-liquid flavor/bottle size/nicotine, disposable model/puffs,
pod compatibility/color, coil resistance/compatibility, accessory type/specs) are persisted
in the Product.attributes JSON column and strictly schema-validated here per Category.attribute_type.
This avoids sparse nullable-column bloat and EAV join complexity while remaining portable
across SQLite and PostgreSQL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from database.connection import DatabaseManager
from database.models import Product, StockMovement
from repositories.brand_repository import BrandRepository
from repositories.category_repository import CategoryRepository
from repositories.product_repository import ProductRepository
from repositories.user_repository import UserRepository
from services.auth_service import (
    AuthenticatedUser,
    require_active_permission,
    require_any_active_permission,
)
from services.exceptions import (
    DuplicateError,
    NotFoundError,
    PermissionDeniedError,
    StockConstraintError,
    ValidationError,
)
from utils.datetime_utils import utc_naive_to_local


MOVEMENT_LABELS: dict[str, str] = {
    "opening_stock": "Opening Stock",
    "initial": "Opening Stock",
    "stock_adjustment": "Stock Adjustment",
    "adjustment": "Stock Adjustment",
    "stock_received": "Stock Received",
    "purchase_receive": "Stock Received",
    "sale": "Sale",
    "return": "Return",
    "refund": "Return",
}


@dataclass(frozen=True)
class SupplierChoice:
    id: int
    name: str


@dataclass(frozen=True)
class ProductListItem:
    id: int
    name: str
    sku: str
    brand_id: int
    brand_name: str
    category_id: int
    category_name: str
    attribute_type: str
    supplier_id: int | None
    variant: str
    purchase_price: Decimal
    selling_price: Decimal
    quantity: int
    min_stock_threshold: int
    stock_valuation: Decimal
    is_active: bool
    is_demo: bool
    stock_status: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PaginatedProducts:
    items: list[ProductListItem]
    total_count: int


@dataclass(frozen=True)
class ProductDetail:
    id: int
    name: str
    sku: str
    barcode: str | None
    brand_id: int
    brand_name: str
    category_id: int
    category_name: str
    attribute_type: str
    supplier_id: int | None
    supplier_name: str
    variant: str
    description: str
    purchase_price: Decimal
    selling_price: Decimal
    quantity: int
    min_stock_threshold: int
    stock_valuation: Decimal
    attributes: dict[str, Any]
    is_active: bool
    is_demo: bool
    stock_status: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class StockMovementRow:
    id: int
    product_id: int
    movement_type: str
    movement_label: str
    quantity_change: int
    quantity_before: int
    quantity_after: int
    unit_cost: Decimal | None
    reference_type: str | None
    reference_id: int | None
    notes: str
    created_at: datetime
    username: str
    user_full_name: str


@dataclass(frozen=True)
class ProductInput:
    name: str
    sku: str
    brand_id: int | None
    category_id: int | None
    supplier_id: int | None = None
    variant: str = ""
    description: str = ""
    purchase_price: Decimal | str | float = Decimal("0.00")
    selling_price: Decimal | str | float = Decimal("0.00")
    initial_quantity: int = 0
    min_stock_threshold: int = 5
    is_active: bool = True
    attributes: dict[str, Any] = field(default_factory=dict)


def compute_stock_valuation(quantity: int, unit_cost: Decimal) -> Decimal:
    """Compute stock valuation from unrounded unit cost, rounded to 2 decimals at display/report."""
    return (Decimal(int(quantity)) * Decimal(str(unit_cost))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def compute_stock_status(quantity: int, min_threshold: int) -> str:
    """Return canonical stock status label for UI display."""
    if quantity <= 0:
        return "Out of Stock"
    if quantity <= min_threshold:
        return "Low Stock"
    return "In Stock"


def validate_category_attributes(
    attribute_type: str, raw_attributes: dict[str, Any]
) -> dict[str, Any]:
    """Validate and normalize product-specific attributes for the selected category."""
    attrs = raw_attributes or {}

    if attribute_type == "eliquid":
        flavor = str(attrs.get("flavor", "")).strip()
        if not flavor:
            raise ValidationError("E-liquids require a Flavor.")
        try:
            bottle_size = int(attrs.get("bottle_size_ml", 0))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Bottle size (ml) must be a whole number.") from exc
        if bottle_size <= 0 or bottle_size > 5000:
            raise ValidationError("Bottle size (ml) must be between 1 and 5000.")

        raw_nic = attrs.get("nicotine_strength", "")
        if raw_nic == "" or raw_nic is None:
            raise ValidationError("E-liquids require a Nicotine strength (mg/ml).")
        try:
            nic_val = float(str(raw_nic).lower().replace("mg/ml", "").replace("mg", "").strip())
        except ValueError as exc:
            raise ValidationError("Nicotine strength (mg/ml) must be a valid number.") from exc
        if nic_val < 0 or nic_val > 100:
            raise ValidationError("Nicotine strength (mg/ml) must be between 0 and 100.")
        nic_clean: int | float = int(nic_val) if nic_val.is_integer() else round(nic_val, 2)
        return {
            "flavor": flavor,
            "bottle_size_ml": bottle_size,
            "nicotine_strength": nic_clean,
        }

    if attribute_type == "disposable":
        model = str(attrs.get("model", "")).strip()
        if not model:
            raise ValidationError("Disposable devices require a Model.")
        try:
            puff_rating = int(attrs.get("puff_rating", 0))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Puff rating must be a positive integer.") from exc
        if puff_rating <= 0 or puff_rating > 100000:
            raise ValidationError("Puff rating must be greater than 0.")
        color_variant = str(attrs.get("color_variant", "")).strip()
        return {
            "model": model,
            "puff_rating": puff_rating,
            "color_variant": color_variant,
        }

    if attribute_type == "pod_system":
        model = str(attrs.get("model", "")).strip()
        if not model:
            raise ValidationError("Pod systems require a Model.")
        compatibility = str(attrs.get("compatibility", "")).strip()
        if not compatibility:
            raise ValidationError("Pod systems require pod/coil Compatibility details.")
        color = str(attrs.get("color", "")).strip()
        return {
            "model": model,
            "compatibility": compatibility,
            "color": color,
        }

    if attribute_type == "coil":
        resistance = str(attrs.get("resistance", "")).strip()
        if not resistance:
            raise ValidationError("Coils require a Resistance value (e.g. 0.6 ohm).")
        compatibility = str(attrs.get("compatibility", "")).strip()
        if not compatibility:
            raise ValidationError("Coils require device/pod Compatibility.")
        return {
            "resistance": resistance,
            "compatibility": compatibility,
        }

    if attribute_type == "accessory":
        product_type = str(attrs.get("product_type", "")).strip()
        if not product_type:
            raise ValidationError("Accessories require a Product type.")
        specifications = str(attrs.get("specifications", "")).strip()
        return {
            "product_type": product_type,
            "specifications": specifications,
        }

    return {}


class InventoryService:
    """Handles product CRUD, category-specific validation, and tracked stock movements."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._products = ProductRepository()
        self._brands = BrandRepository()
        self._categories = CategoryRepository()
        self._users = UserRepository()

    def list_products(
        self,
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
        user: AuthenticatedUser | None = None,
    ) -> PaginatedProducts:
        with self._db.session_scope() as session:
            allow_cost = True
            if user is not None:
                live = require_any_active_permission(
                    session,
                    user,
                    ("can_manage_inventory", "can_adjust_stock", "can_view_reports"),
                    "You do not have permission to view inventory catalog details.",
                )
                allow_cost = live.has_permission("can_manage_inventory") or live.has_permission(
                    "can_view_reports"
                )
            rows, total = self._products.list_products(
                session,
                search=search,
                brand_id=brand_id,
                category_id=category_id,
                stock_status=stock_status,
                active_filter=active_filter,
                sort_by=sort_by,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
            items = [
                ProductListItem(
                    id=r["id"],
                    name=r["name"],
                    sku=r["sku"],
                    brand_id=r["brand_id"],
                    brand_name=r["brand_name"],
                    category_id=r["category_id"],
                    category_name=r["category_name"],
                    attribute_type=r["attribute_type"],
                    supplier_id=r["supplier_id"],
                    variant=r["variant"],
                    purchase_price=r["purchase_price"] if allow_cost else Decimal("0.00"),
                    selling_price=r["selling_price"],
                    quantity=r["quantity"],
                    min_stock_threshold=r["min_stock_threshold"],
                    stock_valuation=(
                        compute_stock_valuation(r["quantity"], r["purchase_price"])
                        if allow_cost
                        else Decimal("0.00")
                    ),
                    is_active=r["is_active"],
                    is_demo=r["is_demo"],
                    stock_status=compute_stock_status(r["quantity"], r["min_stock_threshold"]),
                    created_at=utc_naive_to_local(r["created_at"]),
                    updated_at=utc_naive_to_local(r["updated_at"]),
                )
                for r in rows
            ]
            return PaginatedProducts(items=items, total_count=total)

    def get_product_detail(
        self, product_id: int, *, user: AuthenticatedUser | None = None
    ) -> ProductDetail:
        with self._db.session_scope() as session:
            allow_cost = True
            if user is not None:
                live = require_any_active_permission(
                    session,
                    user,
                    ("can_manage_inventory", "can_adjust_stock", "can_view_reports"),
                    "You do not have permission to view product cost and inventory details.",
                )
                allow_cost = live.has_permission("can_manage_inventory") or live.has_permission(
                    "can_view_reports"
                )
            p = self._products.get_by_id(session, product_id)
            if p is None:
                raise NotFoundError("Product not found.")
            raw_cost = Decimal(str(p.purchase_price))
            return ProductDetail(
                id=p.id,
                name=p.name,
                sku=p.sku,
                barcode=p.barcode,
                brand_id=p.brand_id,
                brand_name=p.brand.name,
                category_id=p.category_id,
                category_name=p.category.name,
                attribute_type=p.category.attribute_type,
                supplier_id=p.supplier_id,
                supplier_name=p.supplier.name if p.supplier else "—",
                variant=p.variant,
                description=p.description,
                purchase_price=raw_cost if allow_cost else Decimal("0.00"),
                selling_price=Decimal(str(p.selling_price)),
                quantity=p.quantity,
                min_stock_threshold=p.min_stock_threshold,
                stock_valuation=(
                    compute_stock_valuation(p.quantity, raw_cost)
                    if allow_cost
                    else Decimal("0.00")
                ),
                attributes=dict(p.attributes or {}),
                is_active=p.is_active,
                is_demo=p.is_demo,
                stock_status=compute_stock_status(p.quantity, p.min_stock_threshold),
                created_at=utc_naive_to_local(p.created_at),
                updated_at=utc_naive_to_local(p.updated_at),
            )

    def get_stock_movements(
        self, product_id: int, limit: int = 100, *, user: AuthenticatedUser | None = None
    ) -> list[StockMovementRow]:
        with self._db.session_scope() as session:
            allow_cost = True
            if user is not None:
                live = require_any_active_permission(
                    session,
                    user,
                    ("can_manage_inventory", "can_adjust_stock", "can_view_reports"),
                    "You do not have permission to view stock movement ledgers.",
                )
                allow_cost = live.has_permission("can_manage_inventory") or live.has_permission(
                    "can_view_reports"
                )
            rows = self._products.list_stock_movements(session, product_id, limit=limit)
            return [
                StockMovementRow(
                    id=r["id"],
                    product_id=r["product_id"],
                    movement_type=r["movement_type"],
                    movement_label=MOVEMENT_LABELS.get(
                        r["movement_type"], r["movement_type"].replace("_", " ").title()
                    ),
                    quantity_change=r["quantity_change"],
                    quantity_before=r["quantity_before"],
                    quantity_after=r["quantity_after"],
                    unit_cost=r["unit_cost"] if allow_cost else None,
                    reference_type=r["reference_type"],
                    reference_id=r["reference_id"],
                    notes=r["notes"],
                    created_at=utc_naive_to_local(r["created_at"]),
                    username=r["username"],
                    user_full_name=r["user_full_name"],
                )
                for r in rows
            ]

    def list_supplier_choices(
        self,
        include_supplier_id: int | None = None,
        *,
        user: AuthenticatedUser | None = None,
    ) -> list[SupplierChoice]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_inventory", "can_manage_purchases", "can_manage_suppliers"),
                    "You do not have permission to list wholesale suppliers.",
                )
            rows = self._products.list_active_suppliers(
                session, include_supplier_id=include_supplier_id
            )
            return [SupplierChoice(id=s.id, name=s.name) for s in rows]

    def _parse_money(
        self, raw: Decimal | str | float, label: str, precision: str = "0.01"
    ) -> Decimal:
        try:
            val = Decimal(str(raw)).quantize(Decimal(precision), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError) as exc:
            raise ValidationError(f"{label} must be a valid monetary amount.") from exc
        if val < Decimal("0.00"):
            raise ValidationError(f"{label} cannot be negative.")
        return val

    def create_product(self, user: AuthenticatedUser, data: ProductInput) -> ProductDetail:
        require_active_permission(
            self._db, user, "can_manage_inventory", "You do not have permission to add products."
        )

        clean_name = data.name.strip()
        clean_sku = data.sku.strip().upper()
        if not clean_name:
            raise ValidationError("Product name is required.")
        if not clean_sku:
            raise ValidationError("SKU is required.")
        if data.brand_id is None:
            raise ValidationError("Please select a brand.")
        if data.category_id is None:
            raise ValidationError("Please select a category.")

        purchase_price = self._parse_money(
            data.purchase_price, "Purchase price", precision="0.00000001"
        )
        selling_price = self._parse_money(data.selling_price, "Selling price")

        if data.initial_quantity < 0:
            raise StockConstraintError("Initial stock quantity cannot be negative.")
        if data.min_stock_threshold < 0:
            raise ValidationError("Minimum stock threshold cannot be negative.")

        with self._db.session_scope() as session:
            if self._products.get_by_sku_ci(session, clean_sku) is not None:
                raise DuplicateError(f"SKU '{clean_sku}' is already assigned to another product.")

            brand = self._brands.get_by_id(session, data.brand_id)
            if brand is None:
                raise ValidationError("Selected brand does not exist.")
            category = self._categories.get_by_id(session, data.category_id)
            if category is None:
                raise ValidationError("Selected category does not exist.")

            validated_attrs = validate_category_attributes(
                category.attribute_type, data.attributes
            )

            product = Product(
                name=clean_name,
                sku=clean_sku,
                brand_id=brand.id,
                category_id=category.id,
                supplier_id=data.supplier_id,
                variant=data.variant.strip(),
                description=data.description.strip(),
                purchase_price=purchase_price,
                selling_price=selling_price,
                quantity=int(data.initial_quantity),
                min_stock_threshold=int(data.min_stock_threshold),
                attributes=validated_attrs,
                is_active=bool(data.is_active),
                is_demo=False,
            )
            session.add(product)
            session.flush()

            # Always record Opening Stock movement for full traceability
            session.add(
                StockMovement(
                    product_id=product.id,
                    movement_type="opening_stock",
                    quantity_change=int(data.initial_quantity),
                    quantity_before=0,
                    quantity_after=int(data.initial_quantity),
                    unit_cost=purchase_price,
                    reference_type="manual",
                    reference_id=product.id,
                    notes="Initial opening stock on product creation",
                    created_by_id=user.id,
                )
            )

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="product_created",
                entity_type="product",
                entity_id=str(product.id),
                details=f"Created '{product.name}' ({product.sku}) with opening stock {product.quantity}",
            )
            product_id = product.id

        return self.get_product_detail(product_id)

    def update_product(
        self, user: AuthenticatedUser, product_id: int, data: ProductInput
    ) -> ProductDetail:
        require_active_permission(
            self._db, user, "can_manage_inventory", "You do not have permission to edit products."
        )

        clean_name = data.name.strip()
        clean_sku = data.sku.strip().upper()
        if not clean_name:
            raise ValidationError("Product name is required.")
        if not clean_sku:
            raise ValidationError("SKU is required.")
        if data.brand_id is None:
            raise ValidationError("Please select a brand.")
        if data.category_id is None:
            raise ValidationError("Please select a category.")

        purchase_price = self._parse_money(
            data.purchase_price, "Purchase price", precision="0.00000001"
        )
        selling_price = self._parse_money(data.selling_price, "Selling price")
        if data.min_stock_threshold < 0:
            raise ValidationError("Minimum stock threshold cannot be negative.")

        with self._db.session_scope() as session:
            product = self._products.get_by_id(session, product_id)
            if product is None:
                raise NotFoundError("Product not found.")

            if (
                self._products.get_by_sku_ci(session, clean_sku, exclude_id=product_id)
                is not None
            ):
                raise DuplicateError(f"SKU '{clean_sku}' is already assigned to another product.")

            brand = self._brands.get_by_id(session, data.brand_id)
            if brand is None:
                raise ValidationError("Selected brand does not exist.")
            category = self._categories.get_by_id(session, data.category_id)
            if category is None:
                raise ValidationError("Selected category does not exist.")

            validated_attrs = validate_category_attributes(
                category.attribute_type, data.attributes
            )

            # Note: quantity is intentionally never modified directly during product edit.
            product.name = clean_name
            product.sku = clean_sku
            product.brand_id = brand.id
            product.category_id = category.id
            product.supplier_id = data.supplier_id
            product.variant = data.variant.strip()
            product.description = data.description.strip()
            product.purchase_price = purchase_price
            product.selling_price = selling_price
            product.min_stock_threshold = int(data.min_stock_threshold)
            product.attributes = validated_attrs
            product.is_active = bool(data.is_active)
            session.add(product)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="product_updated",
                entity_type="product",
                entity_id=str(product.id),
                details=f"Updated product '{product.name}' ({product.sku})",
            )

        return self.get_product_detail(product_id)

    def set_product_active(
        self, user: AuthenticatedUser, product_id: int, is_active: bool
    ) -> None:
        require_active_permission(
            self._db,
            user,
            "can_manage_inventory",
            "You do not have permission to archive products.",
        )

        with self._db.session_scope() as session:
            product = self._products.get_by_id(session, product_id)
            if product is None:
                raise NotFoundError("Product not found.")

            product.is_active = bool(is_active)
            session.add(product)

            action = "product_reactivated" if is_active else "product_archived"
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action=action,
                entity_type="product",
                entity_id=str(product.id),
                details=f"{'Reactivated' if is_active else 'Archived'} '{product.name}' ({product.sku})",
            )

    def adjust_stock(
        self,
        user: AuthenticatedUser,
        product_id: int,
        *,
        quantity_change: int,
        reason: str,
    ) -> StockMovementRow:
        require_active_permission(
            self._db,
            user,
            "can_adjust_stock",
            "You do not have permission to perform manual stock adjustments.",
        )

        clean_reason = reason.strip()
        if not clean_reason:
            raise ValidationError("A reason is required for every stock adjustment.")
        if quantity_change == 0:
            raise ValidationError("Adjustment quantity change cannot be zero.")

        with self._db.session_scope() as session:
            product = self._products.get_by_id(session, product_id)
            if product is None:
                raise NotFoundError("Product not found.")

            qty_before = int(product.quantity)
            qty_after = qty_before + int(quantity_change)
            if qty_after < 0:
                raise StockConstraintError(
                    f"Cannot reduce stock below 0 (current: {qty_before}, requested change: {quantity_change})."
                )

            product.quantity = qty_after
            session.add(product)

            movement = StockMovement(
                product_id=product.id,
                movement_type="stock_adjustment",
                quantity_change=int(quantity_change),
                quantity_before=qty_before,
                quantity_after=qty_after,
                unit_cost=product.purchase_price,
                reference_type="manual",
                reference_id=product.id,
                notes=clean_reason,
                created_by_id=user.id,
            )
            session.add(movement)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="stock_adjusted",
                entity_type="product",
                entity_id=str(product.id),
                details=(
                    f"Adjusted '{product.sku}' from {qty_before} to {qty_after} "
                    f"({quantity_change:+d}): {clean_reason}"
                ),
            )

            return StockMovementRow(
                id=movement.id,
                product_id=product.id,
                movement_type=movement.movement_type,
                movement_label=MOVEMENT_LABELS["stock_adjustment"],
                quantity_change=movement.quantity_change,
                quantity_before=movement.quantity_before,
                quantity_after=movement.quantity_after,
                unit_cost=movement.unit_cost,
                reference_type=movement.reference_type,
                reference_id=movement.reference_id,
                notes=movement.notes,
                created_at=utc_naive_to_local(movement.created_at),
                username=user.username,
                user_full_name=user.full_name,
            )
