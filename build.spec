# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for UE Data Converter.
Run: pyinstaller build.spec
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all

block_cipher = None

src_path = str(Path(SPECPATH) / "src")

# Collect all binaries/datas/imports for packages with native extensions
numpy_datas, numpy_binaries, numpy_hidden = collect_all("numpy")
shapely_datas, shapely_binaries, shapely_hidden = collect_all("shapely")
pyproj_datas, pyproj_binaries, pyproj_hidden = collect_all("pyproj")

a = Analysis(
    [str(Path(SPECPATH) / "src" / "main.py")],
    pathex=[src_path],
    binaries=numpy_binaries + shapely_binaries + pyproj_binaries,
    datas=numpy_datas + shapely_datas + pyproj_datas,
    hiddenimports=(
        numpy_hidden + shapely_hidden + pyproj_hidden + [
            # PyShp
            "shapefile",
            # PySide6
            "PySide6.QtWidgets",
            "PySide6.QtCore",
            "PySide6.QtGui",
            # Converters
            "converters.fire_mtbs",
            "converters.wind_csv",
            "converters.smoke_csv",
            "converters.weather",
            "converters.generic_tabular",
            "converters.registry",
            "converters.base",
        ]
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "pandas",
        "scipy",
        "IPython",
        "jupyter",
        "tkinter",
        "geopandas",
        "pyogrio",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="UE Data Converter",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
