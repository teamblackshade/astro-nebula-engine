"""预览井 —— PyQt6 版。

**关键结论（实测）**：不需要 OpenGL。
Tk 版必须用 WGL 是因为 Tk 的 PhotoImage 走软件贴图；Qt 的 QPainter 本身硬件加速：
    746x476 0.33ms / 1280x720 0.81ms / 1920x1080 1.73ms / 3840x2160 8.31ms
"""
from __future__ import annotations

import numpy as np

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

import qt_marathon as M


class FrameView(QWidget):
    """纯 QPainter 的帧显示控件：保持宽高比居中显示，黑底。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pm = None
        self._bgr = None
        self._image_rect = QRectF()
        self._overlay = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMinimumSize(40, 30)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)

    def set_overlay(self, fn):
        """fn(painter, image_rect) 在图像上绘制叠加层（裁切框 / 蒙版点）。"""
        self._overlay = fn
        self.update()

    def set_frame(self, bgr: np.ndarray | None):
        if bgr is None:
            self._pm = None
            self._bgr = None
            self.update()
            return
        self._bgr = bgr
        h, w = bgr.shape[:2]
        if w < 1 or h < 1:
            return
        bgr_c = np.ascontiguousarray(bgr)
        qi = QImage(bgr_c.data, w, h, w * 3, QImage.Format.Format_BGR888)
        self._pm = QPixmap.fromImage(qi)
        self.update()

    def clear(self):
        self._pm = None
        self._bgr = None
        self.update()

    @property
    def has_frame(self) -> bool:
        return self._pm is not None

    @property
    def image_rect(self) -> QRectF:
        return self._image_rect

    def map_pos(self, pos):
        """控件坐标 -> 图像归一化坐标 (u, v) ∈ [0,1]；在图像外返回 None。"""
        r = self._image_rect
        if r.width() <= 0 or r.height() <= 0:
            return None
        if not r.contains(pos):
            return None
        return ((pos.x() - r.left()) / r.width(),
                (pos.y() - r.top()) / r.height())

    def paintEvent(self, e):
        p = QPainter(self)
        r = self.rect()
        # 图像区纯黑（用户要求：预览井始终纯黑）
        p.fillRect(r, QColor('#000000'))
        if self._pm is None or self._pm.isNull():
            self._image_rect = QRectF()
            p.end()
            return

        pm = self._pm
        iw, ih = pm.width(), pm.height()
        if iw < 1 or ih < 1:
            p.end()
            return

        scale = min(r.width() / iw, r.height() / ih)
        dw = max(1, int(iw * scale))
        dh = max(1, int(ih * scale))
        x = r.left() + (r.width() - dw) // 2
        y = r.top() + (r.height() - dh) // 2
        self._image_rect = QRectF(x, y, dw, dh)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, scale < 1.0)
        p.drawPixmap(QRectF(x, y, dw, dh), pm, QRectF(0, 0, iw, ih))

        if self._overlay is not None:
            p.save()
            try:
                self._overlay(p, self._image_rect)
            finally:
                p.restore()
        p.end()


class PreviewWell(QWidget):
    """一个预览井：圆角面板 + 标题栏 + 图像区。"""

    loadRequested = pyqtSignal()
    fullscreenRequested = pyqtSignal()
    filesDropped = pyqtSignal(list)

    HEADER_H = 22

    def __init__(self, title: str, color: str, kind: str = 'final', parent=None):
        super().__init__(parent)
        self._title = title
        self._color = color
        self._kind = kind
        self._placeholder = ('把星图拖到这里\n或点「载入背景图」'
                             if kind == 'final' else '')
        self._btn_rects = {}
        self.setAcceptDrops(True)
        self.setMinimumSize(160, 120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        v = QVBoxLayout(self)
        v.setContentsMargins(9, 7 + self.HEADER_H, 9, 9)
        v.setSpacing(0)
        self.view = FrameView()
        v.addWidget(self.view, 1)

    def set_frame(self, bgr):
        self.view.set_frame(bgr)

    def clear(self):
        self.view.clear()

    @property
    def has_frame(self) -> bool:
        return self.view.has_frame

    def _header_buttons(self):
        btns = []
        if self._kind == 'final':
            btns.append(('载入背景图', 'load'))
        elif self._kind == 'particle':
            btns.append(('载入星点图', 'star'))
        btns.append(('⛶ 全屏', 'fullscreen'))
        return btns

    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.MouseButton.LeftButton:
            for key, rect in self._btn_rects.items():
                if rect.contains(pos):
                    if key == 'load':
                        self.loadRequested.emit()
                    elif key == 'fullscreen':
                        self.fullscreenRequested.emit()
                    elif key == 'star':
                        self.loadRequested.emit()
                    return
            if self._kind == 'final' and not self.view.has_frame:
                self.loadRequested.emit()

    # ---------- 拖放 ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = []
        for url in e.mimeData().urls():
            p = url.toLocalFile()
            if p:
                paths.append(p)
        if paths:
            self.filesDropped.emit(paths)
            e.acceptProposedAction()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._btn_rects = {}

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()

        M.paint_round(p, QRectF(r), 10, fill=QColor(M.PLATE),
                      outline=QColor(M.PLATE), bw=1)

        p.setFont(M.cjk(14, 'Bold'))
        p.setPen(QColor(self._color))
        p.drawText(QRectF(9, 4, max(0, r.width() - 180), self.HEADER_H),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self._title)

        p.setFont(M.cjk(11))
        bx = r.width() - 9
        self._btn_rects = {}
        for text, key in reversed(self._header_buttons()):
            tw = M.text_width(text, M.cjk(11))
            bx -= tw
            rect = QRectF(bx, 4, tw + 2, self.HEADER_H)
            p.setPen(QColor(M.ACID))
            p.drawText(rect,
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       text)
            self._btn_rects[key] = rect.adjusted(-3, -4, 3, 4)
            bx -= 10

        if self._placeholder and not self.view.has_frame:
            p.setFont(M.cjk(15))
            p.setPen(QColor(M.MUTED_TEXT))
            p.drawText(QRectF(r.left(), r.top() + self.HEADER_H,
                              r.width(), r.height() - self.HEADER_H),
                       Qt.AlignmentFlag.AlignCenter, self._placeholder)
        p.end()
