"""Shared modal helpers, confirmation prompts, and feedback banners."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from ui.styles.theme import Colors


class FeedbackBanner(QFrame):
    """Subtle inline notification banner for success or validation errors."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setVisible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        self._label = QLabel("")
        self._label.setWordWrap(True)
        layout.addWidget(self._label, stretch=1)

        close_btn = QPushButton("Dismiss")
        close_btn.setProperty("variant", "ghost")
        close_btn.clicked.connect(self.hide)
        layout.addWidget(close_btn)

        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self.hide)

    def show_success(self, message: str, auto_hide_ms: int = 4000) -> None:
        self.setStyleSheet(
            f"background-color: {Colors.BADGE_SAGE_BG}; border: 1px solid #2A4D3D; border-radius: 7px;"
        )
        self._label.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {Colors.ACCENT_SAGE};")
        self._label.setText(message)
        self.setVisible(True)
        if auto_hide_ms > 0:
            self._auto_timer.start(auto_hide_ms)

    def show_error(self, message: str) -> None:
        self._auto_timer.stop()
        self.setStyleSheet(
            f"background-color: {Colors.BADGE_RED_BG}; border: 1px solid #52302E; border-radius: 7px;"
        )
        self._label.setStyleSheet(f"font-size: 12px; font-weight: 500; color: {Colors.CRITICAL_RED};")
        self._label.setText(message)
        self.setVisible(True)


def make_badge(text: str, tone: str) -> QLabel:
    """Create a centered flat status pill badge (sage, amber, red, neutral)."""
    badge = QLabel(text)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    badge.setProperty("badge", tone)
    return badge


def confirm_action(parent: QWidget, title: str, message: str, confirm_label: str = "Confirm") -> bool:
    """Display a styled confirmation dialog and return True if confirmed."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(message)
    box.setIcon(QMessageBox.Icon.Question)
    yes_btn = box.addButton(confirm_label, QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(yes_btn)
    box.exec()
    return box.clickedButton() is yes_btn
