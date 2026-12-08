# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec per compilare il backend Python 3.12 di SCENA con tutte le librerie."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve()

hiddenimports = [
    "backend",
    "backend.server",
    "backend.config",
    "backend.bookmarks",
    "backend.account_sync",
    "backend.secure_token_store",
    "backend.manga_service",
    "backend.cast_manager",
    "backend.firestick_cast",
    "backend.watch_party",
    "backend.watch_history",
    "backend.wp_proto",
    "backend.module_manager",
    "backend.hls_utils",
    "backend.headless_stubs",
    "zoneinfo",
    "tzdata",
    "requests",
    "urllib3",
    "certifi",
    "charset_normalizer",
    "idna",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFilter",
    "PIL.ImageSequence",
    "ctypes",
    "ctypes.wintypes",
    "inspect",
    "xml.etree.ElementTree",
    "xml.dom",
    "xml.sax",
    "http.server",
    "concurrent.futures",
    "importlib.util",
    "difflib",
    "dataclasses",
    "gzip",
    "html",
    "ipaddress",
    "secrets",
    "shlex",
    "sqlite3",
    "unicodedata",
    "webbrowser",
    "zipfile",
]

for pkg in ("Cryptodome", "cryptography", "requests", "urllib3", "PIL"):
    try:
        if pkg == "Cryptodome":
            subs = collect_submodules(pkg, filter=lambda name: not name.startswith("Cryptodome.SelfTest"))
        else:
            subs = collect_submodules(pkg)
        hiddenimports += subs
    except Exception:
        pass

datas = []
build_defaults_file = ROOT / "backend" / "build_defaults.json"
if build_defaults_file.is_file():
    datas.append((str(build_defaults_file), "backend"))
binaries = []

for pkg in ("certifi", "tzdata"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

for pkg in ("Cryptodome", "cryptography", "PIL"):
    try:
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass

icon_file = ROOT / "build_assets" / "logo.ico"

a = Analysis(
    [str(ROOT / "backend_entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "unittest",
        "matplotlib",
        "numpy",
        "scipy",
        "pandas",
        "tkinter",
        "_tkinter",
        "customtkinter",
        "vlc",
        "Cryptodome.SelfTest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="scena_backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=str(icon_file) if icon_file.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="scena_backend",
)
