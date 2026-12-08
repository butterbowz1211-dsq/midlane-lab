# -*- mode: python ; coding: utf-8 -*-
r"""PyInstaller 打包配置：便携目录 + 内置 UI/头像（无需临时解压）

    .venv-dota\Scripts\pyinstaller.exe build.spec --noconfirm
产物: dist/DotaMidlane/DotaMidlane.exe（必须连同 _internal 目录分发）
"""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[('ui', 'ui')] + collect_data_files('gem'),
    hiddenimports=collect_submodules('gem'),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'pandas', 'tkinter', 'PIL', 'pytest', 'IPython'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DotaMidlane',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon='assets/icon.ico',
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='DotaMidlane')
