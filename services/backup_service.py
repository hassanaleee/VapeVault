"""SQLite WAL-safe manual backup, validation, safety-snapshot restore, and backup history service."""

from __future__ import annotations

import gc
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text

from database.connection import DatabaseManager, get_default_backup_dir, get_default_db_path
from database.migrations import (
    SCHEMA_VERSION,
    SUPPORTED_SCHEMA_MAJORS,
    initialize_database,
)
from database.models import User as DbUser
from repositories.backup_repository import BackupRepository
from repositories.user_repository import UserRepository
from services.auth_service import AuthenticatedUser, require_active_permission
from services.exceptions import PermissionDeniedError, ServiceError, ValidationError
from utils.datetime_utils import utc_naive_to_local


SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"

REQUIRED_VAPEVAULT_TABLES: set[str] = {
    "users",
    "brands",
    "categories",
    "products",
    "suppliers",
    "purchases",
    "purchase_items",
    "supplier_payments",
    "sales",
    "sale_items",
    "refunds",
    "refund_items",
    "expense_categories",
    "expenses",
    "stock_movements",
    "audit_logs",
    "settings",
}

REQUIRED_COLUMNS: dict[str, set[str]] = {
    "users": {"id", "username", "password_hash", "role", "permissions", "is_active"},
    "products": {"id", "name", "sku", "brand_id", "category_id", "purchase_price", "selling_price", "quantity"},
    "suppliers": {"id", "name", "is_active"},
    "purchases": {"id", "purchase_number", "supplier_id", "status", "total_amount", "paid_amount"},
    "sales": {"id", "transaction_id", "cashier_id", "status", "total_amount", "total_cost"},
    "sale_items": {"id", "sale_id", "product_id", "quantity", "unit_cost_snapshot", "line_total"},
    "refunds": {"id", "refund_number", "original_sale_id", "total_refund_amount"},
    "expenses": {"id", "title", "category", "amount", "expense_date", "is_active"},
    "settings": {"key", "value"},
    "audit_logs": {"id", "username_snapshot", "action", "entity_type"},
}


@dataclass(frozen=True)
class BackupInfo:
    id: int | None
    filename: str
    file_path: str
    file_size_bytes: int
    schema_version: str
    backup_type: str
    status: str
    status_label: str
    notes: str
    created_by_name: str
    created_at: datetime
    exists_on_disk: bool


@dataclass(frozen=True)
class BackupValidationResult:
    file_path: Path
    file_size_bytes: int
    schema_version: str
    integrity_ok: bool
    foreign_keys_ok: bool
    table_counts: dict[str, int]


@dataclass(frozen=True)
class RestoreResult:
    restored_from: Path
    safety_backup: BackupInfo
    schema_version: str
    table_counts: dict[str, int]
    wal_mode: str
    foreign_keys_enabled: bool


def default_backup_filename(prefix: str = "VapeVault_Backup") -> str:
    """Return a readable timestamped backup filename."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return f"{prefix}_{stamp}.db"


def _remove_wal_sidecars(db_file: Path) -> None:
    """Remove stale SQLite WAL/SHM sidecar files after connections have closed cleanly."""
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(f"{db_file}{suffix}")
        if sidecar.exists():
            try:
                sidecar.unlink()
            except OSError:
                pass


class BackupService:
    """Manages WAL-safe SQLite online backups, validation, and atomic database restoration."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._repo = BackupRepository()
        self._users = UserRepository()

    def _require_permission(self, user: AuthenticatedUser | None) -> AuthenticatedUser:
        return require_active_permission(
            self._db,
            user,
            "can_backup_restore",
            "You do not have permission to perform database backup or restore operations.",
        )

    def _resolve_default_backup_dir(self) -> Path:
        db_path = self._db.db_path
        if db_path is not None and db_path.resolve() != get_default_db_path().resolve():
            bdir = db_path.parent / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            return bdir
        return get_default_backup_dir()

    def default_backup_dir(self) -> Path:
        """Public helper returning the appropriate default backup folder for this DB instance."""
        return self._resolve_default_backup_dir()

    def _unique_backup_path(self, directory: Path, prefix: str = "VapeVault_Backup") -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        base_name = default_backup_filename(prefix=prefix)
        candidate = directory / base_name
        if not candidate.exists():
            return candidate
        stem = candidate.stem
        for idx in range(1, 100):
            alt = directory / f"{stem}_{idx:02d}.db"
            if not alt.exists():
                return alt
        raise ServiceError("Unable to allocate a unique backup filename in destination directory.")

    def _sqlite_backup_file(self, src_path: Path, dst_path: Path) -> None:
        """Create a consistent SQLite snapshot using sqlite3.Connection.backup."""
        tmp_path = dst_path.with_name(f".{dst_path.name}.tmp")
        if tmp_path.exists():
            tmp_path.unlink()

        src_conn: sqlite3.Connection | None = None
        dst_conn: sqlite3.Connection | None = None
        try:
            src_conn = sqlite3.connect(str(src_path), timeout=15.0)
            src_conn.execute("PRAGMA busy_timeout=5000;")
            # Passive WAL checkpoint lets committed WAL pages sync cleanly without blocking readers
            try:
                src_conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
            except sqlite3.DatabaseError:
                pass

            dst_conn = sqlite3.connect(str(tmp_path), timeout=15.0)
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            if dst_conn is not None:
                dst_conn.close()
            if src_conn is not None:
                src_conn.close()

        _remove_wal_sidecars(tmp_path)
        self.validate_backup_file(tmp_path)
        os.replace(tmp_path, dst_path)
        _remove_wal_sidecars(dst_path)

    def validate_backup_file(self, backup_path: Path | str) -> BackupValidationResult:
        """Strictly verify SQLite magic bytes, integrity, FK validity, VapeVault tables, and schema version."""
        path = Path(backup_path)
        if not path.exists() or not path.is_file():
            raise ValidationError(f"Backup file does not exist: '{path}'.")

        size = path.stat().st_size
        if size < 100:
            raise ValidationError("Selected file is empty or too small to be a valid SQLite database.")

        try:
            with path.open("rb") as fh:
                header = fh.read(16)
        except OSError as exc:
            raise ValidationError(f"Unable to read backup file '{path}': {exc}") from exc

        if header != SQLITE_HEADER_MAGIC:
            raise ValidationError(
                "Invalid file format: selected file is not a valid SQLite database."
            )

        conn: sqlite3.Connection | None = None
        try:
            uri = f"file:///{path.resolve().as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=10.0)

            integrity_rows = conn.execute("PRAGMA integrity_check;").fetchall()
            if not integrity_rows or [r[0] for r in integrity_rows] != ["ok"]:
                raise ValidationError(
                    "Database integrity check failed. The selected backup file appears corrupt."
                )

            fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_rows:
                raise ValidationError(
                    f"Foreign key integrity check failed ({len(fk_rows)} violation(s))."
                )

            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing_tables = sorted(REQUIRED_VAPEVAULT_TABLES - tables)
            if missing_tables:
                raise ValidationError(
                    "Unrelated or incompatible SQLite file: missing VapeVault table(s): "
                    + ", ".join(missing_tables[:6])
                )

            for tbl, req_cols in REQUIRED_COLUMNS.items():
                cols = {
                    row[1]
                    for row in conn.execute(f'PRAGMA table_info("{tbl}")').fetchall()
                }
                missing_cols = sorted(req_cols - cols)
                if missing_cols:
                    raise ValidationError(
                        f"Incompatible backup schema: table '{tbl}' is missing required column(s): "
                        + ", ".join(missing_cols)
                    )

            ver_row = conn.execute(
                "SELECT value FROM settings WHERE key = 'schema_version'"
            ).fetchone()
            if ver_row is None or not str(ver_row[0]).strip():
                raise ValidationError(
                    "Incompatible backup schema: VapeVault schema version metadata is missing."
                )
            schema_ver = str(ver_row[0]).strip()
            major = schema_ver.split(".", 1)[0]
            if major not in SUPPORTED_SCHEMA_MAJORS:
                raise ValidationError(
                    f"Incompatible backup schema version '{schema_ver}'. "
                    f"Expected VapeVault major schema {', '.join(sorted(SUPPORTED_SCHEMA_MAJORS))}.x."
                )

            counts: dict[str, int] = {}
            for tbl in ("users", "products", "suppliers", "purchases", "sales", "refunds", "expenses"):
                counts[tbl] = int(conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0])

            return BackupValidationResult(
                file_path=path.resolve(),
                file_size_bytes=size,
                schema_version=schema_ver,
                integrity_ok=True,
                foreign_keys_ok=True,
                table_counts=counts,
            )
        except ValidationError:
            raise
        except sqlite3.DatabaseError as exc:
            raise ValidationError(
                f"Corrupt or unreadable SQLite database file: {exc}"
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def verify_wal_mode(self) -> dict[str, Any]:
        """Return live SQLite PRAGMA journal_mode, foreign_keys, and integrity status."""
        if self._db.db_path is None:
            return {"journal_mode": "unknown", "foreign_keys": True, "integrity": "ok"}
        with self._db.session_scope() as session:
            jm = str(session.execute(text("PRAGMA journal_mode;")).scalar() or "").lower()
            fk = int(session.execute(text("PRAGMA foreign_keys;")).scalar() or 0)
            ic = str(session.execute(text("PRAGMA quick_check;")).scalar() or "")
            return {
                "journal_mode": jm,
                "foreign_keys": fk == 1,
                "integrity": ic,
            }

    def _to_backup_info(self, rec) -> BackupInfo:
        path = Path(rec.file_path)
        exists = path.exists() and path.is_file()
        valid_header = False
        if exists:
            try:
                with path.open("rb") as fh:
                    valid_header = fh.read(16) == SQLITE_HEADER_MAGIC
            except OSError:
                valid_header = False

        if rec.status == "failed":
            label = "Failed"
        elif rec.status == "safety_snapshot":
            label = "Safety Snapshot" if (exists and valid_header) else "Safety (Missing)"
        elif not exists:
            label = "Missing on Disk"
        elif not valid_header:
            label = "Invalid / Corrupt"
        else:
            label = "Verified"

        actual_size = path.stat().st_size if exists else int(rec.file_size_bytes)
        return BackupInfo(
            id=rec.id,
            filename=rec.filename,
            file_path=str(path),
            file_size_bytes=int(actual_size),
            schema_version=rec.schema_version,
            backup_type=rec.backup_type,
            status=rec.status,
            status_label=label,
            notes=rec.notes or "",
            created_by_name=rec.created_by.full_name if rec.created_by else "System",
            created_at=utc_naive_to_local(rec.created_at),
            exists_on_disk=exists and valid_header,
        )

    def create_backup(
        self,
        user: AuthenticatedUser,
        destination_path: Path | str | None = None,
        *,
        destination_dir: Path | str | None = None,
        backup_type: str = "manual",
        notes: str = "",
    ) -> BackupInfo:
        """Create a consistent WAL-safe SQLite backup snapshot and log audit + history."""
        actor = self._require_permission(user)
        if self._db.db_path is None:
            raise ValidationError("Backups are only supported for local file-based SQLite databases.")

        src_path = self._db.db_path
        if destination_path is not None:
            target_path = Path(destination_path)
            target_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            base_dir = Path(destination_dir) if destination_dir else self._resolve_default_backup_dir()
            prefix = (
                "VapeVault_SafetyBeforeRestore"
                if backup_type == "safety_snapshot"
                else "VapeVault_Backup"
            )
            target_path = self._unique_backup_path(base_dir, prefix=prefix)

        if target_path.resolve() == src_path.resolve():
            raise ValidationError("Backup destination cannot overwrite the active database file.")

        try:
            self._sqlite_backup_file(src_path, target_path)
        except Exception as exc:
            # Attempt best-effort failure history + audit without masking root failure
            try:
                with self._db.session_scope() as session:
                    self._repo.add_record(
                        session,
                        filename=target_path.name,
                        file_path=str(target_path),
                        file_size_bytes=0,
                        schema_version=SCHEMA_VERSION,
                        backup_type=backup_type,
                        status="failed",
                        notes=str(exc),
                        created_by_id=actor.id,
                    )
                    self._users.record_audit_log(
                        session,
                        user_id=actor.id,
                        username=actor.username,
                        action="database_backup_failed",
                        entity_type="database",
                        entity_id=target_path.name,
                        details=f"Backup failed for '{target_path.name}': {exc}",
                    )
            except Exception:
                pass
            if isinstance(exc, ServiceError):
                raise
            raise ServiceError(f"Database backup failed: {exc}") from exc

        size_bytes = target_path.stat().st_size
        rec_status = "safety_snapshot" if backup_type == "safety_snapshot" else "completed"
        with self._db.session_scope() as session:
            rec = self._repo.add_record(
                session,
                filename=target_path.name,
                file_path=str(target_path.resolve()),
                file_size_bytes=size_bytes,
                schema_version=SCHEMA_VERSION,
                backup_type=backup_type,
                status=rec_status,
                notes=notes.strip(),
                created_by_id=actor.id,
            )
            self._users.record_audit_log(
                session,
                user_id=actor.id,
                username=actor.username,
                action="database_backup_created",
                entity_type="database",
                entity_id=str(rec.id),
                details=f"Created {backup_type} database backup '{rec.filename}' ({size_bytes} bytes)",
            )
            session.refresh(rec)
            return self._to_backup_info(rec)

    def list_backup_history(
        self, user: AuthenticatedUser | None = None, *, limit: int = 100
    ) -> list[BackupInfo]:
        self._require_permission(user)
        with self._db.session_scope() as session:
            recs = self._repo.list_records(session, limit=limit)
            return [self._to_backup_info(r) for r in recs]

    def get_last_successful_backup(
        self, user: AuthenticatedUser | None = None
    ) -> BackupInfo | None:
        self._require_permission(user)
        with self._db.session_scope() as session:
            rec = self._repo.get_latest_successful(session)
            return self._to_backup_info(rec) if rec is not None else None

    def restore_backup(
        self,
        user: AuthenticatedUser,
        backup_path: Path | str,
        *,
        confirm: bool = False,
        safety_backup_dir: Path | str | None = None,
    ) -> RestoreResult:
        """Validate backup, snapshot current DB safely, replace active DB cleanly, and reopen connections."""
        actor = self._require_permission(user)
        if not confirm:
            raise ValidationError(
                "Restore cancelled: explicit administrator confirmation is required."
            )
        if self._db.db_path is None:
            raise ValidationError("Database restore is only supported for local file-based SQLite.")

        src_backup = Path(backup_path)
        active_db = self._db.db_path
        if src_backup.exists() and src_backup.resolve() == active_db.resolve():
            raise ValidationError("Cannot restore the currently active database over itself.")

        # 1. Validate selected backup BEFORE altering active database or creating safety files
        validation = self.validate_backup_file(src_backup)

        # 2. Stage validated backup into an isolated temp DB on the active filesystem
        staging_db = active_db.with_name(f".{active_db.stem}_restore_staging.db")
        pre_swap_db = active_db.with_name(f".{active_db.stem}_pre_restore_swap.db")
        for leftover in (staging_db, pre_swap_db):
            if leftover.exists():
                leftover.unlink()
            _remove_wal_sidecars(leftover)

        try:
            self._sqlite_backup_file(src_backup, staging_db)
        except Exception as exc:
            if staging_db.exists():
                staging_db.unlink()
            raise ServiceError(f"Unable to stage validated backup for restore: {exc}") from exc

        # 3. Preserve pre-restore backup history in memory
        with self._db.session_scope() as session:
            preserved_history = self._repo.snapshot_raw_records(session)

        # 4. Create mandatory automatic Safety Backup BEFORE touching active DB
        safety_dir = (
            Path(safety_backup_dir) if safety_backup_dir else self._resolve_default_backup_dir()
        )
        safety_path = self._unique_backup_path(
            safety_dir, prefix="VapeVault_SafetyBeforeRestore"
        )
        try:
            self._sqlite_backup_file(active_db, safety_path)
        except Exception as exc:
            if staging_db.exists():
                staging_db.unlink()
            _remove_wal_sidecars(staging_db)
            raise ServiceError(
                f"Restore aborted before modifying active database: failed to create safety backup ({exc})."
            ) from exc

        safety_size = safety_path.stat().st_size

        # 5. Checkpoint & close all active DB connections before replacing the DB file
        try:
            ck_conn = sqlite3.connect(str(active_db), timeout=10.0)
            try:
                ck_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                ck_conn.commit()
            finally:
                ck_conn.close()
        except sqlite3.DatabaseError:
            pass

        self._db.dispose()
        gc.collect()

        swapped_original = False
        try:
            os.replace(active_db, pre_swap_db)
            swapped_original = True
            _remove_wal_sidecars(active_db)
            os.replace(staging_db, active_db)
            _remove_wal_sidecars(active_db)

            # 6. Reinitialize SQLAlchemy engine cleanly & validate reopened restored DB
            self._db.reinitialize()
            initialize_database(self._db)
            wal_info = self.verify_wal_mode()
            if wal_info["integrity"] != "ok" or not wal_info["foreign_keys"]:
                raise ValidationError("Restored database failed post-restore verification.")

            post_check = self.validate_backup_file(active_db)

            # 7. Preserve history, record safety snapshot, and record audit entry in restored DB
            with self._db.session_scope() as session:
                self._repo.merge_preserved_records(session, preserved_history)
                actor_exists = session.get(DbUser, actor.id) is not None
                safety_rec = self._repo.add_record(
                    session,
                    filename=safety_path.name,
                    file_path=str(safety_path.resolve()),
                    file_size_bytes=safety_size,
                    schema_version=SCHEMA_VERSION,
                    backup_type="safety_snapshot",
                    status="safety_snapshot",
                    notes=f"Automatic pre-restore safety snapshot before restoring '{src_backup.name}'",
                    created_by_id=actor.id if actor_exists else None,
                )
                safety_info = self._to_backup_info(safety_rec)
                self._users.record_audit_log(
                    session,
                    user_id=actor.id if actor_exists else None,
                    username=actor.username,
                    action="database_restored",
                    entity_type="database",
                    entity_id=src_backup.name,
                    details=(
                        f"Restored database from '{src_backup.name}' (schema {post_check.schema_version}); "
                        f"safety backup preserved at '{safety_path.name}'"
                    ),
                )

            if pre_swap_db.exists():
                pre_swap_db.unlink()
            _remove_wal_sidecars(pre_swap_db)

            return RestoreResult(
                restored_from=src_backup.resolve(),
                safety_backup=safety_info,
                schema_version=post_check.schema_version,
                table_counts=post_check.table_counts,
                wal_mode=wal_info["journal_mode"],
                foreign_keys_enabled=wal_info["foreign_keys"],
            )
        except Exception as exc:
            # Roll back cleanly to original DB (or safety backup) so live DB is never left corrupted
            self._db.dispose()
            gc.collect()
            try:
                if swapped_original and pre_swap_db.exists():
                    _remove_wal_sidecars(active_db)
                    os.replace(pre_swap_db, active_db)
                    _remove_wal_sidecars(active_db)
                elif not active_db.exists() and safety_path.exists():
                    self._sqlite_backup_file(safety_path, active_db)
            except Exception as rollback_exc:
                raise ServiceError(
                    f"Restore failed ({exc}) and automatic rollback encountered an error ({rollback_exc}). "
                    f"Recover manually using safety backup: '{safety_path}'."
                ) from exc
            finally:
                if staging_db.exists():
                    try:
                        staging_db.unlink()
                    except OSError:
                        pass
                self._db.reinitialize()

            try:
                with self._db.session_scope() as session:
                    self._users.record_audit_log(
                        session,
                        user_id=actor.id,
                        username=actor.username,
                        action="database_restore_failed",
                        entity_type="database",
                        entity_id=src_backup.name,
                        details=(
                            f"Restore from '{src_backup.name}' failed and rolled back cleanly; "
                            f"safety snapshot saved at '{safety_path.name}'"
                        ),
                    )
            except Exception:
                pass

            raise ServiceError(
                f"Database restore failed and original database was preserved intact ({exc}). "
                f"Safety backup is available at '{safety_path}'."
            ) from exc
