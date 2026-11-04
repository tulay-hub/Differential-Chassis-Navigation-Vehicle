# -*- mode: python ; coding: utf-8 -*-

robostudio_icon = r'D:\00-Slamtec\03-支持文档\00-RoboStudio\01 Window版本\2.1.1-rtm\RoboStudio_2.1.1_rtm\RoboStudio_2.1.1_rtm\RoboStudio.ico'

a = Analysis(
    ['joystick_controller_ui.py'],
    pathex=[],
    binaries=[],
    datas=[('configs', 'configs')],
    hiddenimports=['yaml'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pygame'],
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
    name='Joystick_Controller',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=['SDL2.dll'],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=robostudio_icon,
)
