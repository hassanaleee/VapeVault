"""User and audit-log persistence operations."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from database.models import AuditLog, User, utc_now


class UserRepository:
    """Data-access operations for User and AuditLog records."""

    def list_users(
        self,
        session: Session,
        *,
        search: str = "",
        status_filter: str = "all",
        role_filter: str = "all",
    ) -> list[User]:
        stmt = select(User)
        if status_filter == "active":
            stmt = stmt.where(User.is_active.is_(True))
        elif status_filter == "inactive":
            stmt = stmt.where(User.is_active.is_(False))

        if role_filter and role_filter != "all":
            stmt = stmt.where(func.lower(User.role) == role_filter.strip().lower())

        if search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(User.username.ilike(term), User.full_name.ilike(term))
            )

        stmt = stmt.order_by(User.is_active.desc(), User.role.asc(), User.username.asc())
        return list(session.scalars(stmt).all())

    def count_active_admins(
        self, session: Session, *, exclude_user_id: int | None = None
    ) -> int:
        stmt = select(func.count(User.id)).where(
            func.lower(User.role) == "admin",
            User.is_active.is_(True),
        )
        if exclude_user_id is not None:
            stmt = stmt.where(User.id != exclude_user_id)
        return int(session.scalar(stmt) or 0)

    def get_by_username(self, session: Session, username: str) -> User | None:
        stmt = select(User).where(User.username == username.strip().lower())
        user = session.scalar(stmt)
        if user is not None:
            return user
        # Fallback case-insensitive lookup
        stmt_ci = select(User).where(User.username.ilike(username.strip()))
        return session.scalar(stmt_ci)

    def get_by_id(self, session: Session, user_id: int) -> User | None:
        return session.get(User, user_id)

    def update_last_login(self, session: Session, user: User) -> None:
        user.last_login_at = utc_now()
        session.add(user)

    def record_audit_log(
        self,
        session: Session,
        *,
        user_id: int | None,
        username: str,
        action: str,
        entity_type: str,
        entity_id: str | None = None,
        details: str = "",
    ) -> AuditLog:
        entry = AuditLog(
            user_id=user_id,
            username_snapshot=username,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details,
        )
        session.add(entry)
        return entry
