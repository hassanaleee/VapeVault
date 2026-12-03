"""Dialogs for user creation/editing, role permission editing, password resets, and forced password change."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from database.migrations import resolve_role_permissions
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.user_service import (
    PERMISSION_SPECS,
    ROLE_LABELS,
    VALID_ROLES,
    UserCreateInput,
    UserService,
    UserSummary,
    UserUpdateInput,
    validate_password_strength,
    validate_username,
)
from ui.components.cards import Card
from ui.components.dialogs import FeedbackBanner, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_datetime_short


class UserFormDialog(QDialog):
    """Modal for creating a new staff user or editing display name, role, and permissions."""

    def __init__(
        self,
        *,
        user: UserSummary | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._existing = user
        self._perm_checks: dict[str, QCheckBox] = {}

        self.setWindowTitle(
            f"Edit User — {user.username}" if user else "Create Staff User"
        )
        self.setMinimumWidth(620)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        hdr = QLabel("Edit User Account & Permissions" if user else "Create New User Account")
        hdr.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        root.addWidget(hdr)

        self.error_banner = FeedbackBanner()
        root.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)

        self.username_input = QLineEdit(user.username if user else "")
        self.username_input.setPlaceholderText("e.g. ali.manager (lowercase letters/digits)")
        if user is not None:
            self.username_input.setReadOnly(True)
            self.username_input.setEnabled(False)
        form.addRow("Username *", self.username_input)

        self.full_name_input = QLineEdit(user.full_name if user else "")
        self.full_name_input.setPlaceholderText("e.g. Ali Raza")
        form.addRow("Display Name *", self.full_name_input)

        self.role_combo = QComboBox()
        for r_key in VALID_ROLES:
            self.role_combo.addItem(ROLE_LABELS[r_key], r_key)
        if user is not None:
            idx = self.role_combo.findData(user.role)
            if idx >= 0:
                self.role_combo.setCurrentIndex(idx)
        else:
            # Default new user selection cleanly to Cashier
            idx = self.role_combo.findData("cashier")
            if idx >= 0:
                self.role_combo.setCurrentIndex(idx)
        self.role_combo.currentIndexChanged.connect(self._on_role_changed)
        form.addRow("Role *", self.role_combo)

        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("Min 8 chars, include letter & number/symbol")
        self.confirm_pw_input = QLineEdit()
        self.confirm_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_pw_input.setPlaceholderText("Re-enter password")
        self.must_change_check = QCheckBox("Require password change on next login")

        if user is None:
            form.addRow("Password *", self.password_input)
            form.addRow("Confirm Password *", self.confirm_pw_input)
            form.addRow("", self.must_change_check)

        root.addLayout(form)

        # Role & Permission Matrix
        perm_group = QGroupBox("Role Permissions")
        pg_layout = QVBoxLayout(perm_group)
        pg_layout.setContentsMargins(12, 12, 12, 10)
        pg_layout.setSpacing(8)

        top_perm = QHBoxLayout()
        self.perm_note = QLabel(
            "Permissions auto-fill from the selected role. Admins always retain full access."
        )
        self.perm_note.setWordWrap(True)
        self.perm_note.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
        top_perm.addWidget(self.perm_note, stretch=1)

        reset_role_btn = QPushButton("Reset to Role Defaults")
        reset_role_btn.setProperty("variant", "secondary")
        reset_role_btn.clicked.connect(self._apply_role_defaults)
        top_perm.addWidget(reset_role_btn)
        pg_layout.addLayout(top_perm)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(210)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        matrix_w = QWidget()
        grid = QGridLayout(matrix_w)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)

        for idx, (pkey, label, category) in enumerate(PERMISSION_SPECS):
            cb = QCheckBox(f"{label} ({category})")
            self._perm_checks[pkey] = cb
            grid.addWidget(cb, idx // 2, idx % 2)

        scroll.setWidget(matrix_w)
        pg_layout.addWidget(scroll)
        root.addWidget(perm_group)

        if user is not None:
            self._populate_permissions(user.role, user.permissions)
        else:
            self._apply_role_defaults()

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Save Changes" if user else "Create User")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    def _populate_permissions(self, role: str, perms: dict[str, bool]) -> None:
        effective = resolve_role_permissions(role, perms)
        is_admin = role == "admin"
        for pkey, cb in self._perm_checks.items():
            cb.setChecked(bool(effective.get(pkey, False)))
            cb.setEnabled((not is_admin) and pkey != "can_manage_users")

    def _apply_role_defaults(self) -> None:
        role = str(self.role_combo.currentData() or "cashier")
        self._populate_permissions(role, resolve_role_permissions(role))

    def _on_role_changed(self) -> None:
        self._apply_role_defaults()

    def _collect_permissions(self) -> dict[str, bool]:
        role = str(self.role_combo.currentData() or "cashier")
        if role == "admin":
            return resolve_role_permissions("admin")
        collected = {k: cb.isChecked() for k, cb in self._perm_checks.items()}
        collected["can_manage_users"] = False
        return collected

    def _on_submit(self) -> None:
        try:
            if self._existing is None:
                uname = validate_username(self.username_input.text())
            else:
                uname = self._existing.username
            if not self.full_name_input.text().strip():
                raise ServiceError("Display name is required.")
            if self._existing is None:
                pw = self.password_input.text()
                if pw != self.confirm_pw_input.text():
                    raise ServiceError("Password and confirmation do not match.")
                validate_password_strength(pw, uname)
        except ServiceError as exc:
            self.error_banner.show_error(str(exc))
            return
        self.accept()

    def to_create_input(self) -> UserCreateInput:
        return UserCreateInput(
            username=self.username_input.text().strip(),
            full_name=self.full_name_input.text().strip(),
            password=self.password_input.text(),
            role=str(self.role_combo.currentData() or "cashier"),
            permissions=self._collect_permissions(),
            must_change_password=self.must_change_check.isChecked(),
        )

    def to_update_input(self) -> UserUpdateInput:
        return UserUpdateInput(
            full_name=self.full_name_input.text().strip(),
            role=str(self.role_combo.currentData() or "cashier"),
            permissions=self._collect_permissions(),
        )


class ResetPasswordDialog(QDialog):
    """Modal allowing administrators to set a temporary password requiring next-login reset."""

    def __init__(self, user: UserSummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Reset Password — {user.username}")
        self.setMinimumWidth(460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        hdr = QLabel(f"Reset Password for {user.full_name} (@{user.username})")
        hdr.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        hdr.setWordWrap(True)
        layout.addWidget(hdr)

        note = QLabel(
            "The user will be required to choose a new personal password on their next login."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"font-size: 12px; color: {Colors.WARNING_AMBER};")
        layout.addWidget(note)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(8)
        self.new_password_input = QLineEdit()
        self.new_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_password_input.setPlaceholderText("Min 8 chars, letter + number/symbol")
        form.addRow("Temporary Password *", self.new_password_input)

        self.confirm_password_input = QLineEdit()
        self.confirm_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_password_input.setPlaceholderText("Confirm temporary password")
        form.addRow("Confirm Password *", self.confirm_password_input)
        layout.addLayout(form)

        self._username = user.username

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        save_btn = QPushButton("Reset Password")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btns.addWidget(save_btn)
        layout.addLayout(btns)

    def _on_submit(self) -> None:
        pw = self.new_password_input.text()
        if pw != self.confirm_password_input.text():
            self.error_banner.show_error("Temporary passwords do not match.")
            return
        try:
            validate_password_strength(pw, self._username)
        except ServiceError as exc:
            self.error_banner.show_error(str(exc))
            return
        self.accept()

    def new_password(self) -> str:
        return self.new_password_input.text()


class ChangePasswordDialog(QDialog):
    """Modal enabling any active logged-in user to change their own password."""

    def __init__(self, username: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._username = username
        self.setWindowTitle("Change Password")
        self.setMinimumWidth(440)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        hdr = QLabel(f"Change Password (@{username})")
        hdr.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        layout.addWidget(hdr)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(8)
        self.current_pw_input = QLineEdit()
        self.current_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Current Password *", self.current_pw_input)

        self.new_pw_input = QLineEdit()
        self.new_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_pw_input.setPlaceholderText("Min 8 chars, letter + number/symbol")
        form.addRow("New Password *", self.new_pw_input)

        self.confirm_pw_input = QLineEdit()
        self.confirm_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Confirm New Password *", self.confirm_pw_input)
        layout.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        save_btn = QPushButton("Update Password")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btns.addWidget(save_btn)
        layout.addLayout(btns)

    def _on_submit(self) -> None:
        cur = self.current_pw_input.text()
        nxt = self.new_pw_input.text()
        if not cur:
            self.error_banner.show_error("Current password is required.")
            return
        if nxt != self.confirm_pw_input.text():
            self.error_banner.show_error("New password and confirmation do not match.")
            return
        try:
            validate_password_strength(nxt, self._username)
        except ServiceError as exc:
            self.error_banner.show_error(str(exc))
            return
        self.accept()

    def values(self) -> tuple[str, str]:
        return self.current_pw_input.text(), self.new_pw_input.text()


class ForcePasswordChangeView(QWidget):
    """Non-blocking screen shown inside MainWindow when an account requires password reset on login."""

    password_updated = Signal(object)
    cancelled_logout = Signal()

    def __init__(self, user_service: UserService) -> None:
        super().__init__()
        self._user_service = user_service
        self._user: AuthenticatedUser | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("LoginCard")
        card.setFixedWidth(440)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(28, 26, 28, 24)
        cl.setSpacing(12)

        self.title_lbl = QLabel("Password Reset Required")
        self.title_lbl.setStyleSheet(
            f"font-size: 18px; font-weight: 700; color: {Colors.TEXT_MAIN};"
        )
        cl.addWidget(self.title_lbl)

        self.sub_lbl = QLabel(
            "Your password was reset by an administrator. Please set a new personal password to continue."
        )
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(self.sub_lbl)

        self.error_banner = FeedbackBanner()
        cl.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(8)
        self.current_pw_input = QLineEdit()
        self.current_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Temporary Password *", self.current_pw_input)

        self.new_pw_input = QLineEdit()
        self.new_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_pw_input.setPlaceholderText("Min 8 chars, letter + number/symbol")
        form.addRow("New Password *", self.new_pw_input)

        self.confirm_pw_input = QLineEdit()
        self.confirm_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Confirm Password *", self.confirm_pw_input)
        cl.addLayout(form)

        btn_row = QHBoxLayout()
        logout_btn = QPushButton("Back to Login")
        logout_btn.setProperty("variant", "secondary")
        logout_btn.clicked.connect(self.cancelled_logout.emit)
        btn_row.addWidget(logout_btn)

        btn_row.addStretch(1)
        self.submit_btn = QPushButton("Update Password & Sign In")
        self.submit_btn.setProperty("variant", "primary")
        self.submit_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(self.submit_btn)
        cl.addLayout(btn_row)

        root.addWidget(card)

    def load_user(self, user: AuthenticatedUser) -> None:
        self._user = user
        self.title_lbl.setText(f"Password Reset Required — @{user.username}")
        self.current_pw_input.clear()
        self.new_pw_input.clear()
        self.confirm_pw_input.clear()
        self.error_banner.hide()

    def _on_submit(self) -> None:
        if self._user is None:
            return
        cur = self.current_pw_input.text()
        nxt = self.new_pw_input.text()
        if nxt != self.confirm_pw_input.text():
            self.error_banner.show_error("New password and confirmation do not match.")
            return
        try:
            updated_user = self._user_service.change_own_password(self._user, cur, nxt)
        except ServiceError as exc:
            self.error_banner.show_error(str(exc))
            return
        self.password_updated.emit(updated_user)


class UserDetailDialog(QDialog):
    """Read-only inspector displaying user account dates, role, status, and granted permissions."""

    def __init__(self, user: UserSummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"User Account Details — {user.username}")
        self.setMinimumWidth(540)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        t_lbl = QLabel(f"{user.full_name} (@{user.username})")
        t_lbl.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)
        hdr.addWidget(
            make_badge(
                user.role_label,
                "sage" if user.role == "admin" else ("amber" if user.role == "manager" else "neutral"),
            )
        )
        hdr.addWidget(
            make_badge(
                "Active" if user.is_active else "Inactive",
                "sage" if user.is_active else "red",
            )
        )
        layout.addLayout(hdr)

        card = Card()
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        rows = [
            ("Username", user.username),
            ("Display Name", user.full_name),
            ("Role", user.role_label),
            ("Status", "Active" if user.is_active else "Inactive"),
            (
                "Password Reset Pending",
                "Yes — change required on next login" if user.must_change_password else "No",
            ),
            ("Account Created", format_datetime_short(user.created_at)),
            (
                "Last Login",
                format_datetime_short(user.last_login_at) if user.last_login_at else "Never logged in",
            ),
        ]
        for idx, (k, v) in enumerate(rows):
            kl = QLabel(k)
            kl.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
            vl = QLabel(v)
            vl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {Colors.TEXT_MAIN};")
            grid.addWidget(kl, idx, 0)
            grid.addWidget(vl, idx, 1)
        layout.addWidget(card)

        granted = [label for pkey, label, _cat in PERMISSION_SPECS if user.permissions.get(pkey)]
        perm_card = Card()
        pl = QVBoxLayout(perm_card)
        pl.setContentsMargins(14, 12, 14, 12)
        p_hdr = QLabel(f"Granted Permissions ({len(granted)}/{len(PERMISSION_SPECS)})")
        p_hdr.setProperty("cardTitle", True)
        p_list = QLabel(" • ".join(granted) if granted else "No permissions assigned.")
        p_list.setWordWrap(True)
        p_list.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        pl.addWidget(p_hdr)
        pl.addWidget(p_list)
        layout.addWidget(perm_card)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setProperty("variant", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)
