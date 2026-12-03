"""Settings retrieval service."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from database.connection import DatabaseManager, get_default_data_dir
from repositories.settings_repository import SettingsRepository


@dataclass(frozen=True)
class ShopProfile:
    """Core shop metadata and operational configuration used across POS, UI, and receipts."""

    shop_name: str
    shop_phone: str
    shop_address: str
    currency_code: str
    require_age_verification: bool
    minimum_legal_age: int
    allow_negative_stock: bool
    payment_methods: list[str]
    shop_logo_path: str
    receipt_output_dir: str
    receipt_page_format: str
    receipt_footer: str

    def resolved_receipt_dir(self) -> Path:
        if self.receipt_output_dir.strip():
            path = Path(self.receipt_output_dir.strip())
        else:
            path = get_default_data_dir() / "receipts"
        path.mkdir(parents=True, exist_ok=True)
        return path


class SettingsService:
    """Provides typed access to application configuration."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager
        self._repo = SettingsRepository()

    def get_shop_profile(self) -> ShopProfile:
        with self._db.session_scope() as session:
            cfg = self._repo.get_all(session)
            raw_methods = cfg.get("payment_methods", "Cash,Card,Bank Transfer,JazzCash / Easypaisa")
            methods = [m.strip() for m in raw_methods.split(",") if m.strip()] or ["Cash"]
            try:
                min_age = max(1, int(cfg.get("minimum_legal_age", "18")))
            except ValueError:
                min_age = 18

            return ShopProfile(
                shop_name=cfg.get("shop_name", "VapeVault Retail"),
                shop_phone=cfg.get("shop_phone", ""),
                shop_address=cfg.get("shop_address", ""),
                currency_code=cfg.get("currency_code", "PKR"),
                require_age_verification=cfg.get("require_age_verification", "true").lower()
                == "true",
                minimum_legal_age=min_age,
                allow_negative_stock=cfg.get("allow_negative_stock", "false").lower() == "true",
                payment_methods=methods,
                shop_logo_path=cfg.get("shop_logo_path", ""),
                receipt_output_dir=cfg.get("receipt_output_dir", ""),
                receipt_page_format=cfg.get("receipt_page_format", "A4"),
                receipt_footer=cfg.get(
                    "receipt_footer",
                    "Thank you for shopping with us. Goods sold can only be returned per store policy.",
                ),
            )
