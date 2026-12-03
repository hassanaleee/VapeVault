# VapeVault — Offline Retail Inventory & Sales Management System

**VapeVault** is a standalone, offline-first 64-bit Windows desktop retail inventory and point-of-sale (POS) management application built by **Zeploy Tech**. No Python installation, terminal, or internet connection is required on the client workstation.

All store data is stored locally under `%LOCALAPPDATA%\VapeVault`.

## Technology Stack

- **Python 3.13 + PySide6** — Native Windows 10/11 desktop UI
- **SQLite + SQLAlchemy** — Local transactional storage behind isolated repositories/services (`WAL` mode + `PRAGMA foreign_keys=ON`)
- **Matplotlib** — Embedded retail performance charts
- **ReportLab & openpyxl** — A4/80mm PDF receipts, financial reports, CSV, and Excel (`.xlsx`) exports
- **bcrypt** — Password hashing
- **PyInstaller & Inno Setup 6** — Standalone Windows executable and installer

---

## Client Installation (Windows 10 / Windows 11 64-bit)

1. Run `release\VapeVault_Setup.exe` (`VapeVault` v1.0.0 by **Zeploy Tech**).
2. Choose an installation folder (defaults cleanly to your user programs directory without requiring Administrator elevation) and optionally enable a Desktop shortcut.
3. Launch **VapeVault** from the Start Menu or Desktop shortcut.

### First-Run Administrator Setup

- On a **brand-new installation** (no existing database/users), VapeVault opens the **First-Run Administrator Setup** screen.
- Enter your Administrator username, full name, and a personal password (at least 8 characters including letters and numbers/symbols; legacy default passwords are rejected).
- Once created, subsequent launches always go to the **Sign In** screen. Initial setup cannot be triggered again on an initialized database.
- If upgrading over a legacy database that still has `admin/admin123`, VapeVault preserves all existing records and enforces changing the legacy password before opening the workspace.

### Data, Backups, Receipts & Logs Location

All client records live outside the installation directory in:

```text
%LOCALAPPDATA%\VapeVault\
├── vapevault.db          # Main SQLite retail database (+ -wal/-shm when active)
├── backups\              # Manual backups & automatic pre-restore safety snapshots
├── receipts\             # Generated A4 & 80mm PDF receipts
└── logs\                 # Rotating diagnostic logs (vapevault.log, 2 MB x 5)
```

> **Important:** Upgrading or uninstalling VapeVault via Windows **Apps & Features** removes only the application program files. Your database, backups, receipts, and logs in `%LOCALAPPDATA%\VapeVault\` are **never** overwritten or deleted.

### Troubleshooting

- **Permission / folder errors at launch**: Verify write access to `%LOCALAPPDATA%\VapeVault\`.
- **Inspecting diagnostic logs**: Open `%LOCALAPPDATA%\VapeVault\logs\vapevault.log` (passwords and password hashes are scrubbed automatically).
- **Accidental data issue**: Sign in as an Administrator → **Settings → Database Backup & Restore** → select a `.db` backup snapshot from `%LOCALAPPDATA%\VapeVault\backups\` (VapeVault automatically saves a pre-restore safety snapshot before swapping).

---

## Development Setup & Automated Tests

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

Run the full automated regression suite (uses isolated temporary databases only):

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Optional fictional demo catalog helper for development testing (never bundled or auto-seeded in production):

```powershell
.\.venv\Scripts\python.exe seed_demo.py seed
.\.venv\Scripts\python.exe seed_demo.py reset
```

---

## Building Executable & Windows Installer (Maintainers)

1. Build the 64-bit standalone executable into `dist\VapeVault\`:

   ```powershell
   .\.venv\Scripts\pyinstaller.exe --clean --noconfirm VapeVault.spec
   ```

2. Compile the Windows installer (`release\VapeVault_Setup.exe`) using Inno Setup 6 (`ISCC.exe`):

   ```powershell
   & "C:\Users\hassa\AppData\Local\Programs\Antigravity IDE\resources\app\node_modules\innosetup\bin\ISCC.exe" installer\VapeVault_Setup.iss
   ```
