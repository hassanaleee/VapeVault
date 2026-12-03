"""Resource path resolver and application metadata constants for dev and PyInstaller builds."""

from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "VapeVault"
APP_PUBLISHER = "Zeploy Tech"
APP_VERSION = "1.0.0"
APP_DESCRIPTION = "Retail Inventory Management System"
APP_USER_MODEL_ID = f"ZeployTech.{APP_NAME}.Desktop.{APP_VERSION}"


def get_app_base_dir() -> Path:
    """Return the root bundle directory in frozen PyInstaller mode or repo root in dev."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent.parent


def get_resource_path(*parts: str) -> Path:
    """Resolve an immutable read-only application asset path safely."""
    return get_app_base_dir().joinpath(*parts)
