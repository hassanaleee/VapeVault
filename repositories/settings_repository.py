"""Settings repository for reading and updating persistent shop settings."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import Setting


class SettingsRepository:
    """Data-access operations for application settings."""

    def get_all(self, session: Session) -> dict[str, str]:
        rows = session.scalars(select(Setting)).all()
        return {row.key: row.value for row in rows}

    def get_value(self, session: Session, key: str, default: str = "") -> str:
        row = session.get(Setting, key)
        return row.value if row is not None else default
