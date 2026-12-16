# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('ANE2.2_Win版.exe_extracted\\icon.ico', '.'), ('ANE2.2_Win版.exe_extracted\\open.png', '.'), ('ANE2.2_Win版.exe_extracted\\assets', 'assets')]
binaries = []
hiddenimports = ['qt_marathon', 'qt_widgets', 'qt_preview', 'qt_timeline', 'qt_render_bridge', 'ane.renderer', 'ane.io_fits']
tmp_ret = collect_all('imageio_ffmpeg')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# Qt 版用纯 QPainter 预览，不再需要 OpenGL / PyOpenGL
excludes = [
    'PyQt6.QtQuick', 'PyQt6.QtQml', 'PyQt6.QtPdf', 'PyQt6.QtPdfWidgets',
    'PyQt6.QtMultimedia', 'PyQt6.QtMultimediaWidgets', 'PyQt6.Qt3DCore',
    'PyQt6.QtCharts', 'PyQt6.QtDataVisualization', 'PyQt6.QtBluetooth',
    'PyQt6.QtNfc', 'PyQt6.QtPositioning', 'PyQt6.QtSerialPort',
    'PyQt6.QtSql', 'PyQt6.QtTest', 'PyQt6.QtDesigner', 'PyQt6.QtHelp',
    'PyQt6.QtNetwork', 'PyQt6.QtPrintSupport', 'PyQt6.QtDBus',
    'PyQt6.QtXml', 'PyQt6.QtSensors', 'PyQt6.QtWebChannel',
    'PyQt6.QtWebSockets', 'PyQt6.QtRemoteObjects', 'PyQt6.QtStateMachine',
    'PyQt6.QtTextToSpeech', 'PyQt6.QtHttpServer', 'PyQt6.QtSpatialAudio',
    'tkinter', 'lcars', 'timeline', 'wgl_preview', 'ui_widgets', 'contact_ui',
]


a = Analysis(
    ['ANE_V2.5\\src\\qt_main.py'],
    pathex=['ANE_V2.5\\src', 'build_work\\pylibs'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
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
    name='AstroNebulaEngine_V2.5',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir='_runtime',
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['ANE2.2_Win版.exe_extracted\\icon.ico'],
)
