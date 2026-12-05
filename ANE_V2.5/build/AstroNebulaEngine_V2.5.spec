# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('ANE2.2_Win版.exe_extracted\\icon.ico', '.'), ('ANE2.2_Win版.exe_extracted\\open.png', '.'), ('ANE2.2_Win版.exe_extracted\\assets', 'assets')]
binaries = []
hiddenimports = ['ui_widgets', 'timeline', 'lcars', 'wgl_preview', 'ane.renderer', 'ane.io_fits', 'contact_ui']
tmp_ret = collect_all('imageio_ffmpeg')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# PyOpenGL 用延迟导入加载平台后端（OpenGL.platform.* / OpenGL.arrays.* / raw.*），
# 单写 hiddenimports=['OpenGL'] 会漏子模块，打出来的 exe 里 GL 静默失效、
# 全屏掉到 CPU 贴图（4K 每帧 46ms）。必须 collect_all 全量收。
tmp_ret = collect_all('OpenGL')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['ANE_V2.5\\src\\main.py'],
    pathex=['ANE_V2.5\\src', 'build_work\\pylibs'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
