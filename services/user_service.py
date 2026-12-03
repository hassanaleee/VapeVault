"""User account, role/permission administration, and password security service."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from database.connection import DatabaseManager
from database.migrations import (
    ADMIN_DEFAULT_PERMISSIONS,
    DEFAULT_ADMIN_PASSWORD,
    ROLE_DEFAULT_PERMISSIONS,
    hash_password,
    resolve_role_permissions,
    verify_password,
)
from database.models import User, utc_now
from repositories.user_repository import UserRepository
from services.auth_service import AuthenticatedUser, require_active_permission
from services.exceptions import DuplicateError, NotFoundError, PermissionDeniedError, ValidationError
from utils.datetime_utils import utc_naive_to_local


_USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,40}$")

VALID_ROLES = ("admin", "manager", "cashier")
ROLE_LABELS: dict[str, str] = {
    "admin": "Administrator",
    "manager": "Manager",
    "cashier": "Cashier",
}

PERMISSION_SPECS: list[tuple[str, str, str]] = [
    ("can_view_dashboard", "View Dashboard", "General"),
    ("can_sell", "POS Checkout & Sales", "Point of Sale"),
    ("can_apply_discount", "Apply Checkout Discounts", "Point of Sale"),
    ("can_refund", "Process Refunds & Returns", "Point of Sale"),
    ("can_manage_inventory", "Manage Products & Cost View", "Inventory"),
    ("can_adjust_stock", "Manual Stock Adjustments", "Inventory"),
    ("can_manage_brands", "Manage Brands", "Catalog"),
    ("can_manage_categories", "Manage Categories", "Catalog"),
    ("can_manage_purchases", "Manage Supplier Purchases", "Purchasing"),
    ("can_manage_suppliers", "Manage Suppliers & Payables", "Purchasing"),
    ("can_manage_expenses", "Manage Operating Expenses", "Finance"),
    ("can_view_reports", "View & Export Financial Reports", "Finance"),
    ("can_manage_users", "Manage Users & Permissions", "Administration"),
    ("can_manage_settings", "Access Settings", "Administration"),
    ("can_backup_restore", "Database Backup & Restore", "Administration"),
]


def validate_username(raw_username: str) -> str:
    clean = raw_username.strip().lower()
    if not _USERNAME_RE.match(clean):
        raise ValidationError(
            "Username must be 3–40 characters using lowercase letters, numbers, '.', '_', or '-'."
        )
    return clean


def validate_password_strength(password: str, username: str = "") -> str:
    if not password or password.strip() == "":
        raise ValidationError("Password cannot be blank.")
    if len(password) < 8:
        raise ValidationError("Password must be at least 8 characters long.")
    if not any(ch.isalpha() for ch in password) or not any(
        ch.isdigit() or not ch.isalnum() for ch in password
    ):
        raise ValidationError(
            "Password must include at least one letter and one number or special character."
        )
    if username and password.strip().lower() == username.strip().lower():
        raise ValidationError("Password cannot be the same as the username.")
    return password


@dataclass(frozen=True)
class UserSummary:
    id: int
    username: str
    full_name: str
    role: str
    role_label: str
    is_active: bool
    must_change_password: bool
    permissions: dict[str, bool]
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class InitialAdminSetupInput:
    username: str
    full_name: str
    password: str


@dataclass(frozen=True)
class UserCreateInput:
    username: str
    full_name: str
    password: str
    role: str
    permissions: dict[str, bool] | None = None
    must_change_password: bool = False


@dataclass(frozen=True)
class UserUpdateInput:
    full_name: str
    role: str
    permissions: dict[str, bool] | None = None


class UserService:
    """Manages staff user accounts, role permissions, status transitions, and password resets."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._users = UserRepository()

    def _to_summary(self, u: User) -> UserSummary:
        clean_role = (u.role or "cashier").strip().lower()
        return UserSummary(
            id=u.id,
            username=u.username,
            full_name=u.full_name,
            role=clean_role,
            role_label=ROLE_LABELS.get(clean_role, clean_role.capitalize()),
            is_active=bool(u.is_active),
            must_change_password=bool(u.must_change_password),
            permissions=resolve_role_permissions(clean_role, u.permissions),
            last_login_at=utc_naive_to_local(u.last_login_at) if u.last_login_at else None,
            created_at=utc_naive_to_local(u.created_at),
            updated_at=utc_naive_to_local(u.updated_at),
        )

    def _validate_role(self, raw_role: str) -> str:
        clean = (raw_role or "").strip().lower()
        if clean not in ROLE_DEFAULT_PERMISSIONS:
            raise ValidationError(
                f"Invalid role '{raw_role}'. Must be one of: {', '.join(VALID_ROLES)}."
            )
        return clean

    def list_users(
        self,
        actor: AuthenticatedUser,
        *,
        search: str = "",
        status_filter: str = "all",
        role_filter: str = "all",
    ) -> list[UserSummary]:
        with self._db.session_scope() as session:
            require_active_permission(
                session,
                actor,
                "can_manage_users",
                "You do not have permission to view or manage staff users.",
            )
            rows = self._users.list_users(
                session, search=search, status_filter=status_filter, role_filter=role_filter
            )
            return [self._to_summary(u) for u in rows]

    def get_user_detail(self, actor: AuthenticatedUser, user_id: int) -> UserSummary:
        with self._db.session_scope() as session:
            require_active_permission(
                session,
                actor,
                "can_manage_users",
                "You do not have permission to view staff user accounts.",
            )
            u = self._users.get_by_id(session, user_id)
            if u is None:
                raise NotFoundError("User account not found.")
            return self._to_summary(u)

    def create_user(self, actor: AuthenticatedUser, data: UserCreateInput) -> UserSummary:
        clean_username = validate_username(data.username)
        clean_name = data.full_name.strip()
        if not clean_name:
            raise ValidationError("Display name (full name) is required.")
        if len(clean_name) > 120:
            raise ValidationError("Display name must be 120 characters or fewer.")
        clean_role = self._validate_role(data.role)
        validate_password_strength(data.password, clean_username)
        effective_perms = resolve_role_permissions(clean_role, data.permissions)

        with self._db.session_scope() as session:
            live_actor = require_active_permission(
                session,
                actor,
                "can_manage_users",
                "You do not have permission to create user accounts.",
            )
            if self._users.get_by_username(session, clean_username) is not None:
                raise DuplicateError(f"Username '{clean_username}' already exists.")

            new_user = User(
                username=clean_username,
                full_name=clean_name,
                password_hash=hash_password(data.password),
                role=clean_role,
                is_active=True,
                must_change_password=bool(data.must_change_password),
                permissions=effective_perms,
            )
            session.add(new_user)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=live_actor.id,
                username=live_actor.username,
                action="user_created",
                entity_type="user",
                entity_id=str(new_user.id),
                details=(
                    f"Created user '{new_user.username}' ({new_user.full_name}) "
                    f"with role '{clean_role}'"
                ),
            )
            return self._to_summary(new_user)

    def update_user(
        self, actor: AuthenticatedUser, user_id: int, data: UserUpdateInput
    ) -> UserSummary:
        clean_name = data.full_name.strip()
        if not clean_name:
            raise ValidationError("Display name (full name) is required.")
        if len(clean_name) > 120:
            raise ValidationError("Display name must be 120 characters or fewer.")
        clean_role = self._validate_role(data.role)
        effective_perms = resolve_role_permissions(clean_role, data.permissions)

        with self._db.session_scope() as session:
            if session.bind and session.bind.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            live_actor = require_active_permission(
                session,
                actor,
                "can_manage_users",
                "You do not have permission to edit user accounts.",
            )
            target = self._users.get_by_id(session, user_id)
            if target is None:
                raise NotFoundError("User account not found.")

            old_role = (target.role or "cashier").strip().lower()
            if old_role == "admin" and target.is_active and clean_role != "admin":
                remaining_admins = self._users.count_active_admins(
                    session, exclude_user_id=target.id
                )
                if remaining_admins < 1:
                    raise ValidationError(
                        "Cannot demote the last active administrator account."
                    )

            old_name = target.full_name
            target.full_name = clean_name
            target.role = clean_role
            target.permissions = effective_perms
            session.add(target)
            session.flush()
            if self._users.count_active_admins(session) < 1:
                raise ValidationError(
                    "Cannot demote the last active administrator account."
                )

            if old_role != clean_role:
                self._users.record_audit_log(
                    session,
                    user_id=live_actor.id,
                    username=live_actor.username,
                    action="user_role_changed",
                    entity_type="user",
                    entity_id=str(target.id),
                    details=(
                        f"Changed role for '{target.username}': '{old_role}' -> '{clean_role}'"
                    ),
                )

            self._users.record_audit_log(
                session,
                user_id=live_actor.id,
                username=live_actor.username,
                action="user_updated",
                entity_type="user",
                entity_id=str(target.id),
                details=(
                    f"Updated user '{target.username}' "
                    f"(name: '{old_name}' -> '{clean_name}', role='{clean_role}')"
                ),
            )
            return self._to_summary(target)

    def set_user_active(
        self, actor: AuthenticatedUser, user_id: int, is_active: bool
    ) -> UserSummary:
        with self._db.session_scope() as session:
            if session.bind and session.bind.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            live_actor = require_active_permission(
                session,
                actor,
                "can_manage_users",
                "You do not have permission to activate or deactivate accounts.",
            )
            target = self._users.get_by_id(session, user_id)
            if target is None:
                raise NotFoundError("User account not found.")

            target_active = bool(is_active)
            if not target_active and target.role.lower() == "admin" and target.is_active:
                remaining_admins = self._users.count_active_admins(
                    session, exclude_user_id=target.id
                )
                if remaining_admins < 1:
                    raise ValidationError(
                        "Cannot deactivate the last active administrator account."
                    )

            target.is_active = target_active
            session.add(target)
            session.flush()
            if self._users.count_active_admins(session) < 1:
                raise ValidationError(
                    "Cannot deactivate the last active administrator account."
                )

            self._users.record_audit_log(
                session,
                user_id=live_actor.id,
                username=live_actor.username,
                action="user_activated" if target_active else "user_deactivated",
                entity_type="user",
                entity_id=str(target.id),
                details=(
                    f"{'Activated' if target_active else 'Deactivated'} user account '{target.username}'"
                ),
            )
            return self._to_summary(target)

    def reset_user_password(
        self, actor: AuthenticatedUser, user_id: int, new_password: str
    ) -> UserSummary:
        """Reset another user's password and require a password change at their next login."""
        with self._db.session_scope() as session:
            live_actor = require_active_permission(
                session,
                actor,
                "can_manage_users",
                "You do not have permission to reset user passwords.",
            )
            target = self._users.get_by_id(session, user_id)
            if target is None:
                raise NotFoundError("User account not found.")

            validate_password_strength(new_password, target.username)
            target.password_hash = hash_password(new_password)
            target.must_change_password = True
            session.add(target)

            self._users.record_audit_log(
                session,
                user_id=live_actor.id,
                username=live_actor.username,
                action="user_password_reset",
                entity_type="user",
                entity_id=str(target.id),
                details=(
                    f"Administrator reset password for '{target.username}' "
                    "(password change required on next login)"
                ),
            )
            return self._to_summary(target)

    def change_own_password(
        self,
        actor: AuthenticatedUser,
        current_password: str,
        new_password: str,
    ) -> AuthenticatedUser:
        """Allow an active logged-in user to securely change their own password."""
        if not current_password:
            raise ValidationError("Current password is required.")

        with self._db.session_scope() as session:
            db_user = self._users.get_by_id(session, actor.id)
            if db_user is None or not db_user.is_active:
                raise PermissionDeniedError(
                    "Your account has been deactivated and cannot perform this operation."
                )
            if not verify_password(current_password, db_user.password_hash):
                raise ValidationError("Current password is incorrect.")

            validate_password_strength(new_password, db_user.username)
            if new_password == current_password:
                raise ValidationError("New password must be different from the current password.")

            db_user.password_hash = hash_password(new_password)
            db_user.must_change_password = False
            session.add(db_user)

            self._users.record_audit_log(
                session,
                user_id=db_user.id,
                username=db_user.username,
                action="user_password_changed",
                entity_type="user",
                entity_id=str(db_user.id),
                details=f"User '{db_user.username}' changed their own password",
            )

            return AuthenticatedUser(
                id=db_user.id,
                username=db_user.username,
                full_name=db_user.full_name,
                role=db_user.role,
                must_change_password=False,
                permissions=resolve_role_permissions(db_user.role, db_user.permissions),
            )

    def complete_initial_setup(self, data: InitialAdminSetupInput) -> AuthenticatedUser:
        """Create the very first administrator account on a fresh installation.

        Strictly blocked once any user record already exists so initial setup
        cannot be abused to create unauthorized accounts on existing databases.
        """
        username = validate_username(data.username)
        clean_name = data.full_name.strip()
        if not clean_name:
            raise ValidationError("Administrator display name is required.")
        if len(clean_name) > 120:
            raise ValidationError("Display name must be 120 characters or fewer.")
        validate_password_strength(data.password, username)
        if data.password == DEFAULT_ADMIN_PASSWORD:
            raise ValidationError(
                "Please choose a personal password instead of the legacy default password."
            )

        with self._db.session_scope() as session:
            if session.bind and session.bind.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            existing_count = session.scalar(select(func.count(User.id))) or 0
            if existing_count > 0:
                raise PermissionDeniedError(
                    "Initial administrator setup has already been completed. "
                    "Unauthorized setup is blocked."
                )

            admin_user = User(
                username=username,
                full_name=clean_name,
                password_hash=hash_password(data.password),
                role="admin",
                is_active=True,
                must_change_password=False,
                permissions=dict(ADMIN_DEFAULT_PERMISSIONS),
                last_login_at=utc_now(),
            )
            session.add(admin_user)
            session.flush()

            self._users.record_audit_log(
                session,
                user_id=admin_user.id,
                username=admin_user.username,
                action="initial_admin_setup",
                entity_type="user",
                entity_id=str(admin_user.id),
                details=(
                    f"Completed first-run administrator setup for '{admin_user.username}' "
                    f"({admin_user.full_name})"
                ),
            )
            return AuthenticatedUser(
                id=admin_user.id,
                username=admin_user.username,
                full_name=admin_user.full_name,
                role="admin",
                must_change_password=False,
                permissions=dict(ADMIN_DEFAULT_PERMISSIONS),
            )
