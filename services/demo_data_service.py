"""Optional fictional demonstration data seeder and safe reset utility."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import delete, func, select

from database.connection import DatabaseManager
from database.models import (
    Brand,
    Category,
    Product,
    PurchaseItem,
    SaleItem,
    StockMovement,
)
from repositories.user_repository import UserRepository


DEMO_BRANDS: list[dict[str, str]] = [
    {
        "name": "Northstar Labs",
        "country": "United Kingdom",
        "description": "[Demo] Fictional precision e-liquid and nic-salt laboratory.",
    },
    {
        "name": "Cloudline",
        "country": "United States",
        "description": "[Demo] Fictional compact pod systems and replacement hardware brand.",
    },
    {
        "name": "EmberWorks",
        "country": "Malaysia",
        "description": "[Demo] Fictional high-capacity disposable and mesh coil maker.",
    },
    {
        "name": "MistHouse",
        "country": "Canada",
        "description": "[Demo] Fictional botanical and dessert e-liquid studio.",
    },
]

DEMO_PRODUCTS: list[dict] = [
    {
        "name": "EmberWorks Pulse 9000",
        "sku": "DEMO-EW-9000-MNT",
        "brand": "EmberWorks",
        "category": "Disposable Vapes",
        "variant": "Arctic Mint",
        "description": "[Demo] Fictional 9000-puff rechargeable disposable device.",
        "purchase_price": Decimal("2100.00"),
        "selling_price": Decimal("3200.00"),
        "quantity": 18,
        "min_stock_threshold": 6,
        "attributes": {
            "model": "Pulse 9000",
            "puff_rating": 9000,
            "color_variant": "Arctic Mint / Matte Slate",
        },
    },
    {
        "name": "EmberWorks Air 5000",
        "sku": "DEMO-EW-5000-BLU",
        "brand": "EmberWorks",
        "category": "Disposable Vapes",
        "variant": "Blue Razz Ice",
        "description": "[Demo] Fictional compact 5000-puff disposable.",
        "purchase_price": Decimal("1650.00"),
        "selling_price": Decimal("2500.00"),
        "quantity": 4,
        "min_stock_threshold": 5,
        "attributes": {
            "model": "Air 5000",
            "puff_rating": 5000,
            "color_variant": "Blue Razz Ice",
        },
    },
    {
        "name": "Cloudline Kestrel Pod Kit",
        "sku": "DEMO-CL-KST-GRN",
        "brand": "Cloudline",
        "category": "Pod Systems",
        "variant": "Forest Green",
        "description": "[Demo] Fictional 30W aluminum alloy pod system with USB-C.",
        "purchase_price": Decimal("4300.00"),
        "selling_price": Decimal("6200.00"),
        "quantity": 9,
        "min_stock_threshold": 4,
        "attributes": {
            "model": "Kestrel Pro",
            "compatibility": "Cloudline K-Series Pods (0.6 / 0.8 / 1.0 ohm)",
            "color": "Forest Green",
        },
    },
    {
        "name": "Cloudline Apex Mod 80W",
        "sku": "DEMO-CL-APX-BLK",
        "brand": "Cloudline",
        "category": "Refillable Devices",
        "variant": "Obsidian Black",
        "description": "[Demo] Fictional single-18650 refillable kit.",
        "purchase_price": Decimal("6800.00"),
        "selling_price": Decimal("9400.00"),
        "quantity": 5,
        "min_stock_threshold": 3,
        "attributes": {
            "model": "Apex 80W",
            "compatibility": "Cloudline M-Mesh Coils",
            "color": "Obsidian Black",
        },
    },
    {
        "name": "Northstar Salts Mango Frost 30ml",
        "sku": "DEMO-NS-MNG-30-25",
        "brand": "Northstar Labs",
        "category": "E-liquids",
        "variant": "30ml / 25mg",
        "description": "[Demo] Fictional tropical mango nicotine salt blend.",
        "purchase_price": Decimal("1450.00"),
        "selling_price": Decimal("2300.00"),
        "quantity": 24,
        "min_stock_threshold": 8,
        "attributes": {
            "flavor": "Mango Frost",
            "bottle_size_ml": 30,
            "nicotine_strength": 25,
        },
    },
    {
        "name": "MistHouse Vanilla Custard 60ml",
        "sku": "DEMO-MH-VNC-60-3",
        "brand": "MistHouse",
        "category": "E-liquids",
        "variant": "60ml / 3mg",
        "description": "[Demo] Fictional freebase dessert e-liquid.",
        "purchase_price": Decimal("1900.00"),
        "selling_price": Decimal("2950.00"),
        "quantity": 0,
        "min_stock_threshold": 5,
        "attributes": {
            "flavor": "Vanilla Custard",
            "bottle_size_ml": 60,
            "nicotine_strength": 3,
        },
    },
    {
        "name": "Cloudline K-Series Mesh Coil 0.6Ω",
        "sku": "DEMO-CL-COIL-06",
        "brand": "Cloudline",
        "category": "Coils",
        "variant": "0.6 ohm (Single)",
        "description": "[Demo] Fictional RDL mesh replacement coil.",
        "purchase_price": Decimal("420.00"),
        "selling_price": Decimal("700.00"),
        "quantity": 35,
        "min_stock_threshold": 10,
        "attributes": {
            "resistance": "0.6 ohm",
            "compatibility": "Cloudline Kestrel & K-Series Tanks",
        },
    },
    {
        "name": "Cloudline K-Series Empty Pod 2ml",
        "sku": "DEMO-CL-POD-2ML",
        "brand": "Cloudline",
        "category": "Replacement Pods",
        "variant": "0.8 ohm Top-Fill",
        "description": "[Demo] Fictional leak-resistant replacement cartridge.",
        "purchase_price": Decimal("550.00"),
        "selling_price": Decimal("900.00"),
        "quantity": 3,
        "min_stock_threshold": 6,
        "attributes": {
            "resistance": "0.8 ohm",
            "compatibility": "Cloudline Kestrel Pro",
        },
    },
    {
        "name": "EmberWorks 18650 3000mAh Cell",
        "sku": "DEMO-EW-18650-30",
        "brand": "EmberWorks",
        "category": "Batteries",
        "variant": "Flat-Top 20A",
        "description": "[Demo] Fictional high-drain IMR rechargeable battery.",
        "purchase_price": Decimal("1150.00"),
        "selling_price": Decimal("1800.00"),
        "quantity": 11,
        "min_stock_threshold": 4,
        "attributes": {
            "product_type": "18650 Li-ion Cell",
            "specifications": "3000mAh / 20A CDR / 3.7V",
        },
    },
    {
        "name": "MistHouse Braided USB-C Cable",
        "sku": "DEMO-MH-USBC-1M",
        "brand": "MistHouse",
        "category": "Accessories",
        "variant": "1m Charcoal",
        "description": "[Demo] Fictional durable charging cable for pod devices.",
        "purchase_price": Decimal("320.00"),
        "selling_price": Decimal("650.00"),
        "quantity": 14,
        "min_stock_threshold": 5,
        "attributes": {
            "product_type": "Charging Cable",
            "specifications": "USB-A to USB-C, 1m nylon braided, 5V/2A",
        },
    },
]


@dataclass(frozen=True)
class DemoSeedResult:
    brands_added: int
    products_added: int
    skipped_existing: int


@dataclass(frozen=True)
class DemoResetResult:
    products_removed: int
    products_preserved_with_history: int
    brands_removed: int


class DemoDataService:
    """Safely seeds and resets fictional demonstration catalog data."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._users = UserRepository()

    def seed_demo_data(self, actor_username: str = "cli") -> DemoSeedResult:
        brands_added = 0
        products_added = 0
        skipped = 0

        with self._db.session_scope() as session:
            categories_by_name = {
                c.name.lower(): c for c in session.scalars(select(Category)).all()
            }
            brands_by_name = {
                b.name.lower(): b for b in session.scalars(select(Brand)).all()
            }

            for b_spec in DEMO_BRANDS:
                key = b_spec["name"].lower()
                if key not in brands_by_name:
                    brand = Brand(
                        name=b_spec["name"],
                        country_of_origin=b_spec["country"],
                        description=b_spec["description"],
                        is_active=True,
                        is_demo=True,
                    )
                    session.add(brand)
                    session.flush()
                    brands_by_name[key] = brand
                    brands_added += 1

            for p_spec in DEMO_PRODUCTS:
                existing = session.scalar(
                    select(Product).where(func.lower(Product.sku) == p_spec["sku"].lower())
                )
                if existing is not None:
                    skipped += 1
                    continue

                brand = brands_by_name[p_spec["brand"].lower()]
                category = categories_by_name.get(p_spec["category"].lower())
                if category is None:
                    category = next(iter(categories_by_name.values()))

                product = Product(
                    name=p_spec["name"],
                    sku=p_spec["sku"],
                    brand_id=brand.id,
                    category_id=category.id,
                    variant=p_spec["variant"],
                    description=p_spec["description"],
                    purchase_price=p_spec["purchase_price"],
                    selling_price=p_spec["selling_price"],
                    quantity=p_spec["quantity"],
                    min_stock_threshold=p_spec["min_stock_threshold"],
                    attributes=dict(p_spec["attributes"]),
                    is_active=True,
                    is_demo=True,
                )
                session.add(product)
                session.flush()

                session.add(
                    StockMovement(
                        product_id=product.id,
                        movement_type="opening_stock",
                        quantity_change=p_spec["quantity"],
                        quantity_before=0,
                        quantity_after=p_spec["quantity"],
                        unit_cost=p_spec["purchase_price"],
                        reference_type="demo_seed",
                        reference_id=product.id,
                        notes="Fictional demo opening stock",
                        created_by_id=None,
                    )
                )
                products_added += 1

            self._users.record_audit_log(
                session,
                user_id=None,
                username=actor_username,
                action="demo_data_seeded",
                entity_type="system",
                details=f"Seeded {brands_added} demo brands and {products_added} demo products ({skipped} skipped)",
            )

        return DemoSeedResult(
            brands_added=brands_added,
            products_added=products_added,
            skipped_existing=skipped,
        )

    def reset_demo_data(self, actor_username: str = "cli") -> DemoResetResult:
        """Remove fictional demo products/brands safely without touching real records or history."""
        products_removed = 0
        products_preserved = 0
        brands_removed = 0

        with self._db.session_scope() as session:
            demo_products = list(
                session.scalars(select(Product).where(Product.is_demo.is_(True))).all()
            )
            for product in demo_products:
                has_sales = (
                    session.scalar(
                        select(func.count(SaleItem.id)).where(SaleItem.product_id == product.id)
                    )
                    or 0
                ) > 0
                has_purchases = (
                    session.scalar(
                        select(func.count(PurchaseItem.id)).where(
                            PurchaseItem.product_id == product.id
                        )
                    )
                    or 0
                ) > 0

                if has_sales or has_purchases:
                    product.is_active = False
                    session.add(product)
                    products_preserved += 1
                else:
                    session.execute(
                        delete(StockMovement).where(StockMovement.product_id == product.id)
                    )
                    session.delete(product)
                    products_removed += 1

            session.flush()

            demo_brands = list(
                session.scalars(select(Brand).where(Brand.is_demo.is_(True))).all()
            )
            for brand in demo_brands:
                remaining_products = (
                    session.scalar(
                        select(func.count(Product.id)).where(Product.brand_id == brand.id)
                    )
                    or 0
                )
                if remaining_products == 0:
                    session.delete(brand)
                    brands_removed += 1

            self._users.record_audit_log(
                session,
                user_id=None,
                username=actor_username,
                action="demo_data_reset",
                entity_type="system",
                details=(
                    f"Removed {products_removed} demo products, archived {products_preserved} with history, "
                    f"removed {brands_removed} demo brands"
                ),
            )

        return DemoResetResult(
            products_removed=products_removed,
            products_preserved_with_history=products_preserved,
            brands_removed=brands_removed,
        )
