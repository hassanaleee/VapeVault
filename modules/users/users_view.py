"""Users & Permissions administration desktop screen."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.users.user_dialogs import (
    ResetPasswordDialog,
    UserDetailDialog,
    UserFormDialog,
)
from services.auth_service import AuthenticatedUser
from services.exceptions import ServiceError
from services.user_service import ROLE_LABELS, VALID_ROLES, UserService, UserSummary
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget, KpiCard
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_datetime_short, format_number


class UsersView(QWidget):
    """Administrator user directory, role/permission editor, and account status controls."""

    data_changed = Signal()
    current_user_updated = Signal()

    def __init__(
        self,
        *,
        user_service: UserService,
        current_user: AuthenticatedUser,
    ) -> None:
        super().__init__()
        self._service = user_service
        self._user = current_user
        self._users: list[UserSummary] = []

        self._build_ui()
        self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 24)
        root.setSpacing(12)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        # Row 1: Summary KPI strip
        kpis = QGridLayout()
        kpis.setSpacing(12)
        self.kpi_total = KpiCard("Total Staff Accounts", "users", Colors.ACCENT_SAGE)
        self.kpi_active = KpiCard("Active Accounts", "shield_check", Colors.ACCENT_SAGE)
        self.kpi_admins = KpiCard("Active Administrators", "vault", Colors.ACCENT_SAGE)
        self.kpi_staff = KpiCard("Managers & Cashiers", "suppliers", Colors.ACCENT_SAGE)
        kpis.addWidget(self.kpi_total, 0, 0)
        kpis.addWidget(self.kpi_active, 0, 1)
        kpis.addWidget(self.kpi_admins, 0, 2)
        kpis.addWidget(self.kpi_staff, 0, 3)
        root.addLayout(kpis)

        # Row 2: Search, Role/Status filters, Add User
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search users by username or display name...")
        self.search_input.setMinimumWidth(230)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            get_icon("search", color=Colors.TEXT_MUTED, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self.refresh_data)
        toolbar.addWidget(self.search_input, stretch=1)

        self.role_filter = QComboBox()
        self.role_filter.addItem("All Roles", "all")
        for r_key in VALID_ROLES:
            self.role_filter.addItem(ROLE_LABELS[r_key], r_key)
        self.role_filter.currentIndexChanged.connect(self.refresh_data)
        toolbar.addWidget(self.role_filter)

        self.status_filter = QComboBox()
        self.status_filter.addItem("All Accounts", "all")
        self.status_filter.addItem("Active Only", "active")
        self.status_filter.addItem("Inactive Only", "inactive")
        self.status_filter.currentIndexChanged.connect(self.refresh_data)
        toolbar.addWidget(self.status_filter)

        self.add_btn = QPushButton(" Add User")
        self.add_btn.setProperty("variant", "primary")
        self.add_btn.setIcon(get_icon("plus", color=Colors.TEXT_MAIN, size=15))
        self.add_btn.setEnabled(self._user.has_permission("can_manage_users"))
        self.add_btn.clicked.connect(self._open_add_dialog)
        toolbar.addWidget(self.add_btn)

        root.addLayout(toolbar)

        # Row 3: Users Table Card
        card = Card()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 14, 14, 12)
        cl.setSpacing(10)

        stack_host = QWidget()
        self.stack = QStackedLayout(stack_host)
        self.stack.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            [
                "Username",
                "Display Name",
                "Role",
                "Created",
                "Last Login",
                "Status",
                "Actions",
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.doubleClicked.connect(self._on_row_double_clicked)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(6, 285)

        self.empty_state = EmptyStateWidget(
            icon_name="users",
            title="No matching user accounts",
            message="Adjust your search or role filter, or add a new staff user.",
        )

        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        cl.addWidget(stack_host, stretch=1)

        self.footer_label = QLabel("0 user account(s)")
        self.footer_label.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        cl.addWidget(self.footer_label)

        root.addWidget(card, stretch=1)

    def set_search_filter(self, query: str) -> None:
        if self.search_input.text() != query:
            self.search_input.setText(query)

    def refresh_data(self) -> None:
        if not self._user.has_permission("can_manage_users"):
            self.stack.setCurrentWidget(self.empty_state)
            self.footer_label.setText("User administration permission required.")
            return

        try:
            all_users = self._service.list_users(self._user)
            self._users = self._service.list_users(
                self._user,
                search=self.search_input.text(),
                role_filter=str(self.role_filter.currentData() or "all"),
                status_filter=str(self.status_filter.currentData() or "all"),
            )
        except ServiceError as exc:
            self.banner.show_error(str(exc))
            return

        active_all = [u for u in all_users if u.is_active]
        admin_cnt = sum(1 for u in active_all if u.role == "admin")
        staff_cnt = sum(1 for u in active_all if u.role in ("manager", "cashier"))
        self.kpi_total.set_value(format_number(len(all_users)), "Total staff accounts")
        self.kpi_active.set_value(format_number(len(active_all)), "Enabled login accounts")
        self.kpi_admins.set_value(format_number(admin_cnt), "Full administrative access")
        self.kpi_staff.set_value(format_number(staff_cnt), "Active operational accounts")

        self.footer_label.setText(f"Showing {format_number(len(self._users))} of {len(all_users)} account(s)")

        if not self._users:
            self.stack.setCurrentWidget(self.empty_state)
            return

        self.stack.setCurrentWidget(self.table)
        self.table.setRowCount(len(self._users))
        can_manage = self._user.has_permission("can_manage_users")

        for idx, u in enumerate(self._users):
            uname_txt = f"{u.username} (Reset Due)" if u.must_change_password else u.username
            self.table.setItem(idx, 0, QTableWidgetItem(uname_txt))
            self.table.setItem(idx, 1, QTableWidgetItem(u.full_name))
            self.table.setCellWidget(
                idx,
                2,
                make_badge(
                    u.role_label,
                    "sage" if u.role == "admin" else ("amber" if u.role == "manager" else "neutral"),
                ),
            )
            self.table.setItem(idx, 3, QTableWidgetItem(format_datetime_short(u.created_at)))
            self.table.setItem(
                idx,
                4,
                QTableWidgetItem(
                    format_datetime_short(u.last_login_at) if u.last_login_at else "Never"
                ),
            )
            self.table.setCellWidget(
                idx,
                5,
                make_badge("Active" if u.is_active else "Inactive", "sage" if u.is_active else "red"),
            )

            act_w = QWidget()
            al = QHBoxLayout(act_w)
            al.setContentsMargins(4, 2, 4, 2)
            al.setSpacing(4)

            view_btn = QPushButton("View")
            view_btn.setProperty("tableAction", True)
            view_btn.clicked.connect(lambda _c=False, usr=u: self._open_detail(usr))
            al.addWidget(view_btn)

            edit_btn = QPushButton("Edit")
            edit_btn.setProperty("tableAction", True)
            edit_btn.setEnabled(can_manage)
            edit_btn.clicked.connect(lambda _c=False, usr=u: self._open_edit_dialog(usr))
            al.addWidget(edit_btn)

            reset_btn = QPushButton("Reset PW")
            reset_btn.setProperty("tableAction", True)
            reset_btn.setEnabled(can_manage)
            reset_btn.clicked.connect(lambda _c=False, usr=u: self._open_reset_pw_dialog(usr))
            al.addWidget(reset_btn)

            toggle_btn = QPushButton("Deactivate" if u.is_active else "Activate")
            toggle_btn.setProperty("tableAction", True)
            toggle_btn.setEnabled(can_manage)
            toggle_btn.clicked.connect(lambda _c=False, usr=u: self._toggle_active(usr))
            al.addWidget(toggle_btn)

            self.table.setCellWidget(idx, 6, act_w)

    def _on_row_double_clicked(self, index) -> None:
        row = index.row()
        if 0 <= row < len(self._users):
            self._open_detail(self._users[row])

    def _open_detail(self, user: UserSummary) -> None:
        dlg = UserDetailDialog(user, parent=self)
        dlg.exec()

    def _open_add_dialog(self) -> None:
        dlg = UserFormDialog(parent=self)
        while dlg.exec() == UserFormDialog.DialogCode.Accepted:
            try:
                created = self._service.create_user(self._user, dlg.to_create_input())
                self.banner.show_success(
                    f"User '{created.username}' ({created.role_label}) created."
                )
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_edit_dialog(self, user: UserSummary) -> None:
        dlg = UserFormDialog(user=user, parent=self)
        while dlg.exec() == UserFormDialog.DialogCode.Accepted:
            upd = dlg.to_update_input()
            if upd.role != user.role:
                if not confirm_action(
                    dlg,
                    "Confirm Role Change",
                    f"Change role for '{user.username}' from '{user.role_label}' to '{ROLE_LABELS.get(upd.role, upd.role)}'?",
                    confirm_label="Change Role",
                ):
                    continue
            try:
                updated = self._service.update_user(self._user, user.id, upd)
                self.banner.show_success(
                    f"Updated account '{updated.username}' ({updated.role_label})."
                )
                self.refresh_data()
                self.data_changed.emit()
                if updated.id == self._user.id:
                    self.current_user_updated.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _open_reset_pw_dialog(self, user: UserSummary) -> None:
        dlg = ResetPasswordDialog(user, parent=self)
        while dlg.exec() == ResetPasswordDialog.DialogCode.Accepted:
            if not confirm_action(
                dlg,
                "Confirm Password Reset",
                f"Reset password for '{user.username}'? They will be required to choose a new password on next login.",
                confirm_label="Reset Password",
            ):
                continue
            try:
                self._service.reset_user_password(self._user, user.id, dlg.new_password())
                self.banner.show_success(
                    f"Password reset for '{user.username}'. New password setup required on next login."
                )
                self.refresh_data()
                self.data_changed.emit()
                return
            except ServiceError as exc:
                dlg.error_banner.show_error(str(exc))

    def _toggle_active(self, user: UserSummary) -> None:
        target = not user.is_active
        verb = "Activate" if target else "Deactivate"
        msg = (
            f"Activate account '{user.username}' so they can sign in again?"
            if target
            else f"Deactivate account '{user.username}'? They will no longer be able to log in or perform operations."
        )
        if not confirm_action(self, f"{verb} User Account", msg, confirm_label=verb):
            return
        try:
            self._service.set_user_active(self._user, user.id, target)
            self.banner.show_success(
                f"User '{user.username}' {'activated' if target else 'deactivated'}."
            )
            self.refresh_data()
            self.data_changed.emit()
        except ServiceError as exc:
            self.banner.show_error(str(exc))
