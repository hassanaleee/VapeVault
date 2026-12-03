"""Optional standalone CLI utility to seed or reset fictional demo catalog data.

Usage:
    python seed_demo.py seed
    python seed_demo.py reset
"""

from __future__ import annotations

import argparse
import sys

from database.connection import DatabaseManager
from database.migrations import initialize_database
from services.demo_data_service import DemoDataService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed or reset fictional VapeVault demonstration brands and products."
    )
    parser.add_argument(
        "action",
        choices=["seed", "reset"],
        help="'seed' adds fictional demo brands/products once; 'reset' safely removes demo data.",
    )
    args = parser.parse_args(argv)

    db_manager = DatabaseManager()
    initialize_database(db_manager)
    service = DemoDataService(db_manager)

    if args.action == "seed":
        res = service.seed_demo_data()
        print(
            f"Demo seed complete: {res.brands_added} brand(s) added, "
            f"{res.products_added} product(s) added, {res.skipped_existing} existing skipped."
        )
    else:
        res = service.reset_demo_data()
        print(
            f"Demo reset complete: {res.products_removed} product(s) removed, "
            f"{res.products_preserved_with_history} preserved due to transaction history, "
            f"{res.brands_removed} brand(s) removed."
        )

    db_manager.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
