"""POS checkout, historical costing, sales history, and refund service."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from database.connection import DatabaseManager
from database.models import Product, Refund, RefundItem, Sale, SaleItem, StockMovement, utc_now
from repositories.sales_repository import SalesRepository
from repositories.settings_repository import SettingsRepository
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


TWO_PLACES = Decimal("0.01")


def _to_money(raw: Decimal | str | float | int, label: str) -> Decimal:
    try:
        val = Decimal(str(raw)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{label} must be a valid monetary amount.") from exc
    if val < Decimal("0.00"):
        raise ValidationError(f"{label} cannot be negative.")
    return val


def allocate_order_discount(
    line_gross_amounts: list[Decimal], total_discount: Decimal
) -> list[Decimal]:
    """Allocate an order-level discount proportionally across lines so totals reconcile exactly."""
    if not line_gross_amounts or total_discount <= Decimal("0.00"):
        return [Decimal("0.00")] * len(line_gross_amounts)

    subtotal = sum(line_gross_amounts, Decimal("0.00"))
    if subtotal <= Decimal("0.00"):
        return [Decimal("0.00")] * len(line_gross_amounts)

    allocations: list[Decimal] = []
    running = Decimal("0.00")
    for idx, gross in enumerate(line_gross_amounts):
        if idx == len(line_gross_amounts) - 1:
            part = (total_discount - running).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        else:
            part = ((gross / subtotal) * total_discount).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            running += part
        allocations.append(part)
    return allocations


@dataclass(frozen=True)
class PosProductItem:
    id: int
    name: str
    sku: str
    brand_name: str
    category_name: str
    variant: str
    selling_price: Decimal
    quantity: int
    min_stock_threshold: int


@dataclass(frozen=True)
class CheckoutItemInput:
    product_id: int
    quantity: int


@dataclass(frozen=True)
class CheckoutInput:
    items: list[CheckoutItemInput]
    discount_amount: Decimal | str | float = Decimal("0.00")
    payment_method: str = "Cash"
    payment_reference: str = ""
    amount_tendered: Decimal | str | float | None = None
    customer_name: str = ""
    customer_phone: str = ""
    age_verified: bool = False
    notes: str = ""
    idempotency_key: str | None = None


@dataclass(frozen=True)
class RefundItemInput:
    sale_item_id: int
    quantity_returned: int
    is_resalable: bool = True


@dataclass(frozen=True)
class RefundInput:
    sale_id: int
    reason: str
    refund_method: str = "Cash"
    items: list[RefundItemInput] = field(default_factory=list)
    idempotency_key: str | None = None


@dataclass(frozen=True)
class SaleListItem:
    id: int
    transaction_id: str
    created_at: datetime
    cashier_name: str
    payment_method: str
    subtotal: Decimal
    discount_amount: Decimal
    total_amount: Decimal
    total_cost: Decimal
    gross_profit: Decimal
    status: str
    age_verified: bool
    customer_name: str
    line_count: int
    total_units: int
    refunded_units: int
    refunded_amount: Decimal
    cogs_reversed: Decimal

    @property
    def net_retained_revenue(self) -> Decimal:
        return (self.total_amount - self.refunded_amount).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )


@dataclass(frozen=True)
class PaginatedSales:
    items: list[SaleListItem]
    total_count: int


@dataclass(frozen=True)
class SaleItemDetail:
    id: int
    product_id: int
    product_name: str
    sku: str
    quantity: int
    refunded_quantity: int
    remaining_refundable: int
    unit_selling_price: Decimal
    unit_cost_snapshot: Decimal
    discount_amount: Decimal
    line_total: Decimal


@dataclass(frozen=True)
class RefundItemDetail:
    id: int
    sale_item_id: int
    product_name: str
    sku: str
    quantity_returned: int
    is_resalable: bool
    unit_refund_price: Decimal
    refund_amount: Decimal
    cogs_reversed: Decimal


@dataclass(frozen=True)
class RefundDetail:
    id: int
    refund_number: str
    original_sale_id: int
    processed_by_name: str
    refund_method: str
    reason: str
    total_refund_amount: Decimal
    total_cogs_reversed: Decimal
    gross_profit_reversed: Decimal
    created_at: datetime
    items: list[RefundItemDetail]


@dataclass(frozen=True)
class SaleDetail:
    id: int
    transaction_id: str
    created_at: datetime
    cashier_id: int
    cashier_name: str
    status: str
    payment_method: str
    payment_reference: str
    subtotal: Decimal
    discount_amount: Decimal
    total_amount: Decimal
    amount_tendered: Decimal
    change_due: Decimal
    total_cost: Decimal
    gross_profit: Decimal
    customer_name: str
    customer_phone: str
    age_verified: bool
    age_verified_by_name: str
    age_verified_at: datetime | None
    age_threshold_snapshot: int | None
    notes: str
    items: list[SaleItemDetail]
    refunds: list[RefundDetail]

    @property
    def total_refunded(self) -> Decimal:
        return sum((r.total_refund_amount for r in self.refunds), Decimal("0.00"))

    @property
    def total_cogs_reversed(self) -> Decimal:
        return sum((r.total_cogs_reversed for r in self.refunds), Decimal("0.00"))

    @property
    def retained_revenue(self) -> Decimal:
        return (self.total_amount - self.total_refunded).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )

    @property
    def retained_gross_profit(self) -> Decimal:
        retained_cogs = self.total_cost - self.total_cogs_reversed
        return (self.retained_revenue - retained_cogs).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )


class SalesService:
    """Manages POS product lookup, atomic checkout, sales history, and controlled refunds."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._sales = SalesRepository()
        self._settings = SettingsRepository()
        self._users = UserRepository()

    def search_sellable_products(
        self,
        *,
        search: str = "",
        category_id: int | None = None,
        limit: int = 100,
        user: AuthenticatedUser | None = None,
    ) -> list[PosProductItem]:
        with self._db.session_scope() as session:
            if user is not None:
                require_any_active_permission(
                    session,
                    user,
                    ("can_sell", "can_refund", "can_view_reports"),
                    "You do not have permission to access Point of Sale product lookup.",
                )
            rows = self._sales.search_sellable_products(
                session, search=search, category_id=category_id, limit=limit
            )
            return [PosProductItem(**r) for r in rows]

    def list_sales(
        self,
        *,
        search: str = "",
        start_date: date | None = None,
        end_date: date | None = None,
        payment_method: str = "all",
        status_filter: str = "all",
        limit: int = 50,
        offset: int = 0,
        user: AuthenticatedUser | None = None,
    ) -> PaginatedSales:
        with self._db.session_scope() as session:
            allow_cost = True
            if user is not None:
                live = require_any_active_permission(
                    session,
                    user,
                    ("can_sell", "can_refund", "can_view_reports"),
                    "You do not have permission to view sales history.",
                )
                allow_cost = live.has_permission("can_view_reports") or live.has_permission(
                    "can_manage_inventory"
                )
            rows, total = self._sales.list_sales(
                session,
                search=search,
                start_date=start_date,
                end_date=end_date,
                payment_method=payment_method,
                status_filter=status_filter,
                limit=limit,
                offset=offset,
            )
            items = [
                SaleListItem(
                    id=r["id"],
                    transaction_id=r["transaction_id"],
                    created_at=utc_naive_to_local(r["created_at"]),
                    cashier_name=r["cashier_name"],
                    payment_method=r["payment_method"],
                    subtotal=r["subtotal"],
                    discount_amount=r["discount_amount"],
                    total_amount=r["total_amount"],
                    total_cost=r["total_cost"] if allow_cost else Decimal("0.00"),
                    gross_profit=r["gross_profit"] if allow_cost else Decimal("0.00"),
                    status=r["status"],
                    age_verified=r["age_verified"],
                    customer_name=r["customer_name"],
                    line_count=r["line_count"],
                    total_units=r["total_units"],
                    refunded_units=r["refunded_units"],
                    refunded_amount=r["refunded_amount"],
                    cogs_reversed=r["cogs_reversed"] if allow_cost else Decimal("0.00"),
                )
                for r in rows
            ]
            return PaginatedSales(items=items, total_count=total)

    def get_sale_detail(
        self, sale_id: int, *, user: AuthenticatedUser | None = None
    ) -> SaleDetail:
        with self._db.session_scope() as session:
            allow_cost = True
            if user is not None:
                live = require_any_active_permission(
                    session,
                    user,
                    ("can_sell", "can_refund", "can_view_reports"),
                    "You do not have permission to view sale transaction details.",
                )
                allow_cost = live.has_permission("can_view_reports") or live.has_permission(
                    "can_manage_inventory"
                )
            sale = self._sales.get_sale_by_id(session, sale_id)
            if sale is None:
                raise NotFoundError("Sale transaction not found.")
            return self._to_sale_detail(sale, include_cost_profit=allow_cost)

    def _to_sale_detail(
        self, sale: Sale, *, include_cost_profit: bool = True
    ) -> SaleDetail:
        return SaleDetail(
            id=sale.id,
            transaction_id=sale.transaction_id,
            created_at=utc_naive_to_local(sale.created_at),
            cashier_id=sale.cashier_id,
            cashier_name=sale.cashier.full_name if sale.cashier else "System",
            status=sale.status,
            payment_method=sale.payment_method,
            payment_reference=sale.payment_reference,
            subtotal=Decimal(str(sale.subtotal)),
            discount_amount=Decimal(str(sale.discount_amount)),
            total_amount=Decimal(str(sale.total_amount)),
            amount_tendered=Decimal(str(sale.amount_tendered)),
            change_due=Decimal(str(sale.change_due)),
            total_cost=(
                Decimal(str(sale.total_cost)) if include_cost_profit else Decimal("0.00")
            ),
            gross_profit=(
                Decimal(str(sale.gross_profit)) if include_cost_profit else Decimal("0.00")
            ),
            customer_name=sale.customer_name,
            customer_phone=sale.customer_phone,
            age_verified=bool(sale.age_verified),
            age_verified_by_name=(
                sale.age_verified_by.full_name if sale.age_verified_by else "—"
            ),
            age_verified_at=(
                utc_naive_to_local(sale.age_verified_at) if sale.age_verified_at else None
            ),
            age_threshold_snapshot=sale.age_threshold_snapshot,
            notes=sale.notes,
            items=[
                SaleItemDetail(
                    id=it.id,
                    product_id=it.product_id,
                    product_name=it.product_name_snapshot,
                    sku=it.sku_snapshot,
                    quantity=int(it.quantity),
                    refunded_quantity=int(it.refunded_quantity),
                    remaining_refundable=max(0, int(it.quantity) - int(it.refunded_quantity)),
                    unit_selling_price=Decimal(str(it.unit_selling_price)),
                    unit_cost_snapshot=(
                        Decimal(str(it.unit_cost_snapshot))
                        if include_cost_profit
                        else Decimal("0.00")
                    ),
                    discount_amount=Decimal(str(it.discount_amount)),
                    line_total=Decimal(str(it.line_total)),
                )
                for it in sale.items
            ],
            refunds=[
                RefundDetail(
                    id=rf.id,
                    refund_number=rf.refund_number,
                    original_sale_id=rf.original_sale_id,
                    processed_by_name=rf.processed_by.full_name if rf.processed_by else "System",
                    refund_method=rf.refund_method,
                    reason=rf.reason,
                    total_refund_amount=Decimal(str(rf.total_refund_amount)),
                    total_cogs_reversed=(
                        Decimal(str(rf.total_cogs_reversed))
                        if include_cost_profit
                        else Decimal("0.00")
                    ),
                    gross_profit_reversed=(
                        Decimal(str(rf.gross_profit_reversed))
                        if include_cost_profit
                        else Decimal("0.00")
                    ),
                    created_at=utc_naive_to_local(rf.created_at),
                    items=[
                        RefundItemDetail(
                            id=ri.id,
                            sale_item_id=ri.sale_item_id,
                            product_name=ri.product_name_snapshot,
                            sku=ri.sku_snapshot,
                            quantity_returned=int(ri.quantity_returned),
                            is_resalable=bool(ri.is_resalable),
                            unit_refund_price=Decimal(str(ri.unit_refund_price)),
                            refund_amount=Decimal(str(ri.refund_amount)),
                            cogs_reversed=(
                                Decimal(str(ri.cogs_reversed))
                                if include_cost_profit
                                else Decimal("0.00")
                            ),
                        )
                        for ri in rf.items
                    ],
                )
                for rf in sorted(sale.refunds, key=lambda x: x.id, reverse=True)
            ],
        )

    def complete_checkout(
        self, user: AuthenticatedUser, data: CheckoutInput
    ) -> SaleDetail:
        """Atomically validate stock, record sale + historical cost snapshots, and deduct inventory."""
        require_active_permission(
            self._db, user, "can_sell", "You do not have permission to process retail sales."
        )
        if not data.items:
            raise ValidationError("Shopping cart is empty.")

        discount_amount = _to_money(data.discount_amount, "Discount")
        if discount_amount > Decimal("0.00"):
            require_active_permission(
                self._db,
                user,
                "can_apply_discount",
                "You do not have permission to apply checkout discounts.",
            )

        payment_method = data.payment_method.strip()
        if not payment_method:
            raise ValidationError("Please select a payment method.")

        # Aggregate quantities per product_id so duplicate lines cannot bypass stock check
        requested_by_product: dict[int, int] = {}
        for item in data.items:
            if int(item.quantity) <= 0:
                raise ValidationError("Cart item quantities must be greater than zero.")
            requested_by_product[item.product_id] = (
                requested_by_product.get(item.product_id, 0) + int(item.quantity)
            )

        with self._db.session_scope() as session:
            if data.idempotency_key:
                existing = self._sales.get_sale_by_idempotency_key(session, data.idempotency_key)
                if existing is not None:
                    raise DuplicateError("This checkout submission has already been completed.")

            cfg = self._settings.get_all(session)
            require_age = cfg.get("require_age_verification", "true").lower() == "true"
            allow_neg = cfg.get("allow_negative_stock", "false").lower() == "true"
            try:
                min_age = max(1, int(cfg.get("minimum_legal_age", "18")))
            except ValueError:
                min_age = 18

            if require_age and not data.age_verified:
                raise ValidationError(
                    f"Age verification ({min_age}+) confirmation is required before completing checkout."
                )

            # Lock & validate products
            products_by_id: dict[int, Product] = {}
            for pid, total_qty in requested_by_product.items():
                product = session.get(Product, pid)
                if product is None:
                    raise NotFoundError(f"Product ID {pid} no longer exists.")
                if not product.is_active:
                    raise ValidationError(
                        f"Product '{product.name}' ({product.sku}) is archived and cannot be sold."
                    )
                if not allow_neg and int(product.quantity) < total_qty:
                    raise StockConstraintError(
                        f"Insufficient stock for '{product.name}' ({product.sku}): "
                        f"available {product.quantity}, requested {total_qty}."
                    )
                products_by_id[pid] = product

            # Compute gross totals per consolidated product line
            consolidated_lines: list[tuple[Product, int, Decimal, Decimal]] = []
            line_gross_list: list[Decimal] = []
            for pid, qty in requested_by_product.items():
                product = products_by_id[pid]
                sell_price = Decimal(str(product.selling_price)).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                gross = (Decimal(qty) * sell_price).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
                consolidated_lines.append((product, qty, sell_price, gross))
                line_gross_list.append(gross)

            subtotal = sum(line_gross_list, Decimal("0.00")).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            if discount_amount > subtotal:
                raise ValidationError(
                    f"Discount ({discount_amount}) cannot exceed subtotal ({subtotal})."
                )

            net_total = (subtotal - discount_amount).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )

            # Validate payment tendered & change due
            if payment_method.lower() == "cash":
                if data.amount_tendered is None:
                    tendered = net_total
                else:
                    tendered = _to_money(data.amount_tendered, "Cash received")
                if tendered < net_total:
                    raise ValidationError(
                        f"Cash received ({tendered}) is less than grand total ({net_total})."
                    )
                change_due = (tendered - net_total).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
            else:
                tendered = (
                    net_total
                    if data.amount_tendered is None
                    else _to_money(data.amount_tendered, "Payment amount")
                )
                if tendered < net_total:
                    raise ValidationError(
                        f"Payment amount ({tendered}) must cover the full grand total ({net_total})."
                    )
                change_due = Decimal("0.00")

            line_discounts = allocate_order_discount(line_gross_list, discount_amount)

            now_local = datetime.now().astimezone()
            tx_id = self._sales.generate_next_transaction_id(session, now_local)
            now_utc = utc_now()

            # Compute exact COGS from unrounded weighted-average costs before sale
            raw_total_cogs = Decimal("0.00000000")
            sale_item_specs: list[tuple[Product, int, Decimal, Decimal, Decimal, Decimal]] = []
            for idx, (product, qty, sell_price, gross) in enumerate(consolidated_lines):
                unit_cost_snap = Decimal(str(product.purchase_price))
                line_disc = line_discounts[idx]
                line_total = (gross - line_disc).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
                raw_total_cogs += Decimal(qty) * unit_cost_snap
                sale_item_specs.append(
                    (product, qty, sell_price, unit_cost_snap, line_disc, line_total)
                )

            total_cogs = raw_total_cogs.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            gross_profit = (net_total - total_cogs).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )

            sale = Sale(
                transaction_id=tx_id,
                cashier_id=user.id,
                status="completed",
                payment_method=payment_method,
                payment_reference=data.payment_reference.strip(),
                subtotal=subtotal,
                discount_amount=discount_amount,
                total_amount=net_total,
                amount_tendered=tendered,
                change_due=change_due,
                total_cost=total_cogs,
                gross_profit=gross_profit,
                customer_name=data.customer_name.strip(),
                customer_phone=data.customer_phone.strip(),
                age_verified=bool(data.age_verified),
                age_verified_by_id=user.id if data.age_verified else None,
                age_verified_at=now_utc if data.age_verified else None,
                age_threshold_snapshot=min_age if require_age or data.age_verified else None,
                idempotency_key=data.idempotency_key,
                notes=data.notes.strip(),
            )
            session.add(sale)
            session.flush()

            for product, qty, sell_price, unit_cost_snap, line_disc, line_total in sale_item_specs:
                qty_before = int(product.quantity)
                qty_after = qty_before - qty
                if not allow_neg and qty_after < 0:
                    raise StockConstraintError(f"Stock deduction failed for '{product.sku}'.")

                product.quantity = qty_after
                session.add(product)

                session.add(
                    SaleItem(
                        sale_id=sale.id,
                        product_id=product.id,
                        product_name_snapshot=product.name,
                        sku_snapshot=product.sku,
                        brand_name_snapshot=(
                            product.brand.name if product.brand else "Unassigned Brand"
                        ),
                        category_name_snapshot=(
                            product.category.name if product.category else "Unassigned Category"
                        ),
                        quantity=qty,
                        refunded_quantity=0,
                        unit_selling_price=sell_price,
                        unit_cost_snapshot=unit_cost_snap,
                        discount_amount=line_disc,
                        line_total=line_total,
                    )
                )

                session.add(
                    StockMovement(
                        product_id=product.id,
                        movement_type="sale",
                        quantity_change=-qty,
                        quantity_before=qty_before,
                        quantity_after=qty_after,
                        unit_cost=unit_cost_snap,
                        reference_type="sale",
                        reference_id=sale.id,
                        notes=f"POS Sale {tx_id}",
                        created_by_id=user.id,
                    )
                )

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="sale_completed",
                entity_type="sale",
                entity_id=str(sale.id),
                details=(
                    f"Completed {tx_id}: {len(sale_item_specs)} item(s), "
                    f"total={net_total}, COGS={total_cogs}, profit={gross_profit}"
                ),
            )
            sale_id = sale.id

        return self.get_sale_detail(sale_id)

    def preview_refund(self, sale_id: int, items: list[RefundItemInput]) -> dict[str, Decimal]:
        """Compute exact refund amount, COGS reversal, and profit reversal without modifying DB."""
        with self._db.session_scope() as session:
            sale = self._sales.get_sale_by_id(session, sale_id)
            if sale is None:
                raise NotFoundError("Sale transaction not found.")
            sale_items = {it.id: it for it in sale.items}
            total_amt = Decimal("0.00")
            raw_cogs = Decimal("0.00000000")

            for req in items:
                if req.quantity_returned <= 0:
                    continue
                si = sale_items.get(req.sale_item_id)
                if si is None:
                    continue
                remaining_qty = int(si.quantity) - int(si.refunded_quantity)
                if req.quantity_returned > remaining_qty:
                    raise ValidationError(
                        f"Cannot return {req.quantity_returned} of '{si.sku_snapshot}' "
                        f"(only {remaining_qty} remaining refundable)."
                    )
                prev_amt = self._sales.get_previously_refunded_amount(session, si.id)
                remaining_amt = Decimal(str(si.line_total)) - prev_amt
                if req.quantity_returned == remaining_qty:
                    line_ref_amt = remaining_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
                else:
                    unit_net = Decimal(str(si.line_total)) / Decimal(int(si.quantity))
                    line_ref_amt = (unit_net * Decimal(req.quantity_returned)).quantize(
                        TWO_PLACES, rounding=ROUND_HALF_UP
                    )
                total_amt += line_ref_amt
                raw_cogs += Decimal(req.quantity_returned) * Decimal(str(si.unit_cost_snapshot))

            cogs_rev = raw_cogs.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            return {
                "refund_amount": total_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                "cogs_reversed": cogs_rev,
                "gross_profit_reversed": (total_amt - cogs_rev).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                ),
            }

    def process_refund(self, user: AuthenticatedUser, data: RefundInput) -> SaleDetail:
        """Create a linked refund record, reverse COGS/revenue, and restock resalable items atomically."""
        require_active_permission(
            self._db, user, "can_refund", "You do not have permission to process refunds."
        )

        clean_reason = data.reason.strip()
        if not clean_reason:
            raise ValidationError("A reason is required to process a refund.")

        requested_items = [it for it in data.items if int(it.quantity_returned) > 0]
        if not requested_items:
            raise ValidationError("Select at least one item with quantity greater than zero to refund.")

        with self._db.session_scope() as session:
            if data.idempotency_key:
                existing = self._sales.get_refund_by_idempotency_key(
                    session, data.idempotency_key
                )
                if existing is not None:
                    raise DuplicateError("This refund submission has already been processed.")

            sale = self._sales.get_sale_by_id(session, data.sale_id)
            if sale is None:
                raise NotFoundError("Original sale transaction not found.")
            if sale.status == "refunded":
                raise ValidationError("This sale has already been fully refunded.")

            sale_items_by_id = {it.id: it for it in sale.items}

            # Consolidate duplicate sale_item_id entries in request
            qty_by_sale_item: dict[int, tuple[int, bool]] = {}
            for req in requested_items:
                if req.sale_item_id not in sale_items_by_id:
                    raise ValidationError("Refund references an item not belonging to this sale.")
                if req.sale_item_id in qty_by_sale_item:
                    prev_q, prev_res = qty_by_sale_item[req.sale_item_id]
                    qty_by_sale_item[req.sale_item_id] = (
                        prev_q + int(req.quantity_returned),
                        prev_res and req.is_resalable,
                    )
                else:
                    qty_by_sale_item[req.sale_item_id] = (
                        int(req.quantity_returned),
                        bool(req.is_resalable),
                    )

            refund_lines: list[tuple[SaleItem, int, bool, Decimal, Decimal, Decimal]] = []
            total_refund_amount = Decimal("0.00")
            raw_total_cogs_reversed = Decimal("0.00000000")

            for si_id, (qty_ret, is_resalable) in qty_by_sale_item.items():
                si = sale_items_by_id[si_id]
                remaining_qty = int(si.quantity) - int(si.refunded_quantity)
                if qty_ret <= 0 or qty_ret > remaining_qty:
                    raise ValidationError(
                        f"Cannot refund {qty_ret} of '{si.product_name_snapshot}' ({si.sku_snapshot}); "
                        f"remaining refundable quantity is {remaining_qty}."
                    )

                prev_refunded_amt = self._sales.get_previously_refunded_amount(session, si.id)
                remaining_amt = Decimal(str(si.line_total)) - prev_refunded_amt
                unit_net_price = (Decimal(str(si.line_total)) / Decimal(int(si.quantity))).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                if qty_ret == remaining_qty:
                    refund_amt = remaining_amt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
                else:
                    refund_amt = (
                        (Decimal(str(si.line_total)) / Decimal(int(si.quantity))) * Decimal(qty_ret)
                    ).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

                unit_cost_snap = Decimal(str(si.unit_cost_snapshot))
                line_raw_cogs = Decimal(qty_ret) * unit_cost_snap
                line_cogs_rev = line_raw_cogs.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

                total_refund_amount += refund_amt
                raw_total_cogs_reversed += line_raw_cogs
                refund_lines.append(
                    (si, qty_ret, is_resalable, unit_net_price, refund_amt, line_cogs_rev)
                )

            total_cogs_reversed = raw_total_cogs_reversed.quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            gross_profit_reversed = (total_refund_amount - total_cogs_reversed).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )

            now_local = datetime.now().astimezone()
            refund_number = self._sales.generate_next_refund_number(session, now_local)

            refund = Refund(
                refund_number=refund_number,
                original_sale_id=sale.id,
                processed_by_id=user.id,
                refund_method=data.refund_method.strip() or sale.payment_method,
                reason=clean_reason,
                total_refund_amount=total_refund_amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                total_cogs_reversed=total_cogs_reversed,
                gross_profit_reversed=gross_profit_reversed,
                idempotency_key=data.idempotency_key,
            )
            session.add(refund)
            session.flush()

            for si, qty_ret, is_resalable, unit_net_price, refund_amt, line_cogs_rev in refund_lines:
                si.refunded_quantity = int(si.refunded_quantity) + qty_ret
                session.add(si)

                session.add(
                    RefundItem(
                        refund_id=refund.id,
                        sale_item_id=si.id,
                        product_id=si.product_id,
                        product_name_snapshot=si.product_name_snapshot,
                        sku_snapshot=si.sku_snapshot,
                        quantity_returned=qty_ret,
                        is_resalable=is_resalable,
                        unit_refund_price=unit_net_price,
                        refund_amount=refund_amt,
                        unit_cost_snapshot=Decimal(str(si.unit_cost_snapshot)),
                        cogs_reversed=line_cogs_rev,
                    )
                )

                if is_resalable:
                    product = session.get(Product, si.product_id)
                    if product is None:
                        raise NotFoundError(
                            f"Product ID {si.product_id} not found for restocking."
                        )
                    qty_before = int(product.quantity)
                    qty_after = qty_before + qty_ret
                    product.quantity = qty_after
                    session.add(product)

                    session.add(
                        StockMovement(
                            product_id=product.id,
                            movement_type="return",
                            quantity_change=qty_ret,
                            quantity_before=qty_before,
                            quantity_after=qty_after,
                            unit_cost=Decimal(str(si.unit_cost_snapshot)),
                            reference_type="refund",
                            reference_id=refund.id,
                            notes=(
                                f"Resalable return {refund_number} from {sale.transaction_id}: "
                                f"{clean_reason}"
                            ),
                            created_by_id=user.id,
                        )
                    )

            # Update sale status without altering original sale monetary/cost snapshots
            all_refunded = all(int(it.refunded_quantity) >= int(it.quantity) for it in sale.items)
            sale.status = "refunded" if all_refunded else "partially_refunded"
            session.add(sale)

            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="sale_refunded",
                entity_type="refund",
                entity_id=str(refund.id),
                details=(
                    f"Processed {refund_number} on {sale.transaction_id}: "
                    f"refund={total_refund_amount}, COGS_rev={total_cogs_reversed}, "
                    f"reason='{clean_reason}'"
                ),
            )

        return self.get_sale_detail(data.sale_id)
