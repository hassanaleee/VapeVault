"""Application entry point for VapeVault."""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from database.connection import DatabaseManager, get_default_data_dir
from database.migrations import initialize_database
from ui.assets.icons import get_app_icon
from ui.styles.theme import apply_theme
from utils.logging_config import configure_logging, install_global_exception_hook
from utils.resources import (
    APP_NAME,
    APP_PUBLISHER,
    APP_USER_MODEL_ID,
    APP_VERSION,
)


def _set_windows_app_id() -> None:
    """Register explicit Windows taskbar identity so pinned/running icons match VapeVault."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _show_error_dialog(title: str, message: str, log_path: Path | None = None) -> None:
    detail = message
    if log_path is not None:
        detail = f"{message}\n\nDiagnostic log location:\n{log_path}"
    QMessageBox.critical(None, title, detail)


def main() -> int:
    """Configure production logging, initialize local SQLite database, and launch VapeVault."""
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _set_windows_app_id()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_PUBLISHER)
    app.setApplicationVersion(APP_VERSION)
    apply_theme(app)
    app.setWindowIcon(get_app_icon())

    log_file: Path | None = None
    try:
        log_file = configure_logging()
    except Exception as exc:
        _show_error_dialog(
            "VapeVault Startup Error",
            "VapeVault could not initialize its local data or logging directory.\n\n"
            f"Details: {exc}",
        )
        return 1

    logger = logging.getLogger("vapevault.startup")
    install_global_exception_hook(
        lambda title, msg: _show_error_dialog(title, msg, log_file)
    )

    try:
        data_dir = get_default_data_dir()
        logger.info(
            "Starting %s v%s (%s) | frozen=%s | data_dir=%s",
            APP_NAME,
            APP_VERSION,
            APP_PUBLISHER,
            bool(getattr(sys, "frozen", False)),
            data_dir,
        )
        db_manager = DatabaseManager()
        initialize_database(db_manager, seed_default_admin=False)
        logger.info("Database initialized cleanly at %s", db_manager.db_path or db_manager.database_url)
    except Exception as exc:
        logger.exception("Fatal database startup failure")
        _show_error_dialog(
            "VapeVault Database Error",
            "VapeVault could not open or initialize its local database.\n\n"
            f"{exc}\n\nYour existing data files were not modified.",
            log_file,
        )
        return 1

    try:
        from ui.main_window import MainWindow

        window = MainWindow(db_manager, enforce_default_admin_reset=True)
        window.showMaximized()
        exit_code = app.exec()
        logger.info("Shutting down %s normally (exit_code=%s)", APP_NAME, exit_code)
        db_manager.dispose()
        return exit_code
    except Exception as exc:
        logger.exception("Fatal UI initialization failure")
        try:
            db_manager.dispose()
        except Exception:
            pass
        _show_error_dialog(
            "VapeVault Application Error",
            "VapeVault encountered an unexpected startup error and needs to close.\n\n"
            f"{exc}",
            log_file,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
