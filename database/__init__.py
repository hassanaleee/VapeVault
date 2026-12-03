"""Database package for VapeVault."""

from database.connection import DatabaseManager, get_default_data_dir, get_default_db_path
from database.migrations import initialize_database

__all__ = [
    "DatabaseManager",
    "get_default_data_dir",
    "get_default_db_path",
    "initialize_database",
]
