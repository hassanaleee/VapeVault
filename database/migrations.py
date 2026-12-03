"""Database schema initialization and default configuration seeding."""

from __future__ import annotations

import bcrypt
from sqlalchemy import func, inspect, select, text

from database.connection import DatabaseManager
from database.models import Category, ExpenseCategory, Setting, User


SCHEMA_VERSION = "6.1"
SUPPORTED_SCHEMA_MAJORS = {"6"}


INITIAL_CATEGORIES: list[tuple[str, str, str]] = [
    ("Disposable Vapes", "Single-use pre-filled vaping devices", "disposable"),
    ("Refillable Devices", "Open-system mods and refillable kits", "pod_system"),
    ("Pod Systems", "Compact pod-based vaping systems", "pod_system"),
    ("E-liquids", "Freebase and nicotine salt e-liquids", "eliquid"),
    ("Replacement Pods", "Empty and pre-coiled replacement pods", "coil"),
    ("Coils", "Replacement atomizer coils and mesh heads", "coil"),
    ("Batteries", "Rechargeable vape cells and chargers", "accessory"),
    ("Accessories", "Drip tips, glass tubes, cases, and cables", "accessory"),
]

INITIAL_EXPENSE_CATEGORIES: list[tuple[str, str]] = [
    ("Rent", "Shop and storage facility rent"),
    ("Electricity", "Power and utility electricity bills"),
    ("Internet", "Broadband and mobile data connectivity"),
    ("Salaries", "Staff wages and payroll"),
    ("Transport", "Local delivery, fuel, and logistics"),
    ("Maintenance", "Shop repairs, fixtures, and cleaning"),
    ("Marketing", "Signage, flyers, and local promotions"),
    ("Other", "Miscellaneous operating expenses"),
]

DEFAULT_SETTINGS: list[tuple[str, str, str, str]] = [
    ("shop_name", "VapeVault Retail", "string", "Display name printed on receipts and headers"),
    ("shop_phone", "+92 300 0000000", "string", "Shop contact phone number for receipts"),
    ("shop_address", "Main Commercial Market", "string", "Shop street address for receipts"),
    ("currency_code", "PKR", "string", "Primary retail currency code"),
    ("require_age_verification", "true", "bool", "Require legal age verification confirmation at checkout"),
    ("minimum_legal_age", "18", "int", "Configurable minimum legal age threshold shown at checkout"),
    ("allow_negative_stock", "false", "bool", "Prevent completing sales when stock is insufficient"),
    ("default_low_stock_threshold", "5", "int", "Default minimum stock alert threshold"),
    ("payment_methods", "Cash,Card,Bank Transfer,JazzCash / Easypaisa", "string", "Comma-separated POS payment methods"),
    ("shop_logo_path", "", "string", "Optional file path to store logo image for PDF receipts"),
    ("receipt_output_dir", "", "string", "Optional custom output directory for generated PDF receipts"),
    ("receipt_page_format", "A4", "string", "Default receipt layout format (A4 or 80mm)"),
    ("auto_backup_enabled", "true", "bool", "Create automatic local backup on startup/schedule"),
    ("receipt_footer", "Thank you for shopping with us. Goods sold can only be returned per store policy.", "string", "Footer text on printed PDF receipts"),
    ("schema_version", SCHEMA_VERSION, "string", "Database schema compatibility version"),
]

DEFAULT_ADMIN_USERNAME = "admin"
DEFAULT_ADMIN_PASSWORD = "admin123"

ADMIN_DEFAULT_PERMISSIONS: dict[str, bool] = {
    "can_view_dashboard": True,
    "can_manage_inventory": True,
    "can_manage_brands": True,
    "can_manage_categories": True,
    "can_sell": True,
    "can_apply_discount": True,
    "can_refund": True,
    "can_adjust_stock": True,
    "can_manage_purchases": True,
    "can_manage_suppliers": True,
    "can_manage_expenses": True,
    "can_view_reports": True,
    "can_manage_users": True,
    "can_manage_settings": True,
    "can_backup_restore": True,
}

MANAGER_DEFAULT_PERMISSIONS: dict[str, bool] = {
    "can_view_dashboard": True,
    "can_manage_inventory": True,
    "can_manage_brands": True,
    "can_manage_categories": True,
    "can_sell": True,
    "can_apply_discount": True,
    "can_refund": True,
    "can_adjust_stock": True,
    "can_manage_purchases": True,
    "can_manage_suppliers": True,
    "can_manage_expenses": True,
    "can_view_reports": True,
    "can_manage_users": False,
    "can_manage_settings": False,
    "can_backup_restore": False,
}

CASHIER_DEFAULT_PERMISSIONS: dict[str, bool] = {
    "can_view_dashboard": True,
    "can_manage_inventory": False,
    "can_manage_brands": False,
    "can_manage_categories": False,
    "can_sell": True,
    "can_apply_discount": False,
    "can_refund": False,
    "can_adjust_stock": False,
    "can_manage_purchases": False,
    "can_manage_suppliers": False,
    "can_manage_expenses": False,
    "can_view_reports": False,
    "can_manage_users": False,
    "can_manage_settings": False,
    "can_backup_restore": False,
}

ROLE_DEFAULT_PERMISSIONS: dict[str, dict[str, bool]] = {
    "admin": ADMIN_DEFAULT_PERMISSIONS,
    "manager": MANAGER_DEFAULT_PERMISSIONS,
    "cashier": CASHIER_DEFAULT_PERMISSIONS,
}


def resolve_role_permissions(
    role: str, overrides: dict[str, bool] | None = None
) -> dict[str, bool]:
    """Compute effective permission dictionary from role defaults and safe boolean overrides."""
    clean_role = (role or "cashier").strip().lower()
    if clean_role == "admin":
        return dict(ADMIN_DEFAULT_PERMISSIONS)
    base = dict(ROLE_DEFAULT_PERMISSIONS.get(clean_role, CASHIER_DEFAULT_PERMISSIONS))
    if overrides:
        for key in base:
            if key in overrides:
                base[key] = bool(overrides[key])
    # User administration is strictly reserved for active Admin accounts.
    base["can_manage_users"] = False
    return base


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _apply_schema_migrations(db_manager: DatabaseManager) -> None:
    """Safely add new columns to existing tables without resetting or deleting data."""
    inspector = inspect(db_manager.engine)
    existing_tables = set(inspector.get_table_names())

    expected_columns: dict[str, list[tuple[str, str]]] = {
        "brands": [
            ("is_demo", "ALTER TABLE brands ADD COLUMN is_demo BOOLEAN NOT NULL DEFAULT 0"),
        ],
        "products": [
            ("is_demo", "ALTER TABLE products ADD COLUMN is_demo BOOLEAN NOT NULL DEFAULT 0"),
        ],
        "suppliers": [
            ("city", "ALTER TABLE suppliers ADD COLUMN city VARCHAR(100) NOT NULL DEFAULT ''"),
        ],
        "purchases": [
            ("purchase_date", "ALTER TABLE purchases ADD COLUMN purchase_date DATE"),
            (
                "invoice_number",
                "ALTER TABLE purchases ADD COLUMN invoice_number VARCHAR(80) NOT NULL DEFAULT ''",
            ),
            (
                "additional_charges",
                "ALTER TABLE purchases ADD COLUMN additional_charges NUMERIC(12, 2) NOT NULL DEFAULT 0.00",
            ),
            (
                "payment_method",
                "ALTER TABLE purchases ADD COLUMN payment_method VARCHAR(40) NOT NULL DEFAULT 'Cash'",
            ),
        ],
        "purchase_items": [
            (
                "line_discount",
                "ALTER TABLE purchase_items ADD COLUMN line_discount NUMERIC(12, 2) NOT NULL DEFAULT 0.00",
            ),
        ],
        "sales": [
            (
                "gross_profit",
                "ALTER TABLE sales ADD COLUMN gross_profit NUMERIC(12, 2) NOT NULL DEFAULT 0.00",
            ),
            (
                "payment_reference",
                "ALTER TABLE sales ADD COLUMN payment_reference VARCHAR(80) NOT NULL DEFAULT ''",
            ),
            (
                "customer_name",
                "ALTER TABLE sales ADD COLUMN customer_name VARCHAR(120) NOT NULL DEFAULT ''",
            ),
            (
                "customer_phone",
                "ALTER TABLE sales ADD COLUMN customer_phone VARCHAR(50) NOT NULL DEFAULT ''",
            ),
            (
                "age_verified_by_id",
                "ALTER TABLE sales ADD COLUMN age_verified_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
            ),
            (
                "age_verified_at",
                "ALTER TABLE sales ADD COLUMN age_verified_at DATETIME",
            ),
            (
                "age_threshold_snapshot",
                "ALTER TABLE sales ADD COLUMN age_threshold_snapshot INTEGER",
            ),
            (
                "idempotency_key",
                "ALTER TABLE sales ADD COLUMN idempotency_key VARCHAR(80)",
            ),
        ],
        "sale_items": [
            (
                "brand_name_snapshot",
                "ALTER TABLE sale_items ADD COLUMN brand_name_snapshot VARCHAR(120)",
            ),
            (
                "category_name_snapshot",
                "ALTER TABLE sale_items ADD COLUMN category_name_snapshot VARCHAR(120)",
            ),
        ],
        "expenses": [
            (
                "notes",
                "ALTER TABLE expenses ADD COLUMN notes TEXT NOT NULL DEFAULT ''",
            ),
            (
                "supplier_id",
                "ALTER TABLE expenses ADD COLUMN supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL",
            ),
            (
                "is_active",
                "ALTER TABLE expenses ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1",
            ),
            (
                "is_voided",
                "ALTER TABLE expenses ADD COLUMN is_voided BOOLEAN NOT NULL DEFAULT 0",
            ),
            (
                "void_reason",
                "ALTER TABLE expenses ADD COLUMN void_reason TEXT NOT NULL DEFAULT ''",
            ),
            (
                "voided_by_id",
                "ALTER TABLE expenses ADD COLUMN voided_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
            ),
            (
                "voided_at",
                "ALTER TABLE expenses ADD COLUMN voided_at DATETIME",
            ),
        ],
    }

    alter_statements: list[str] = []
    added_purchase_date = False
    for table_name, cols_spec in expected_columns.items():
        if table_name not in existing_tables:
            continue
        existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
        for col_name, ddl in cols_spec:
            if col_name not in existing_cols:
                alter_statements.append(ddl)
                if table_name == "purchases" and col_name == "purchase_date":
                    added_purchase_date = True

    if alter_statements:
        with db_manager.engine.begin() as conn:
            for stmt in alter_statements:
                conn.execute(text(stmt))
            if added_purchase_date:
                conn.execute(
                    text(
                        "UPDATE purchases SET purchase_date = DATE(created_at) "
                        "WHERE purchase_date IS NULL"
                    )
                )
            # Ensure unique index on sales.idempotency_key if newly added via ALTER TABLE
            if "sales" in existing_tables:
                conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS ix_sales_idempotency_key "
                        "ON sales (idempotency_key)"
                    )
                )


def initialize_database(
    db_manager: DatabaseManager,
    *,
    seed_default_admin: bool = True,
) -> None:
    """Create missing tables, apply incremental migrations, and seed missing defaults."""
    db_manager.create_all_tables()
    _apply_schema_migrations(db_manager)

    with db_manager.session_scope() as session:
        # Seed initial categories if none exist
        existing_category_count = session.scalar(select(func.count(Category.id))) or 0
        if existing_category_count == 0:
            for name, desc, attr_type in INITIAL_CATEGORIES:
                session.add(
                    Category(
                        name=name,
                        description=desc,
                        attribute_type=attr_type,
                        is_active=True,
                    )
                )

        # Seed initial expense categories if none exist
        existing_exp_cat_count = session.scalar(select(func.count(ExpenseCategory.id))) or 0
        if existing_exp_cat_count == 0:
            for name, desc in INITIAL_EXPENSE_CATEGORIES:
                session.add(ExpenseCategory(name=name, description=desc, is_active=True))

        # Seed default settings for any missing keys & keep schema_version current
        existing_keys = set(session.scalars(select(Setting.key)).all())
        for key, value, value_type, description in DEFAULT_SETTINGS:
            if key not in existing_keys:
                session.add(
                    Setting(
                        key=key,
                        value=value,
                        value_type=value_type,
                        description=description,
                    )
                )
        schema_row = session.get(Setting, "schema_version")
        if schema_row is not None and schema_row.value != SCHEMA_VERSION:
            schema_row.value = SCHEMA_VERSION
            session.add(schema_row)

        # Seed initial admin user ONLY when explicitly enabled (dev/test fixture compatibility).
        # Production startup runs with seed_default_admin=False and launches interactive setup instead.
        if seed_default_admin:
            existing_user_count = session.scalar(select(func.count(User.id))) or 0
            if existing_user_count == 0:
                session.add(
                    User(
                        username=DEFAULT_ADMIN_USERNAME,
                        full_name="Store Administrator",
                        password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
                        role="admin",
                        is_active=True,
                        must_change_password=True,
                        permissions=dict(ADMIN_DEFAULT_PERMISSIONS),
                    )
                )
