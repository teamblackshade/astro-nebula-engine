"""AstroNebulaEngine —— PyQt6 主窗口。

结构完全沿用 Tk 版（main.py）：
- 顶栏：酸绿色带字标 + 状态 + 保存/载入预设 + 常驻进度线
- 主区：三个可拖拽分隔的预览井（成品 / 星云 / 粒子）
- 底栏：五个检查器页签（01 星场 / 02 运动 / 03 时间 / 04 导出 / 05 蒙版）

所有控件都与 settings 双向接线：
- 星场参数 → 阈值/星点上限触发重新检测，其余即时重渲染
- 运动参数 → 8 个滑块 + 速度矢量盘
- 时间页   → 曲线节点、IN/OUT/FI/FO/BLK 把手、播放/暂停/逐帧/跳转/擦洗、时长、循环
- 导出页   → 画幅/裁剪方式/分辨率/帧率/编码 + 导出 mp4
- 蒙版页   → 多边形蒙版 + 权重
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QImage, QKeySequence, QPainter, QPen, QPixmap,
                         QShortcut)
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog,
                             QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                             QMessageBox, QProgressDialog, QSizePolicy,
                             QSplitter, QVBoxLayout, QWidget)

from ane.renderer import RenderSettings, StarMask
import qt_marathon as M
from qt_preview import FrameView, PreviewWell
from qt_render_bridge import PlaybackClock, RenderBridge
from qt_timeline import LANE_BG, LANE_STAR, TimelineWidget
from qt_widgets import (Bar, Block, Pill, Readout, SectionTag, Slider,
                        VectorPad)

APP_DIR = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
APP_TITLE = 'AstroNebulaEngine · 星图粒子引擎 V2.5'

INSPECTOR_TABS = [
    ('stars', '星场', M.ACID),
    ('motion', '运动', M.CYAN),
    ('timing', '时间', M.MAGENTA),
    ('export', '导出', M.ORANGE),
    ('mask', '蒙版', '#7B5CFF'),
]

ENCODING_IDS = {
    '兼容 MP4 · 哪儿都能播': 'compatible',
    '高画质 MP4 · 更小体积': 'rgb_high_quality',
    'RGB 无损 · 精确色彩': 'rgb_lossless',
}
ENCODING_HELP = {
    'rgb_high_quality': '推荐日常导出：文件比无损小，颜色接近原图；并非逐像素一致，部分播放器可能不支持 RGB 编码。',
    'rgb_lossless': '适合归档或精确调色：解码颜色与渲染画面一致；文件最大，部分播放器可能无法播放。',
    'compatible': '适合分享和常见播放器：通用性较强；可能有轻微偏色或串色，尤其在红色与星点边缘。',
}


class BandWidget(QWidget):
    """顶栏酸绿色带 + 黑字字标 + 右端编号块。"""

    TEXT = 'ASTRO NEBULA ENGINE'

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self._font = M.display(24, 'SemiBold Condensed')
        tw = M.text_width(self.TEXT, self._font, track=2.0)
        self.setFixedWidth(int(tw) + 28 + 44)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        M.paint_chamfer(p, QRectF(0, 0, w, h), 10,
                        fill=QColor(M.ACID), outline=None,
                        corners=(False, True, True, False))
        M.tracked_text(p, 14, h / 2, self.TEXT, self._font, QColor(M.VOID), 2.0)
        M.paint_chamfer(p, QRectF(w - 42, 0, 42, h), 10,
                        fill=QColor(M.VOID), outline=None,
                        corners=(True, False, False, True))
        p.setFont(M.display(16, 'SemiBold Condensed'))
        p.setPen(QColor(M.ACID))
        p.drawText(QRectF(w - 42, 0, 42, h), Qt.AlignmentFlag.AlignCenter, 'V2.5')
        p.end()


class HeaderBar(QWidget):
    """顶栏：字标 + 状态 + 主操作。"""

    save_preset = pyqtSignal()
    load_preset = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(38)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(14)

        h.addWidget(BandWidget())

        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 2, 0, 0)
        mv.setSpacing(0)
        self.status = QLabel('●  等待载入星云背景图')
        self.status.setFont(M.mono(12, 'Medium'))
        self.status.setStyleSheet('color:%s;border:0' % M.ACID)
        mv.addWidget(self.status)
        self.sub = QLabel('就绪')
        self.sub.setFont(M.cjk(11))
        self.sub.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        mv.addWidget(self.sub)
        h.addWidget(mid)
        h.addStretch(1)

        self.btn_load = Pill(text='载入预设', color=M.CYAN, width=104, height=28)
        self.btn_load.clicked.connect(self.load_preset.emit)
        h.addWidget(self.btn_load)
        self.btn_save = Pill(text='保存预设', color=M.ACID, width=112, height=28)
        self.btn_save.clicked.connect(self.save_preset.emit)
        h.addWidget(self.btn_save)

    def set_status(self, text: str, color: str = None):
        self.status.setText(text)
        if color:
            self.status.setStyleSheet('color:%s;border:0' % color)

    def set_sub(self, text: str, color: str = None):
        self.sub.setText(text)
        if color:
            self.sub.setStyleSheet('color:%s;border:0' % color)


class InspectorPanel(QWidget):
    """底栏检查器：五页签 + 每页一个铺满的面板。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        tabbar = QWidget()
        tabbar.setFixedHeight(28)
        th = QHBoxLayout(tabbar)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(6)
        self._tabs = {}
        for idx, (key, title, color) in enumerate(INSPECTOR_TABS, 1):
            btn = Pill(text='%02d  %s' % (idx, title), color=color,
                       solid=False, width=92, height=26,
                       font=M.cjk(13, 'Bold'))
            btn.clicked.connect(lambda k=key: self.select_tab(k))
            th.addWidget(btn)
            self._tabs[key] = btn
        th.addStretch(1)

        hint = QLabel('检查器')
        hint.setFont(M.cjk(13, 'Bold'))
        hint.setStyleSheet('color:%s;border:0' % M.ACID)
        th.addWidget(hint)
        v.addWidget(tabbar)

        self._host = QWidget()
        v.addWidget(self._host, 1)
        self._pages = {}
        self._active = None

    def add_page(self, key: str, widget: QWidget):
        if not hasattr(self, '_host_lay'):
            self._host_lay = QVBoxLayout(self._host)
            self._host_lay.setContentsMargins(0, 0, 0, 0)
        widget.setParent(self._host)
        widget.hide()
        self._host_lay.addWidget(widget)
        self._pages[key] = widget

    def select_tab(self, key: str):
        for k, page in self._pages.items():
            page.setVisible(k == key)
        for k, btn in self._tabs.items():
            btn.set_active(k == key)
        self._active = key


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        from ane.renderer import RenderSettings, StarMask, FPS_VALUES, RESOLUTION_VALUES

        self.setWindowTitle(APP_TITLE)
        self.resize(1560, 940)
        self.setMinimumSize(1340, 760)
        self.setStyleSheet('QMainWindow{background:%s}' % M.VOID)

        self.settings = RenderSettings()
        self.renderer = None
        self.image_bgr = None
        self.render_bgr = None
        self.star_bgr = None
        self.image_path = None
        self.star_path = None
        self.mask = StarMask()
        self.crop_rect = None
        self._crop_mode = False
        self._crop_drag = None
        self._mask_mode = False
        self._mask_points = []
        self._threshold_manual = False
        self._particle_mode = 'A'
        self._detection_img = None
        self._playhead = 0.0
        self._playing = False
        self._dirty = True
        self.sliders = {}
        self.pads = {}
        self._entries = {}
        self._combos = {}
        self._last_frames = {}
        self._fps_values = FPS_VALUES
        self._res_values = RESOLUTION_VALUES

        # 渲染桥：后台线程 + 结果回传
        self.bridge = RenderBridge(self)
        self.bridge.frameReady.connect(self._on_frame)
        self.bridge.errorOccurred.connect(self._on_render_error)
        self.clock = PlaybackClock(self, duration=self.settings.duration)
        self.clock.tick.connect(self._on_clock_tick)

        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(10, 0, 10, 8)
        v.setSpacing(0)

        self.header = HeaderBar()
        self.header.save_preset.connect(self.save_preset)
        self.header.load_preset.connect(self.load_preset)
        v.addWidget(self.header)

        # 常驻导出进度（2px 细线）
        self.progress = Bar(color=M.ACID, height=2)
        prog_wrap = QWidget()
        prog_wrap.setFixedHeight(8)
        pw = QVBoxLayout(prog_wrap)
        pw.setContentsMargins(0, 3, 0, 3)
        pw.addWidget(self.progress)
        v.addWidget(prog_wrap)

        # ---- 垂直分隔：预览 / 检查器 ----
        self.vsplit = QSplitter(Qt.Orientation.Vertical)
        self.vsplit.setHandleWidth(8)
        self.vsplit.setStyleSheet(
            'QSplitter::handle{background:%s;}'
            'QSplitter::handle:hover{background:%s;}'
            % (M.VOID, M.ACID))

        self.stage = QWidget()
        sv = QVBoxLayout(self.stage)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(6)

        # 工具条
        tools = QWidget()
        tools.setFixedHeight(24)
        th = QHBoxLayout(tools)
        th.setContentsMargins(8, 0, 8, 0)
        th.setSpacing(8)
        self.file_label = QLabel('支持 JPG / PNG / TIFF / BMP / FITS')
        self.file_label.setFont(M.cjk(12))
        self.file_label.setStyleSheet('color:%s;background:%s;padding:2px 6px;'
                                      % (M.MUTED_TEXT, M.PLATE))
        th.addWidget(self.file_label)
        self.star_label = QLabel('星点图：未载入（将用背景图检测）')
        self.star_label.setFont(M.cjk(12))
        self.star_label.setStyleSheet('color:%s;background:%s;padding:2px 6px;'
                                      % (M.MUTED_TEXT, M.PLATE))
        th.addWidget(self.star_label)
        self.btn_star = Pill(text='载入星点图', color=M.CYAN, width=94, height=20,
                             font=M.cjk(11), padx=6)
        self.btn_star.clicked.connect(self.load_star_image)
        th.addWidget(self.btn_star)
        th.addStretch(0)

        # ---- 常驻播放控制（每个标签页都能点，不藏在 03 时间页里）----
        self.btn_prev = Pill(text='◀◀', color=M.CYAN, solid=False, width=34,
                             height=22, font=M.mono(11), padx=2)
        self.btn_prev.clicked.connect(lambda: self._step_frame(-1))
        th.addWidget(self.btn_prev)
        self.btn_play = Pill(text='▶ 播放', color=M.ACID, solid=True, width=84,
                             height=22, font=M.cjk(12, 'Bold'))
        self.btn_play.clicked.connect(self._toggle_play)
        th.addWidget(self.btn_play)
        self.btn_next = Pill(text='▶▶', color=M.CYAN, solid=False, width=34,
                             height=22, font=M.mono(11), padx=2)
        self.btn_next.clicked.connect(lambda: self._step_frame(1))
        th.addWidget(self.btn_next)
        self.global_timecode = QLabel('00:00:00:00')
        self.global_timecode.setFont(M.mono(12, 'Medium'))
        self.global_timecode.setStyleSheet('color:%s;border:0' % M.ACID)
        th.addWidget(self.global_timecode)
        th.addStretch(1)
        self.fps_label = QLabel('PREVIEW  -- FPS')
        self.fps_label.setFont(M.mono(12, 'Medium'))
        self.fps_label.setStyleSheet('color:%s;background:%s;padding:2px 6px;'
                                     % (M.ACID, M.PLATE))
        th.addWidget(self.fps_label)
        sv.addWidget(tools)

        # 三个预览井（可拖拽分隔）
        self.hsplit = QSplitter(Qt.Orientation.Horizontal)
        self.hsplit.setHandleWidth(6)
        self.hsplit.setStyleSheet(
            'QSplitter::handle{background:%s;}' % M.VOID)

        self.well_final = PreviewWell('成品', M.ACID, kind='final')
        self.well_nebula = PreviewWell('星云', M.CYAN, kind='nebula')
        self.well_particle = PreviewWell('粒子', M.MAGENTA, kind='particle')
        self.well_final.loadRequested.connect(self.load_background)
        self.well_final.fullscreenRequested.connect(lambda: self.open_fullscreen('final'))
        self.well_nebula.fullscreenRequested.connect(lambda: self.open_fullscreen('nebula'))
        self.well_particle.fullscreenRequested.connect(lambda: self.open_fullscreen('particle'))
        self.well_particle.loadRequested.connect(self.load_star_image)
        self.well_final.filesDropped.connect(lambda ps: self.load_background(ps[0]))
        self.well_nebula.filesDropped.connect(lambda ps: self.load_background(ps[0]))
        self.well_particle.filesDropped.connect(lambda ps: self.load_star_image(ps[0]))
        for w, stretch in ((self.well_final, 2), (self.well_nebula, 1),
                           (self.well_particle, 1)):
            self.hsplit.addWidget(w)
        self.hsplit.setStretchFactor(0, 2)
        self.hsplit.setStretchFactor(1, 1)
        self.hsplit.setStretchFactor(2, 1)
        sv.addWidget(self.hsplit, 1)

        self.vsplit.addWidget(self.stage)

        # 检查器
        self.inspector = InspectorPanel()
        self._build_inspector_pages()
        self.vsplit.addWidget(self.inspector)

        self.vsplit.setStretchFactor(0, 1)
        self.vsplit.setStretchFactor(1, 0)
        self.vsplit.setSizes([600, 330])
        v.addWidget(self.vsplit, 1)

        # 预览井的鼠标事件：裁切 / 蒙版
        self.well_final.view.mousePressEvent = self._final_view_press
        self.well_final.view.mouseMoveEvent = self._final_view_move
        self.well_final.view.mouseReleaseEvent = self._final_view_release
        self.well_final.view.mouseDoubleClickEvent = self._final_view_double

        # 快捷键：全局事件过滤（空格在输入框聚焦时也要能触发播放）
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        self.bridge.start()
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(33)
        self._preview_timer.timeout.connect(self._on_tick_timer)
        self._preview_timer.start()
        self._rebuild_job = None
        self._fullscreen = {}

    # ---------- 状态 ----------
    def _set_status(self, text, color=None):
        self.header.set_status(text, color)

    def _set_sub(self, text, color=None):
        self.header.set_sub(text, color)

    def _on_tick_timer(self):
        """空闲时有脏标记就刷新预览（播放时由 clock.tick 驱动）。"""
        if self._dirty and not self._playing:
            self._dirty = False
            self._request_preview()

    # ---------- 载入 ----------
    @staticmethod
    def _decode_image(path):
        ext = os.path.splitext(path)[1].lower()
        if ext in ('.fits', '.fit', '.fts'):
            # FITS 的读取错误（坏文件 / 不支持的压缩）向上抛，调用方展示具体原因
            from ane.io_fits import load_fits_to_bgr
            return load_fits_to_bgr(path)
        try:
            data = np.fromfile(path, dtype=np.uint8)
            return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
        except Exception:
            return None

    @staticmethod
    def _find_star_image(path: str) -> str | None:
        d = os.path.dirname(path)
        base = os.path.basename(path)
        stem, ext = os.path.splitext(base)
        for suffix in ('-base', '_base', '-bg', '_bg'):
            if stem.endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        for cand in ('%s-stars%s' % (stem, ext), '%s_stars%s' % (stem, ext),
                     '%s-stars.png' % stem, '%s_stars.png' % stem):
            full = os.path.join(d, cand)
            if os.path.isfile(full):
                return full
        return None

    def load_background(self, path: str | None = None):
        from PyQt6.QtWidgets import QFileDialog
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, '载入星云背景图', '',
                '图片 (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.fits *.fit *.fts);;所有文件 (*)')
        if not path:
            return
        try:
            img = self._decode_image(path)
        except Exception as exc:
            QMessageBox.warning(self, '载入失败', str(exc))
            return
        if img is None:
            QMessageBox.warning(self, '载入失败', '无法解码：%s' % path)
            return

        self.image_bgr = img
        self.render_bgr = img
        self.image_path = path
        self.crop_rect = None
        self._crop_mode = False
        self._playhead = 0.0

        # 自动查找同名星点图
        self.star_bgr = None
        self.star_path = None
        star_path = self._find_star_image(path)
        if star_path:
            s_img = self._decode_image(star_path)
            if s_img is not None:
                self.star_bgr = s_img
                self.star_path = star_path

        # 阈值自动建议（未手动改过时）
        if not self._threshold_manual:
            try:
                from ane.renderer import NebulaRenderer
                th = NebulaRenderer.suggest_threshold(img, int(self.settings.max_stars))
                self.settings.threshold = int(th)
                if 'threshold' in self.sliders:
                    self.sliders['threshold'].set_value(th, fire=False)
            except Exception:
                pass

        self._rebuild_renderer()
        self._push_settings_to_widgets()

        # 播放头放到动画中段，避开 t=0 的全黑淡入
        self.clock.set_duration(self.settings.duration)
        self._playhead = self.settings.duration * 0.4
        if hasattr(self, 'timeline'):
            self.timeline.set_duration(self.settings.duration)
            self.timeline.reload_from_settings(self.settings)
            self.timeline.set_position(self._playhead)
        self.clock.seek(self._playhead)

        h, w = img.shape[:2]
        self._set_status('●  已载入 %s' % os.path.basename(path), M.ACID)
        self.file_label.setText('%s · %d × %d' % (os.path.basename(path), w, h))
        if self.star_bgr is not None:
            self.star_label.setText('星点图：%s' % os.path.basename(star_path))
        else:
            self.star_label.setText('星点图：未找到（已从背景图检测）')
        self._update_output_size_label()
        self._update_crop_info()
        self._dirty = True
        self._request_preview()

    def load_star_image(self, path: str | None = None):
        from PyQt6.QtWidgets import QFileDialog
        if path is None:
            if self.image_bgr is None:
                QMessageBox.information(self, '载入星点图', '请先载入背景图。')
                return
            path, _ = QFileDialog.getOpenFileName(
                self, '选择星点图', '',
                '图片 (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.fits *.fit *.fts);;所有文件 (*)')
        if not path:
            return
        try:
            img = self._decode_image(path)
        except Exception as exc:
            QMessageBox.warning(self, '载入失败', str(exc))
            return
        if img is None:
            QMessageBox.warning(self, '载入失败', '无法解码：%s' % path)
            return
        self.star_bgr = img
        self.star_path = path
        h, w = img.shape[:2]
        self.star_label.setText('星点图：%s · %d × %d' % (os.path.basename(path), w, h))
        if self.image_bgr is not None:
            self._rebuild_renderer()

    def _rebuild_renderer(self):
        """（重新）创建渲染器 —— 阈值/星点上限/蒙版/裁切变化时调用。"""
        if self.render_bgr is None:
            return
        from ane.renderer import NebulaRenderer
        try:
            self._set_status('●  正在分析星点…', M.ORANGE)
            r = NebulaRenderer(self.render_bgr, self.settings,
                               star_image_bgr=self.star_bgr, mask=self.mask)
            r.detect_particles()
            self.renderer = r
            self.bridge.set_renderer(r)
            n = len(r.particles.xy)
            h, w = self.render_bgr.shape[:2]
            self._set_sub('%d × %d · %d 颗星' % (w, h, n))
            self._set_status('●  已载入 %s' % os.path.basename(self.image_path or ''), M.ACID)
            if self._particle_mode == 'B':
                self._render_detection_overlay()
            self._dirty = True
        except Exception as exc:
            self._set_status('●  渲染错误', M.ORANGE)
            self._set_sub('%s: %s' % (type(exc).__name__, exc), M.ORANGE)

    # ---------- 设置应用 ----------
    def _apply_render_settings(self):
        if self.renderer is None:
            return
        self.renderer.settings = self.settings
        self.renderer._sprite_cache = None
        self.renderer._delta_cache = None
        self.renderer._spike_cache = {}
        self._dirty = True

    def _schedule_rebuild(self):
        """阈值 / 星点上限变化：延迟 120ms 后重新检测，避免拖动时连续重算。"""
        if self._rebuild_job is not None:
            try:
                self._rebuild_job.stop()
            except Exception:
                pass
        from PyQt6.QtCore import QTimer
        self._rebuild_job = QTimer(self)
        self._rebuild_job.setSingleShot(True)
        self._rebuild_job.timeout.connect(self._do_rebuild)
        self._rebuild_job.start(120)

    def _do_rebuild(self):
        self._rebuild_job = None
        if self.image_bgr is not None:
            self._rebuild_renderer()
            self._request_preview()

    def _push_settings_to_widgets(self):
        """把 settings 的值推回滑块/矢量盘。"""
        s = self.settings
        for key, sl in self.sliders.items():
            try:
                sl.set_value(getattr(s, key), fire=False)
            except Exception:
                pass
        for g, (pad, xk, yk, sk) in self.pads.items():
            pad.set(getattr(s, xk), getattr(s, yk), getattr(s, sk), fire=False)
        if 'duration' in self._entries:
            self._entries['duration'].setText('%g' % s.duration)

    # ---------- 预览渲染 ----------
    def _request_preview(self):
        if self.renderer is None:
            return
        w = max(320, self.well_final.view.width())
        h = max(180, self.well_final.view.height())
        scale = min(1.0, 1280.0 / max(w, h))
        size = (max(2, int(w * scale)), max(2, int(h * scale)))
        self.bridge.request(self._playhead, size)

    def _on_frame(self, final, nebula, star, t):
        self._last_frames = {'final': final, 'nebula': nebula, 'particle': star}
        self.well_final.set_frame(final)
        self.well_nebula.set_frame(nebula)
        if self._particle_mode == 'A':
            self.well_particle.set_frame(star)
        for which, fs in list(self._fullscreen.items()):
            try:
                if fs is not None:
                    fs.set_frame(self._last_frames.get(which))
            except Exception:
                pass
        fps = self.bridge.fps
        if fps > 0:
            self.fps_label.setText('GPU  PREVIEW  %.0f FPS' % fps)

    def _on_render_error(self, msg: str):
        self._set_status('●  渲染错误', M.ORANGE)
        self._set_sub(msg[:80], M.ORANGE)

    # ---------- 播放 ----------
    def _tc(self, t: float) -> str:
        if hasattr(self, 'timeline'):
            return self.timeline._tc(t)
        t = max(0.0, t)
        fps = max(1, int(round(float(self.settings.fps or 30))))
        return '00:00:%02d:%02d' % (int(t % 60), min(fps - 1, int(round((t - int(t)) * fps))))

    def _update_transport_ui(self):
        """常驻播放按钮与时间码。"""
        if hasattr(self, 'btn_play'):
            self.btn_play.set_text('■ 暂停' if self._playing else '▶ 播放')
        if hasattr(self, 'global_timecode'):
            self.global_timecode.setText(self._tc(self._playhead))

    def eventFilter(self, obj, event):
        """全局快捷键：空格播放/暂停；左右逐帧（输入框编辑时让位给光标）。"""
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if mods == Qt.KeyboardModifier.NoModifier:
                if (QApplication.activeModalWidget() is not None
                        or QApplication.activePopupWidget() is not None):
                    return super().eventFilter(obj, event)
                focus = QApplication.focusWidget()
                if focus is not None:
                    win = focus.window()
                    if win is not self and not isinstance(win, FullscreenWindow):
                        return super().eventFilter(obj, event)
                editing = (isinstance(focus, (QLineEdit, QComboBox))
                           or (focus is not None and focus.inherits('QLineEdit')))
                if key == Qt.Key.Key_Space:
                    self._toggle_play()
                    return True
                if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and not editing:
                    self._step_frame(-1 if key == Qt.Key.Key_Left else 1)
                    return True
        return super().eventFilter(obj, event)

    def _on_clock_tick(self, t: float):
        self._playhead = t
        if hasattr(self, 'timeline'):
            self.timeline.set_position(t)
        self._update_transport_ui()
        self._request_preview()

    def _toggle_play(self):
        if self.renderer is None:
            return
        self._playing = not self._playing
        if self._playing:
            self.clock.seek(self._playhead)
            self.clock.play()
        else:
            self.clock.pause()
        if hasattr(self, 'timeline'):
            self.timeline.set_playing(self._playing)
        self._update_transport_ui()

    def _stop_play(self):
        if self._playing:
            self._playing = False
            self.clock.pause()
            if hasattr(self, 'timeline'):
                self.timeline.set_playing(False)
            self._update_transport_ui()

    def _on_space(self):
        self._toggle_play()

    def _on_seek(self, t: float, phase: str = 'move'):
        self._playhead = max(0.0, min(self.settings.duration, float(t)))
        if phase == 'start':
            self._stop_play()
        if hasattr(self, 'timeline'):
            self.timeline.position = self._playhead
            self.timeline.timecode.setText(self.timeline._tc(self._playhead))
            self.timeline.canvas.update()
        self._update_transport_ui()
        self._request_preview()

    def _step_frame(self, delta: int):
        if self.renderer is None:
            return
        fps = max(1.0, float(self.settings.fps or 30))
        self._stop_play()
        self._playhead = max(0.0, min(self.settings.duration,
                                     self._playhead + delta / fps))
        if hasattr(self, 'timeline'):
            self.timeline.set_position(self._playhead)
        self._update_transport_ui()
        self._request_preview()

    def _jump_to(self, t: float):
        self._playhead = max(0.0, min(self.settings.duration, float(t)))
        if hasattr(self, 'timeline'):
            self.timeline.set_position(self._playhead)
        self._update_transport_ui()
        self._request_preview()

    # ---------- 时间线回调 ----------
    def _on_timeline_changed(self):
        tl = self.timeline
        s = self.settings
        d = max(0.1, s.duration)
        h = tl._h
        for k in h:
            h[k] = min(d, max(0.0, h[k]))
        s.motion_in = h['motion_in']
        s.motion_out = 0.0 if abs(h['motion_out'] - d) < 0.02 else h['motion_out']
        s.fade_in = h['fade_in']
        s.fade_out = 0.0 if abs(h['fade_out'] - d) < 0.02 else d - h['fade_out']
        s.fade_to_black = 0.0 if abs(h['fade_to_black'] - d) < 0.02 else d - h['fade_to_black']
        if s.motion_out > 0 and s.motion_out <= s.motion_in:
            s.motion_out = min(d, s.motion_in + 0.1)
            h['motion_out'] = s.motion_out
        s.speed_keys = tl.keys(LANE_STAR)
        s.bg_speed_keys = tl.keys(LANE_BG)
        self._apply_render_settings()
        self._dirty = True
        if not self._playing:
            self._request_preview()

    # ---------- 检查器页 ----------
    def _build_inspector_pages(self):
        for key, title, color in INSPECTOR_TABS:
            page = QWidget()
            pv = QVBoxLayout(page)
            pv.setContentsMargins(0, 0, 0, 0)
            block = Block(title=self._page_title(key), color=M.ACID,
                          index='%02d' % ([k for k, _, _ in INSPECTOR_TABS].index(key) + 1))
            block.setSizePolicy(QSizePolicy.Policy.Expanding,
                                QSizePolicy.Policy.Expanding)
            pv.addWidget(block)
            body = QVBoxLayout(block.body)
            body.setContentsMargins(0, 0, 0, 0)
            body.setSpacing(4)
            self._fill_page(key, body)
            self.inspector.add_page(key, page)
        self.inspector.select_tab('stars')

    def _page_title(self, key: str) -> str:
        return {
            'stars': '星场参数',
            'motion': '星点与背景运动',
            'timing': '时间与动画',
            'export': '导出设置',
            'mask': '蒙版',
        }.get(key, key)

    def _slider(self, parent_layout, label: str, key: str, low, high, step,
                default, color, sub='') -> Slider:
        s = Slider(label=label, low=low, high=high, step=step,
                   default=default, color=color, sub=sub)
        s.valueChanged.connect(lambda v, k=key: self._on_slider(k, v))
        parent_layout.addWidget(s)
        self.sliders[key] = s
        return s

    def _subhead(self, parent_layout, text: str, color, cn=''):
        tag = SectionTag(text=text, color=color, cn=cn)
        parent_layout.addWidget(tag)
        return tag

    def _fill_page(self, key: str, body: QVBoxLayout):
        if key == 'stars':
            self._build_stars_page(body)
        elif key == 'motion':
            self._build_motion_page(body)
        elif key == 'timing':
            self._build_timing_page(body)
        elif key == 'export':
            self._build_export_page(body)
        elif key == 'mask':
            self._build_mask_page(body)

    # ----- 01 星场 -----
    def _build_stars_page(self, body: QVBoxLayout):
        cols = QHBoxLayout()
        cols.setSpacing(16)
        col_widgets = []
        for _ in range(3):
            c = QWidget()
            cv = QVBoxLayout(c)
            cv.setContentsMargins(0, 0, 0, 0)
            cv.setSpacing(2)
            cols.addWidget(c, 1)
            col_widgets.append(c)
        body.addLayout(cols)
        c0, c1, c2 = col_widgets
        self._slider(c0.layout(), '亮度阈值', 'threshold', 30, 250, 1,
                     self.settings.threshold, M.ACID, '越高星越少')
        self._slider(c0.layout(), '星点上限', 'max_stars', 0, 3000, 10,
                     self.settings.max_stars, M.ACID, '0 = 不限')
        self._slider(c1.layout(), '最小半径', 'min_radius', 1, 10, 1,
                     self.settings.min_radius, M.ACID, 'px')
        self._slider(c1.layout(), '最大半径', 'max_radius', 1, 20, 1,
                     self.settings.max_radius, M.ACID, 'px')
        self._slider(c2.layout(), '闪烁', 'twinkle', 0, 1, 0.05,
                     self.settings.twinkle, M.ACID, '0 = 恒定')
        self._slider(c2.layout(), '星芒', 'spikes', 0, 1, 0.05,
                     self.settings.spikes, M.ACID, '0 = 无')

        # 星芒数 4 / 6
        srow = QWidget()
        sh = QHBoxLayout(srow)
        sh.setContentsMargins(0, 4, 0, 0)
        sh.setSpacing(5)
        lbl = QLabel('星芒数')
        lbl.setFont(M.cjk(12, 'Bold'))
        lbl.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        sh.addWidget(lbl)
        self._spike_btns = {}
        for n in (4, 6):
            b = Pill(text=str(n), color=M.CYAN, solid=False, width=26,
                     height=20, font=M.display(14, 'SemiBold Condensed'),
                     bg=M.PLATE2, padx=4)
            b.clicked.connect(lambda v=n: self._set_spike_count(v))
            sh.addWidget(b)
            self._spike_btns[n] = b
        sh.addStretch(1)
        c2.layout().addWidget(srow)
        self._refresh_spike_btns()

        tip = QLabel('阈值越高 → 只保留最亮的星；\n'
                     '半径按亮度连续映射，不会跳变。\n'
                     '闪烁默认 0：画面 100% 是原图抠出的真实星光。')
        tip.setFont(M.cjk(11))
        tip.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        c2.layout().addWidget(tip)
        for c in col_widgets:
            c.layout().addStretch(1)

    def _set_spike_count(self, n: int):
        self.settings.spike_count = int(n)
        self._refresh_spike_btns()
        self._apply_render_settings()
        self._request_preview()

    def _refresh_spike_btns(self):
        cur = int(getattr(self.settings, 'spike_count', 4))
        for n, b in getattr(self, '_spike_btns', {}).items():
            b.set_active(n == cur)

    # ----- 02 运动 -----
    def _build_motion_page(self, body: QVBoxLayout):
        row = QHBoxLayout()
        row.setSpacing(18)
        self._motion_cols = []
        for _ in range(2):
            c = QWidget()
            cv = QVBoxLayout(c)
            cv.setContentsMargins(0, 0, 0, 0)
            cv.setSpacing(2)
            row.addWidget(c, 1)
            self._motion_cols.append(c)
        body.addLayout(row)

        self._build_motion_group(
            self._motion_cols[0], '星点运动', M.CYAN,
            xk='star_dir_x', yk='star_dir_y', sk='star_speed', smax=1.5,
            defs=[
                ('初始 X', 'star_offset_x', -1000, 1000, 5, '水平 px'),
                ('初始 Y', 'star_offset_y', -1000, 1000, 5, '垂直 px'),
                ('初始缩放', 'star_zoom', -0.9, 2, 0.05, '×'),
                ('推进', 'star_dir_z', -1, 1, 0.05, '远 / 近'),
                ('旋转', 'star_rotation', -45, 45, 1, '°'),
            ])
        self._build_motion_group(
            self._motion_cols[1], '星云运动', M.MAGENTA,
            xk='bg_dir_x', yk='bg_dir_y', sk='bg_speed', smax=1.0,
            defs=[
                ('初始 X', 'bg_offset_x', -500, 500, 5, '水平 px'),
                ('初始 Y', 'bg_offset_y', -500, 500, 5, '垂直 px'),
                ('初始缩放', 'bg_zoom', -0.6, 1.5, 0.05, '×'),
                ('推进', 'bg_dir_z', -1, 1, 0.05, '远 / 近'),
                ('旋转', 'bg_rotation', -30, 30, 1, '°'),
            ])

    def _build_motion_group(self, col, title, color, xk, yk, sk, smax, defs):
        self._subhead(col.layout(), title, color, '独立曲线')
        content = QWidget()
        ch = QHBoxLayout(content)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(10)
        pad = VectorPad(max_mag=smax, color=color)
        pad.valueChanged.connect(lambda dx, dy, sp, g=title: self._on_pad(dx, dy, sp, xk, yk, sk))
        ch.addWidget(pad, 0, Qt.AlignmentFlag.AlignTop)

        grid = QWidget()
        gh = QHBoxLayout(grid)
        gh.setContentsMargins(0, 0, 0, 0)
        gh.setSpacing(8)
        sub_cols = []
        for _ in range(3):
            c = QWidget()
            cv = QVBoxLayout(c)
            cv.setContentsMargins(0, 0, 0, 0)
            cv.setSpacing(2)
            gh.addWidget(c, 1)
            sub_cols.append(c)
        ch.addWidget(grid, 1)
        col.layout().addWidget(content)

        all_defs = list(defs) + [
            ('水平位置', xk, -1, 1, 0.05, '左 / 右'),
            ('垂直位置', yk, -1, 1, 0.05, '上 / 下'),
            ('速度', sk, 0, smax, 0.05, '×'),
        ]
        for i, (label, key, lo, hi, st, unit) in enumerate(all_defs):
            self._slider(sub_cols[i % 3].layout(), label, key, lo, hi, st,
                         getattr(self.settings, key), color, unit)
        self.pads[title] = (pad, xk, yk, sk)
        for c in sub_cols:
            c.layout().addStretch(1)
        col.layout().addStretch(1)

    def _on_slider(self, key: str, value: float):
        s = self.settings
        if key == 'duration':
            return
        if key in ('min_radius', 'max_radius', 'twinkle', 'spikes'):
            setattr(s, key, float(value))
        elif key == 'threshold':
            s.threshold = int(value)
            self._threshold_manual = True
            self._schedule_rebuild()
            return
        elif key == 'max_stars':
            s.max_stars = int(value)
            self._schedule_rebuild()
            return
        else:
            try:
                cur = getattr(s, key)
                setattr(s, key, type(cur)(value) if isinstance(cur, bool) else float(value))
            except Exception:
                setattr(s, key, value)
        self._apply_render_settings()
        self._request_preview()

    def _on_pad(self, dx, dy, sp, xk, yk, sk):
        """矢量盘拖动：同步 3 个滑块并应用。"""
        for key, val in ((xk, dx), (yk, dy), (sk, sp)):
            if key in self.sliders:
                self.sliders[key].set_value(val, fire=False)
            setattr(self.settings, key, float(val))
        self._apply_render_settings()
        self._request_preview()

    # ----- 03 时间 -----
    def _build_timing_page(self, body: QVBoxLayout):
        self.timeline = TimelineWidget(duration=self.settings.duration,
                                       fps=max(1, int(self.settings.fps)))
        self.timeline.seekRequested.connect(self._on_seek)
        self.timeline.playPauseRequested.connect(self._toggle_play)
        self.timeline.stepRequested.connect(self._step_frame)
        self.timeline.jumpRequested.connect(self._jump_to)
        self.timeline.changed.connect(self._on_timeline_changed)
        self.timeline.set_playing(False)
        body.addWidget(self.timeline, 1)

        ctl = QWidget()
        ch = QHBoxLayout(ctl)
        ch.setContentsMargins(0, 2, 0, 0)
        ch.setSpacing(8)

        lbl = QLabel('时长')
        lbl.setFont(M.display(14, 'SemiBold Condensed'))
        lbl.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        ch.addWidget(lbl)
        dur = QLineEdit('%g' % self.settings.duration)
        dur.setFixedWidth(64)
        dur.setFont(M.mono(12))
        dur.setStyleSheet('QLineEdit{background:%s;color:%s;border:none;padding:2px 4px;}'
                          % (M.PLATE2, M.CYAN))
        dur.editingFinished.connect(lambda: self._on_duration_entry(dur))
        ch.addWidget(dur)
        self._entries['duration'] = dur
        unit = QLabel('秒')
        unit.setFont(M.cjk(11))
        unit.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        ch.addWidget(unit)

        loop = QCheckBox('循环运动')
        loop.setFont(M.cjk(12))
        loop.setStyleSheet('QCheckBox{color:%s;spacing:6px;border:0;}' % M.FG)
        loop.setChecked(bool(self.settings.loop_motion))
        loop.toggled.connect(self._on_loop_toggled)
        ch.addWidget(loop)
        ch.addStretch(1)

        self.btn_crop = Pill(text='裁切模式', color=M.ORANGE, solid=False,
                             width=96, height=24, font=M.cjk(12))
        self.btn_crop.clicked.connect(self.toggle_crop_mode)
        ch.addWidget(self.btn_crop)
        self.btn_particle = Pill(text='粒子 A/B', color=M.MAGENTA, solid=False,
                                 width=88, height=24, font=M.cjk(12))
        self.btn_particle.clicked.connect(self.toggle_particle_mode)
        ch.addWidget(self.btn_particle)
        self.particle_mode_label = QLabel('运动叠加')
        self.particle_mode_label.setFont(M.cjk(11))
        self.particle_mode_label.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        ch.addWidget(self.particle_mode_label)
        for text, view in (('全屏 成品', 'final'), ('全屏 星云', 'nebula'),
                           ('全屏 粒子', 'particle')):
            b = Pill(text=text, color=M.CYAN, solid=False, width=88, height=24,
                     font=M.cjk(12))
            b.clicked.connect(lambda v=view: self.open_fullscreen(v))
            ch.addWidget(b)
        body.addWidget(ctl)

    def _on_duration_entry(self, edit: QLineEdit):
        try:
            v = float(edit.text())
        except Exception:
            return
        v = max(0.5, min(600.0, v))
        old = max(0.1, float(self.settings.duration))
        k = v / old
        self.settings.duration = v
        # 时长变化时节点按比例缩放（与 Tk 版 set_duration 一致）
        if self.settings.speed_keys:
            self.settings.speed_keys = [(round(t * k, 4), val)
                                        for t, val in self.settings.speed_keys]
        if self.settings.bg_speed_keys:
            self.settings.bg_speed_keys = [(round(t * k, 4), val)
                                           for t, val in self.settings.bg_speed_keys]
        self.clock.set_duration(v)
        self.timeline.set_duration(v)
        self.timeline.reload_from_settings(self.settings)
        self._playhead = min(self._playhead, v)
        edit.setText('%g' % v)
        self._apply_render_settings()
        self._update_transport_ui()
        self._request_preview()

    def _on_loop_toggled(self, on: bool):
        self.settings.loop_motion = bool(on)
        self._apply_render_settings()

    # ---------- 粒子 A/B：运动叠加 / 星点识别 ----------
    def toggle_particle_mode(self):
        self.set_particle_mode('B' if self._particle_mode == 'A' else 'A')

    def set_particle_mode(self, mode: str):
        self._particle_mode = 'B' if mode == 'B' else 'A'
        if self._particle_mode == 'A':
            self.particle_mode_label.setText('运动叠加')
            if self._last_frames.get('particle') is not None:
                self.well_particle.set_frame(self._last_frames['particle'])
            self._set_status('●  粒子处理为运动叠加预览', M.CYAN)
        else:
            self.particle_mode_label.setText('星点识别')
            self._set_status('●  粒子处理为星点识别框', M.ORANGE)
            self._render_detection_overlay()

    def _render_detection_overlay(self):
        """粒子窗切到 B：显示星点源图 + 四角括号框出检出的星点。"""
        src = self.star_bgr if self.star_bgr is not None else self.render_bgr
        if src is None:
            return
        ih, iw = src.shape[:2]
        dw = min(1100, iw)
        dh = max(1, int(ih * dw / max(1, iw)))
        thumb = cv2.resize(src, (dw, dh), interpolation=cv2.INTER_AREA)
        s = dw / float(iw)
        bgw = self.render_bgr.shape[1] if self.render_bgr is not None else iw
        bgh = self.render_bgr.shape[0] if self.render_bgr is not None else ih
        col = (0x5a, 0xb4, 0xff)   # RGB ffb45a -> BGR
        if self.renderer is not None:
            sprites = getattr(self.renderer.particles, 'sprites', None) or []
            for k, (x, y) in enumerate(self.renderer.particles.xy):
                R = 4.0
                if k < len(sprites):
                    try:
                        R = float(sprites[k][2])
                    except Exception:
                        pass
                px = int(x * (iw / bgw) * s)
                py = int(y * (ih / bgh) * s)
                b = max(4.0, R * s * 1.4)
                L = min(b, 7.0)
                for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                    qx = int(round(px + sx * b))
                    qy = int(round(py + sy * b))
                    cv2.line(thumb, (qx, qy), (int(round(qx - sx * L)), qy), col, 1)
                    cv2.line(thumb, (qx, qy), (qx, int(round(qy - sy * L))), col, 1)
        self._detection_img = thumb
        self.well_particle.set_frame(thumb)

    # ----- 04 导出 -----
    def _combo(self, values, current=None, width=None):
        cb = QComboBox()
        cb.addItems(values)
        if current is not None and current in values:
            cb.setCurrentText(current)
        cb.setFont(M.mono(12))
        cb.setStyleSheet(
            'QComboBox{background:%s;color:%s;border:1px solid %s;padding:2px 6px;}'
            'QComboBox:hover{border-color:%s;}'
            'QComboBox::drop-down{border:none;width:16px;}'
            'QComboBox QAbstractItemView{background:%s;color:%s;'
            'selection-background-color:%s;selection-color:%s;}'
            % (M.PLATE2, M.FG, M.RULE, M.ACID, M.PLATE2, M.FG, M.ACID, M.VOID))
        if width:
            cb.setFixedWidth(width)
        return cb

    def _build_export_page(self, body: QVBoxLayout):
        row = QHBoxLayout()
        row.setSpacing(14)
        body.addLayout(row)

        # ---- 列 1：裁切 ----
        c1 = QWidget()
        c1v = QVBoxLayout(c1)
        c1v.setContentsMargins(0, 0, 0, 0)
        c1v.setSpacing(4)
        self._subhead(c1v, '裁切设置', M.ORANGE)
        tip = QLabel('点「裁切模式」在成品预览上框选区域')
        tip.setFont(M.cjk(11))
        tip.setWordWrap(True)
        tip.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        c1v.addWidget(tip)
        r = QHBoxLayout()
        r.setSpacing(6)
        l = QLabel('比例')
        l.setFont(M.display(13, 'SemiBold Condensed'))
        l.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        r.addWidget(l)
        self.crop_ratio = self._combo(['FREE', '1:1', '4:3', '3:2', '16:9', '9:16'])
        r.addWidget(self.crop_ratio)
        c1v.addLayout(r)
        btns = QHBoxLayout()
        btns.setSpacing(4)
        for text, cb, color in (
                ('裁切模式', self.toggle_crop_mode, M.ORANGE),
                ('全选', self._crop_select_all, M.CYAN),
                ('居中比例', self._crop_center_ratio, M.CYAN),
                ('应用裁切', self._apply_crop, M.ACID),
                ('重置', self._reset_crop, M.ORANGE)):
            b = Pill(text=text, color=color, solid=False, width=68, height=22,
                     font=M.cjk(11), padx=4)
            b.clicked.connect(cb)
            btns.addWidget(b)
        c1v.addLayout(btns)
        self.crop_info = QLabel('裁切框未设置（使用整张图）')
        self.crop_info.setFont(M.mono(11, 'Medium'))
        self.crop_info.setStyleSheet('color:%s;border:0' % M.ACID)
        c1v.addWidget(self.crop_info)
        c1v.addStretch(1)
        row.addWidget(c1, 1)

        # ---- 列 2：输出格式 ----
        c2 = QWidget()
        c2v = QVBoxLayout(c2)
        c2v.setContentsMargins(0, 0, 0, 0)
        c2v.setSpacing(4)
        self._subhead(c2v, '输出格式', M.ACID)

        def add_row(label, widget):
            rr = QHBoxLayout()
            rr.setSpacing(8)
            lab = QLabel(label)
            lab.setFont(M.cjk(11))
            lab.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
            lab.setFixedWidth(58)
            rr.addWidget(lab)
            rr.addWidget(widget, 1)
            c2v.addLayout(rr)

        self.cb_aspect = self._combo(['SOURCE', '16:9', '9:16', '1:1'])
        add_row('画幅', self.cb_aspect)
        self.cb_framing = self._combo(['COVER', 'CONTAIN', 'STRETCH'])
        add_row('裁剪方式', self.cb_framing)
        self.cb_resolution = self._combo(['SOURCE'] + list(self._res_values))
        add_row('分辨率', self.cb_resolution)

        self._entries['custom_w'] = QLineEdit('1920')
        self._entries['custom_h'] = QLineEdit('1080')
        for e in (self._entries['custom_w'], self._entries['custom_h']):
            e.setFixedWidth(58)
            e.setFont(M.mono(11))
            e.setStyleSheet('QLineEdit{background:%s;color:%s;border:none;padding:2px 4px;}'
                            % (M.PLATE2, M.FG))
            e.editingFinished.connect(self._update_output_size_label)

        rw = QHBoxLayout()
        rw.setSpacing(6)
        l = QLabel('自定义尺寸')
        l.setFont(M.cjk(11))
        l.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        l.setFixedWidth(58)
        rw.addWidget(l)
        rw.addWidget(self._entries['custom_w'])
        x = QLabel('×')
        x.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        rw.addWidget(x)
        rw.addWidget(self._entries['custom_h'])
        rw.addWidget(QLabel('px'))
        rw.addStretch(1)
        c2v.addLayout(rw)

        self.cb_fps = self._combo(self._fps_values, '%g' % float(self.settings.fps))
        add_row('帧率', self.cb_fps)
        self.cb_aspect.currentTextChanged.connect(self._output_changed)
        self.cb_framing.currentTextChanged.connect(self._output_changed)
        self.cb_resolution.currentTextChanged.connect(self._output_changed)
        self.cb_fps.currentTextChanged.connect(self._output_changed)
        c2v.addStretch(1)
        row.addWidget(c2, 1)

        # ---- 列 3：编码 ----
        c3 = QWidget()
        c3v = QVBoxLayout(c3)
        c3v.setContentsMargins(0, 0, 0, 0)
        c3v.setSpacing(4)
        self._subhead(c3v, '编码与大小', M.ACID)
        self.cb_encoding = self._combo(list(ENCODING_IDS.keys()))
        self.cb_encoding.currentTextChanged.connect(self._output_changed)
        c3v.addWidget(self.cb_encoding)
        self.encoding_help = QLabel(ENCODING_HELP['compatible'])
        self.encoding_help.setFont(M.cjk(11))
        self.encoding_help.setWordWrap(True)
        self.encoding_help.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        c3v.addWidget(self.encoding_help)
        self.output_size_label = QLabel('载入图片后显示输出尺寸')
        self.output_size_label.setFont(M.mono(11, 'Medium'))
        self.output_size_label.setStyleSheet('color:%s;border:0' % M.CYAN)
        c3v.addWidget(self.output_size_label)
        c3v.addStretch(1)
        row.addWidget(c3, 1)

        # ---- 列 4：动作 ----
        c4 = QWidget()
        c4v = QVBoxLayout(c4)
        c4v.setContentsMargins(0, 0, 0, 0)
        c4v.setSpacing(6)
        self._subhead(c4v, '导出动作', M.ACID)
        self.export_btn = Pill(text='导出 MP4', color=M.ACID, solid=True,
                               width=128, height=32, font=M.cjk(13, 'Bold'))
        self.export_btn.clicked.connect(self.export_video)
        c4v.addWidget(self.export_btn)
        self.export_status = QLabel('准备就绪')
        self.export_status.setFont(M.cjk(11))
        self.export_status.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        c4v.addWidget(self.export_status)
        c4v.addStretch(1)
        row.addWidget(c4, 1)

        self._output_changed()

    def _output_changed(self, *args):
        enc = self.cb_encoding.currentText()
        self.encoding_help.setText(ENCODING_HELP.get(ENCODING_IDS.get(enc, 'compatible'), ''))
        try:
            self.settings.fps = float(self.cb_fps.currentText())
            self.timeline.fps = max(1, int(self.settings.fps))
        except Exception:
            pass
        self._update_output_size_label()

    def _custom_resolution(self):
        try:
            w = int(float(self._entries['custom_w'].text()))
            h = int(float(self._entries['custom_h'].text()))
            return (w, h) if w > 1 and h > 1 else None
        except Exception:
            return None

    def _output_size(self):
        from ane.renderer import output_size
        shape = (self.image_bgr.shape[:2] if self.image_bgr is not None
                 else (1080, 1920))
        return output_size(shape, self.cb_resolution.currentText(),
                           self.cb_aspect.currentText(),
                           self._custom_resolution())

    def _update_output_size_label(self, *args):
        if self.image_bgr is None:
            self.output_size_label.setText('载入图片后显示输出尺寸')
            return
        try:
            w, h = self._output_size()
            fps = float(self.cb_fps.currentText())
            dur = float(self.settings.duration)
            self.output_size_label.setText('%d × %d · %d 帧 · %.2fs'
                                           % (w, h, int(round(dur * fps)), dur))
        except Exception as exc:
            self.output_size_label.setText('—')

    # ----- 05 蒙版 -----
    def _build_mask_page(self, body: QVBoxLayout):
        tip = QLabel('在「成品预览」上单击逐点勾出多边形，双击闭合；'
                     '权重 < 1 抑制该处星点，> 1 增强。绘制不影响背景图。')
        tip.setFont(M.cjk(11))
        tip.setWordWrap(True)
        tip.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        body.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_mask = Pill(text='绘制蒙版', color=M.CYAN, solid=False,
                             width=92, height=24, font=M.cjk(12))
        self.btn_mask.clicked.connect(self.toggle_mask_mode)
        row.addWidget(self.btn_mask)
        for text, cb, color in (
                ('完成蒙版', self._mask_finish, M.CYAN),
                ('撤销点', self._mask_undo_point, M.FG),
                ('撤销面', self._mask_undo_region, M.FG),
                ('清空全部', self._mask_clear, M.ORANGE)):
            b = Pill(text=text, color=color, solid=False, width=76, height=24,
                     font=M.cjk(12))
            b.clicked.connect(cb)
            row.addWidget(b)
        row.addStretch(1)
        body.addLayout(row)

        wrow = QHBoxLayout()
        wrow.setSpacing(6)
        l = QLabel('蒙版权重')
        l.setFont(M.display(14, 'SemiBold Condensed'))
        l.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        wrow.addWidget(l)
        self.mask_weight = QLineEdit('0.3')
        self.mask_weight.setFixedWidth(56)
        self.mask_weight.setFont(M.mono(12))
        self.mask_weight.setStyleSheet(
            'QLineEdit{background:%s;color:%s;border:none;padding:2px 4px;}' % (M.PLATE2, M.CYAN))
        wrow.addWidget(self.mask_weight)
        note = QLabel('(0 = 关闭  ·  1 = 正常  ·  >1 = 增强)')
        note.setFont(M.cjk(11))
        note.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        wrow.addWidget(note)
        for label, val in (('默认', '0.3'), ('关闭', '0.0'),
                           ('增强 ×2', '2.0'), ('增强 ×4', '4.0')):
            b = Pill(text=label, color=M.CYAN, solid=False, width=64, height=22,
                     font=M.cjk(11), padx=4)
            b.clicked.connect(lambda v=val: self.mask_weight.setText(v))
            wrow.addWidget(b)
        wrow.addStretch(1)
        body.addLayout(wrow)

        self.mask_info = QLabel('蒙版：未设置（使用整张图）')
        self.mask_info.setFont(M.mono(12, 'Medium'))
        self.mask_info.setStyleSheet('color:%s;border:0' % M.ACID)
        body.addWidget(self.mask_info)
        body.addStretch(1)

    def _selected_weight(self) -> float:
        try:
            return max(0.0, min(8.0, float(self.mask_weight.text())))
        except Exception:
            return 1.0

    def toggle_mask_mode(self):
        if self.image_bgr is None:
            QMessageBox.information(self, '蒙版', '请先载入星云背景图。')
            return
        self._mask_mode = not self._mask_mode
        if self._mask_mode:
            if self._crop_mode:
                self.toggle_crop_mode()
            self._mask_points = []
            self._refresh_mask_overlay()
            self.btn_mask.set_active(True)
            self._set_status('●  蒙版模式：在成品预览上单击加点，双击闭合', M.ORANGE)
        else:
            self._mask_points = []
            self.btn_mask.set_active(False)
            self._set_status('●  就绪', M.ACID)
            self.well_final.view.set_overlay(None)

    def _mask_finish(self):
        if self._mask_mode and len(self._mask_points) >= 3:
            self.mask.add_region(list(self._mask_points), self._selected_weight())
            self._mask_points = []
            self._update_mask_info()
            self._refresh_mask_overlay()
            self._rebuild_renderer()
            self._request_preview()

    def _mask_undo_point(self):
        if self._mask_points:
            self._mask_points.pop()
            self._refresh_mask_overlay()

    def _mask_undo_region(self):
        self.mask.remove_last()
        self._update_mask_info()
        self._refresh_mask_overlay()
        if self.image_bgr is not None:
            self._rebuild_renderer()
            self._request_preview()

    def _mask_clear(self):
        self.mask.clear()
        self._mask_points = []
        self._update_mask_info()
        self._refresh_mask_overlay()
        if self.image_bgr is not None:
            self._rebuild_renderer()
            self._request_preview()

    def _update_mask_info(self):
        n = len(self.mask.regions)
        if n == 0:
            self.mask_info.setText('蒙版：未设置（使用整张图）')
        else:
            wsum = '/'.join('%g' % r.weight for r in self.mask.regions[:4])
            self.mask_info.setText('蒙版：%d 个区域 · 权重 %s' % (n, wsum))

    def _refresh_mask_overlay(self):
        if not self._mask_mode:
            return
        self.well_final.view.set_overlay(self._draw_mask_overlay)

    def _draw_mask_overlay(self, p: QPainter, rect: QRectF):
        pts = self._mask_points
        if not pts:
            return
        ih, iw = self.image_bgr.shape[:2]
        sx, sy = rect.width() / iw, rect.height() / ih
        poly = []
        for px_, py_ in pts:
            poly.append(QPointF(rect.left() + px_ * sx, rect.top() + py_ * sy))
        pen = QPen(QColor(M.CYAN), 2)
        p.setPen(pen)
        for i in range(len(poly)):
            p.drawLine(poly[i], poly[(i + 1) % len(poly)])
        p.setBrush(QColor(M.CYAN))
        for pt in poly:
            p.drawEllipse(pt, 3, 3)

    def _on_mask_press(self, pos, button):
        if not self._mask_mode or self.image_bgr is None:
            return False
        if button == Qt.MouseButton.RightButton:
            self._mask_undo_point()
            return True
        if button != Qt.MouseButton.LeftButton:
            return False
        u, v = pos
        ih, iw = self.image_bgr.shape[:2]
        self._mask_points.append((u * iw, v * ih))
        self._refresh_mask_overlay()
        return True

    # ---------- 成品预览鼠标事件：裁切 / 蒙版 ----------
    def _final_view_press(self, e):
        pos = e.position()
        view = self.well_final.view
        uv = view.map_pos(pos)
        if self._mask_mode and uv is not None:
            self._on_mask_press(uv, e.button())
            return
        if self._crop_mode and self.image_bgr is not None:
            if e.button() == Qt.MouseButton.LeftButton and uv is not None:
                ih, iw = self.image_bgr.shape[:2]
                x, y = uv[0] * iw, uv[1] * ih
                self._crop_drag = (x, y)
                self.crop_rect = [x, y, x, y]
                self._refresh_crop_overlay()
            return
        if e.button() == Qt.MouseButton.LeftButton and not view.has_frame:
            self.load_background()

    def _final_view_move(self, e):
        if self._crop_mode and self._crop_drag is not None and self.image_bgr is not None:
            uv = self.well_final.view.map_pos(e.position())
            if uv is None:
                return
            ih, iw = self.image_bgr.shape[:2]
            x, y = uv[0] * iw, uv[1] * ih
            x0, y0 = self._crop_drag
            r = self.crop_ratio.currentText()
            if r != 'FREE':
                try:
                    a, b = r.split(':')
                    ratio = float(a) / float(b)
                    w = abs(x - x0)
                    h = w / ratio
                    if abs(y - y0) > abs(x - x0) / max(ratio, 1e-6):
                        h = abs(y - y0)
                        w = h * ratio
                    x = x0 + math.copysign(w, x - x0 if x != x0 else 1)
                    y = y0 + math.copysign(h, y - y0 if y != y0 else 1)
                except Exception:
                    pass
            self.crop_rect = [min(x0, x), min(y0, y), max(x0, x), max(y0, y)]
            self._refresh_crop_overlay()

    def _final_view_release(self, e):
        if self._crop_mode and self._crop_drag is not None:
            self._crop_drag = None
            self._update_crop_info()
            self._refresh_crop_overlay()

    def _final_view_double(self, e):
        pos = e.position()
        uv = self.well_final.view.map_pos(pos)
        if self._mask_mode and uv is not None:
            ih, iw = self.image_bgr.shape[:2]
            self._mask_points.append((uv[0] * iw, uv[1] * ih))
            self._mask_finish()
            return
        if self._crop_mode and uv is not None and self.image_bgr is not None:
            self._crop_select_all()
            return

    def _crop_ratio_value(self):
        r = self.crop_ratio.currentText()
        if r == 'FREE':
            return None
        try:
            a, b = r.split(':')
            return float(a) / float(b)
        except Exception:
            return None

    def toggle_crop_mode(self):
        if self.image_bgr is None:
            QMessageBox.information(self, '裁切', '请先载入星云背景图。')
            return
        self._crop_mode = not self._crop_mode
        if self._crop_mode:
            if self._mask_mode:
                self.toggle_mask_mode()
            self.btn_crop.set_active(True)
            if self.crop_rect is None:
                ih, iw = self.image_bgr.shape[:2]
                w, h = iw * 0.7, ih * 0.7
                x0, y0 = (iw - w) / 2, (ih - h) / 2
                self.crop_rect = [x0, y0, x0 + w, y0 + h]
            self._set_status('●  裁切模式：在成品预览上拖动框选，完成后点「应用裁切」', M.ORANGE)
            self._refresh_crop_overlay()
        else:
            self.btn_crop.set_active(False)
            self.well_final.view.set_overlay(None)
            self._set_status('●  就绪', M.ACID)
        self._update_crop_info()

    def _crop_select_all(self):
        if self.image_bgr is None:
            return
        ih, iw = self.image_bgr.shape[:2]
        self.crop_rect = [0.0, 0.0, float(iw), float(ih)]
        self._update_crop_info()
        if self._crop_mode:
            self._refresh_crop_overlay()

    def _crop_center_ratio(self):
        if self.image_bgr is None:
            return
        ih, iw = self.image_bgr.shape[:2]
        ratio = self._crop_ratio_value()
        if ratio is None:
            self._crop_select_all()
            return
        w, h = iw, iw / ratio
        if h > ih:
            h, w = ih, ih * ratio
        x0, y0 = (iw - w) / 2, (ih - h) / 2
        self.crop_rect = [x0, y0, x0 + w, y0 + h]
        self._update_crop_info()
        if self._crop_mode:
            self._refresh_crop_overlay()

    def _update_crop_info(self):
        if getattr(self, 'crop_info', None) is None:
            return
        if self.image_bgr is None:
            self.crop_info.setText('裁切框未设置（使用整张图）')
            return
        ih, iw = self.image_bgr.shape[:2]
        if self.crop_rect is None:
            self.crop_info.setText('裁切框未设置（使用整张图）')
        else:
            x0, y0, x1, y1 = self.crop_rect
            self.crop_info.setText('裁切框：%d × %d @ (%d, %d)'
                                   % (int(x1 - x0), int(y1 - y0), int(x0), int(y0)))

    def _refresh_crop_overlay(self):
        if not self._crop_mode:
            return
        self.well_final.view.set_overlay(self._draw_crop_overlay)

    def _draw_crop_overlay(self, p: QPainter, rect: QRectF):
        if self.image_bgr is None:
            return
        ih, iw = self.image_bgr.shape[:2]
        sx, sy = rect.width() / iw, rect.height() / ih
        x0, y0, x1, y1 = self.crop_rect
        rx0, ry0 = rect.left() + x0 * sx, rect.top() + y0 * sy
        rx1, ry1 = rect.left() + x1 * sx, rect.top() + y1 * sy
        # 暗化外部
        p.setBrush(QColor(0, 0, 0, 140))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(rect.left(), rect.top(), rect.width(), ry0 - rect.top()))
        p.drawRect(QRectF(rect.left(), ry1, rect.width(), rect.bottom() - ry1))
        p.drawRect(QRectF(rect.left(), ry0, rx0 - rect.left(), ry1 - ry0))
        p.drawRect(QRectF(rx1, ry0, rect.right() - rx1, ry1 - ry0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(M.ACID), 2))
        p.drawRect(QRectF(rx0, ry0, rx1 - rx0, ry1 - ry0))

    def _apply_crop(self):
        if self.image_bgr is None:
            return
        ih, iw = self.image_bgr.shape[:2]
        if self.crop_rect is None:
            self.render_bgr = self.image_bgr
        else:
            x0, y0, x1, y1 = self.crop_rect
            x0, y0 = max(0, int(round(x0))), max(0, int(round(y0)))
            x1, y1 = min(iw, int(round(x1))), min(ih, int(round(y1)))
            if x1 - x0 < 16 or y1 - y0 < 16:
                QMessageBox.warning(self, '裁切无效', '裁切区域太小，请重新框选。')
                return
            self.render_bgr = self.image_bgr[y0:y1, x0:x1].copy()
            if self.star_bgr is not None:
                sh, sw = self.star_bgr.shape[:2]
                self.star_bgr = self.star_bgr[max(0, min(y0, sh - 1)):min(y1, sh),
                                              max(0, min(x0, sw - 1)):min(x1, sw)].copy()
        if self._crop_mode:
            self.toggle_crop_mode()
        self._update_crop_info()
        self._update_output_size_label()
        self._rebuild_renderer()
        self._request_preview()

    def _reset_crop(self):
        self.crop_rect = None
        self.render_bgr = self.image_bgr
        self._update_crop_info()
        self._update_output_size_label()
        if self.image_bgr is not None:
            self._rebuild_renderer()
            self._request_preview()
        if self._crop_mode:
            self._refresh_crop_overlay()

    # ---------- 全屏预览 ----------
    def open_fullscreen(self, which='final'):
        if self.renderer is None:
            return
        win = FullscreenWindow(self, which)
        win.set_frame(self._last_frames.get(which))
        win.show()
        self._fullscreen[which] = win

    # ---------- 预设 ----------
    def save_preset(self, path: str | None = None):
        if self.image_bgr is None:
            QMessageBox.information(self, '保存预设', '请先载入背景图。')
            return
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, '保存预设', 'look.ane.json', '预设 (*.ane.json);;JSON (*.json)')
        if not path:
            return
        try:
            payload = {
                'format_version': 2,
                'render': self.settings.to_dict(),
                'mask': self.mask.to_dict(),
                'output': {
                    'aspect': self.cb_aspect.currentText(),
                    'framing': self.cb_framing.currentText(),
                    'resolution': self.cb_resolution.currentText(),
                    'fps': self.cb_fps.currentText(),
                    'encoding': ENCODING_IDS.get(self.cb_encoding.currentText(), 'compatible'),
                    'custom_w': self._entries['custom_w'].text(),
                    'custom_h': self._entries['custom_h'].text(),
                },
            }
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                  encoding='utf-8')
            self._set_sub('已保存 %s' % os.path.basename(path), M.ACID)
        except Exception as exc:
            QMessageBox.critical(self, '保存失败', '%s: %s' % (type(exc).__name__, exc))

    def load_preset(self, path: str | None = None):
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, '载入预设', '', '预设 (*.ane.json *.json)')
        if not path:
            return
        try:
            from ane.renderer import (RenderSettings, StarMask, norm_aspect,
                                      norm_framing, norm_resolution)
            data = json.loads(Path(path).read_text(encoding='utf-8'))
            render_data = data.get('render', data)
            output_data = data.get('output', {})
            loaded = RenderSettings.from_dict(render_data)
            self.settings = loaded
            self.mask = StarMask.from_dict(data.get('mask'))
            self._update_mask_info()
            if self._mask_mode:
                self.toggle_mask_mode()

            if output_data.get('fps'):
                self.cb_fps.setCurrentText(str(output_data.get('fps')))
            self.cb_aspect.setCurrentText(norm_aspect(
                output_data.get('aspect', 'SOURCE')))
            self.cb_resolution.setCurrentText(norm_resolution(
                output_data.get('resolution', 'SOURCE')))
            if output_data.get('custom_w'):
                self._entries['custom_w'].setText(str(output_data.get('custom_w')))
            if output_data.get('custom_h'):
                self._entries['custom_h'].setText(str(output_data.get('custom_h')))
            default_framing = {'cover': 'COVER', 'contain': 'CONTAIN',
                               'stretch': 'STRETCH'}.get(loaded.framing, 'COVER')
            self.cb_framing.setCurrentText(norm_framing(
                output_data.get('framing', default_framing)))
            enc = output_data.get('encoding', 'compatible')
            for label, key in ENCODING_IDS.items():
                if key == enc:
                    self.cb_encoding.setCurrentText(label)
                    break

            if hasattr(self, 'timeline'):
                self.timeline.set_duration(self.settings.duration)
                self.timeline.fps = max(1, int(self.settings.fps))
                self.timeline.reload_from_settings(self.settings)
            self._push_settings_to_widgets()
            self.clock.set_duration(self.settings.duration)
            self._assign_combo_settings()
            self._update_output_size_label()
            if self.image_bgr is not None:
                self._rebuild_renderer()
                self._request_preview()
            self._set_sub('已载入预设 %s' % os.path.basename(path), M.ACID)
        except Exception as exc:
            QMessageBox.critical(self, '预设载入失败', '%s: %s' % (type(exc).__name__, exc))

    def _assign_combo_settings(self):
        """把下拉框的当前值同步回 settings（供重建渲染器用）。"""
        fmap = {'SOURCE': 'cover', 'COVER': 'cover', 'CONTAIN': 'contain',
                'STRETCH': 'stretch'}
        self.settings.framing = fmap.get(self.cb_framing.currentText(), 'cover')
        try:
            self.settings.fps = float(self.cb_fps.currentText())
        except Exception:
            pass

    # ---------- 导出 ----------
    def export_video(self, path: str | None = None):
        if self.renderer is None:
            QMessageBox.information(self, '导出', '请先载入背景图。')
            return
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, '导出视频', 'output.mp4', '视频 (*.mp4)')
        if not path:
            return
        try:
            from ane.renderer import export_video, output_size
            self._assign_combo_settings()
            self.renderer.settings = self.settings
            size = self._output_size()
            enc = ENCODING_IDS.get(self.cb_encoding.currentText(), 'compatible')
            fps = max(1, int(round(float(self.cb_fps.currentText()))))

            dlg = QProgressDialog('正在导出…', '取消', 0, 100, self)
            dlg.setWindowModality(Qt.WindowModality.WindowModal)
            dlg.setMinimumDuration(0)
            cancelled = {'v': False}

            def on_progress(frac):
                dlg.setValue(int(frac * 100))
                app = QApplication.instance()
                if app:
                    app.processEvents()
                if dlg.wasCanceled():
                    cancelled['v'] = True

            self.progress.set_progress(0.01)
            export_video(self.renderer, path, size, fps,
                         cancelled=lambda: cancelled['v'],
                         progress=on_progress,
                         encoding=enc)
            self.progress.set_progress(1.0 if not cancelled['v'] else 0.0)
            dlg.close()
            self.export_status.setText('已导出 %s' % os.path.basename(path))
            if not cancelled['v']:
                QMessageBox.information(self, '导出完成', path)
            else:
                self.export_status.setText('已取消')
        except Exception as exc:
            QMessageBox.critical(self, '导出失败', '%s: %s' % (type(exc).__name__, exc))

    def closeEvent(self, e):
        self._preview_timer.stop()
        self.clock.pause()
        self.bridge.stop()
        super().closeEvent(e)


class FullscreenWindow(QWidget):
    """全屏预览窗口：黑底居中显示所选层的实时帧。Esc 或双击关闭。"""

    def __init__(self, main, which='final'):
        super().__init__(None, Qt.WindowType.Window)
        self.main = main
        self._which = which
        self.setWindowTitle('全屏预览 · %s' % which)
        self.setStyleSheet('background:#000000')
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.resize(max(640, main.width()), max(400, main.height()))
        self._view = FrameView()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._view)
        self._view.set_overlay(self._hint)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)

    def _hint(self, p, rect):
        p.setFont(M.cjk(12))
        p.setPen(QColor(M.MUTED_TEXT))
        p.drawText(QRectF(12, 8, 400, 20), Qt.AlignmentFlag.AlignLeft,
                   '全屏预览 · 按 Esc 退出')

    def set_frame(self, bgr):
        if bgr is not None:
            self._view.set_frame(bgr)

    def closeEvent(self, e):
        self.main._fullscreen.pop(self._which, None)
        super().closeEvent(e)


if __name__ == '__main__':
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    for arg in sys.argv[1:]:
        if os.path.isfile(arg):
            QTimer.singleShot(200, lambda p=arg: w.load_background(p))
            break
    sys.exit(app.exec())
