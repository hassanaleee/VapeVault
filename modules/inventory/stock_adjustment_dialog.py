"""Audited manual stock adjustment modal dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.components.dialogs import FeedbackBanner
from ui.styles.theme import Colors


class StockAdjustmentDialog(QDialog):
    """Modal enforcing traceable stock adjustments with mandatory reason and non-negative check."""

    def __init__(
        self,
        *,
        product_name: str,
        sku: str,
        current_quantity: int,
        min_threshold: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._current_qty = int(current_quantity)
        self._min_threshold = int(min_threshold)

        self.setWindowTitle(f"Adjust Stock — {sku}")
        self.setMinimumWidth(440)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        title = QLabel(f"Stock Adjustment: {product_name}")
        title.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {Colors.TEXT_MAIN};")
        subtitle = QLabel(f"SKU: {sku} • Current Available Stock: {self._current_qty} unit(s)")
        subtitle.setStyleSheet(f"font-size: 12px; color: {Colors.TEXT_SECONDARY};")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.error_banner = FeedbackBanner()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(10)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Adjust by Delta (+/- units)", "delta")
        self.mode_combo.addItem("Set Exact Physical Count", "absolute")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        form.addRow("Adjustment Mode", self.mode_combo)

        self.value_spin = QSpinBox()
        self.value_spin.setRange(-100_000, 100_000)
        self.value_spin.setValue(0)
        self.value_spin.valueChanged.connect(self._update_preview)
        self.value_label = QLabel("Quantity Change (+/-)")
        form.addRow(self.value_label, self.value_spin)

        self.preview_label = QLabel(str(self._current_qty))
        self.preview_label.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {Colors.ACCENT_SAGE};"
        )
        form.addRow("Resulting Stock", self.preview_label)

        self.reason_input = QLineEdit()
        self.reason_input.setPlaceholderText("Required (e.g. Physical count correction, Damaged unit)")
        form.addRow("Reason *", self.reason_input)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setProperty("variant", "secondary")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("Apply Stock Adjustment")
        save_btn.setProperty("variant", "primary")
        save_btn.clicked.connect(self._on_submit)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

        self._update_preview()

    def _on_mode_changed(self) -> None:
        mode = self.mode_combo.currentData()
        if mode == "absolute":
            self.value_label.setText("New Stock Count")
            self.value_spin.setRange(0, 1_000_000)
            self.value_spin.setValue(self._current_qty)
        else:
            self.value_label.setText("Quantity Change (+/-)")
            self.value_spin.setRange(-100_000, 100_000)
            self.value_spin.setValue(0)
        self._update_preview()

    def quantity_change(self) -> int:
        mode = self.mode_combo.currentData()
        if mode == "absolute":
            return self.value_spin.value() - self._current_qty
        return self.value_spin.value()

    def _update_preview(self) -> None:
        resulting = self._current_qty + self.quantity_change()
        if resulting < 0:
            self.preview_label.setText(f"{resulting} (Invalid: negative stock prevented)")
            self.preview_label.setStyleSheet(
                f"font-size: 13px; font-weight: 600; color: {Colors.CRITICAL_RED};"
            )
        elif resulting == 0:
            self.preview_label.setText("0 (Out of Stock)")
            self.preview_label.setStyleSheet(
                f"font-size: 13px; font-weight: 600; color: {Colors.CRITICAL_RED};"
            )
        elif resulting <= self._min_threshold:
            self.preview_label.setText(f"{resulting} unit(s) (Low Stock)")
            self.preview_label.setStyleSheet(
                f"font-size: 13px; font-weight: 600; color: {Colors.WARNING_AMBER};"
            )
        else:
            self.preview_label.setText(f"{resulting} unit(s)")
            self.preview_label.setStyleSheet(
                f"font-size: 13px; font-weight: 600; color: {Colors.ACCENT_SAGE};"
            )

    def _on_submit(self) -> None:
        delta = self.quantity_change()
        if delta == 0:
            self.error_banner.show_error("Adjustment must change the stock quantity (non-zero).")
            return
        if self._current_qty + delta < 0:
            self.error_banner.show_error("Resulting stock cannot be negative.")
            return
        if not self.reason_input.text().strip():
            self.error_banner.show_error("Please enter a reason for this stock adjustment.")
            self.reason_input.setFocus()
            return
        self.accept()

    def reason(self) -> str:
        return self.reason_input.text().strip()
