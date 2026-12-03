"""VapeVault design tokens and flat dark-forest commercial stylesheet.

Strict design constraints:
- No gradients, no neon colors, no glowing borders, no decorative clutter.
- Consistent spacing, subtle 1px borders, rounded cards/tables, crisp typography.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


class Colors:
    BG_MAIN = "#111815"
    BG_SIDEBAR = "#17231D"
    BG_SURFACE = "#1D2923"
    BG_SURFACE_ALT = "#18231E"
    BG_INPUT = "#141D19"
    BG_HOVER = "#23332B"
    BG_ROW_ALT = "#1A2620"

    PRIMARY = "#254C40"
    PRIMARY_HOVER = "#2D5C4E"
    PRIMARY_PRESSED = "#1E3F35"

    ACCENT_SAGE = "#65B891"
    WARNING_AMBER = "#D8B46B"
    CRITICAL_RED = "#CB7770"

    TEXT_MAIN = "#F1F5F2"
    TEXT_SECONDARY = "#9CAFA5"
    TEXT_MUTED = "#6E8277"

    BORDER_SUBTLE = "#26352E"
    BORDER_STRONG = "#32473D"

    BADGE_SAGE_BG = "#1B3328"
    BADGE_AMBER_BG = "#332A19"
    BADGE_RED_BG = "#34201F"
    BADGE_NEUTRAL_BG = "#23302A"


def resolve_app_font() -> QFont:
    """Select Inter if installed, otherwise fall back cleanly to Segoe UI."""
    available = set(QFontDatabase.families())
    family = "Inter" if "Inter" in available else "Segoe UI"
    font = QFont(family, 10)
    font.setStyleHint(QFont.StyleHint.SansSerif)
    return font


def apply_theme(app: QApplication) -> None:
    """Apply application-wide palette, typography, and flat commercial QSS."""
    app.setStyle("Fusion")
    app.setFont(resolve_app_font())

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(Colors.BG_MAIN))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(Colors.TEXT_MAIN))
    palette.setColor(QPalette.ColorRole.Base, QColor(Colors.BG_INPUT))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(Colors.BG_ROW_ALT))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(Colors.BG_SURFACE))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(Colors.TEXT_MAIN))
    palette.setColor(QPalette.ColorRole.Text, QColor(Colors.TEXT_MAIN))
    palette.setColor(QPalette.ColorRole.Button, QColor(Colors.BG_SURFACE))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(Colors.TEXT_MAIN))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(Colors.PRIMARY))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(Colors.TEXT_MAIN))
    app.setPalette(palette)

    app.setStyleSheet(build_stylesheet())


def build_stylesheet() -> str:
    """Return the global Qt stylesheet using flat surfaces and subtle borders."""
    return f"""
    * {{
        font-family: "Inter", "Segoe UI", sans-serif;
        color: {Colors.TEXT_MAIN};
        outline: none;
    }}

    QMainWindow, QDialog, QWidget#AppRoot {{
        background-color: {Colors.BG_MAIN};
    }}

    /* Sidebar */
    QFrame#Sidebar {{
        background-color: {Colors.BG_SIDEBAR};
        border-right: 1px solid {Colors.BORDER_SUBTLE};
    }}

    QLabel#SidebarBrandTitle {{
        font-size: 16px;
        font-weight: 700;
        color: {Colors.TEXT_MAIN};
        letter-spacing: 0.3px;
    }}

    QLabel#SidebarBrandSubtitle {{
        font-size: 11px;
        color: {Colors.TEXT_SECONDARY};
    }}

    QPushButton[navItem="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 9px 12px;
        text-align: left;
        font-size: 13px;
        font-weight: 500;
        color: {Colors.TEXT_SECONDARY};
    }}

    QPushButton[navItem="true"]:hover {{
        background-color: {Colors.BG_HOVER};
        color: {Colors.TEXT_MAIN};
    }}

    QPushButton[navItem="true"][active="true"] {{
        background-color: {Colors.PRIMARY};
        border: 1px solid {Colors.BORDER_STRONG};
        color: {Colors.TEXT_MAIN};
        font-weight: 600;
    }}

    QPushButton[navItem="true"]:disabled {{
        color: {Colors.TEXT_MUTED};
    }}

    /* Header Bar */
    QFrame#TopHeader {{
        background-color: {Colors.BG_MAIN};
        border-bottom: 1px solid {Colors.BORDER_SUBTLE};
    }}

    QLabel#HeaderPageTitle {{
        font-size: 18px;
        font-weight: 600;
        color: {Colors.TEXT_MAIN};
    }}

    QLabel#HeaderPageSubtitle {{
        font-size: 12px;
        color: {Colors.TEXT_SECONDARY};
    }}

    /* Cards & Surfaces */
    QFrame[card="true"] {{
        background-color: {Colors.BG_SURFACE};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 10px;
    }}

    QFrame#LoginCard {{
        background-color: {Colors.BG_SURFACE};
        border: 1px solid {Colors.BORDER_STRONG};
        border-radius: 12px;
    }}

    QLabel[cardTitle="true"] {{
        font-size: 13px;
        font-weight: 600;
        color: {Colors.TEXT_MAIN};
    }}

    QLabel[cardSubtitle="true"] {{
        font-size: 12px;
        color: {Colors.TEXT_SECONDARY};
    }}

    QLabel[kpiLabel="true"] {{
        font-size: 12px;
        font-weight: 500;
        color: {Colors.TEXT_SECONDARY};
    }}

    QLabel[kpiValue="true"] {{
        font-size: 22px;
        font-weight: 700;
        color: {Colors.TEXT_MAIN};
    }}

    QLabel[kpiHint="true"] {{
        font-size: 11px;
        color: {Colors.TEXT_SECONDARY};
    }}

    /* Inputs */
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTextEdit, QPlainTextEdit {{
        background-color: {Colors.BG_INPUT};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 7px;
        padding: 7px 10px;
        font-size: 13px;
        color: {Colors.TEXT_MAIN};
        selection-background-color: {Colors.PRIMARY};
    }}

    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus, QTextEdit:focus {{
        border: 1px solid {Colors.ACCENT_SAGE};
    }}

    QLineEdit::placeholder {{
        color: {Colors.TEXT_MUTED};
    }}

    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}

    /* Buttons */
    QPushButton[variant="primary"] {{
        background-color: {Colors.PRIMARY};
        border: 1px solid {Colors.BORDER_STRONG};
        border-radius: 7px;
        padding: 8px 16px;
        font-size: 13px;
        font-weight: 600;
        color: {Colors.TEXT_MAIN};
    }}

    QPushButton[variant="primary"]:hover {{
        background-color: {Colors.PRIMARY_HOVER};
    }}

    QPushButton[variant="primary"]:pressed {{
        background-color: {Colors.PRIMARY_PRESSED};
    }}

    QPushButton[variant="primary"]:disabled {{
        background-color: {Colors.BG_SURFACE_ALT};
        color: {Colors.TEXT_MUTED};
        border-color: {Colors.BORDER_SUBTLE};
    }}

    QPushButton[variant="secondary"] {{
        background-color: {Colors.BG_SURFACE};
        border: 1px solid {Colors.BORDER_STRONG};
        border-radius: 7px;
        padding: 7px 14px;
        font-size: 13px;
        font-weight: 500;
        color: {Colors.TEXT_MAIN};
    }}

    QPushButton[variant="secondary"]:hover {{
        background-color: {Colors.BG_HOVER};
    }}

    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 6px 10px;
        font-size: 12px;
        font-weight: 500;
        color: {Colors.TEXT_SECONDARY};
    }}

    QPushButton[variant="ghost"]:hover {{
        background-color: {Colors.BG_HOVER};
        color: {Colors.TEXT_MAIN};
    }}

    QPushButton[variant="danger"] {{
        background-color: {Colors.BADGE_RED_BG};
        border: 1px solid {Colors.CRITICAL_RED};
        border-radius: 7px;
        padding: 7px 14px;
        font-size: 13px;
        font-weight: 600;
        color: {Colors.CRITICAL_RED};
    }}

    QPushButton[variant="danger"]:hover {{
        background-color: #412725;
    }}

    /* Segmented toggle buttons */
    QPushButton[segment="true"] {{
        background-color: {Colors.BG_INPUT};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 6px;
        padding: 5px 11px;
        font-size: 12px;
        font-weight: 500;
        color: {Colors.TEXT_SECONDARY};
    }}

    QPushButton[segment="true"]:hover {{
        color: {Colors.TEXT_MAIN};
        background-color: {Colors.BG_HOVER};
    }}

    QPushButton[segment="true"]:checked {{
        background-color: {Colors.PRIMARY};
        border-color: {Colors.BORDER_STRONG};
        color: {Colors.TEXT_MAIN};
        font-weight: 600;
    }}

    /* Tables */
    QTableWidget, QTableView {{
        background-color: {Colors.BG_SURFACE};
        alternate-background-color: {Colors.BG_ROW_ALT};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 8px;
        gridline-color: {Colors.BORDER_SUBTLE};
        selection-background-color: {Colors.PRIMARY};
        selection-color: {Colors.TEXT_MAIN};
        font-size: 12px;
    }}

    QHeaderView::section {{
        background-color: {Colors.BG_SURFACE_ALT};
        color: {Colors.TEXT_SECONDARY};
        padding: 8px 10px;
        border: none;
        border-bottom: 1px solid {Colors.BORDER_SUBTLE};
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
    }}

    QTableWidget::item, QTableView::item {{
        padding: 6px 10px;
        border-bottom: 1px solid {Colors.BORDER_SUBTLE};
    }}

    /* Scrollbars */
    QScrollArea {{
        border: none;
        background-color: transparent;
    }}

    QScrollBar:vertical {{
        background: {Colors.BG_MAIN};
        width: 8px;
        margin: 0px;
    }}

    QScrollBar::handle:vertical {{
        background: {Colors.BORDER_STRONG};
        border-radius: 4px;
        min-height: 24px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: {Colors.TEXT_MUTED};
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
        height: 0px;
    }}

    QScrollBar:horizontal {{
        background: {Colors.BG_MAIN};
        height: 8px;
        margin: 0px;
    }}

    QScrollBar::handle:horizontal {{
        background: {Colors.BORDER_STRONG};
        border-radius: 4px;
        min-width: 24px;
    }}

    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: none;
        width: 0px;
    }}

    /* Badges */
    QLabel[badge="sage"] {{
        background-color: {Colors.BADGE_SAGE_BG};
        color: {Colors.ACCENT_SAGE};
        border: 1px solid #2A4D3D;
        border-radius: 5px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel[badge="amber"] {{
        background-color: {Colors.BADGE_AMBER_BG};
        color: {Colors.WARNING_AMBER};
        border: 1px solid #4D3F24;
        border-radius: 5px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel[badge="red"] {{
        background-color: {Colors.BADGE_RED_BG};
        color: {Colors.CRITICAL_RED};
        border: 1px solid #52302E;
        border-radius: 5px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel[badge="neutral"] {{
        background-color: {Colors.BADGE_NEUTRAL_BG};
        color: {Colors.TEXT_SECONDARY};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 5px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}

    /* Tooltips and Menus */
    QToolTip {{
        background-color: {Colors.BG_SURFACE};
        color: {Colors.TEXT_MAIN};
        border: 1px solid {Colors.BORDER_STRONG};
        padding: 5px 8px;
        border-radius: 5px;
        font-size: 12px;
    }}

    QMenu {{
        background-color: {Colors.BG_SURFACE};
        border: 1px solid {Colors.BORDER_STRONG};
        border-radius: 8px;
        padding: 4px;
    }}

    QMenu::item {{
        padding: 6px 14px;
        border-radius: 5px;
        font-size: 12px;
    }}

    QMenu::item:selected {{
        background-color: {Colors.PRIMARY};
    }}

    /* Dialogs, GroupBoxes, ComboBox Popup, Checkboxes */
    QComboBox QAbstractItemView {{
        background-color: {Colors.BG_SURFACE};
        border: 1px solid {Colors.BORDER_STRONG};
        selection-background-color: {Colors.PRIMARY};
        selection-color: {Colors.TEXT_MAIN};
        color: {Colors.TEXT_MAIN};
        padding: 4px;
    }}

    QGroupBox {{
        background-color: {Colors.BG_SURFACE_ALT};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 8px;
        margin-top: 10px;
        padding: 14px 12px 12px 12px;
        font-size: 12px;
        font-weight: 600;
        color: {Colors.ACCENT_SAGE};
    }}

    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 6px;
        color: {Colors.ACCENT_SAGE};
    }}

    QCheckBox {{
        spacing: 8px;
        font-size: 13px;
        color: {Colors.TEXT_MAIN};
    }}

    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 4px;
        border: 1px solid {Colors.BORDER_STRONG};
        background-color: {Colors.BG_INPUT};
    }}

    QCheckBox::indicator:checked {{
        background-color: {Colors.PRIMARY};
        border-color: {Colors.ACCENT_SAGE};
    }}

    QPushButton[tableAction="true"] {{
        background-color: {Colors.BG_INPUT};
        border: 1px solid {Colors.BORDER_SUBTLE};
        border-radius: 5px;
        padding: 4px 9px;
        font-size: 11px;
        font-weight: 500;
        color: {Colors.TEXT_MAIN};
    }}

    QPushButton[tableAction="true"]:hover {{
        background-color: {Colors.BG_HOVER};
        border-color: {Colors.BORDER_STRONG};
    }}

    QPushButton[tableAction="true"]:disabled {{
        color: {Colors.TEXT_MUTED};
        border-color: {Colors.BORDER_SUBTLE};
    }}

    QMessageBox {{
        background-color: {Colors.BG_SURFACE};
    }}
    """
