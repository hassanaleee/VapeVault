# -*- mode: python ; coding: utf-8 -*-
"""Repeatable PyInstaller build specification for VapeVault (64-bit Windows one-folder)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = Path(SPECPATH).resolve()

hiddenimports = [
    "sqlite3",
    "sqlalchemy.dialects.sqlite",
    "bcrypt",
    "_bcrypt",
    "platformdirs.windows",
    "openpyxl.cell._writer",
    "reportlab.graphics.barcode",
    "reportlab.lib",
    "reportlab.platypus",
    "matplotlib.backends.backend_qtagg",
    "matplotlib.backends.backend_agg",
    "PySide6.QtSvg",
    "PySide6.QtPrintSupport",
]
hiddenimports += collect_submodules("reportlab.graphics.barcode")

a = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=[
        (str(PROJECT_ROOT / "ui" / "assets" / "vapevault.ico"), "ui/assets"),
        (str(PROJECT_ROOT / "ui" / "assets" / "vapevault.png"), "ui/assets"),
        (str(PROJECT_ROOT / "ui" / "assets" / "vapevault.svg"), "ui/assets"),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "_tkinter",
        "pytest",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtQuick",
        "PySide6.QtQml",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VapeVault",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PROJECT_ROOT / "ui" / "assets" / "vapevault.ico"),
    version=str(PROJECT_ROOT / "installer" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="VapeVault",
)
