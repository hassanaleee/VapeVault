"""Authentication, session user context, and permission checks."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.connection import DatabaseManager
from database.migrations import (
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    resolve_role_permissions,
    verify_password,
)
from database.models import User
from repositories.user_repository import UserRepository
from services.exceptions import PermissionDeniedError


@dataclass(frozen=True)
class AuthenticatedUser:
    """Immutable DTO representing the currently signed-in staff member."""

    id: int
    username: str
    full_name: str
    role: str
    must_change_password: bool
    permissions: dict[str, bool] = field(default_factory=dict)

    def has_permission(self, permission_key: str) -> bool:
        if self.role == "admin":
            return True
        return bool(self.permissions.get(permission_key, False))


class AuthService:
    """Handles credential verification, permission resolution, and auth audit logging."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._users = UserRepository()

    def authenticate(self, username: str, password: str) -> AuthenticatedUser | None:
        clean_username = username.strip()
        if not clean_username or not password:
            return None

        with self._db.session_scope() as session:
            user = self._users.get_by_username(session, clean_username)
            if user is None or not user.is_active:
                self._users.record_audit_log(
                    session,
                    user_id=user.id if user else None,
                    username=clean_username,
                    action="login_failed",
                    entity_type="user",
                    entity_id=str(user.id) if user else None,
                    details="Invalid username/password or inactive account",
                )
                return None

            if not verify_password(password, user.password_hash):
                self._users.record_audit_log(
                    session,
                    user_id=user.id,
                    username=user.username,
                    action="login_failed",
                    entity_type="user",
                    entity_id=str(user.id),
                    details="Incorrect password",
                )
                return None

            self._users.update_last_login(session, user)
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="login_success",
                entity_type="user",
                entity_id=str(user.id),
                details=f"Signed in with role '{user.role}'",
            )

            merged_permissions = resolve_role_permissions(user.role, user.permissions)

            return AuthenticatedUser(
                id=user.id,
                username=user.username,
                full_name=user.full_name,
                role=user.role,
                must_change_password=user.must_change_password,
                permissions=merged_permissions,
            )

    def record_logout(self, user: AuthenticatedUser) -> None:
        with self._db.session_scope() as session:
            self._users.record_audit_log(
                session,
                user_id=user.id,
                username=user.username,
                action="logout",
                entity_type="user",
                entity_id=str(user.id),
                details="User signed out",
            )

    def get_active_user_by_username(self, username: str) -> AuthenticatedUser | None:
        """Reload an active user context cleanly after database restore or profile update."""
        with self._db.session_scope() as session:
            user = self._users.get_by_username(session, username.strip())
            if user is None or not user.is_active:
                return None
            merged_permissions = resolve_role_permissions(user.role, user.permissions)
            return AuthenticatedUser(
                id=user.id,
                username=user.username,
                full_name=user.full_name,
                role=user.role,
                must_change_password=user.must_change_password,
                permissions=merged_permissions,
            )

    def needs_initial_setup(self) -> bool:
        """Return True only when the database has zero user accounts yet."""
        with self._db.session_scope() as session:
            count = session.scalar(select(func.count(User.id))) or 0
            return count == 0

    def is_default_admin_credentials_active(self) -> bool:
        """Check whether the built-in admin account still uses the initial default password."""
        with self._db.session_scope() as session:
            user = self._users.get_by_username(session, DEFAULT_ADMIN_USERNAME)
            if user is None or not user.is_active:
                return False
            return verify_password(DEFAULT_ADMIN_PASSWORD, user.password_hash)


def _check_live_user_permissions(
    session: Session,
    user: AuthenticatedUser | None,
    permission_keys: tuple[str, ...],
    denied_message: str,
) -> AuthenticatedUser:
    if user is None:
        raise PermissionDeniedError(denied_message)
    db_user = session.get(User, user.id)
    if db_user is None or not db_user.is_active:
        raise PermissionDeniedError(
            "Your account has been deactivated. Privileged operations are blocked."
        )
    effective_perms = resolve_role_permissions(db_user.role, db_user.permissions)
    is_admin = (db_user.role or "").strip().lower() == "admin"
    if not is_admin and not any(bool(effective_perms.get(k, False)) for k in permission_keys):
        raise PermissionDeniedError(denied_message)
    return AuthenticatedUser(
        id=db_user.id,
        username=db_user.username,
        full_name=db_user.full_name,
        role=db_user.role,
        must_change_password=bool(db_user.must_change_password),
        permissions=effective_perms,
    )


def require_active_permission(
    session_or_db: DatabaseManager | Session,
    user: AuthenticatedUser | None,
    permission_key: str,
    denied_message: str = "You do not have permission to perform this action.",
) -> AuthenticatedUser:
    """Verify the user is active in the database and currently holds the required permission."""
    return require_any_active_permission(
        session_or_db, user, (permission_key,), denied_message
    )


def require_any_active_permission(
    session_or_db: DatabaseManager | Session,
    user: AuthenticatedUser | None,
    permission_keys: tuple[str, ...],
    denied_message: str = "You do not have permission to perform this action.",
) -> AuthenticatedUser:
    """Verify the user is active in DB and holds at least one of `permission_keys`."""
    if isinstance(session_or_db, Session):
        return _check_live_user_permissions(session_or_db, user, permission_keys, denied_message)
    with session_or_db.session_scope() as session:
        return _check_live_user_permissions(session, user, permission_keys, denied_message)
