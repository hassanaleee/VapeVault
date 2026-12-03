"""Settings screen featuring offline SQLite WAL Database Backup & Restore."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from services.auth_service import AuthenticatedUser
from services.backup_service import (
    BackupInfo,
    BackupService,
    BackupValidationResult,
    RestoreResult,
    default_backup_filename,
)
from services.exceptions import PermissionDeniedError, ServiceError
from ui.assets.icons import get_icon
from ui.components.cards import Card, EmptyStateWidget, KpiCard
from ui.components.dialogs import FeedbackBanner, confirm_action, make_badge
from ui.styles.theme import Colors
from utils.formatters import format_datetime_short, format_number


def _format_file_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    kb = num_bytes / 1024.0
    if kb < 1024.0:
        return f"{kb:.1f} KB"
    mb = kb / 1024.0
    return f"{mb:.2f} MB"


class SettingsView(QWidget):
    """Settings workspace focused on safe local SQLite WAL Backup & Restore."""

    database_restored = Signal()

    def __init__(
        self,
        *,
        backup_service: BackupService,
        current_user: AuthenticatedUser,
        db_path_display: str = "",
    ) -> None:
        super().__init__()
        self._backup_service = backup_service
        self._user = current_user
        self._db_path_display = db_path_display or "Local SQLite Database"
        self._history: list[BackupInfo] = []

        self._build_ui()
        self.refresh_data()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(14)

        self.banner = FeedbackBanner()
        root.addWidget(self.banner)

        # Row 1: 3 Status KPI Cards
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(14)

        self.kpi_last_backup = KpiCard(
            "Last Successful Backup", "history", Colors.ACCENT_SAGE
        )
        self.kpi_storage_mode = KpiCard(
            "Database Mode & Integrity", "database", Colors.ACCENT_SAGE
        )
        self.kpi_backup_count = KpiCard(
            "Recorded Backups", "shield_check", Colors.ACCENT_SAGE
        )

        kpi_grid.addWidget(self.kpi_last_backup, 0, 0)
        kpi_grid.addWidget(self.kpi_storage_mode, 0, 1)
        kpi_grid.addWidget(self.kpi_backup_count, 0, 2)
        root.addLayout(kpi_grid)

        # Row 2: Two Action Cards (Create Backup & Restore Backup)
        actions_row = QHBoxLayout()
        actions_row.setSpacing(14)

        can_backup = self._user.has_permission("can_backup_restore")

        # Manual Backup Card
        backup_card = Card()
        bc_l = QVBoxLayout(backup_card)
        bc_l.setContentsMargins(18, 16, 18, 16)
        bc_l.setSpacing(10)

        bc_title = QLabel("Manual Database Backup")
        bc_title.setProperty("cardTitle", True)
        bc_sub = QLabel(
            "Creates a complete, transaction-consistent SQLite snapshot (WAL-safe) at your "
            "chosen local destination without interrupting shop operations."
        )
        bc_sub.setWordWrap(True)
        bc_sub.setProperty("cardSubtitle", True)
        bc_l.addWidget(bc_title)
        bc_l.addWidget(bc_sub)

        self.last_backup_path_label = QLabel("No verified backup recorded yet.")
        self.last_backup_path_label.setWordWrap(True)
        self.last_backup_path_label.setStyleSheet(
            f"font-size: 11px; color: {Colors.TEXT_SECONDARY}; "
            f"background-color: {Colors.BG_INPUT}; border: 1px solid {Colors.BORDER_SUBTLE}; "
            f"border-radius: 6px; padding: 8px 10px;"
        )
        bc_l.addWidget(self.last_backup_path_label)
        bc_l.addStretch(1)

        bc_btn_row = QHBoxLayout()
        bc_btn_row.addStretch(1)
        self.backup_btn = QPushButton(" Create Backup...")
        self.backup_btn.setProperty("variant", "primary")
        self.backup_btn.setIcon(get_icon("download", color=Colors.TEXT_MAIN, size=15))
        self.backup_btn.setEnabled(can_backup)
        self.backup_btn.clicked.connect(self._on_create_backup_clicked)
        bc_btn_row.addWidget(self.backup_btn)
        bc_l.addLayout(bc_btn_row)

        # Restore Backup Card
        restore_card = Card()
        rc_l = QVBoxLayout(restore_card)
        rc_l.setContentsMargins(18, 16, 18, 16)
        rc_l.setSpacing(10)

        rc_title = QLabel("Restore Database from Backup")
        rc_title.setProperty("cardTitle", True)
        rc_sub = QLabel(
            "Validates SQLite integrity, foreign keys, required tables, and schema version "
            "before creating an automatic safety backup and safely replacing the active database."
        )
        rc_sub.setWordWrap(True)
        rc_sub.setProperty("cardSubtitle", True)
        rc_l.addWidget(rc_title)
        rc_l.addWidget(rc_sub)

        safety_note = QLabel(
            "An automatic safety backup is always created before any database replacement."
        )
        safety_note.setWordWrap(True)
        safety_note.setStyleSheet(
            f"font-size: 11px; color: {Colors.WARNING_AMBER}; "
            f"background-color: {Colors.BADGE_AMBER_BG}; border: 1px solid #4A3A1E; "
            f"border-radius: 6px; padding: 8px 10px;"
        )
        rc_l.addWidget(safety_note)
        rc_l.addStretch(1)

        rc_btn_row = QHBoxLayout()
        rc_btn_row.addStretch(1)
        self.restore_btn = QPushButton(" Restore Backup...")
        self.restore_btn.setProperty("variant", "secondary")
        self.restore_btn.setIcon(get_icon("upload", color=Colors.TEXT_MAIN, size=15))
        self.restore_btn.setEnabled(can_backup)
        self.restore_btn.clicked.connect(self._on_restore_backup_clicked)
        rc_btn_row.addWidget(self.restore_btn)
        rc_l.addLayout(rc_btn_row)

        actions_row.addWidget(backup_card, stretch=1)
        actions_row.addWidget(restore_card, stretch=1)
        root.addLayout(actions_row)

        # Row 3: Backup History Table
        hist_card = Card()
        hc_l = QVBoxLayout(hist_card)
        hc_l.setContentsMargins(16, 14, 16, 14)
        hc_l.setSpacing(10)

        hist_hdr = QHBoxLayout()
        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(2)
        h_title = QLabel("Backup History")
        h_title.setProperty("cardTitle", True)
        h_sub = QLabel("Verified VapeVault manual backups and pre-restore safety snapshots")
        h_sub.setProperty("cardSubtitle", True)
        hdr_text.addWidget(h_title)
        hdr_text.addWidget(h_sub)
        hist_hdr.addLayout(hdr_text)
        hist_hdr.addStretch(1)

        self.refresh_btn = QPushButton(" Refresh")
        self.refresh_btn.setProperty("variant", "secondary")
        self.refresh_btn.setIcon(get_icon("refresh", color=Colors.TEXT_MAIN, size=14))
        self.refresh_btn.clicked.connect(self.refresh_data)
        hist_hdr.addWidget(self.refresh_btn)
        hc_l.addLayout(hist_hdr)

        stack_host = QWidget()
        self.history_stack = QStackedLayout(stack_host)
        self.history_stack.setContentsMargins(0, 0, 0, 0)

        self.history_table = QTableWidget(0, 6)
        self.history_table.setHorizontalHeaderLabels(
            ["Filename", "Type", "Created Date & Time", "File Size", "Status", "Location"]
        )
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.verticalHeader().setDefaultSectionSize(40)
        self.history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.setShowGrid(False)
        hdr = self.history_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.history_table.setColumnWidth(1, 130)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.history_table.setColumnWidth(3, 100)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.history_table.setColumnWidth(4, 130)

        self.empty_state = EmptyStateWidget(
            icon_name="database",
            title="No backups created yet",
            message="Use 'Create Backup...' above to save a verified offline snapshot of your VapeVault database.",
        )

        self.history_stack.addWidget(self.history_table)
        self.history_stack.addWidget(self.empty_state)
        hc_l.addWidget(stack_host, stretch=1)

        root.addWidget(hist_card, stretch=1)

    def refresh_data(self) -> None:
        wal = self._backup_service.verify_wal_mode()
        jm_upper = wal["journal_mode"].upper() or "SQLITE"
        fk_text = "FK Integrity ON" if wal["foreign_keys"] else "FK Check Off"
        self.kpi_storage_mode.set_value(
            f"SQLite ({jm_upper})",
            f"{fk_text} • Integrity: {wal['integrity'].upper()}",
        )

        if not self._user.has_permission("can_backup_restore"):
            self.kpi_last_backup.set_value("Restricted", "Administrator permission required", alert=True)
            self.kpi_backup_count.set_value("0", "Backup & Restore disabled for this account")
            self.last_backup_path_label.setText(
                "Backup and restore actions require the 'can_backup_restore' permission."
            )
            self.history_stack.setCurrentWidget(self.empty_state)
            return

        try:
            self._history = self._backup_service.list_backup_history(self._user, limit=100)
            last_ok = self._backup_service.get_last_successful_backup(self._user)
        except PermissionDeniedError as exc:
            self.banner.show_error(str(exc))
            return

        if last_ok is None:
            self.kpi_last_backup.set_value("None", "No manual backup recorded yet", alert=True)
            self.last_backup_path_label.setText(
                f"Active DB: {self._db_path_display}\nNo completed manual backup on record."
            )
        else:
            self.kpi_last_backup.set_value(
                format_datetime_short(last_ok.created_at),
                f"{last_ok.filename} ({_format_file_size(last_ok.file_size_bytes)})",
                alert=not last_ok.exists_on_disk,
            )
            self.last_backup_path_label.setText(
                f"Last backup file ({last_ok.status_label}): {last_ok.file_path}"
            )

        verified_count = sum(1 for h in self._history if h.exists_on_disk)
        self.kpi_backup_count.set_value(
            format_number(len(self._history)),
            f"{verified_count} verified file(s) available on disk",
        )

        if not self._history:
            self.history_stack.setCurrentWidget(self.empty_state)
            return

        self.history_stack.setCurrentWidget(self.history_table)
        self.history_table.setRowCount(len(self._history))
        for idx, rec in enumerate(self._history):
            self.history_table.setItem(idx, 0, QTableWidgetItem(rec.filename))
            type_label = (
                "Safety Snapshot"
                if rec.backup_type == "safety_snapshot"
                else rec.backup_type.capitalize()
            )
            self.history_table.setItem(idx, 1, QTableWidgetItem(type_label))
            self.history_table.setItem(
                idx, 2, QTableWidgetItem(format_datetime_short(rec.created_at))
            )
            size_item = QTableWidgetItem(_format_file_size(rec.file_size_bytes))
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.history_table.setItem(idx, 3, size_item)

            if rec.status == "failed" or "Invalid" in rec.status_label:
                tone = "red"
            elif rec.status == "safety_snapshot":
                tone = "amber" if rec.exists_on_disk else "red"
            elif not rec.exists_on_disk:
                tone = "neutral"
            else:
                tone = "sage"

            self.history_table.setCellWidget(idx, 4, make_badge(rec.status_label, tone))
            loc_item = QTableWidgetItem(rec.file_path)
            loc_item.setToolTip(rec.file_path)
            self.history_table.setItem(idx, 5, loc_item)

    def _choose_backup_save_path(self) -> str:
        default_dir = self._backup_service.default_backup_dir()
        suggested = str(default_dir / default_backup_filename())
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save VapeVault Database Backup",
            suggested,
            "SQLite Backup Files (*.db);;All Files (*.*)",
        )
        return chosen

    def _choose_restore_file_path(self) -> str:
        default_dir = str(self._backup_service.default_backup_dir())
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select VapeVault Backup File to Restore",
            default_dir,
            "SQLite Backup Files (*.db);;All Files (*.*)",
        )
        return chosen

    def _on_create_backup_clicked(self) -> None:
        chosen = self._choose_backup_save_path()
        if not chosen:
            return
        self.create_backup_to_path(Path(chosen))

    def create_backup_to_path(self, destination_path: Path | str) -> BackupInfo | None:
        try:
            info = self._backup_service.create_backup(
                self._user, destination_path=destination_path
            )
            self.banner.show_success(
                f"Backup saved successfully ({_format_file_size(info.file_size_bytes)}): {info.file_path}",
                auto_hide_ms=0,
            )
            self.refresh_data()
            return info
        except ServiceError as exc:
            self.banner.show_error(f"Backup failed: {exc}")
            self.refresh_data()
            return None

    def _on_restore_backup_clicked(self) -> None:
        chosen = self._choose_restore_file_path()
        if not chosen:
            return
        self.validate_and_restore_from_path(Path(chosen))

    def validate_and_restore_from_path(
        self, backup_path: Path | str, *, skip_prompt: bool = False
    ) -> RestoreResult | None:
        try:
            check: BackupValidationResult = self._backup_service.validate_backup_file(backup_path)
        except ServiceError as exc:
            self.banner.show_error(f"Cannot restore backup: {exc}")
            return None

        if not skip_prompt:
            counts_summary = (
                f"Products: {check.table_counts.get('products', 0)} | "
                f"Suppliers: {check.table_counts.get('suppliers', 0)} | "
                f"Purchases: {check.table_counts.get('purchases', 0)} | "
                f"Sales: {check.table_counts.get('sales', 0)} | "
                f"Expenses: {check.table_counts.get('expenses', 0)}"
            )
            confirmed = confirm_action(
                self,
                "Confirm Database Restore",
                (
                    f"Restoring from '{check.file_path.name}' (Schema v{check.schema_version}) will "
                    f"replace the current VapeVault application database.\n\n"
                    f"Backup contents: {counts_summary}\n\n"
                    f"An automatic safety backup of your current database will be created before "
                    f"replacement. Continue?"
                ),
                confirm_label="Restore Database",
            )
            if not confirmed:
                return None

        try:
            result = self._backup_service.restore_backup(
                self._user, backup_path, confirm=True
            )
            self.banner.show_success(
                f"Database restored from '{result.restored_from.name}'. "
                f"Safety backup preserved at: {result.safety_backup.file_path}",
                auto_hide_ms=0,
            )
            self.refresh_data()
            self.database_restored.emit()
            return result
        except ServiceError as exc:
            self.banner.show_error(f"Restore failed: {exc}")
            self.refresh_data()
            return None
