# VapeVault v1.0.0 — Release Notes

- **Product:** VapeVault (`VapeVault.exe`)
- **Publisher:** Zeploy Tech
- **Description:** Retail Inventory Management System
- **Target Platform:** Windows 10 & Windows 11 (64-bit), standalone offline desktop installer

## Included Capabilities (Milestones 1–6.3)

- **Secure First-Run Setup & RBAC**: Fresh installations require creating an initial store Administrator account with a personal password; supports `Administrator`, `Manager`, and `Cashier` roles, per-user permissions, live session revocation, bcrypt password hashing, and audit logs.
- **Inventory, Brands & Categories**: Product catalog with category-specific vape attributes, SKU uniqueness, low-stock alerts, stock adjustments, and immutable stock movement history.
- **Suppliers & Purchases**: Draft/received/cancelled purchase orders, weighted-average unit costing (`8`-decimal internal precision), and supplier payment tracking.
- **POS Checkout, Refunds & PDF Receipts**: Atomic checkout, order discount allocation, optional age verification, A4/80mm ReportLab PDF receipts, and linked refunds.
- **Operating Expenses & Financial Reporting**: Categorized expense tracking/voiding, Profit & Loss, Sales, Product/Brand/Category Performance, Inventory Valuation, Supplier Balances, and PDF/CSV/Excel exports.
- **Backup, Restore & Diagnostics**: WAL-safe SQLite online backups, validated pre-restore safety snapshots, and rotating diagnostic logs under `%LOCALAPPDATA%\VapeVault\logs\`.

## Persistent Client Data Location

All store records, backups, PDF receipts, and logs are stored outside the program folder inside:

`%LOCALAPPDATA%\VapeVault\`

Upgrading or uninstalling VapeVault preserves this folder completely.
