"""Milestone 6.1 verification tests: SQLite WAL-safe Backup & Restore, validation, safety snapshots, permissions, audit logs, and Settings UI."""

from __future__ import annotations

import os
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text

from database.connection import DatabaseManager
from database.migrations import (
    CASHIER_DEFAULT_PERMISSIONS,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    SCHEMA_VERSION,
    hash_password,
    initialize_database,
)
from database.models import AuditLog, BackupRecord, Product, Setting, User
from services.auth_service import AuthService
from services.backup_service import BackupService
from services.brand_service import BrandService
from services.category_service import CategoryService
from services.exceptions import PermissionDeniedError, ServiceError, ValidationError
from services.expense_service import ExpenseInput, ExpenseService
from services.inventory_service import InventoryService, ProductInput
from services.purchase_service import PurchaseInput, PurchaseItemInput, PurchaseService
from services.sales_service import (
    CheckoutInput,
    CheckoutItemInput,
    RefundInput,
    RefundItemInput,
    SalesService,
)
from services.settings_service import SettingsService
from services.supplier_service import SupplierInput, SupplierService


@pytest.fixture()
def m6_ctx(tmp_path: Path):
    db_path = tmp_path / "m6_vapevault.db"
    manager = DatabaseManager(db_path=db_path)
    initialize_database(manager)

    auth = AuthService(manager)
    admin = auth.authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    assert admin is not None

    with manager.session_scope() as session:
        session.add(
            User(
                username="cashier_m6",
                full_name="Cashier M6",
                password_hash=hash_password("cashier123"),
                role="cashier",
                permissions=dict(CASHIER_DEFAULT_PERMISSIONS),
                is_active=True,
            )
        )
        mgr_perms = dict(CASHIER_DEFAULT_PERMISSIONS)
        mgr_perms["can_backup_restore"] = True
        mgr_perms["can_manage_settings"] = True
        session.add(
            User(
                username="backup_mgr",
                full_name="Backup Manager",
                password_hash=hash_password("mgr123"),
                role="manager",
                permissions=mgr_perms,
                is_active=True,
            )
        )

    cashier = auth.authenticate("cashier_m6", "cashier123")
    backup_mgr = auth.authenticate("backup_mgr", "mgr123")
    assert cashier is not None and backup_mgr is not None

    brand_svc = BrandService(manager)
    cat_svc = CategoryService(manager)
    inv_svc = InventoryService(manager)
    sup_svc = SupplierService(manager)
    purch_svc = PurchaseService(manager)
    sales_svc = SalesService(manager)
    exp_svc = ExpenseService(manager)
    backup_svc = BackupService(manager)

    yield {
        "manager": manager,
        "tmp_path": tmp_path,
        "admin": admin,
        "cashier": cashier,
        "backup_mgr": backup_mgr,
        "brand_svc": brand_svc,
        "cat_svc": cat_svc,
        "inv_svc": inv_svc,
        "sup_svc": sup_svc,
        "purch_svc": purch_svc,
        "sales_svc": sales_svc,
        "exp_svc": exp_svc,
        "backup_svc": backup_svc,
    }
    manager.dispose()


def _seed_business_dataset(ctx: dict) -> dict:
    admin = ctx["admin"]
    inv_svc: InventoryService = ctx["inv_svc"]
    sup_svc: SupplierService = ctx["sup_svc"]
    purch_svc: PurchaseService = ctx["purch_svc"]
    sales_svc: SalesService = ctx["sales_svc"]
    exp_svc: ExpenseService = ctx["exp_svc"]
    manager: DatabaseManager = ctx["manager"]
    today = date.today()

    brand = ctx["brand_svc"].create_brand(admin, name="Uwell", country_of_origin="China")
    cats = ctx["cat_svc"].list_categories(status_filter="active")
    pod_cat = next(c for c in cats if c.name == "Pod Systems")

    prod = inv_svc.create_product(
        admin,
        ProductInput(
            name="Caliburn G3 Kit",
            sku="UWL-CG3-01",
            brand_id=brand.id,
            category_id=pod_cat.id,
            purchase_price=Decimal("3000.00"),
            selling_price=Decimal("4500.00"),
            initial_quantity=10,
            min_stock_threshold=4,
            attributes={"model": "G3", "compatibility": "G3 Pods", "color": "Black"},
        ),
    )

    sup = sup_svc.create_supplier(admin, SupplierInput(name="Metro Vape Supply", city="Lahore"))
    po = purch_svc.create_purchase_draft(
        admin,
        PurchaseInput(
            supplier_id=sup.id,
            purchase_date=today,
            items=[PurchaseItemInput(product_id=prod.id, quantity=10, unit_cost=Decimal("3200.00"))],
        ),
    )
    purch_svc.receive_purchase(admin, po.id)
    purch_svc.record_payment(
        admin, po.id, amount=Decimal("15000.00"), payment_method="Cash", payment_date=today
    )

    # Stock is now 20 @ 3100.00; sell 3 units with PKR 300 discount -> 13,200 net; then refund 1 unit
    sale = sales_svc.complete_checkout(
        admin,
        CheckoutInput(
            items=[CheckoutItemInput(product_id=prod.id, quantity=3)],
            discount_amount=Decimal("300.00"),
            payment_method="Cash",
            amount_tendered=Decimal("14000.00"),
            age_verified=True,
        ),
    )
    refund = sales_svc.process_refund(
        admin,
        RefundInput(
            sale_id=sale.id,
            reason="Customer exchanged 1 kit",
            items=[
                RefundItemInput(
                    sale_item_id=sale.items[0].id,
                    quantity_returned=1,
                    is_resalable=True,
                )
            ],
        ),
    )

    exp = exp_svc.create_expense(
        admin,
        ExpenseInput(
            title="Showroom Rent",
            category="Rent",
            amount=Decimal("25000.00"),
            expense_date=today,
            supplier_id=sup.id,
        ),
    )

    with manager.session_scope() as session:
        phone = session.get(Setting, "shop_phone")
        assert phone is not None
        phone.value = "+92 321 9876543"
        session.add(phone)

    return {
        "brand": brand,
        "pod_cat": pod_cat,
        "prod": prod,
        "sup": sup,
        "po": po,
        "sale": sale,
        "refund": refund,
        "exp": exp,
    }


# 1
def test_manual_backup_success_naming_and_metadata(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    dest_dir = tmp_path / "custom_backups"
    info = backup_svc.create_backup(admin, destination_dir=dest_dir)
    saved = Path(info.file_path)

    assert saved.exists()
    assert saved.parent == dest_dir.resolve()
    assert info.filename.startswith("VapeVault_Backup_")
    assert info.filename.endswith(".db")
    assert info.file_size_bytes == saved.stat().st_size > 0
    assert info.status == "completed"
    assert info.status_label == "Verified"
    assert info.exists_on_disk is True
    assert info.schema_version == SCHEMA_VERSION

    latest = backup_svc.get_last_successful_backup(admin)
    assert latest is not None
    assert latest.file_path == info.file_path


# 2
def test_backup_contains_latest_committed_records(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    seeded = _seed_business_dataset(m6_ctx)

    backup_file = tmp_path / "latest_snapshot.db"
    backup_svc.create_backup(admin, destination_path=backup_file)

    conn = sqlite3.connect(f"file:///{backup_file.as_posix()}?mode=ro", uri=True)
    try:
        sku = conn.execute("SELECT sku, quantity FROM products WHERE id = ?", (seeded["prod"].id,)).fetchone()
        assert sku == ("UWL-CG3-01", 18)  # 10 + 10 received - 3 sold + 1 resalable refund = 18
        sup_name = conn.execute("SELECT name FROM suppliers WHERE id = ?", (seeded["sup"].id,)).fetchone()[0]
        assert sup_name == "Metro Vape Supply"
        exp_amt = conn.execute("SELECT amount FROM expenses WHERE id = ?", (seeded["exp"].id,)).fetchone()[0]
        assert Decimal(str(exp_amt)) == Decimal("25000.00")
        phone = conn.execute("SELECT value FROM settings WHERE key = 'shop_phone'").fetchone()[0]
        assert phone == "+92 321 9876543"
    finally:
        conn.close()


# 3
def test_backup_consistency_under_active_sqlite_wal_mode(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    manager: DatabaseManager = m6_ctx["manager"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    wal_state = backup_svc.verify_wal_mode()
    assert wal_state["journal_mode"] == "wal"
    assert wal_state["foreign_keys"] is True
    assert wal_state["integrity"] == "ok"

    # Write multiple committed records (which reside in WAL before full checkpoint)
    brand = m6_ctx["brand_svc"].create_brand(admin, name="WALBrand")
    m6_ctx["exp_svc"].create_expense(
        admin,
        ExpenseInput(title="WAL Transaction Expense", category="Other", amount=Decimal("990.00"), expense_date=date.today()),
    )

    # Keep a concurrent reader open while performing online SQLite backup
    with manager.session_scope() as read_session:
        assert read_session.scalar(select(text("1"))) == 1
        backup_file = tmp_path / "wal_online_backup.db"
        info = backup_svc.create_backup(admin, destination_path=backup_file)
        assert Path(info.file_path).exists()

    # Confirm backed-up file has the committed WAL writes and passes standalone integrity checks
    conn = sqlite3.connect(f"file:///{backup_file.as_posix()}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
        b_name = conn.execute("SELECT name FROM brands WHERE id = ?", (brand.id,)).fetchone()[0]
        assert b_name == "WALBrand"
        e_title = conn.execute("SELECT title FROM expenses WHERE title = 'WAL Transaction Expense'").fetchone()[0]
        assert e_title == "WAL Transaction Expense"
    finally:
        conn.close()


# 4
def test_backup_file_integrity_and_foreign_key_checks(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    _seed_business_dataset(m6_ctx)

    backup_file = tmp_path / "integrity_check.db"
    backup_svc.create_backup(admin, destination_path=backup_file)

    val = backup_svc.validate_backup_file(backup_file)
    assert val.integrity_ok is True
    assert val.foreign_keys_ok is True
    assert val.schema_version == SCHEMA_VERSION
    assert val.table_counts["products"] == 1
    assert val.table_counts["sales"] == 1
    assert val.table_counts["refunds"] == 1
    assert val.table_counts["expenses"] == 1


# 5
def test_successful_restore_and_post_restore_wal_and_fk(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    exp_svc: ExpenseService = m6_ctx["exp_svc"]

    exp1 = exp_svc.create_expense(
        admin,
        ExpenseInput(title="Pre-Backup Expense", category="Other", amount=Decimal("500.00"), expense_date=date.today()),
    )
    backup_file = tmp_path / "restore_target.db"
    backup_svc.create_backup(admin, destination_path=backup_file)

    # Modify data after backup
    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Post-Backup Temporary Expense", category="Other", amount=Decimal("9999.00"), expense_date=date.today()),
    )
    assert exp_svc.list_expenses(active_filter="active").total_count == 2

    # Unconfirmed restore must fail without modifying DB
    with pytest.raises(ValidationError):
        backup_svc.restore_backup(admin, backup_file, confirm=False)
    assert exp_svc.list_expenses(active_filter="active").total_count == 2

    # Confirmed restore restores exact pre-backup DB state
    res = backup_svc.restore_backup(admin, backup_file, confirm=True)
    assert res.wal_mode == "wal"
    assert res.foreign_keys_enabled is True
    restored_list = exp_svc.list_expenses(active_filter="active")
    assert restored_list.total_count == 1
    assert restored_list.items[0].id == exp1.id
    assert restored_list.items[0].title == "Pre-Backup Expense"


# 6
def test_restore_preserves_products_suppliers_purchases_sales_refunds_expenses_settings(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    seeded = _seed_business_dataset(m6_ctx)

    snap_file = tmp_path / "full_business_state.db"
    backup_svc.create_backup(admin, destination_path=snap_file)

    # Mutate data heavily after backup (new product, new supplier, new sale, setting change)
    brand2 = m6_ctx["brand_svc"].create_brand(admin, name="Temporary Brand")
    m6_ctx["inv_svc"].create_product(
        admin,
        ProductInput(
            name="Temp Device",
            sku="TMP-999",
            brand_id=brand2.id,
            category_id=seeded["pod_cat"].id,
            purchase_price=Decimal("1000.00"),
            selling_price=Decimal("2000.00"),
            initial_quantity=5,
            attributes={"model": "T", "compatibility": "T", "color": "Red"},
        ),
    )
    with m6_ctx["manager"].session_scope() as session:
        p = session.get(Setting, "shop_phone")
        p.value = "+92 000 0000000"
        session.add(p)

    # Restore backup
    backup_svc.restore_backup(admin, snap_file, confirm=True)

    # Verify all restored entities & exact financial metrics
    assert m6_ctx["inv_svc"].list_products().total_count == 1
    restored_prod = m6_ctx["inv_svc"].get_product_detail(seeded["prod"].id)
    assert restored_prod.sku == "UWL-CG3-01"
    assert restored_prod.quantity == 18
    assert restored_prod.purchase_price == Decimal("3100.00000000")

    sup_rows = m6_ctx["sup_svc"].list_suppliers()
    assert len(sup_rows) == 1
    assert sup_rows[0].outstanding_balance == Decimal("17000.00")

    po_detail = m6_ctx["purch_svc"].get_purchase_detail(seeded["po"].id)
    assert po_detail.paid_amount == Decimal("15000.00")

    sale_detail = m6_ctx["sales_svc"].get_sale_detail(seeded["sale"].id)
    assert sale_detail.total_amount == Decimal("13200.00")
    assert len(sale_detail.refunds) == 1
    assert sale_detail.refunds[0].total_refund_amount == Decimal("4400.00")

    exp_detail = m6_ctx["exp_svc"].get_expense_detail(seeded["exp"].id)
    assert exp_detail.amount == Decimal("25000.00")

    assert SettingsService(m6_ctx["manager"]).get_shop_profile().shop_phone == "+92 321 9876543"


# 7
def test_corrupt_database_rejection(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    garbage = tmp_path / "corrupt_text.db"
    garbage.write_text("NOT A VALID SQLITE FILE", encoding="utf-8")
    with pytest.raises(ValidationError):
        backup_svc.validate_backup_file(garbage)
    with pytest.raises(ValidationError):
        backup_svc.restore_backup(admin, garbage, confirm=True)

    # Corrupt active SQLite B-tree pages and truncated file
    valid = tmp_path / "valid_then_corrupt.db"
    backup_svc.create_backup(admin, destination_path=valid)
    raw = bytearray(valid.read_bytes())
    raw[4096:8192] = b"\xff" * 4096
    corrupt_bin = tmp_path / "corrupt_btree.db"
    corrupt_bin.write_bytes(bytes(raw))
    with pytest.raises(ValidationError):
        backup_svc.restore_backup(admin, corrupt_bin, confirm=True)

    truncated = tmp_path / "truncated.db"
    truncated.write_bytes(valid.read_bytes()[: len(raw) // 2])
    with pytest.raises(ValidationError):
        backup_svc.validate_backup_file(truncated)


# 8
def test_unrelated_sqlite_database_rejection(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    unrelated = tmp_path / "unrelated_app.db"
    conn = sqlite3.connect(str(unrelated))
    conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    conn.execute("INSERT INTO notes (body) VALUES ('hello')")
    conn.commit()
    conn.close()

    with pytest.raises(ValidationError, match="missing VapeVault table"):
        backup_svc.validate_backup_file(unrelated)
    with pytest.raises(ValidationError):
        backup_svc.restore_backup(admin, unrelated, confirm=True)


# 9
def test_incompatible_schema_rejection(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    # (a) Incompatible schema_version major
    bad_ver = tmp_path / "bad_schema_ver.db"
    backup_svc.create_backup(admin, destination_path=bad_ver)
    conn = sqlite3.connect(str(bad_ver))
    conn.execute("UPDATE settings SET value = '99.0' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()
    with pytest.raises(ValidationError, match="Incompatible backup schema version"):
        backup_svc.restore_backup(admin, bad_ver, confirm=True)

    # (b) Missing schema_version key
    no_ver = tmp_path / "no_schema_ver.db"
    backup_svc.create_backup(admin, destination_path=no_ver)
    conn = sqlite3.connect(str(no_ver))
    conn.execute("DELETE FROM settings WHERE key = 'schema_version'")
    conn.commit()
    conn.close()
    with pytest.raises(ValidationError, match="schema version metadata is missing"):
        backup_svc.restore_backup(admin, no_ver, confirm=True)

    # (c) Missing required table
    missing_tbl = tmp_path / "missing_table.db"
    backup_svc.create_backup(admin, destination_path=missing_tbl)
    conn = sqlite3.connect(str(missing_tbl))
    conn.execute("DROP TABLE refund_items")
    conn.commit()
    conn.close()
    with pytest.raises(ValidationError, match="missing VapeVault table"):
        backup_svc.restore_backup(admin, missing_tbl, confirm=True)


# 10
def test_failed_restore_leaves_original_database_intact(m6_ctx, monkeypatch) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    exp_svc: ExpenseService = m6_ctx["exp_svc"]

    snap = tmp_path / "good_snapshot.db"
    backup_svc.create_backup(admin, destination_path=snap)

    live_exp = exp_svc.create_expense(
        admin,
        ExpenseInput(title="Must Survive Failed Restore", category="Rent", amount=Decimal("7777.00"), expense_date=date.today()),
    )

    # Simulate Windows PermissionError lock when swapping staging_db over active_db
    real_replace = os.replace

    def flaky_replace(src, dst):
        if Path(src).name.endswith("_restore_staging.db"):
            raise PermissionError("Simulated Windows file lock during DB swap")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)

    with pytest.raises(ServiceError, match="original database was preserved intact"):
        backup_svc.restore_backup(admin, snap, confirm=True)

    monkeypatch.undo()

    # Original DB & data must remain intact and functional
    after = exp_svc.get_expense_detail(live_exp.id)
    assert after.title == "Must Survive Failed Restore"
    assert after.amount == Decimal("7777.00")

    with m6_ctx["manager"].session_scope() as session:
        actions = session.scalars(
            select(AuditLog.action).where(AuditLog.entity_type == "database")
        ).all()
        assert "database_restore_failed" in actions


# 11
def test_safety_backup_created_before_restoration_and_retained(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    exp_svc: ExpenseService = m6_ctx["exp_svc"]

    old_snap = tmp_path / "earlier.db"
    backup_svc.create_backup(admin, destination_path=old_snap)

    # Pre-restore change that must be captured inside the automatic safety backup
    exp_svc.create_expense(
        admin,
        ExpenseInput(title="Captured In Safety Backup", category="Electricity", amount=Decimal("3100.00"), expense_date=date.today()),
    )

    safety_dir = tmp_path / "custom_safety"
    res = backup_svc.restore_backup(admin, old_snap, confirm=True, safety_backup_dir=safety_dir)
    safety_file = Path(res.safety_backup.file_path)

    assert safety_file.exists()
    assert safety_file.parent == safety_dir.resolve()
    assert safety_file.name.startswith("VapeVault_SafetyBeforeRestore_")
    assert res.safety_backup.backup_type == "safety_snapshot"

    # Safety backup contains the pre-restore state
    conn = sqlite3.connect(f"file:///{safety_file.as_posix()}?mode=ro", uri=True)
    try:
        found = conn.execute(
            "SELECT amount FROM expenses WHERE title = 'Captured In Safety Backup'"
        ).fetchone()
        assert found is not None and Decimal(str(found[0])) == Decimal("3100.00")
    finally:
        conn.close()


# 12
def test_backup_and_restore_permissions(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    cashier = m6_ctx["cashier"]
    backup_mgr = m6_ctx["backup_mgr"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    snap = tmp_path / "perm_test.db"

    with pytest.raises(PermissionDeniedError):
        backup_svc.create_backup(cashier, destination_path=snap)
    with pytest.raises(PermissionDeniedError):
        backup_svc.list_backup_history(cashier)
    with pytest.raises(PermissionDeniedError):
        backup_svc.get_last_successful_backup(cashier)

    # Authorized manager & admin succeed
    backup_svc.create_backup(backup_mgr, destination_path=snap)

    with pytest.raises(PermissionDeniedError):
        backup_svc.restore_backup(cashier, snap, confirm=True)

    res = backup_svc.restore_backup(admin, snap, confirm=True)
    assert res.restored_from == snap.resolve()


# 13
def test_audit_log_entries_and_no_sensitive_secrets(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]
    manager: DatabaseManager = m6_ctx["manager"]

    snap = tmp_path / "audited.db"
    backup_svc.create_backup(admin, destination_path=snap)

    with manager.session_scope() as session:
        pre_logs = session.scalars(
            select(AuditLog).where(AuditLog.entity_type == "database").order_by(AuditLog.id.asc())
        ).all()
        assert "database_backup_created" in [l.action for l in pre_logs]
        for entry in pre_logs:
            assert DEFAULT_ADMIN_PASSWORD not in entry.details
            assert "$2b$" not in entry.details
            assert "password" not in entry.details.lower()

    backup_svc.restore_backup(admin, snap, confirm=True)

    with manager.session_scope() as session:
        logs = session.scalars(
            select(AuditLog).where(AuditLog.entity_type == "database").order_by(AuditLog.id.asc())
        ).all()
        actions = [l.action for l in logs]
        assert "database_restored" in actions
        for entry in logs:
            assert DEFAULT_ADMIN_PASSWORD not in entry.details
            assert "$2b$" not in entry.details
            assert "password" not in entry.details.lower()


# 14
def test_backup_history_ignores_random_db_files_and_tracks_disk_status(m6_ctx) -> None:
    admin = m6_ctx["admin"]
    tmp_path: Path = m6_ctx["tmp_path"]
    backup_svc: BackupService = m6_ctx["backup_svc"]

    bdir = backup_svc.default_backup_dir()
    # Drop unrelated arbitrary .db files into the backup directory
    (bdir / "random_junk.db").write_text("not a backup", encoding="utf-8")
    unrelated = bdir / "other_app.db"
    conn = sqlite3.connect(str(unrelated))
    conn.execute("CREATE TABLE x (id INT)")
    conn.close()

    b1 = backup_svc.create_backup(admin, destination_path=bdir / "VapeVault_Backup_Test1.db")
    b2 = backup_svc.create_backup(admin, destination_path=bdir / "VapeVault_Backup_Test2.db")

    hist = backup_svc.list_backup_history(admin)
    filenames = [h.filename for h in hist]
    assert filenames == ["VapeVault_Backup_Test2.db", "VapeVault_Backup_Test1.db"]
    assert "random_junk.db" not in filenames
    assert "other_app.db" not in filenames
    assert all(h.status_label == "Verified" for h in hist)

    # Deleting b1 externally marks only its status as Missing on Disk; does not delete b2
    Path(b1.file_path).unlink()
    hist_after = {h.filename: h for h in backup_svc.list_backup_history(admin)}
    assert hist_after["VapeVault_Backup_Test1.db"].status_label == "Missing on Disk"
    assert hist_after["VapeVault_Backup_Test1.db"].exists_on_disk is False
    assert hist_after["VapeVault_Backup_Test2.db"].status_label == "Verified"
    assert Path(b2.file_path).exists()


# 15
def test_ui_milestone6_1_settings_backup_restore_and_full_app_reload(m6_ctx) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    manager: DatabaseManager = m6_ctx["manager"]
    tmp_path: Path = m6_ctx["tmp_path"]
    admin = m6_ctx["admin"]

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    # Seed initial state via service
    seeded = _seed_business_dataset(m6_ctx)

    win = MainWindow(manager)
    win.show()
    win._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    win._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    win._login_view._attempt_login()

    # Navigate to Settings -> Backup & Restore
    win._navigate_to("settings")
    assert win._header_title.text() == "Settings"
    sv = win._settings_view
    assert sv.backup_btn.isEnabled()
    assert sv.restore_btn.isEnabled()

    ui_backup = tmp_path / "ui_snapshot.db"
    info = sv.create_backup_to_path(ui_backup)
    assert info is not None and ui_backup.exists()
    assert sv.history_table.rowCount() == 1
    assert "Verified" in sv.last_backup_path_label.text()

    # Add post-backup expense and verify Dashboard shows increased expenses
    win._expense_service.create_expense(
        admin,
        ExpenseInput(title="Post-UI-Backup Fee", category="Other", amount=Decimal("4000.00"), expense_date=date.today()),
    )
    win._navigate_to("dashboard")
    assert "29,000.00" in win._dashboard_view.today_expenses_val.text()

    # Restore via SettingsView -> emits database_restored -> reloads entire workspace UI
    win._navigate_to("settings")
    res = sv.validate_and_restore_from_path(ui_backup, skip_prompt=True)
    assert res is not None

    win._navigate_to("dashboard")
    assert "25,000.00" in win._dashboard_view.today_expenses_val.text()

    win._navigate_to("inventory")
    assert win._inventory_view.table.rowCount() == 1
    assert win._inventory_view.table.item(0, 1).text() == seeded["prod"].sku

    win._navigate_to("settings")
    assert sv.history_table.rowCount() >= 2  # original backup + safety snapshot

    # Verify cashier cannot open Backup & Restore
    win._handle_logout()
    win._login_view.username_input.setText("cashier_m6")
    win._login_view.password_input.setText("cashier123")
    win._login_view._attempt_login()
    assert not win._nav_buttons["settings"].isEnabled()

    win.close()
