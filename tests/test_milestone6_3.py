"""Milestone 6.3 verification tests: Production Packaging Readiness, First-Run Setup, Logging & Upgrade Safety."""

from __future__ import annotations

import logging
import os
from datetime import date
from decimal import Decimal
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from sqlalchemy import func, select

from database.connection import DatabaseManager, get_default_data_dir, get_default_log_dir
from database.migrations import (
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    initialize_database,
)
from database.models import AuditLog, Product, User
from services.auth_service import AuthService
from services.exceptions import PermissionDeniedError, ValidationError
from services.user_service import InitialAdminSetupInput, UserService
from utils.logging_config import configure_logging
from utils.resources import (
    APP_DESCRIPTION,
    APP_NAME,
    APP_PUBLISHER,
    APP_VERSION,
    get_resource_path,
)


# 1
def test_resources_icon_and_metadata_present() -> None:
    assert APP_NAME == "VapeVault"
    assert APP_PUBLISHER == "Zeploy Tech"
    assert APP_DESCRIPTION == "Retail Inventory Management System"
    assert APP_VERSION == "1.0.0"

    ico = get_resource_path("ui", "assets", "vapevault.ico")
    png = get_resource_path("ui", "assets", "vapevault.png")
    svg = get_resource_path("ui", "assets", "vapevault.svg")
    assert ico.exists() and ico.stat().st_size > 1000
    assert png.exists() and png.stat().st_size > 1000
    assert svg.exists() and svg.stat().st_size > 200


# 2
def test_isolated_data_and_log_dir_resolution_and_error_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iso_dir = tmp_path / "appdata_vapevault"
    monkeypatch.setenv("VAPEVAULT_DATA_DIR", str(iso_dir))
    monkeypatch.delenv("VAPEVAULT_DB_PATH", raising=False)

    resolved_data = get_default_data_dir()
    resolved_log_dir = get_default_log_dir()
    assert resolved_data == iso_dir
    assert resolved_log_dir == iso_dir / "logs"

    log_file = configure_logging()
    assert log_file == iso_dir / "logs" / "vapevault.log"
    root = logging.getLogger()
    assert any(isinstance(h, RotatingFileHandler) for h in root.handlers)

    test_logger = logging.getLogger("vapevault.test")
    test_logger.info("Attempted action with password=MySecret123 hash=$2b$12$abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQ")
    for h in root.handlers:
        h.flush()

    log_text = log_file.read_text(encoding="utf-8")
    assert "MySecret123" not in log_text
    assert "$2b$12$" not in log_text
    assert "[REDACTED" in log_text

    # Inaccessible target file passed as directory must fail clearly without raw crash confusion
    blocker_file = tmp_path / "not_a_dir"
    blocker_file.write_text("file", encoding="utf-8")
    monkeypatch.setenv("VAPEVAULT_DATA_DIR", str(blocker_file))
    with pytest.raises(RuntimeError, match="Unable to create or access"):
        get_default_data_dir()


# 3
def test_production_first_run_setup_security_and_upgrade_preservation(tmp_path: Path) -> None:
    db_path = tmp_path / "prod_install.db"
    manager = DatabaseManager(db_path=db_path)

    # Production startup uses seed_default_admin=False -> zero default admin & zero demo products
    initialize_database(manager, seed_default_admin=False)

    auth = AuthService(manager)
    user_svc = UserService(manager)
    assert auth.needs_initial_setup() is True
    assert auth.authenticate(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD) is None

    with manager.session_scope() as session:
        assert session.scalar(select(func.count(User.id))) == 0
        assert session.scalar(select(func.count(Product.id))) == 0

    # Reject default password and weak password on initial setup
    with pytest.raises(ValidationError, match="legacy default password"):
        user_svc.complete_initial_setup(
            InitialAdminSetupInput(
                username="owner",
                full_name="Store Owner",
                password=DEFAULT_ADMIN_PASSWORD,
            )
        )
    with pytest.raises(ValidationError):
        user_svc.complete_initial_setup(
            InitialAdminSetupInput(username="owner", full_name="Owner", password="weak")
        )

    # Valid personal administrator account creation
    created_admin = user_svc.complete_initial_setup(
        InitialAdminSetupInput(
            username="zaid.owner",
            full_name="Zaid Owner",
            password="VapeOwner@2026",
        )
    )
    assert created_admin.username == "zaid.owner"
    assert created_admin.role == "admin"
    assert created_admin.must_change_password is False
    assert auth.needs_initial_setup() is False

    # Any follow-up attempt to invoke initial setup must be rejected immediately
    with pytest.raises(PermissionDeniedError, match="already been completed"):
        user_svc.complete_initial_setup(
            InitialAdminSetupInput(
                username="rogue.admin",
                full_name="Rogue",
                password="RoguePass@123",
            )
        )

    # Simulated application upgrade re-running initialize_database keeps existing admin & hash
    with manager.session_scope() as session:
        hash_before = session.scalar(select(User.password_hash).where(User.username == "zaid.owner"))
        assert hash_before is not None

    initialize_database(manager, seed_default_admin=False)
    initialize_database(manager, seed_default_admin=True)

    with manager.session_scope() as session:
        users = session.scalars(select(User)).all()
        assert len(users) == 1
        assert users[0].username == "zaid.owner"
        assert users[0].password_hash == hash_before
        logs = session.scalars(select(AuditLog).where(AuditLog.action == "initial_admin_setup")).all()
        assert len(logs) == 1
        assert "VapeOwner@2026" not in logs[0].details


# 4
def test_ui_first_run_setup_and_legacy_admin_forced_reset(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.styles.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    # Case A: Brand-new production install -> launches FirstRunSetupView -> enters workspace -> reopen shows LoginView
    fresh_db = tmp_path / "fresh_ui.db"
    m_fresh = DatabaseManager(db_path=fresh_db)
    initialize_database(m_fresh, seed_default_admin=False)

    w1 = MainWindow(m_fresh, enforce_default_admin_reset=True)
    w1.show()
    assert w1._root_stack.currentWidget() is w1._setup_view

    w1._setup_view.username_input.setText("store.owner")
    w1._setup_view.full_name_input.setText("Store Owner")
    w1._setup_view.password_input.setText("OwnerStrong@99")
    w1._setup_view.confirm_password_input.setText("WrongConfirm@99")
    w1._setup_view._on_submit()
    assert w1._setup_view.error_label.isVisible()
    assert w1._root_stack.currentWidget() is w1._setup_view

    w1._setup_view.confirm_password_input.setText("OwnerStrong@99")
    w1._setup_view._on_submit()
    assert w1._root_stack.currentWidget() is w1._workspace_widget
    assert w1._current_user is not None and w1._current_user.username == "store.owner"
    w1.close()

    # Reopen -> must go straight to LoginView (never FirstRunSetupView again)
    w2 = MainWindow(m_fresh, enforce_default_admin_reset=True)
    w2.show()
    assert w2._root_stack.currentWidget() is w2._login_view
    w2.close()
    m_fresh.dispose()

    # Case B: Legacy DB still using admin/admin123 in production -> forced password change before workspace
    legacy_db = tmp_path / "legacy_ui.db"
    m_legacy = DatabaseManager(db_path=legacy_db)
    initialize_database(m_legacy, seed_default_admin=True)

    wl = MainWindow(m_legacy, enforce_default_admin_reset=True)
    wl.show()
    assert wl._root_stack.currentWidget() is wl._login_view
    wl._login_view.username_input.setText(DEFAULT_ADMIN_USERNAME)
    wl._login_view.password_input.setText(DEFAULT_ADMIN_PASSWORD)
    wl._login_view._attempt_login()
    assert wl._root_stack.currentWidget() is wl._force_pw_view
    wl.close()
    m_legacy.dispose()
