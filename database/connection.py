"""Database connection, engine lifecycle, and session management.

Designed with an isolated connection/session manager so the current local SQLite
storage can later transition to a local API server or PostgreSQL backend without
modifying UI or business-service interfaces.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from platformdirs import user_data_dir
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


APP_NAME = "VapeVault"


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy ORM models."""


def _ensure_directory(path: Path, purpose: str) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(
            f"Unable to create or access the {purpose} directory at '{path}'. "
            "Check Windows folder permissions or free disk space."
        ) from exc
    return path


def get_default_data_dir() -> Path:
    """Return the persistent OS application-data directory for VapeVault.

    On Windows this resolves inside %LOCALAPPDATA%\\VapeVault rather than
    any temporary PyInstaller extraction or working directory.
    """
    override = os.environ.get("VAPEVAULT_DATA_DIR")
    base_dir = Path(override) if override else Path(user_data_dir(APP_NAME, appauthor=False))
    return _ensure_directory(base_dir, "application data")


def get_default_db_path() -> Path:
    """Return the default SQLite database file path."""
    override = os.environ.get("VAPEVAULT_DB_PATH")
    if override:
        path = Path(override)
        _ensure_directory(path.parent, "database")
        return path
    return get_default_data_dir() / "vapevault.db"


def get_default_backup_dir() -> Path:
    """Return the default directory for automatic and manual local backups."""
    return _ensure_directory(get_default_data_dir() / "backups", "backups")


def get_default_log_dir() -> Path:
    """Return the default directory for rotating diagnostic logs."""
    return _ensure_directory(get_default_data_dir() / "logs", "logs")


def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    """Enforce foreign keys and reliable WAL journaling on SQLite connections."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.close()


class DatabaseManager:
    """Manages the SQLAlchemy Engine and Session factory."""

    def __init__(self, database_url: str | None = None, db_path: Path | str | None = None) -> None:
        if database_url is not None:
            self.database_url = database_url
            self.db_path: Path | None = None
        else:
            resolved_path = Path(db_path) if db_path is not None else get_default_db_path()
            _ensure_directory(resolved_path.parent, "database")
            self.db_path = resolved_path
            self.database_url = f"sqlite:///{resolved_path.as_posix()}"

        connect_args = {"check_same_thread": False} if self.database_url.startswith("sqlite") else {}
        self._connect_args = connect_args
        self.engine: Engine = self._build_engine()

        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            class_=Session,
        )

    def _build_engine(self) -> Engine:
        eng = create_engine(
            self.database_url,
            connect_args=self._connect_args,
            future=True,
            pool_pre_ping=True,
        )
        if eng.dialect.name == "sqlite":
            event.listen(eng, "connect", _configure_sqlite_connection)
        return eng

    def reinitialize(self) -> None:
        """Dispose existing pool and rebind Engine/SessionMaker cleanly after restore."""
        self.dispose()
        self.engine = self._build_engine()
        self._session_factory.configure(bind=self.engine)

    def create_all_tables(self) -> None:
        """Create all tables defined on Base metadata if they do not exist."""
        import database.models  # noqa: F401

        Base.metadata.create_all(bind=self.engine)

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Provide a transactional scope around a series of operations."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def create_session(self) -> Session:
        """Create a standalone Session (caller is responsible for closing)."""
        return self._session_factory()

    def dispose(self) -> None:
        """Dispose connection pool cleanly (e.g., before DB restore or shutdown)."""
        self.engine.dispose()
