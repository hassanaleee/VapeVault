"""Professional desktop login screen for VapeVault."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from services.auth_service import AuthService, AuthenticatedUser
from services.exceptions import ServiceError
from services.user_service import InitialAdminSetupInput, UserService
from ui.assets.icons import get_icon, get_pixmap
from ui.styles.theme import Colors


class LoginView(QWidget):
    """Centered desktop login screen rendered on the dark charcoal canvas."""

    login_succeeded = Signal(object)

    def __init__(self, auth_service: AuthService, shop_name: str = "VapeVault Retail") -> None:
        super().__init__()
        self._auth_service = auth_service
        self._shop_name = shop_name
        self._password_visible = False

        self._build_ui()
        self.refresh_state()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 32, 32, 32)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("LoginCard")
        card.setFixedWidth(410)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 32, 32, 28)
        card_layout.setSpacing(16)

        # Brand header
        brand_row = QHBoxLayout()
        brand_row.setSpacing(12)

        logo_box = QFrame()
        logo_box.setFixedSize(42, 42)
        logo_box.setStyleSheet(
            f"background-color: {Colors.PRIMARY}; "
            f"border: 1px solid {Colors.BORDER_STRONG}; border-radius: 9px;"
        )
        logo_layout = QVBoxLayout(logo_box)
        logo_layout.setContentsMargins(0, 0, 0, 0)
        logo_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_icon = QLabel()
        logo_icon.setPixmap(get_pixmap("vault", color=Colors.ACCENT_SAGE, size=20))
        logo_layout.addWidget(logo_icon)
        brand_row.addWidget(logo_box)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        app_title = QLabel("VapeVault")
        app_title.setStyleSheet(
            f"font-size: 20px; font-weight: 700; color: {Colors.TEXT_MAIN};"
        )
        app_sub = QLabel(f"{self._shop_name} • Offline Retail POS")
        app_sub.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        title_col.addWidget(app_title)
        title_col.addWidget(app_sub)
        brand_row.addLayout(title_col)
        brand_row.addStretch(1)

        card_layout.addLayout(brand_row)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {Colors.BORDER_SUBTLE};")
        card_layout.addWidget(divider)

        heading = QLabel("Sign in to your workstation")
        heading.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {Colors.TEXT_MAIN};"
        )
        card_layout.addWidget(heading)

        # Username field
        user_label = QLabel("Username")
        user_label.setStyleSheet(
            f"font-size: 12px; font-weight: 500; color: {Colors.TEXT_SECONDARY};"
        )
        card_layout.addWidget(user_label)

        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Enter staff username")
        self.username_input.setMinimumHeight(38)
        self.username_input.returnPressed.connect(self._focus_password)
        card_layout.addWidget(self.username_input)

        # Password field + eye toggle
        pass_label = QLabel("Password")
        pass_label.setStyleSheet(
            f"font-size: 12px; font-weight: 500; color: {Colors.TEXT_SECONDARY};"
        )
        card_layout.addWidget(pass_label)

        pass_row = QHBoxLayout()
        pass_row.setSpacing(6)
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setMinimumHeight(38)
        self.password_input.returnPressed.connect(self._attempt_login)
        pass_row.addWidget(self.password_input, stretch=1)

        self.toggle_pw_btn = QPushButton()
        self.toggle_pw_btn.setProperty("variant", "secondary")
        self.toggle_pw_btn.setFixedSize(38, 38)
        self.toggle_pw_btn.setToolTip("Show or hide password")
        self.toggle_pw_btn.setIcon(get_icon("eye", color=Colors.TEXT_SECONDARY, size=16))
        self.toggle_pw_btn.clicked.connect(self._toggle_password_visibility)
        pass_row.addWidget(self.toggle_pw_btn)
        card_layout.addLayout(pass_row)

        # Error feedback banner
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        self.error_label.setStyleSheet(
            f"background-color: {Colors.BADGE_RED_BG}; color: {Colors.CRITICAL_RED}; "
            f"border: 1px solid #52302E; border-radius: 6px; padding: 8px 10px; font-size: 12px;"
        )
        card_layout.addWidget(self.error_label)

        # Sign In action
        self.login_button = QPushButton("Sign In")
        self.login_button.setProperty("variant", "primary")
        self.login_button.setMinimumHeight(40)
        self.login_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.login_button.clicked.connect(self._attempt_login)
        card_layout.addWidget(self.login_button)

        # First-run default admin notice (only visible while default password is active)
        self.default_hint_box = QFrame()
        self.default_hint_box.setStyleSheet(
            f"background-color: {Colors.BG_INPUT}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 7px;"
        )
        hint_layout = QVBoxLayout(self.default_hint_box)
        hint_layout.setContentsMargins(12, 10, 12, 10)
        hint_layout.setSpacing(2)
        hint_title = QLabel("Security Notice")
        hint_title.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {Colors.WARNING_AMBER};"
        )
        hint_body = QLabel(
            "Default administrator credentials are active on this legacy database. "
            "Sign in with the 'admin' account to set a personal password."
        )
        hint_body.setWordWrap(True)
        hint_body.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_SECONDARY};")
        hint_layout.addWidget(hint_title)
        hint_layout.addWidget(hint_body)
        card_layout.addWidget(self.default_hint_box)

        footer = QLabel("Local SQLite Storage • Offline Mode Ready")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_MUTED};")
        card_layout.addWidget(footer)

        root.addWidget(card)

        return_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Return), self)
        return_shortcut.activated.connect(self._attempt_login)

    def refresh_state(self) -> None:
        """Reset inputs and check if initial default credentials notice should display."""
        self.password_input.clear()
        self.error_label.setVisible(False)
        self.default_hint_box.setVisible(self._auth_service.is_default_admin_credentials_active())
        self.username_input.setFocus()

    def _focus_password(self) -> None:
        self.password_input.setFocus()

    def _toggle_password_visibility(self) -> None:
        self._password_visible = not self._password_visible
        mode = QLineEdit.EchoMode.Normal if self._password_visible else QLineEdit.EchoMode.Password
        self.password_input.setEchoMode(mode)
        icon_name = "eye_off" if self._password_visible else "eye"
        self.toggle_pw_btn.setIcon(get_icon(icon_name, color=Colors.TEXT_SECONDARY, size=16))

    def _attempt_login(self) -> None:
        username = self.username_input.text().strip()
        password = self.password_input.text()
        if not username or not password:
            self._show_error("Please enter both your username and password.")
            return

        user: AuthenticatedUser | None = self._auth_service.authenticate(username, password)
        if user is None:
            self._show_error("Invalid username or password, or account is inactive.")
            self.password_input.clear()
            self.password_input.setFocus()
            return

        self.error_label.setVisible(False)
        self.login_succeeded.emit(user)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)


class FirstRunSetupView(QWidget):
    """Centered initial setup screen creating the first store Administrator securely."""

    setup_completed = Signal(object)

    def __init__(
        self, user_service: UserService, shop_name: str = "VapeVault Retail"
    ) -> None:
        super().__init__()
        self._user_service = user_service
        self._shop_name = shop_name
        self._password_visible = False
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 32, 32, 32)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("LoginCard")
        card.setFixedWidth(440)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(32, 28, 32, 26)
        cl.setSpacing(12)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(12)
        logo_box = QFrame()
        logo_box.setFixedSize(42, 42)
        logo_box.setStyleSheet(
            f"background-color: {Colors.PRIMARY}; "
            f"border: 1px solid {Colors.BORDER_STRONG}; border-radius: 9px;"
        )
        ll = QVBoxLayout(logo_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        li = QLabel()
        li.setPixmap(get_pixmap("vault", color=Colors.ACCENT_SAGE, size=20))
        ll.addWidget(li)
        brand_row.addWidget(logo_box)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t_lbl = QLabel("Welcome to VapeVault")
        t_lbl.setStyleSheet(f"font-size: 19px; font-weight: 700; color: {Colors.TEXT_MAIN};")
        s_lbl = QLabel(f"{self._shop_name} • First-Run Administrator Setup")
        s_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        title_col.addWidget(t_lbl)
        title_col.addWidget(s_lbl)
        brand_row.addLayout(title_col)
        brand_row.addStretch(1)
        cl.addLayout(brand_row)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {Colors.BORDER_SUBTLE};")
        cl.addWidget(divider)

        intro = QLabel(
            "Create your store Administrator account to initialize this workstation. "
            "Choose a strong personal password (at least 8 characters with letters and numbers/symbols)."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(intro)

        u_lbl = QLabel("Administrator Username *")
        u_lbl.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(u_lbl)
        self.username_input = QLineEdit("admin")
        self.username_input.setPlaceholderText("e.g. admin or owner")
        self.username_input.setMinimumHeight(36)
        cl.addWidget(self.username_input)

        n_lbl = QLabel("Full Name *")
        n_lbl.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(n_lbl)
        self.full_name_input = QLineEdit("Store Administrator")
        self.full_name_input.setPlaceholderText("Store owner or administrator name")
        self.full_name_input.setMinimumHeight(36)
        cl.addWidget(self.full_name_input)

        p_lbl = QLabel("Personal Password *")
        p_lbl.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(p_lbl)
        pass_row = QHBoxLayout()
        pass_row.setSpacing(6)
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Min 8 chars, letter + number/symbol")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setMinimumHeight(36)
        pass_row.addWidget(self.password_input, stretch=1)

        self.toggle_pw_btn = QPushButton()
        self.toggle_pw_btn.setProperty("variant", "secondary")
        self.toggle_pw_btn.setFixedSize(36, 36)
        self.toggle_pw_btn.setToolTip("Show or hide passwords")
        self.toggle_pw_btn.setIcon(get_icon("eye", color=Colors.TEXT_SECONDARY, size=16))
        self.toggle_pw_btn.clicked.connect(self._toggle_password_visibility)
        pass_row.addWidget(self.toggle_pw_btn)
        cl.addLayout(pass_row)

        c_lbl = QLabel("Confirm Password *")
        c_lbl.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(c_lbl)
        self.confirm_password_input = QLineEdit()
        self.confirm_password_input.setPlaceholderText("Re-enter personal password")
        self.confirm_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_password_input.setMinimumHeight(36)
        self.confirm_password_input.returnPressed.connect(self._on_submit)
        cl.addWidget(self.confirm_password_input)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        self.error_label.setStyleSheet(
            f"background-color: {Colors.BADGE_RED_BG}; color: {Colors.CRITICAL_RED}; "
            f"border: 1px solid #52302E; border-radius: 6px; padding: 8px 10px; font-size: 12px;"
        )
        cl.addWidget(self.error_label)

        self.create_btn = QPushButton("Create Administrator && Launch VapeVault")
        self.create_btn.setProperty("variant", "primary")
        self.create_btn.setMinimumHeight(40)
        self.create_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.create_btn.clicked.connect(self._on_submit)
        cl.addWidget(self.create_btn)

        footer = QLabel("Zeploy Tech • Data stored locally under %LOCALAPPDATA%\\VapeVault")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet(f"font-size: 11px; color: {Colors.TEXT_MUTED};")
        cl.addWidget(footer)

        root.addWidget(card)

    def _toggle_password_visibility(self) -> None:
        self._password_visible = not self._password_visible
        mode = QLineEdit.EchoMode.Normal if self._password_visible else QLineEdit.EchoMode.Password
        self.password_input.setEchoMode(mode)
        self.confirm_password_input.setEchoMode(mode)
        icon_name = "eye_off" if self._password_visible else "eye"
        self.toggle_pw_btn.setIcon(get_icon(icon_name, color=Colors.TEXT_SECONDARY, size=16))

    def _on_submit(self) -> None:
        pw = self.password_input.text()
        if pw != self.confirm_password_input.text():
            self.error_label.setText("Password and confirmation do not match.")
            self.error_label.setVisible(True)
            return
        try:
            admin = self._user_service.complete_initial_setup(
                InitialAdminSetupInput(
                    username=self.username_input.text(),
                    full_name=self.full_name_input.text(),
                    password=pw,
                )
            )
        except ServiceError as exc:
            self.error_label.setText(str(exc))
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        self.password_input.clear()
        self.confirm_password_input.clear()
        self.setup_completed.emit(admin)
