"""Purchase management, atomic stock receiving, weighted-average costing, and supplier payments."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from database.connection import DatabaseManager
from database.models import (
    Product,
    Purchase,
    PurchaseItem,
    StockMovement,
    SupplierPayment,
    local_today,
    utc_now,
)
from repositories.product_repository import ProductRepository
from repositories.purchase_repository import PurchaseRepository
from repositories.supplier_repository import SupplierRepository
from repositories.user_repository import UserRepository
from services.auth_service import (
    AuthenticatedUser,
    require_active_permission,
    require_any_active_permission,
)
from services.exceptions import DuplicateError, NotFoundError, PermissionDeniedError, ValidationError
from utils.datetime_utils import utc_naive_to_local


TWO_PLACES = Decimal("0.01")
COST_PRECISION = Decimal("0.00000001")  # 8 decimal places internal average-cost precision


def _to_money(raw: Decimal | str | float | int, label: str) -> Decimal:
    try:
        val = Decimal(str(raw)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{label} must be a valid monetary amount.") from exc
    if val < Decimal("0.00"):
        raise ValidationError(f"{label} cannot be negative.")
    return val


def calculate_weighted_average_cost(
    *,
    existing_quantity: int,
    existing_avg_cost: Decimal,
    received_quantity: int,
    received_total_cost: Decimal,
) -> Decimal:
    """Compute moving weighted-average unit cost retaining 8-decimal internal precision."""
    if received_quantity <= 0:
        raise ValidationError("Received quantity must be positive.")

    if existing_quantity <= 0:
        return (Decimal(str(received_total_cost)) / Decimal(received_quantity)).quantize(
            COST_PRECISION, rounding=ROUND_HALF_UP
        )

    existing_val = Decimal(existing_quantity) * Decimal(str(existing_avg_cost))
    combined_val = existing_val + Decimal(str(received_total_cost))
    combined_qty = Decimal(existing_quantity + received_quantity)
    return (combined_val / combined_qty).quantize(COST_PRECISION, rounding=ROUND_HALF_UP)


def compute_payment_status(total_amount: Decimal, paid_amount: Decimal) -> str:
    if paid_amount <= Decimal("0.00"):
        return "unpaid"
    if paid_amount >= total_amount:
        return "paid"
    return "partial"


@dataclass(frozen=True)
class PurchaseItemInput:
    product_id: int
    quantity: int
    unit_cost: Decimal | str | float
    line_discount: Decimal | str | float = Decimal("0.00")


@dataclass(frozen=True)
class PurchaseInput:
    supplier_id: int
    purchase_date: date = field(default_factory=local_today)
    invoice_number: str = ""
    discount_amount: Decimal | str | float = Decimal("0.00")
    additional_charges: Decimal | str | float = Decimal("0.00")
    payment_method: str = "Cash"
    initial_paid_amount: Decimal | str | float = Decimal("0.00")
    payment_reference: str = ""
    notes: str = ""
    items: list[PurchaseItemInput] = field(default_factory=list)


@dataclass(frozen=True)
class PurchaseProductChoice:
    id: int
    name: str
    sku: str
    brand_name: str
    variant: str
    quantity: int
    purchase_price: Decimal


@dataclass(frozen=True)
class PurchaseListItem:
    id: int
    purchase_number: str
    supplier_id: int
    supplier_name: str
    purchase_date: date
    invoice_number: str
    status: str
    payment_status: str
    payment_method: str
    subtotal: Decimal
    discount_amount: Decimal
    additional_charges: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_balance: Decimal
    line_count: int
    total_units: int
    received_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class PaginatedPurchases:
    items: list[PurchaseListItem]
    total_count: int


@dataclass(frozen=True)
class PurchaseItemDetail:
    id: int
    product_id: int
    product_name: str
    sku: str
    quantity: int
    unit_cost: Decimal
    line_discount: Decimal
    line_total: Decimal


@dataclass(frozen=True)
class SupplierPaymentRow:
    id: int
    purchase_id: int
    payment_date: date
    amount: Decimal
    payment_method: str
    reference_number: str
    notes: str
    created_by_name: str
    created_at: datetime


@dataclass(frozen=True)
class PurchaseDetail:
    id: int
    purchase_number: str
    supplier_id: int
    supplier_name: str
    purchase_date: date
    invoice_number: str
    status: str
    payment_status: str
    payment_method: str
    subtotal: Decimal
    discount_amount: Decimal
    additional_charges: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_balance: Decimal
    notes: str
    created_by_name: str
    received_by_name: str
    received_at: datetime | None
    created_at: datetime
    items: list[PurchaseItemDetail]
    payments: list[SupplierPaymentRow]


class PurchaseService:
    """Manages purchase drafts, atomic stock receiving, weighted-average costing, and payments."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._purchases = PurchaseRepository()
        self._suppliers = SupplierRepository()
        self._products = ProductRepository()
        self._users = UserRepository()

    def list_product_choices(
        self, *, user: AuthenticatedUser | None = None
    ) -> list[PurchaseProductChoice]:
        with self._db.session_scope() as session:
            if user is not None:
                require_active_permission(
                    session,
                    user,
                    "can_manage_purchases",
                    "You do not have permission to view wholesale purchase products.",
                )
            rows = self._purchases.list_product_choices(session)
            return [PurchaseProductChoice(**r) for r in rows]

    def list_purchases(
        self,
        *,
        search: str = "",
        status_filter: str = "all",
        payment_filter: str = "all",
        supplier_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
        user: AuthenticatedUser | None = None,
    ) -> PaginatedPurchases:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_purchases", "can_manage_suppliers", "can_view_reports"),
                    "You do not have permission to view wholesale purchase records.",
                )
            rows, total = self._purchases.list_purchases(
                session,
                search=search,
                status_filter=status_filter,
                payment_filter=payment_filter,
                supplier_id=supplier_id,
                limit=limit,
                offset=offset,
            )
            items = [
                PurchaseListItem(
                    id=r["id"],
                    purchase_number=r["purchase_number"],
                    supplier_id=r["supplier_id"],
                    supplier_name=r["supplier_name"],
                    purchase_date=r["purchase_date"],
                    invoice_number=r["invoice_number"],
                    status=r["status"],
                    payment_status=r["payment_status"],
                    payment_method=r["payment_method"],
                    subtotal=r["subtotal"],
                    discount_amount=r["discount_amount"],
                    additional_charges=r["additional_charges"],
                    total_amount=r["total_amount"],
                    paid_amount=r["paid_amount"],
                    outstanding_balance=r["outstanding_balance"],
                    line_count=r["line_count"],
                    total_units=r["total_units"],
                    received_at=utc_naive_to_local(r["received_at"]) if r["received_at"] else None,
                    created_at=utc_naive_to_local(r["created_at"]),
                )
                for r in rows
            ]
            return PaginatedPurchases(items=items, total_count=total)

    def get_purchase_detail(
        self, purchase_id: int, *, user: AuthenticatedUser | None = None
    ) -> PurchaseDetail:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_manage_purchases", "can_manage_suppliers", "can_view_reports"),
                    "You do not have permission to view wholesale purchase details.",
                )
            p = self._purchases.get_by_id(session, purchase_id)
            if p is None:
                raise NotFoundError("Purchase order not found.")
            return self._to_detail_dto(p)

    def _to_detail_dto(self, p: Purchase) -> PurchaseDetail:
        total_amt = Decimal(str(p.total_amount))
        paid_amt = Decimal(str(p.paid_amount))
        return PurchaseDetail(
            id=p.id,
            purchase_number=p.purchase_number,
            supplier_id=p.supplier_id,
            supplier_name=p.supplier.name,
            purchase_date=p.purchase_date,
            invoice_number=p.invoice_number,
            status=p.status,
            payment_status=p.payment_status,
            payment_method=p.payment_method,
            subtotal=Decimal(str(p.subtotal)),
            discount_amount=Decimal(str(p.discount_amount)),
            additional_charges=Decimal(str(p.additional_charges)),
            total_amount=total_amt,
            paid_amount=paid_amt,
            outstanding_balance=max(Decimal("0.00"), total_amt - paid_amt),
            notes=p.notes,
            created_by_name=p.created_by.full_name if p.created_by else "System",
            received_by_name=p.received_by.full_name if p.received_by else "—",
            received_at=utc_naive_to_local(p.received_at) if p.received_at else None,
            created_at=utc_naive_to_local(p.created_at),
            items=[
                PurchaseItemDetail(
                    id=it.id,
                    product_id=it.product_id,
                    product_name=it.product_name_snapshot,
                    sku=it.sku_snapshot,
                    quantity=int(it.quantity),
                    unit_cost=Decimal(str(it.unit_cost)),
                    line_discount=Decimal(str(it.line_discount)),
                    line_total=Decimal(str(it.line_total)),
                )
                for it in p.items
            ],
            payments=[
                SupplierPaymentRow(
                    id=pay.id,
                    purchase_id=pay.purchase_id,
                    payment_date=pay.payment_date,
                    amount=Decimal(str(pay.amount)),
                    payment_method=pay.payment_method,
                    reference_number=pay.reference_number,
                    notes=pay.notes,
                    created_by_name=pay.created_by.full_name if pay.created_by else "System",
                    created_at=utc_naive_to_local(pay.created_at),
                )
                for pay in sorted(p.payments, key=lambda x: (x.payment_date, x.id), reverse=True)
            ],
        )

    def _validate_and_compute_items(
        self, session, items: list[PurchaseItemInput]
    ) -> tuple[list[tuple[Product, int, Decimal, Decimal, Decimal]], Decimal]:
        if not items:
            raise ValidationError("At least one purchase item is required.")

        computed: list[tuple[Product, int, Decimal, Decimal, Decimal]] = []
        subtotal = Decimal("0.00")

        for idx, item in enumerate(items, start=1):
            if int(item.quantity) <= 0:
                raise ValidationError(f"Line {idx}: quantity must be greater than zero.")
            unit_cost = _to_money(item.unit_cost, f"Line {idx} unit cost")
            line_discount = _to_money(item.line_discount, f"Line {idx} discount")
            gross = (Decimal(int(item.quantity)) * unit_cost).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            if line_discount > gross:
                raise ValidationError(
                    f"Line {idx}: line discount cannot exceed line gross cost ({gross})."
                )
            line_total = (gross - line_discount).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

            product = self._products.get_by_id(session, item.product_id)
            if product is None:
                raise ValidationError(f"Line {idx}: selected product does not exist.")
            if not product.is_active:
                raise ValidationError(
                    f"Line {idx}: product '{product.name}' is archived and cannot be purchased."
                )

            computed.append((product, int(item.quantity), unit_cost, line_discount, line_total))
            subtotal += line_total

        return computed, subtotal.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    def create_purchase_draft(
        self, user: AuthenticatedUser, data: PurchaseInput
    ) -> PurchaseDetail:
        require_active_permission(
            self._db, user, "can_manage_purchases", "You do not have permission to create purchases."
        )

        discount_amount = _to_money(data.discount_amount, "Discount")
        additional_charges = _to_money(data.additional_charges, "Additional charges")
        initial_paid = _to_money(data.initial_paid_amount, "Initial payment")

        with self._db.session_scope() as session:
            supplier = self._suppliers.get_by_id(session, data.supplier_id)
            if supplier is None:
                raise ValidationError("Selected supplier does not exist.")
            if not supplier.is_active:
                raise ValidationError(
                    f"Supplier '{supplier.name}' is archived and cannot be used for new purchases."
                )

            computed_items, subtotal = self._validate_and_compute_items(session, data.items)
            if discount_amount > subtotal:
                raise ValidationError("Purchase discount cannot exceed subtotal.")

            grand_total = (subtotal - discount_amount + additional_charges).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            if initial_paid > grand_total:
                raise ValidationError(
                    f"Payment ({initial_paid}) cannot exceed purchase grand total ({grand_total})."
                )

            purchase_number = self._purchases.generate_next_purchase_number(
                session, data.purchase_date
            )
            payment_status = compute_payment_status(grand_total, initial_paid)

            purchase = Purchase(
                purchase_number=purchase_number,
                supplier_id=supplier.id,
                purchase_date=data.purchase_date,
                invoice_number=data.invoice_number.strip(),
                status="draft",
                payment_status=payment_status,
                payment_method=data.payment_method.strip() or "Cash",
                subtotal=subtotal,
                discount_amount=discount_amount,
                additional_charges=additional_charges,
                total_amount=grand_total,
                paid_amount=initial_paid,
                notes=data.notes.strip(),
                created_by_id=user.id,
            )
            session.add(purchase)
            session.flush()

            for product, qty, unit_cost, line_discount, line_total in computed_items:
                session.add(
                    PurchaseItem(
                        purchase_id=purchase.id,
                        product_id=product.id,
                        product_name_snapshot=product.name,
                        sku_snapshot=product.sku,
                        quantity=qty,
                        unit_cost=unit_cost,
                        line_discount=line_discount,
                        line_total=line_total,
                    )
                )

            if initial_paid > Decimal("0.00"):
                session.add(
                    SupplierPayment(
                        purchase_id=purchase.id,
                        supplier_id=supplier.id,
                        payment_date=data.purchase_date,
                        amount=initial_paid,
                        payment_method=data.payment_method.strip() or "Cash",
                        reference_number=data.payment_reference.strip(),
                        notes="Initial payment recorded on purchase draft",
                        created_by_id=user.id,
                    )
                )

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="purchase_draft_created",
                entity_type="purchase",
                entity_id=str(purchase.id),
                details=(
                    f"Created purchase draft {purchase_number} for '{supplier.name}' "
                    f"totaling {grand_total}"
                ),
            )
            purchase_id = purchase.id

        return self.get_purchase_detail(purchase_id)

    def update_purchase_draft(
        self, user: AuthenticatedUser, purchase_id: int, data: PurchaseInput
    ) -> PurchaseDetail:
        require_active_permission(
            self._db, user, "can_manage_purchases", "You do not have permission to edit purchases."
        )

        discount_amount = _to_money(data.discount_amount, "Discount")
        additional_charges = _to_money(data.additional_charges, "Additional charges")

        with self._db.session_scope() as session:
            purchase = self._purchases.get_by_id(session, purchase_id)
            if purchase is None:
                raise NotFoundError("Purchase order not found.")
            if purchase.status != "draft":
                raise ValidationError(
                    "Only draft purchases can be edited. Received or cancelled purchases are locked."
                )

            supplier = self._suppliers.get_by_id(session, data.supplier_id)
            if supplier is None:
                raise ValidationError("Selected supplier does not exist.")
            if not supplier.is_active and supplier.id != purchase.supplier_id:
                raise ValidationError(
                    f"Supplier '{supplier.name}' is archived and cannot be assigned."
                )

            computed_items, subtotal = self._validate_and_compute_items(session, data.items)
            if discount_amount > subtotal:
                raise ValidationError("Purchase discount cannot exceed subtotal.")

            grand_total = (subtotal - discount_amount + additional_charges).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            already_paid = Decimal(str(purchase.paid_amount))
            if grand_total < already_paid:
                raise ValidationError(
                    f"Grand total ({grand_total}) cannot be less than already paid amount ({already_paid})."
                )

            purchase.supplier_id = supplier.id
            purchase.purchase_date = data.purchase_date
            purchase.invoice_number = data.invoice_number.strip()
            purchase.payment_method = data.payment_method.strip() or "Cash"
            purchase.subtotal = subtotal
            purchase.discount_amount = discount_amount
            purchase.additional_charges = additional_charges
            purchase.total_amount = grand_total
            purchase.payment_status = compute_payment_status(grand_total, already_paid)
            purchase.notes = data.notes.strip()

            purchase.items.clear()
            session.flush()
            for product, qty, unit_cost, line_discount, line_total in computed_items:
                purchase.items.append(
                    PurchaseItem(
                        product_id=product.id,
                        product_name_snapshot=product.name,
                        sku_snapshot=product.sku,
                        quantity=qty,
                        unit_cost=unit_cost,
                        line_discount=line_discount,
                        line_total=line_total,
                    )
                )

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="purchase_draft_updated",
                entity_type="purchase",
                entity_id=str(purchase.id),
                details=f"Updated draft {purchase.purchase_number} total={grand_total}",
            )

        return self.get_purchase_detail(purchase_id)

    def cancel_purchase_draft(self, user: AuthenticatedUser, purchase_id: int) -> PurchaseDetail:
        require_active_permission(
            self._db, user, "can_manage_purchases", "You do not have permission to cancel purchases."
        )

        with self._db.session_scope() as session:
            purchase = self._purchases.get_by_id(session, purchase_id)
            if purchase is None:
                raise NotFoundError("Purchase order not found.")
            if purchase.status != "draft":
                raise ValidationError("Only draft purchases can be cancelled.")
            if Decimal(str(purchase.paid_amount)) > Decimal("0.00"):
                raise ValidationError(
                    "Cannot cancel a purchase that already has recorded supplier payments."
                )

            purchase.status = "cancelled"
            session.add(purchase)
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="purchase_cancelled",
                entity_type="purchase",
                entity_id=str(purchase.id),
                details=f"Cancelled purchase draft {purchase.purchase_number}",
            )

        return self.get_purchase_detail(purchase_id)

    def receive_purchase(self, user: AuthenticatedUser, purchase_id: int) -> PurchaseDetail:
        """Atomically receive purchase items, update weighted-average cost, and log movements."""
        require_active_permission(
            self._db, user, "can_manage_purchases", "You do not have permission to receive stock."
        )

        with self._db.session_scope() as session:
            purchase = self._purchases.get_by_id(session, purchase_id)
            if purchase is None:
                raise NotFoundError("Purchase order not found.")
            if purchase.status == "received":
                raise ValidationError(
                    f"Purchase {purchase.purchase_number} has already been received."
                )
            if purchase.status == "cancelled":
                raise ValidationError("Cancelled purchases cannot be received.")
            if not purchase.items:
                raise ValidationError("Cannot receive a purchase with zero items.")

            for item in purchase.items:
                product = session.get(Product, item.product_id)
                if product is None:
                    raise NotFoundError(
                        f"Referenced product ID {item.product_id} ({item.sku_snapshot}) not found."
                    )

                qty_before = int(product.quantity)
                avg_cost_before = Decimal(str(product.purchase_price))
                received_qty = int(item.quantity)
                received_total_cost = Decimal(str(item.line_total))

                new_avg_cost = calculate_weighted_average_cost(
                    existing_quantity=qty_before,
                    existing_avg_cost=avg_cost_before,
                    received_quantity=received_qty,
                    received_total_cost=received_total_cost,
                )
                qty_after = qty_before + received_qty
                effective_unit_cost = (
                    received_total_cost / Decimal(received_qty)
                ).quantize(COST_PRECISION, rounding=ROUND_HALF_UP)

                product.quantity = qty_after
                product.purchase_price = new_avg_cost
                session.add(product)

                session.add(
                    StockMovement(
                        product_id=product.id,
                        movement_type="stock_received",
                        quantity_change=received_qty,
                        quantity_before=qty_before,
                        quantity_after=qty_after,
                        unit_cost=effective_unit_cost,
                        reference_type="purchase",
                        reference_id=purchase.id,
                        notes=(
                            f"Received {purchase.purchase_number} from {purchase.supplier.name} "
                            f"(avg cost {avg_cost_before.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)} "
                            f"-> {new_avg_cost.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)})"
                        ),
                        created_by_id=user.id,
                    )
                )

            purchase.status = "received"
            purchase.received_by_id = user.id
            purchase.received_at = utc_now()
            session.add(purchase)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="purchase_received",
                entity_type="purchase",
                entity_id=str(purchase.id),
                details=(
                    f"Received {purchase.purchase_number} ({len(purchase.items)} line(s)) "
                    f"from '{purchase.supplier.name}'"
                ),
            )

        return self.get_purchase_detail(purchase_id)

    def record_payment(
        self,
        user: AuthenticatedUser,
        purchase_id: int,
        *,
        amount: Decimal | str | float,
        payment_date: date | None = None,
        payment_method: str = "Cash",
        reference_number: str = "",
        notes: str = "",
        idempotency_key: str | None = None,
    ) -> PurchaseDetail:
        require_active_permission(
            self._db,
            user,
            "can_manage_purchases",
            "You do not have permission to record supplier payments.",
        )

        pay_amount = _to_money(amount, "Payment amount")
        if pay_amount <= Decimal("0.00"):
            raise ValidationError("Payment amount must be greater than zero.")

        with self._db.session_scope() as session:
            if idempotency_key:
                existing = self._purchases.get_payment_by_idempotency_key(
                    session, idempotency_key
                )
                if existing is not None:
                    raise DuplicateError("This payment submission has already been recorded.")

            purchase = self._purchases.get_by_id(session, purchase_id)
            if purchase is None:
                raise NotFoundError("Purchase order not found.")
            if purchase.status == "cancelled":
                raise ValidationError("Cannot record payments on a cancelled purchase.")

            total_amt = Decimal(str(purchase.total_amount))
            paid_amt = Decimal(str(purchase.paid_amount))
            outstanding = (total_amt - paid_amt).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

            if outstanding <= Decimal("0.00"):
                raise ValidationError("This purchase is already fully paid.")
            if pay_amount > outstanding:
                raise ValidationError(
                    f"Payment amount ({pay_amount}) exceeds outstanding balance ({outstanding})."
                )

            new_paid = (paid_amt + pay_amount).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            purchase.paid_amount = new_paid
            purchase.payment_status = compute_payment_status(total_amt, new_paid)
            session.add(purchase)

            session.add(
                SupplierPayment(
                    purchase_id=purchase.id,
                    supplier_id=purchase.supplier_id,
                    payment_date=payment_date or local_today(),
                    amount=pay_amount,
                    payment_method=payment_method.strip() or "Cash",
                    reference_number=reference_number.strip(),
                    idempotency_key=idempotency_key,
                    notes=notes.strip(),
                    created_by_id=user.id,
                )
            )

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="supplier_payment_recorded",
                entity_type="purchase",
                entity_id=str(purchase.id),
                details=(
                    f"Recorded payment of {pay_amount} on {purchase.purchase_number} "
                    f"(paid {new_paid}/{total_amt})"
                ),
            )

        return self.get_purchase_detail(purchase_id)
