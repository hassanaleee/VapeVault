"""Repository for BackupRecord history tracking and post-restore metadata sync."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from database.models import BackupRecord


class BackupRepository:
    """Data-access operations for persistent BackupRecord metadata."""

    def add_record(
        self,
        session: Session,
        *,
        filename: str,
        file_path: str,
        file_size_bytes: int,
        schema_version: str,
        backup_type: str,
        status: str,
        notes: str = "",
        created_by_id: int | None = None,
    ) -> BackupRecord:
        rec = BackupRecord(
            filename=filename,
            file_path=file_path,
            file_size_bytes=file_size_bytes,
            schema_version=schema_version,
            backup_type=backup_type,
            status=status,
            notes=notes,
            created_by_id=created_by_id,
        )
        session.add(rec)
        session.flush()
        return rec

    def list_records(self, session: Session, *, limit: int = 100) -> list[BackupRecord]:
        stmt = (
            select(BackupRecord)
            .options(joinedload(BackupRecord.created_by))
            .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
            .limit(limit)
        )
        return list(session.scalars(stmt).all())

    def get_latest_successful(self, session: Session) -> BackupRecord | None:
        stmt = (
            select(BackupRecord)
            .options(joinedload(BackupRecord.created_by))
            .where(BackupRecord.status == "completed")
            .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
            .limit(1)
        )
        return session.scalar(stmt)

    def snapshot_raw_records(self, session: Session) -> list[dict]:
        """Extract raw backup history dicts before DB replacement to preserve audit visibility."""
        rows = session.scalars(
            select(BackupRecord).order_by(BackupRecord.created_at.asc(), BackupRecord.id.asc())
        ).all()
        return [
            {
                "filename": r.filename,
                "file_path": r.file_path,
                "file_size_bytes": int(r.file_size_bytes),
                "schema_version": r.schema_version,
                "backup_type": r.backup_type,
                "status": r.status,
                "notes": r.notes,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    def merge_preserved_records(self, session: Session, raw_records: list[dict]) -> None:
        """Re-insert preserved pre-restore backup metadata without duplicating existing entries."""
        existing_pairs = {
            (r.file_path, r.filename, r.backup_type)
            for r in session.scalars(select(BackupRecord)).all()
        }
        for raw in raw_records:
            key = (raw["file_path"], raw["filename"], raw["backup_type"])
            if key in existing_pairs:
                continue
            existing_pairs.add(key)
            session.add(
                BackupRecord(
                    filename=raw["filename"],
                    file_path=raw["file_path"],
                    file_size_bytes=raw["file_size_bytes"],
                    schema_version=raw["schema_version"],
                    backup_type=raw["backup_type"],
                    status=raw["status"],
                    notes=raw["notes"],
                    created_by_id=None,
                    created_at=raw["created_at"],
                )
            )
