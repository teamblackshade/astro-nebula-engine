"""AstroNebulaEngine —— PyQt6 主窗口。

结构完全沿用 Tk 版（main.py）：
- 顶栏：酸绿色带字标 + 状态 + 保存预设 + 常驻进度线
- 主区：三个可拖拽分隔的预览井（成品 / 星云 / 粒子）
- 底栏：五个检查器页签（01 星场 / 02 运动 / 03 时间 / 04 导出 / 05 蒙版）
  + 上下可拖的分隔条

视觉零改动。改的只有：
- 真字重（不是合成粗体）
- 真 DPI 感知（Qt 原生）
- 删掉 260 行 WGL hack（QOpenGLWidget 替代）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import cv2
import numpy as np

from PyQt6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QImage, QKeySequence, QPainter, QPen,
                         QPixmap, QShortcut)
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                             QMainWindow, QMessageBox, QPushButton, QSizePolicy,
                             QSplitter, QVBoxLayout, QWidget)

import qt_marathon as M
from qt_preview import PreviewWell
from qt_render_bridge import PlaybackClock, RenderBridge
from qt_widgets import Bar, Block, Pill, Readout, SectionTag, Slider

APP_DIR = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
APP_TITLE = 'AstroNebulaEngine · 星图粒子引擎 V2.5'

INSPECTOR_TABS = [
    ('stars', '星场', M.ACID),
    ('motion', '运动', M.CYAN),
    ('timing', '时间', M.MAGENTA),
    ('export', '导出', M.ORANGE),
    ('mask', '蒙版', '#7B5CFF'),
]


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
        # 左侧直角、右侧切角（与 Tk 版 corners=(0,1,1,0) 一致）
        M.paint_chamfer(p, QRectF(0, 0, w, h), 10,
                        fill=QColor(M.ACID), outline=None,
                        corners=(False, True, True, False))
        M.tracked_text(p, 14, h / 2, self.TEXT, self._font, QColor(M.VOID), 2.0)
        # 右端编号块（反白，左切角）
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

        # 页签行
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

        # 页面容器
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
        self.setWindowTitle(APP_TITLE)
        self.resize(1560, 940)
        self.setMinimumSize(1340, 760)
        self.setStyleSheet('QMainWindow{background:%s}' % M.VOID)

        self.settings = None
        self.renderer = None
        self.image_bgr = None
        self.star_bgr = None
        self.image_path = None
        # 播放头初始值放在动画中段：t=0 时淡入还没开始，画面是全黑的，
        # 会让用户以为载入失败。放在 40% 处能立刻看到画面。
        self._playhead = 0.0
        self._playing = False
        self._load_path = None

        # 渲染桥：后台线程 + 结果回传
        self.bridge = RenderBridge(self)
        self.bridge.frameReady.connect(self._on_frame)
        self.bridge.errorOccurred.connect(self._on_render_error)
        self.clock = PlaybackClock(self, duration=6.0)
        self.clock.tick.connect(self._on_clock_tick)

        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(10, 0, 10, 8)
        v.setSpacing(0)

        # ---- 顶栏 ----
        self.header = HeaderBar()
        self.header.save_preset.connect(self.save_preset)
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

        # 预览区
        self.stage = QWidget()
        sv = QVBoxLayout(self.stage)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(6)

        # 工具条
        tools = QWidget()
        tools.setFixedHeight(24)
        th = QHBoxLayout(tools)
        th.setContentsMargins(8, 0, 8, 0)
        th.setSpacing(12)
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

        # 快捷键
        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._on_space)
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._step_frame(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._step_frame(1))

        self.bridge.start()
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(33)
        self._preview_timer.timeout.connect(self._request_preview)
        self._preview_timer.start()

    # ---------- 渲染 ----------
    def load_background(self, path: str | None = None):
        """载入背景图并建渲染器。"""
        from PyQt6.QtWidgets import QFileDialog
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, '载入星云背景图', '',
                '图片 (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.fits);;所有文件 (*)')
        if not path:
            return
        try:
            from ane.io_fits import load_fits_to_bgr
            from ane.renderer import NebulaRenderer, RenderSettings

            ext = os.path.splitext(path)[1].lower()
            if ext in ('.fits', '.fit', '.fts'):
                img = load_fits_to_bgr(path)
            else:
                # 中文路径必须走 imdecode
                data = np.fromfile(path, dtype=np.uint8)
                img = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
            if img is None:
                QMessageBox.warning(self, '载入失败', '无法解码：%s' % path)
                return

            self.image_bgr = img
            self.image_path = path
            self.settings = RenderSettings()

            # 自动查找同名星点图：ic1848-base.png -> ic1848-stars.png
            star_path = self._find_star_image(path)
            self.star_bgr = None
            if star_path:
                try:
                    sdata = np.fromfile(star_path, dtype=np.uint8)
                    self.star_bgr = cv2.imdecode(sdata, cv2.IMREAD_COLOR) if sdata.size else None
                except Exception:
                    self.star_bgr = None

            self.renderer = NebulaRenderer(img, self.settings,
                                           star_image_bgr=self.star_bgr)
            self.renderer.detect_particles()
            self.bridge.set_renderer(self.renderer)

            # 播放头放到动画中段，避开 t=0 的全黑淡入
            self.clock.set_duration(self.settings.duration)
            self._playhead = self.settings.duration * 0.4
            self.clock.seek(self._playhead)

            h, w = img.shape[:2]
            n_stars = len(self.renderer.particles.xy)
            self.header.set_status('●  已载入 %s' % os.path.basename(path), M.ACID)
            self.header.set_sub('%d × %d · %d 颗星' % (w, h, n_stars))
            self.file_label.setText('%s · %d × %d' % (os.path.basename(path), w, h))
            if self.star_bgr is not None:
                self.star_label.setText('星点图：%s' % os.path.basename(star_path))
            else:
                self.star_label.setText('星点图：未找到（已从背景图检测 %d 颗）' % n_stars)
            self._request_preview()
        except Exception as exc:
            QMessageBox.critical(self, '载入失败', '%s: %s' % (type(exc).__name__, exc))

    @staticmethod
    def _find_star_image(path: str) -> str | None:
        """找同名星点图：xxx-base.png -> xxx-stars.png，也试 xxx_stars.png。"""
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

    def _request_preview(self):
        if self.renderer is None:
            return
        # 预览尺寸跟随成品井的实际像素尺寸
        w = max(320, self.well_final.view.width())
        h = max(180, self.well_final.view.height())
        # 上限 1280：再大对预览没有意义，只会拖慢
        scale = min(1.0, 1280.0 / max(w, h))
        size = (max(2, int(w * scale)), max(2, int(h * scale)))
        self.bridge.request(self._playhead, size)

    def _on_frame(self, final, nebula, star, t):
        self.well_final.set_frame(final)
        self.well_nebula.set_frame(nebula)
        self.well_particle.set_frame(star)
        fps = self.bridge.fps
        if fps > 0:
            self.fps_label.setText('GPU  PREVIEW  %.0f FPS' % fps)

    def _on_render_error(self, msg: str):
        self.header.set_status('●  渲染错误', M.ORANGE)
        self.header.set_sub(msg[:80], M.ORANGE)

    def _on_clock_tick(self, t: float):
        self._playhead = t
        self._request_preview()

    def _on_space(self):
        self._playing = not self._playing
        if self._playing:
            self.clock.play()
        else:
            self.clock.pause()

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

    def _fill_page(self, key: str, body: QVBoxLayout):
        if key == 'stars':
            cols = QHBoxLayout()
            cols.setSpacing(16)
            self._star_cols = []
            for _ in range(3):
                c = QWidget()
                cv = QVBoxLayout(c)
                cv.setContentsMargins(0, 0, 0, 0)
                cv.setSpacing(2)
                cv.addStretch(1)
                cols.addWidget(c, 1)
                self._star_cols.append(c)
            body.addLayout(cols)
            self._slider(self._star_cols[0], '亮度阈值', 30, 250, 1, 150,
                         M.ACID, '越高星越少')
            self._slider(self._star_cols[0], '星点上限', 0, 3000, 10, 900,
                         M.ACID, '0 = 不限')
            self._slider(self._star_cols[1], '最小半径', 1, 10, 1, 2,
                         M.ACID, 'px')
            self._slider(self._star_cols[1], '最大半径', 1, 20, 1, 5,
                         M.ACID, 'px')
            self._slider(self._star_cols[2], '闪烁', 0, 1, 0.05, 0,
                         M.ACID, '0 = 恒定')
            self._slider(self._star_cols[2], '星芒', 0, 1, 0.05, 0,
                         M.ACID, '0 = 无')
        elif key == 'motion':
            row = QHBoxLayout()
            row.setSpacing(18)
            self._motion_cols = []
            for _ in range(2):
                c = QWidget()
                cv = QVBoxLayout(c)
                cv.setContentsMargins(0, 0, 0, 0)
                cv.setSpacing(2)
                cv.addStretch(1)
                row.addWidget(c, 1)
                self._motion_cols.append(c)
            body.addLayout(row)
            left = self._motion_cols[0]
            right = self._motion_cols[1]
            self._subhead(left, '星点运动', M.CYAN, '独立曲线')
            for name, lo, hi, st, dv, unit in (
                    ('速度', 0, 1.5, 0.05, 0.28, '×'),
                    ('旋转', -45, 45, 1, 0, '°'),
                    ('初始 X', -1000, 1000, 5, 0, 'px'),
                    ('初始 Y', -1000, 1000, 5, 0, 'px')):
                self._slider(left, name, lo, hi, st, dv, M.CYAN, unit)
            self._subhead(right, '星云运动', M.MAGENTA, '独立曲线')
            for name, lo, hi, st, dv, unit in (
                    ('速度', 0, 1.0, 0.05, 0.18, '×'),
                    ('旋转', -30, 30, 1, 0, '°'),
                    ('初始 X', -500, 500, 5, 0, 'px'),
                    ('初始 Y', -500, 500, 5, 0, 'px')):
                self._slider(right, name, lo, hi, st, dv, M.MAGENTA, unit)
        elif key == 'timing':
            from qt_timeline import TimelineWidget
            self.timeline = TimelineWidget()
            body.addWidget(self.timeline, 1)
        elif key == 'export':
            self._build_export_page(body)
        elif key == 'mask':
            tip = QLabel('在「成品预览」上双击添加蒙版区域，右键删除。\n'
                         '权重 < 1 抑制该处星点，> 1 增强。')
            tip.setFont(M.cjk(12))
            tip.setWordWrap(True)
            tip.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
            body.addWidget(tip)
            body.addStretch(1)

    def _build_export_page(self, body: QVBoxLayout):
        from PyQt6.QtWidgets import QComboBox, QLineEdit
        grid = QWidget()
        g = QVBoxLayout(grid)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(6)

        rows = [
            ('画幅', ['SOURCE', '16:9', '9:16', '1:1']),
            ('裁剪方式', ['COVER', 'CONTAIN', 'STRETCH']),
            ('分辨率', ['SOURCE', '720p', '1080p', '1440p', '2160p', 'CUSTOM']),
        ]
        self._combos = {}
        for label, values in rows:
            r = QWidget()
            rh = QHBoxLayout(r)
            rh.setContentsMargins(0, 0, 0, 0)
            rh.setSpacing(10)
            lab = QLabel(label)
            lab.setFont(M.cjk(12))
            lab.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
            lab.setFixedWidth(70)
            rh.addWidget(lab)
            cb = QComboBox()
            cb.addItems(values)
            cb.setFont(M.mono(12))
            cb.setStyleSheet(
                'QComboBox{background:%s;color:%s;border:1px solid %s;'
                'padding:3px 8px;}'
                'QComboBox:hover{border-color:%s;}'
                'QComboBox::drop-down{border:none;width:18px;}'
                'QComboBox QAbstractItemView{background:%s;color:%s;'
                'selection-background-color:%s;selection-color:%s;}'
                % (M.PLATE2, M.FG, M.RULE, M.ACID, M.PLATE2, M.FG, M.ACID, M.VOID))
            rh.addWidget(cb, 1)
            self._combos[label] = cb
            g.addWidget(r)

        body.addWidget(grid)
        export_btn = Pill(text='导出视频', color=M.ACID, solid=True,
                          width=140, height=32, font=M.cjk(13, 'Bold'))
        export_btn.clicked.connect(self.export_video)
        body.addWidget(export_btn)
        body.addStretch(1)

    def _slider(self, parent: QWidget, label: str, low, high, step, default,
                color, sub='') -> Slider:
        s = Slider(label=label, low=low, high=high, step=step,
                   default=default, color=color, sub=sub)
        lay = parent.layout()
        # 插在 stretch 之前，让滑块贴顶排列
        lay.insertWidget(lay.count() - 1, s)
        return s

    def _subhead(self, parent: QWidget, text: str, color, cn=''):
        tag = SectionTag(text=text, color=color, cn=cn)
        lay = parent.layout()
        lay.insertWidget(lay.count() - 1, tag)
        return tag

    # ---------- 行为 ----------
    def _step_frame(self, delta: int):
        if self.renderer is None:
            return
        fps = max(1.0, float(self.settings.fps if self.settings else 30))
        self._playhead = max(0.0, min(self.clock.duration,
                                     self._playhead + delta / fps))
        self.clock.seek(self._playhead)
        self._request_preview()

    def save_preset(self):
        """保存预设为 .ane.json。"""
        from PyQt6.QtWidgets import QFileDialog
        if self.settings is None:
            QMessageBox.information(self, '保存预设', '请先载入背景图。')
            return
        path, _ = QFileDialog.getSaveFileName(
            self, '保存预设', 'look.ane.json', '预设 (*.ane.json);;JSON (*.json)')
        if not path:
            return
        try:
            import json
            # 把曲线节点也写进去
            if hasattr(self, 'timeline'):
                self.settings.speed_keys = self.timeline.keys('star')
                self.settings.bg_speed_keys = self.timeline.keys('bg')
            payload = {
                'format_version': 2,
                'render': self.settings.to_dict(),
                'output': {
                    'aspect': 'SOURCE',
                    'framing': 'COVER',
                    'resolution': '1080p',
                    'fps': str(int(self.settings.fps)),
                },
            }
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            self.header.set_sub('已保存 %s' % os.path.basename(path), M.ACID)
        except Exception as exc:
            QMessageBox.critical(self, '保存失败', '%s: %s' % (type(exc).__name__, exc))

    def export_video(self):
        """导出 mp4。"""
        from PyQt6.QtWidgets import QFileDialog
        if self.renderer is None:
            QMessageBox.information(self, '导出', '请先载入背景图。')
            return
        path, _ = QFileDialog.getSaveFileName(
            self, '导出视频', 'output.mp4', '视频 (*.mp4)')
        if not path:
            return
        try:
            from ane.renderer import export_video
            from PyQt6.QtWidgets import QProgressDialog
            if hasattr(self, 'timeline'):
                self.settings.speed_keys = self.timeline.keys('star')
                self.settings.bg_speed_keys = self.timeline.keys('bg')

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

            from ane.renderer import output_size
            size = output_size(self.image_bgr.shape[:2], '1080p', 'SOURCE', 'COVER')
            self.progress.set_progress(0.01)
            export_video(self.renderer, path, size,
                         max(1, int(self.settings.fps)),
                         cancelled=lambda: cancelled['v'],
                         progress=on_progress,
                         encoding='rgb_lossless')
            self.progress.set_progress(1.0)
            dlg.close()
            QMessageBox.information(self, '导出完成', path)
        except Exception as exc:
            QMessageBox.critical(self, '导出失败', '%s: %s' % (type(exc).__name__, exc))

    def closeEvent(self, e):
        self._preview_timer.stop()
        self.clock.pause()
        self.bridge.stop()
        super().closeEvent(e)


if __name__ == '__main__':
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    if '--shot' in sys.argv:
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_main.png')

        def grab():
            w.grab().save(out)
            print('saved', out)
            app.quit()

        QTimer.singleShot(1200, grab)
    sys.exit(app.exec())
