"""Consistent card, KPI metric, empty-state, and placeholder widgets."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ui.assets.icons import get_pixmap
from ui.styles.theme import Colors


class Card(QFrame):
    """Standard flat surface card with subtle 1px border and consistent padding."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)


class KpiCard(Card):
    """Compact executive KPI card displaying label, metric value, icon, and subtext."""

    def __init__(
        self,
        title: str,
        icon_name: str,
        accent_color: str = Colors.ACCENT_SAGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._accent_color = accent_color

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.title_label = QLabel(title)
        self.title_label.setProperty("kpiLabel", True)
        top_row.addWidget(self.title_label)
        top_row.addStretch(1)

        self.icon_badge = QFrame()
        self.icon_badge.setFixedSize(28, 28)
        self.icon_badge.setStyleSheet(
            f"background-color: {Colors.BG_INPUT}; "
            f"border: 1px solid {Colors.BORDER_SUBTLE}; border-radius: 6px;"
        )
        badge_layout = QVBoxLayout(self.icon_badge)
        badge_layout.setContentsMargins(0, 0, 0, 0)
        badge_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_label = QLabel()
        self.icon_label.setPixmap(get_pixmap(icon_name, color=accent_color, size=15))
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge_layout.addWidget(self.icon_label)

        top_row.addWidget(self.icon_badge)
        layout.addLayout(top_row)

        self.value_label = QLabel("0")
        self.value_label.setProperty("kpiValue", True)
        layout.addWidget(self.value_label)

        self.hint_label = QLabel("")
        self.hint_label.setProperty("kpiHint", True)
        layout.addWidget(self.hint_label)

    def set_value(self, value_text: str, hint_text: str = "", alert: bool = False) -> None:
        self.value_label.setText(value_text)
        if alert:
            self.value_label.setStyleSheet(
                f"font-size: 22px; font-weight: 700; color: {Colors.WARNING_AMBER};"
            )
        else:
            self.value_label.setStyleSheet(
                f"font-size: 22px; font-weight: 700; color: {Colors.TEXT_MAIN};"
            )
        self.hint_label.setText(hint_text)
        self.hint_label.setVisible(bool(hint_text))


class EmptyStateWidget(QWidget):
    """Clean empty-state panel shown when a table or chart has no database records yet."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        message: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 28, 24, 28)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(get_pixmap(icon_name, color=Colors.TEXT_MUTED, size=26))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon_lbl)

        title_lbl = QLabel(title)
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: 600; color: {Colors.TEXT_MAIN};"
        )
        layout.addWidget(title_lbl)

        msg_lbl = QLabel(message)
        msg_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        msg_lbl.setWordWrap(True)
        msg_lbl.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        layout.addWidget(msg_lbl)


class MilestonePlaceholderView(QWidget):
    """Honest module placeholder for sections scheduled in upcoming milestones."""

    def __init__(
        self,
        module_name: str,
        milestone_label: str,
        description: str,
        icon_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = Card()
        card.setFixedWidth(480)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 32, 32, 32)
        card_layout.setSpacing(12)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_box = QFrame()
        icon_box.setFixedSize(44, 44)
        icon_box.setStyleSheet(
            f"background-color: {Colors.BG_INPUT}; "
            f"border: 1px solid {Colors.BORDER_STRONG}; border-radius: 10px;"
        )
        ib_layout = QVBoxLayout(icon_box)
        ib_layout.setContentsMargins(0, 0, 0, 0)
        ib_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl = QLabel()
        icon_lbl.setPixmap(get_pixmap(icon_name, color=Colors.ACCENT_SAGE, size=20))
        ib_layout.addWidget(icon_lbl)
        card_layout.addWidget(icon_box, alignment=Qt.AlignmentFlag.AlignCenter)

        badge = QLabel(milestone_label)
        badge.setProperty("badge", "neutral")
        card_layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignCenter)

        title_lbl = QLabel(module_name)
        title_lbl.setStyleSheet(
            f"font-size: 17px; font-weight: 600; color: {Colors.TEXT_MAIN};"
        )
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(title_lbl)

        desc_lbl = QLabel(description)
        desc_lbl.setWordWrap(True)
        desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc_lbl.setStyleSheet(f"font-size: 13px; color: {Colors.TEXT_SECONDARY};")
        card_layout.addWidget(desc_lbl)

        outer.addWidget(card)
