"""Formatting utilities for currency, quantities, and timestamps."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP


def format_currency(amount: Decimal | float | int, currency_code: str = "PKR") -> str:
    """Round monetary values to 2 decimal places only at display time."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{currency_code} {value:,.2f}"


def format_number(value: int | float) -> str:
    """Format an integer with thousand separators."""
    return f"{int(value):,}"


def format_datetime_short(dt: datetime) -> str:
    """Format a local datetime concisely for transaction tables."""
    return dt.strftime("%d %b %Y, %I:%M %p")
