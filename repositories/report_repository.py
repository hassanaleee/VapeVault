"""Read-only analytical SQLAlchemy queries for all Milestone 5 financial reports."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from database.models import (
    Brand,
    Category,
    Expense,
    Product,
    Purchase,
    Refund,
    RefundItem,
    Sale,
    SaleItem,
    Supplier,
    SupplierPayment,
)
from repositories.supplier_repository import SupplierRepository
from utils.datetime_utils import local_range_bounds_utc, utc_naive_to_local


TWO_PLACES = Decimal("0.01")
VALID_SALE_STATUSES = ("completed", "partially_refunded", "refunded")


class ReportRepository:
    """Isolated read-only queries computing P&L, sales, product performance, inventory, and supplier summaries."""

    def get_profit_loss_summary(
        self, session: Session, start_date: date, end_date: date
    ) -> dict:
        start_utc, end_utc = local_range_bounds_utc(start_date, end_date)

        sales_row = session.execute(
            select(
                func.count(Sale.id).label("sale_count"),
                func.coalesce(func.sum(Sale.subtotal), Decimal("0.00")).label("gross_sales"),
                func.coalesce(func.sum(Sale.discount_amount), Decimal("0.00")).label("discounts"),
                func.coalesce(func.sum(Sale.total_amount), Decimal("0.00")).label(
                    "sales_after_discounts"
                ),
                func.coalesce(func.sum(Sale.total_cost), Decimal("0.00")).label("gross_cogs"),
            ).where(
                and_(
                    Sale.created_at >= start_utc,
                    Sale.created_at < end_utc,
                    Sale.status.in_(VALID_SALE_STATUSES),
                )
            )
        ).one()

        refund_row = session.execute(
            select(
                func.coalesce(func.sum(Refund.total_refund_amount), Decimal("0.00")).label(
                    "refunds"
                ),
                func.coalesce(func.sum(Refund.total_cogs_reversed), Decimal("0.00")).label(
                    "cogs_reversed"
                ),
            ).where(
                and_(
                    Refund.created_at >= start_utc,
                    Refund.created_at < end_utc,
                )
            )
        ).one()

        exp_total = session.scalar(
            select(func.coalesce(func.sum(Expense.amount), Decimal("0.00"))).where(
                and_(
                    Expense.is_voided.is_(False),
                    Expense.expense_date >= start_date,
                    Expense.expense_date <= end_date,
                )
            )
        )

        exp_cat_rows = session.execute(
            select(
                Expense.category,
                func.coalesce(func.sum(Expense.amount), Decimal("0.00")).label("total"),
            )
            .where(
                and_(
                    Expense.is_voided.is_(False),
                    Expense.expense_date >= start_date,
                    Expense.expense_date <= end_date,
                )
            )
            .group_by(Expense.category)
            .order_by(func.sum(Expense.amount).desc(), Expense.category.asc())
        ).all()

        gross_sales = Decimal(str(sales_row.gross_sales or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        discounts = Decimal(str(sales_row.discounts or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        sales_after_discounts = Decimal(str(sales_row.sales_after_discounts or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        refunds = Decimal(str(refund_row.refunds or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        net_sales_revenue = (sales_after_discounts - refunds).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )

        gross_cogs = Decimal(str(sales_row.gross_cogs or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        cogs_reversed = Decimal(str(refund_row.cogs_reversed or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        cogs = (gross_cogs - cogs_reversed).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

        gross_profit = (net_sales_revenue - cogs).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        operating_expenses = Decimal(str(exp_total or "0.00")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        net_profit = (gross_profit - operating_expenses).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )

        return {
            "completed_sales_count": int(sales_row.sale_count or 0),
            "gross_sales": gross_sales,
            "discounts": discounts,
            "refunds": refunds,
            "net_sales_revenue": net_sales_revenue,
            "gross_cogs": gross_cogs,
            "cogs_reversed": cogs_reversed,
            "cogs": cogs,
            "gross_profit": gross_profit,
            "operating_expenses": operating_expenses,
            "net_profit": net_profit,
            "expenses_by_category": [
                (r.category, Decimal(str(r.total)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP))
                for r in exp_cat_rows
            ],
        }

    def get_sales_breakdowns(
        self, session: Session, start_date: date, end_date: date
    ) -> dict:
        start_utc, end_utc = local_range_bounds_utc(start_date, end_date)

        sale_rows = session.execute(
            select(
                Sale.created_at,
                Sale.payment_method,
                Sale.subtotal,
                Sale.discount_amount,
                Sale.total_amount,
                Sale.total_cost,
            ).where(
                and_(
                    Sale.created_at >= start_utc,
                    Sale.created_at < end_utc,
                    Sale.status.in_(VALID_SALE_STATUSES),
                )
            )
        ).all()

        refund_rows = session.execute(
            select(
                Refund.created_at,
                Refund.refund_method,
                Refund.total_refund_amount,
                Refund.total_cogs_reversed,
            ).where(
                and_(
                    Refund.created_at >= start_utc,
                    Refund.created_at < end_utc,
                )
            )
        ).all()

        daily: dict[date, dict] = {}
        by_method: dict[str, dict] = {}

        def _ensure_day(d: date) -> dict:
            if d not in daily:
                daily[d] = {
                    "day": d,
                    "sale_count": 0,
                    "gross_sales": Decimal("0.00"),
                    "discounts": Decimal("0.00"),
                    "refunds": Decimal("0.00"),
                    "net_revenue": Decimal("0.00"),
                    "cogs": Decimal("0.00"),
                    "gross_profit": Decimal("0.00"),
                }
            return daily[d]

        def _ensure_method(m: str) -> dict:
            if m not in by_method:
                by_method[m] = {
                    "payment_method": m,
                    "sale_count": 0,
                    "gross_after_discount": Decimal("0.00"),
                    "refunds": Decimal("0.00"),
                    "net_amount": Decimal("0.00"),
                }
            return by_method[m]

        for created_at, method, subtotal, disc, total_amt, total_cost in sale_rows:
            d = utc_naive_to_local(created_at).date()
            sub_d = Decimal(str(subtotal or "0.00"))
            disc_d = Decimal(str(disc or "0.00"))
            tot_d = Decimal(str(total_amt or "0.00"))
            cost_d = Decimal(str(total_cost or "0.00"))

            day_b = _ensure_day(d)
            day_b["sale_count"] += 1
            day_b["gross_sales"] += sub_d
            day_b["discounts"] += disc_d
            day_b["net_revenue"] += tot_d
            day_b["cogs"] += cost_d

            m_b = _ensure_method(method)
            m_b["sale_count"] += 1
            m_b["gross_after_discount"] += tot_d
            m_b["net_amount"] += tot_d

        for created_at, method, ref_amt, cogs_rev in refund_rows:
            d = utc_naive_to_local(created_at).date()
            r_amt = Decimal(str(ref_amt or "0.00"))
            r_cogs = Decimal(str(cogs_rev or "0.00"))

            day_b = _ensure_day(d)
            day_b["refunds"] += r_amt
            day_b["net_revenue"] -= r_amt
            day_b["cogs"] -= r_cogs

            m_b = _ensure_method(method)
            m_b["refunds"] += r_amt
            m_b["net_amount"] -= r_amt

        for b in daily.values():
            b["gross_sales"] = b["gross_sales"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            b["discounts"] = b["discounts"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            b["refunds"] = b["refunds"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            b["net_revenue"] = b["net_revenue"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            b["cogs"] = b["cogs"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            b["gross_profit"] = (b["net_revenue"] - b["cogs"]).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )

        for mb in by_method.values():
            mb["gross_after_discount"] = mb["gross_after_discount"].quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            mb["refunds"] = mb["refunds"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            mb["net_amount"] = mb["net_amount"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

        return {
            "sales_by_day": [daily[k] for k in sorted(daily.keys(), reverse=True)],
            "sales_by_payment_method": sorted(
                by_method.values(), key=lambda x: x["net_amount"], reverse=True
            ),
        }

    def get_performance_report(
        self, session: Session, start_date: date, end_date: date
    ) -> dict:
        start_utc, end_utc = local_range_bounds_utc(start_date, end_date)

        # Historical SaleItems in range: read historical brand/category snapshots directly
        # without joining to mutable current Product.brand_id / Product.category_id.
        sale_items = session.execute(
            select(
                SaleItem.id,
                SaleItem.product_id,
                SaleItem.product_name_snapshot,
                SaleItem.sku_snapshot,
                SaleItem.brand_name_snapshot,
                SaleItem.category_name_snapshot,
                SaleItem.quantity,
                SaleItem.line_total,
                SaleItem.unit_cost_snapshot,
            )
            .join(Sale, SaleItem.sale_id == Sale.id)
            .where(
                and_(
                    Sale.created_at >= start_utc,
                    Sale.created_at < end_utc,
                    Sale.status.in_(VALID_SALE_STATUSES),
                )
            )
        ).all()

        # RefundItems in range preserve historical brand/category attribution via original SaleItem
        refund_items = session.execute(
            select(
                RefundItem.sale_item_id,
                RefundItem.product_id,
                RefundItem.product_name_snapshot,
                RefundItem.sku_snapshot,
                SaleItem.brand_name_snapshot,
                SaleItem.category_name_snapshot,
                RefundItem.quantity_returned,
                RefundItem.refund_amount,
                RefundItem.cogs_reversed,
            )
            .join(Refund, RefundItem.refund_id == Refund.id)
            .outerjoin(SaleItem, RefundItem.sale_item_id == SaleItem.id)
            .where(
                and_(
                    Refund.created_at >= start_utc,
                    Refund.created_at < end_utc,
                )
            )
        ).all()

        legacy_brand = "Legacy / Unrecorded Brand"
        legacy_cat = "Legacy / Unrecorded Category"

        prod_map: dict[tuple[int, str, str, str, str], dict] = {}
        brand_map: dict[str, dict] = {}
        cat_map: dict[str, dict] = {}

        def _resolve_brand(raw: str | None) -> str:
            val = (raw or "").strip()
            return val if val else legacy_brand

        def _resolve_cat(raw: str | None) -> str:
            val = (raw or "").strip()
            return val if val else legacy_cat

        def _get_prod(pid: int, sku: str, name: str, bname: str, cname: str) -> dict:
            key = (pid, sku, name, bname, cname)
            if key not in prod_map:
                prod_map[key] = {
                    "product_id": pid,
                    "sku": sku,
                    "product_name": name,
                    "brand_name": bname,
                    "category_name": cname,
                    "units_sold": 0,
                    "units_refunded": 0,
                    "net_units": 0,
                    "gross_revenue": Decimal("0.00"),
                    "refund_value": Decimal("0.00"),
                    "net_revenue": Decimal("0.00"),
                    "raw_cogs": Decimal("0.00000000"),
                    "cogs_reversed": Decimal("0.00"),
                    "cogs": Decimal("0.00"),
                    "gross_profit": Decimal("0.00"),
                }
            return prod_map[key]

        def _get_group(mapping: dict[str, dict], gname: str) -> dict:
            if gname not in mapping:
                mapping[gname] = {
                    "id": len(mapping) + 1,
                    "name": gname,
                    "units_sold": 0,
                    "units_refunded": 0,
                    "net_units": 0,
                    "gross_revenue": Decimal("0.00"),
                    "refund_value": Decimal("0.00"),
                    "net_revenue": Decimal("0.00"),
                    "raw_cogs": Decimal("0.00000000"),
                    "cogs_reversed": Decimal("0.00"),
                    "cogs": Decimal("0.00"),
                    "gross_profit": Decimal("0.00"),
                }
            return mapping[gname]

        for r in sale_items:
            qty = int(r.quantity)
            rev = Decimal(str(r.line_total))
            raw_cost = Decimal(qty) * Decimal(str(r.unit_cost_snapshot))
            bname = _resolve_brand(r.brand_name_snapshot)
            cname = _resolve_cat(r.category_name_snapshot)

            pb = _get_prod(r.product_id, r.sku_snapshot, r.product_name_snapshot, bname, cname)
            pb["units_sold"] += qty
            pb["gross_revenue"] += rev
            pb["raw_cogs"] += raw_cost

            bb = _get_group(brand_map, bname)
            bb["units_sold"] += qty
            bb["gross_revenue"] += rev
            bb["raw_cogs"] += raw_cost

            cb = _get_group(cat_map, cname)
            cb["units_sold"] += qty
            cb["gross_revenue"] += rev
            cb["raw_cogs"] += raw_cost

        for r in refund_items:
            qty_ret = int(r.quantity_returned)
            ref_amt = Decimal(str(r.refund_amount))
            cogs_rev = Decimal(str(r.cogs_reversed))
            bname = _resolve_brand(r.brand_name_snapshot)
            cname = _resolve_cat(r.category_name_snapshot)

            pb = _get_prod(r.product_id, r.sku_snapshot, r.product_name_snapshot, bname, cname)
            pb["units_refunded"] += qty_ret
            pb["refund_value"] += ref_amt
            pb["cogs_reversed"] += cogs_rev

            bb = _get_group(brand_map, bname)
            bb["units_refunded"] += qty_ret
            bb["refund_value"] += ref_amt
            bb["cogs_reversed"] += cogs_rev

            cb = _get_group(cat_map, cname)
            cb["units_refunded"] += qty_ret
            cb["refund_value"] += ref_amt
            cb["cogs_reversed"] += cogs_rev

        for mapping in (prod_map, brand_map, cat_map):
            for row in mapping.values():
                row["net_units"] = row["units_sold"] - row["units_refunded"]
                row["gross_revenue"] = row["gross_revenue"].quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                row["refund_value"] = row["refund_value"].quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                row["net_revenue"] = (row["gross_revenue"] - row["refund_value"]).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                gross_cogs = row["raw_cogs"].quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
                row["cogs"] = (gross_cogs - row["cogs_reversed"]).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
                row["gross_profit"] = (row["net_revenue"] - row["cogs"]).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )

        return {
            "products": sorted(
                prod_map.values(),
                key=lambda x: (x["net_revenue"], x["net_units"]),
                reverse=True,
            ),
            "brands": sorted(
                brand_map.values(),
                key=lambda x: (x["net_revenue"], x["net_units"]),
                reverse=True,
            ),
            "categories": sorted(
                cat_map.values(),
                key=lambda x: (x["net_revenue"], x["net_units"]),
                reverse=True,
            ),
        }

    def get_inventory_valuation_report(self, session: Session) -> dict:
        rows = session.execute(
            select(
                Product.id,
                Product.sku,
                Product.name,
                Brand.name.label("brand_name"),
                Category.name.label("category_name"),
                Product.quantity,
                Product.min_stock_threshold,
                Product.purchase_price,
            )
            .join(Brand, Product.brand_id == Brand.id)
            .join(Category, Product.category_id == Category.id)
            .where(Product.is_active.is_(True))
            .order_by(Product.name.asc())
        ).all()

        items: list[dict] = []
        low_stock: list[dict] = []
        total_units = 0
        raw_total_value = Decimal("0.00000000")

        for r in rows:
            qty = int(r.quantity)
            avg_cost = Decimal(str(r.purchase_price))
            raw_val = Decimal(qty) * avg_cost
            item_val = raw_val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            total_units += qty
            raw_total_value += raw_val

            status = (
                "Out of Stock"
                if qty <= 0
                else ("Low Stock" if qty <= int(r.min_stock_threshold) else "In Stock")
            )
            entry = {
                "product_id": r.id,
                "sku": r.sku,
                "name": r.name,
                "brand_name": r.brand_name,
                "category_name": r.category_name,
                "quantity": qty,
                "min_stock_threshold": int(r.min_stock_threshold),
                "avg_unit_cost": avg_cost,
                "inventory_value": item_val,
                "stock_status": status,
            }
            items.append(entry)
            if qty <= int(r.min_stock_threshold):
                low_stock.append(entry)

        return {
            "items": items,
            "low_stock_items": low_stock,
            "total_units": total_units,
            "total_inventory_value": raw_total_value.quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            ),
        }

    def get_purchase_supplier_summary(
        self, session: Session, start_date: date, end_date: date
    ) -> dict:
        suppliers = list(session.scalars(select(Supplier).order_by(Supplier.name.asc())).all())

        # Received purchases within period
        recv_rows = session.execute(
            select(
                Purchase.supplier_id,
                func.count(Purchase.id).label("cnt"),
                func.coalesce(func.sum(Purchase.total_amount), Decimal("0.00")).label("total_val"),
            )
            .where(
                and_(
                    Purchase.status == "received",
                    Purchase.purchase_date >= start_date,
                    Purchase.purchase_date <= end_date,
                )
            )
            .group_by(Purchase.supplier_id)
        ).all()
        recv_by_sup = {
            r.supplier_id: (int(r.cnt or 0), Decimal(str(r.total_val or "0.00")))
            for r in recv_rows
        }

        # Payments recorded within period
        pay_rows = session.execute(
            select(
                SupplierPayment.supplier_id,
                func.coalesce(func.sum(SupplierPayment.amount), Decimal("0.00")).label("paid"),
            )
            .where(
                and_(
                    SupplierPayment.payment_date >= start_date,
                    SupplierPayment.payment_date <= end_date,
                )
            )
            .group_by(SupplierPayment.supplier_id)
        ).all()
        paid_by_sup = {r.supplier_id: Decimal(str(r.paid or "0.00")) for r in pay_rows}

        # Reuse canonical SupplierRepository payable & draft-commitment aggregation
        payable_aggs = SupplierRepository().get_supplier_payable_aggregates(session)

        supplier_rows: list[dict] = []
        total_received_count = 0
        total_purchase_value = Decimal("0.00")
        total_paid_in_period = Decimal("0.00")
        total_outstanding = Decimal("0.00")
        total_pending_commitments = Decimal("0.00")

        for sup in suppliers:
            cnt, val = recv_by_sup.get(sup.id, (0, Decimal("0.00")))
            paid = paid_by_sup.get(sup.id, Decimal("0.00"))
            agg = payable_aggs.get(sup.id)
            out = agg["outstanding_balance"] if agg else Decimal("0.00")
            draft_val = agg["pending_commitments"] if agg else Decimal("0.00")

            total_received_count += cnt
            total_purchase_value += val
            total_paid_in_period += paid
            total_outstanding += out
            total_pending_commitments += draft_val

            supplier_rows.append(
                {
                    "supplier_id": sup.id,
                    "supplier_name": sup.name,
                    "is_active": sup.is_active,
                    "received_purchases": cnt,
                    "purchase_value": val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                    "amount_paid": paid.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                    "outstanding_balance": out.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                    "pending_commitments": draft_val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
                }
            )

        return {
            "total_purchases_received": total_received_count,
            "total_purchase_value": total_purchase_value.quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            ),
            "amount_paid_to_suppliers": total_paid_in_period.quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            ),
            "outstanding_supplier_balances": total_outstanding.quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            ),
            "total_pending_commitments": total_pending_commitments.quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            ),
            "supplier_summaries": supplier_rows,
        }
