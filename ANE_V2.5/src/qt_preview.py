"""预览井 —— PyQt6 版。

**关键结论（实测）**：不需要 OpenGL。

Tk 版必须用 WGL，因为 Tk 的 PhotoImage 走软件贴图路径，1080p 每帧 46ms。
但 Qt 的 QPainter 本身就是硬件加速的，实测：

    746x476    0.33 ms
    1280x720   0.81 ms
    1920x1080  1.73 ms
    3840x2160  8.31 ms

比 GL 方案更快，而且没有 GL 上下文、profile、固定管线这些坑。
（实测发现 PyOpenGL 在 Qt 上下文里 glEnd() 会直接崩进程，0xC0000409。）

所以整个 wgl_preview.py 的 260 行可以彻底删掉。
"""
from __future__ import annotations

import numpy as np

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

import qt_marathon as M


class FrameView(QWidget):
    """纯 QPainter 的帧显示控件。

    保持宽高比居中显示，黑底。比 GL 版简单得多，也更快。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pm = None
        self._bgr = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMinimumSize(40, 30)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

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
        # numpy BGR -> QImage（零拷贝引用，QPixmap 时拷一次）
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

    def paintEvent(self, e):
        p = QPainter(self)
        r = self.rect()
        # 图像区纯黑（用户明确要求：预览井始终纯黑）
        p.fillRect(r, QColor('#000000'))
        if self._pm is None or self._pm.isNull():
            p.end()
            return

        pm = self._pm
        iw, ih = pm.width(), pm.height()
        if iw < 1 or ih < 1:
            p.end()
            return

        # 保持宽高比居中
        scale = min(r.width() / iw, r.height() / ih)
        dw = max(1, int(iw * scale))
        dh = max(1, int(ih * scale))
        x = r.left() + (r.width() - dw) // 2
        y = r.top() + (r.height() - dh) // 2
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, scale < 1.0)
        p.drawPixmap(QRectF(x, y, dw, dh), pm, QRectF(0, 0, iw, ih))
        p.end()


class PreviewWell(QWidget):
    """一个预览井：圆角面板 + 标题栏 + 图像区。

    与 Tk 版 RoundedFrame 结构对应：
    - 外框圆角 10px
    - 标题栏：左标题 + 右小按钮
    - 图像区：纯黑
    """

    loadRequested = pyqtSignal()
    fullscreenRequested = pyqtSignal()

    HEADER_H = 22

    def __init__(self, title: str, color: str, kind: str = 'final', parent=None):
        super().__init__(parent)
        self._title = title
        self._color = color
        self._kind = kind
        self._placeholder = ('把星图拖到这里\n或点「载入背景图」'
                             if kind == 'final' else '')
        self.setMinimumSize(160, 120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        v = QVBoxLayout(self)
        # 左边距 9 + 标题栏 + 图像区 + 底边距 9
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

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if self._kind == 'final' and not self.view.has_frame:
                self.loadRequested.emit()

    def _header_buttons(self):
        """标题栏右侧的小按钮：(文字, 是否显示)。"""
        btns = []
        if self._kind == 'final':
            btns.append('载入背景图')
        btns.append('⛶ 全屏')
        return btns

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()

        # 面板底板（圆角 10）
        M.paint_round(p, QRectF(r), 10, fill=QColor(M.PLATE),
                      outline=QColor(M.PLATE), bw=1)

        # 标题
        p.setFont(M.cjk(14, 'Bold'))
        p.setPen(QColor(self._color))
        p.drawText(QRectF(9, 4, max(0, r.width() - 180), self.HEADER_H),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self._title)

        # 右上角小按钮（从右往左排）
        p.setFont(M.cjk(11))
        bx = r.width() - 9
        for text in reversed(self._header_buttons()):
            tw = M.text_width(text, M.cjk(11))
            bx -= tw
            p.setPen(QColor(M.ACID))
            p.drawText(QRectF(bx, 4, tw + 2, self.HEADER_H),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       text)
            bx -= 10

        # 占位文字
        if self._placeholder and not self.view.has_frame:
            p.setFont(M.cjk(15))
            p.setPen(QColor(M.MUTED_TEXT))
            p.drawText(QRectF(r.left(), r.top() + self.HEADER_H,
                              r.width(), r.height() - self.HEADER_H),
                       Qt.AlignmentFlag.AlignCenter, self._placeholder)
        p.end()
