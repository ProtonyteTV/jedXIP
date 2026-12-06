# -*- mode: python ; coding: utf-8 -*-
# Build with:  pyinstaller jedXIP.spec
import os
from PyInstaller.utils.hooks import collect_data_files

# icons shown in the app, plus the drag and drop library files that tkinterdnd2 needs at run time
datas = [('file.png', '.'), ('folder.png', '.'), ('new.png', '.'), ('save.png', '.'), ('open.png', '.'),
         ('extract.png', '.'), ('extract_selected.png', '.'), ('help.png', '.'), ('developer.png', '.'),
         ('jedXIP.ico', '.')]
datas += collect_data_files('tkinterdnd2')

# RAR, 7Z, ARJ, CAB, LZH and .Z are read through 7-Zip. Put 7z.exe and 7z.dll (from your 7-Zip install folder)
# next to this file and they are built into jedXIP.exe; without them jedXIP uses an installed 7-Zip instead.
# (7-Zip is LGPL: keep its license file with your download if you bundle it.)
binaries = [(f, '.') for f in ('7z.exe', '7z.dll') if os.path.exists(f)]

a = Analysis(
    ['jedXIP.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['tkinterdnd2', 'jedXIP_formats', 'zstandard'],  # zstandard is optional (.zst files)
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='jedXIP',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=['7z.exe', '7z.dll'],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['jedXIP.ico'],
    version='version_info.txt',
)
