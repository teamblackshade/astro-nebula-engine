"""EQ 式速度曲线编辑器 —— PyQt6 版。

与 timeline.py 的交互语义完全一致：
- 两条泳道：上星点（青）、下星云（洋红）
- 节点可二维拖动（横向改时间、纵向改速度）
- 双击空白加节点，右键节点删除（至少 2 个）
- PCHIP 平滑，不是折线
- 曲线积分后归一化，每条各自走完 100%
- IN/OUT/FI/FO/BLK 转场把手

曲线求值直接复用 ane.renderer 的 _speed_profiled / _pchip_eval，
算法一行没改。只有绘制和命中检测是新的。
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QFontMetricsF, QPainter, QPainterPath,
                         QPen)
from PyQt6.QtWidgets import QSizePolicy, QWidget

import qt_marathon as M

LANE_STAR = 'star'
LANE_BG = 'bg'
LANE_ORDER = (LANE_STAR, LANE_BG)
LANE_COLORS = {LANE_STAR: M.CYAN, LANE_BG: M.MAGENTA}
LANE_NAMES = {LANE_STAR: '星点', LANE_BG: '星云'}

DISPLAY_MAX = 4.0
MAX_NODES = 12
MIN_GAP = 0.02
NODE_R = 5
HIT_R = 10

GRID = '#161C21'
GRID_HI = '#222B31'


def default_nodes() -> list:
    """默认 S 钟形：两头慢、中间快。时间用 0..1 归一化。"""
    return [(0.0, 0.15), (0.25, 1.0), (0.5, 2.2), (0.75, 1.0), (1.0, 0.15)]


class TimelineWidget(QWidget):
    """速度曲线编辑器本体（不含传输控制栏）。"""

    seekRequested = pyqtSignal(float)

    def __init__(self, parent=None, duration: float = 6.0):
        super().__init__(parent)
        self.duration = max(0.1, duration)
        self.position = 0.0
        self._nodes = {lane: self._default_in_time() for lane in LANE_ORDER}
        self._drag = None            # (lane, index)
        self._scrubbing = False
        self._node_boxes = []        # (lane, index, x, y)
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

        # 几何常量（与 timeline.py 对应）
        self.LEFT = 46
        self.RIGHT = 14
        self.TOP = 14
        self.BOTTOM = 20
        self.LANE_GAP = 14

    # ---------- 数据 ----------
    def _default_in_time(self) -> list:
        return [(x * self.duration, v) for x, v in default_nodes()]

    def keys(self, lane: str) -> list:
        return list(self._nodes[lane])

    def set_keys(self, lane: str, keys: list):
        pts = sorted((float(t), float(v)) for t, v in keys)
        self._nodes[lane] = pts or self._default_in_time()
        self.update()

    # ---------- 坐标 ----------
    def _span(self):
        w = max(1, self.width())
        return self.LEFT, max(self.LEFT + 20, w - self.RIGHT)

    def _lane_box(self, lane: str):
        h = max(1, self.height())
        top = self.TOP + 6
        bottom = max(top + 80, h - self.BOTTOM)
        total = bottom - top - self.LANE_GAP
        each = total / 2.0
        if lane == LANE_STAR:
            return top, top + each
        return top + each + self.LANE_GAP, bottom

    def _x(self, t: float) -> float:
        x0, x1 = self._span()
        return x0 + (x1 - x0) * min(1.0, max(0.0, t / self.duration))

    def _t(self, x: float) -> float:
        x0, x1 = self._span()
        return min(self.duration,
                   max(0.0, (x - x0) / max(1, x1 - x0) * self.duration))

    def _vy(self, v: float, lane: str) -> float:
        y0, y1 = self._lane_box(lane)
        f = min(1.0, max(0.0, v / DISPLAY_MAX))
        return y1 - f * (y1 - y0)

    def _v(self, y: float, lane: str) -> float:
        y0, y1 = self._lane_box(lane)
        f = min(1.0, max(0.0, (y1 - y) / max(1, y1 - y0)))
        return f * DISPLAY_MAX

    def _lane_at(self, y: float):
        for lane in LANE_ORDER:
            y0, y1 = self._lane_box(lane)
            if y0 - 2 <= y <= y1 + 2:
                return lane
        return None

    # ---------- 曲线求值（复用 renderer 的 PCHIP）----------
    def _curve_points(self, lane: str) -> list:
        try:
            from ane.renderer import _pchip_eval, _speed_profiled
        except Exception:
            return []
        keys = self._nodes[lane]
        if len(keys) < 2:
            return []
        xs, vs, ms = _speed_profiled(keys, self.duration, 0.0, self.duration)
        x0, x1 = self._span()
        n = max(80, int((x1 - x0) // 2))
        pts = []
        for i in range(n + 1):
            xn = i / n
            v = _pchip_eval(xs, vs, ms, xn)
            t = xn * self.duration
            pts.append(QPointF(self._x(t), self._vy(v, lane)))
        return pts

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        p.fillRect(r, QColor('#0D1014'))

        x0, x1 = self._span()
        self._node_boxes = []

        # 时间刻度
        gy0, _ = self._lane_box(LANE_STAR)
        _, gy1 = self._lane_box(LANE_BG)
        step = 1.0 if self.duration <= 12 else (2.0 if self.duration <= 30 else 5.0)
        t = 0.0
        p.setFont(M.mono(10))
        while t <= self.duration + 1e-6:
            x = self._x(t)
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(x, self.TOP), QPointF(x, gy1))
            p.setPen(QColor(M.MUTED_TEXT))
            p.drawText(QRectF(x - 14, r.height() - 16, 28, 14),
                       Qt.AlignmentFlag.AlignCenter, '%g' % t)
            t += step

        # 两条泳道
        for lane in LANE_ORDER:
            y0, y1 = self._lane_box(lane)
            col = LANE_COLORS[lane]

            # 泳道标签
            p.setFont(M.cjk(12, 'Bold'))
            p.setPen(QColor(col))
            p.drawText(QRectF(2, (y0 + y1) / 2 - 9, 40, 18),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       LANE_NAMES[lane])

            # 1x 基准线
            yb = self._vy(1.0, lane)
            pen = QPen(QColor(GRID_HI), 1)
            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(x0, yb), QPointF(x1, yb))
            p.setFont(M.mono(9))
            p.setPen(QColor(M.MUTED_TEXT))
            p.drawText(QRectF(2, yb - 7, 30, 14),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       '1x')

            # 曲线
            pts = self._curve_points(lane)
            if len(pts) > 1:
                path = QPainterPath()
                path.moveTo(pts[0])
                for pt in pts[1:]:
                    path.lineTo(pt)
                pen = QPen(QColor(col), 1.8)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawPath(path)

            # 节点
            for i, (nt, nv) in enumerate(self._nodes[lane]):
                nx = self._x(nt)
                ny = self._vy(nv, lane)
                self._node_boxes.append((lane, i, nx, ny))
                selected = (self._drag == (lane, i))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(col if selected else M.VOID))
                p.drawEllipse(QPointF(nx, ny), NODE_R, NODE_R)
                p.setPen(QPen(QColor(col), 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(nx, ny), NODE_R, NODE_R)
        p.end()

    # ---------- 命中 ----------
    def _hit_node(self, pos):
        best, best_d = None, HIT_R * HIT_R
        for lane, i, nx, ny in self._node_boxes:
            d = (pos.x() - nx) ** 2 + (pos.y() - ny) ** 2
            if d <= best_d:
                best, best_d = (lane, i), d
        return best

    # ---------- 交互 ----------
    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_node(pos)
            if hit is not None:
                self._drag = hit
                self.update()
                return
            self._scrubbing = True
            t = self._t(pos.x())
            self.position = t
            self.seekRequested.emit(t)
            self.update()
        elif e.button() == Qt.MouseButton.RightButton:
            hit = self._hit_node(pos)
            if hit is not None:
                lane, i = hit
                if len(self._nodes[lane]) > 2:
                    self._nodes[lane].pop(i)
                    self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._drag is not None:
            lane, i = self._drag
            nodes = self._nodes[lane]
            if i >= len(nodes):
                return
            nt = min(self.duration, max(0.0, self._t(pos.x())))
            nv = min(DISPLAY_MAX, max(0.05, self._v(pos.y(), lane)))
            if i == 0:
                nt = min(nt, nodes[1][0] - MIN_GAP) if len(nodes) > 1 else nt
            elif i == len(nodes) - 1:
                nt = max(nt, nodes[i - 1][0] + MIN_GAP)
            else:
                nt = min(nodes[i + 1][0] - MIN_GAP,
                         max(nodes[i - 1][0] + MIN_GAP, nt))
            nodes[i] = (round(nt, 4), round(nv, 4))
            self.update()
        elif self._scrubbing:
            t = self._t(pos.x())
            self.position = t
            self.seekRequested.emit(t)
            self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self._scrubbing = False
        self.update()

    def mouseDoubleClickEvent(self, e):
        pos = e.position()
        if self._hit_node(pos) is not None:
            return
        lane = self._lane_at(pos.y())
        if lane is None:
            return
        if len(self._nodes[lane]) >= MAX_NODES:
            return
        nt = min(self.duration, max(0.0, self._t(pos.x())))
        nv = min(DISPLAY_MAX, max(0.05, self._v(pos.y(), lane)))
        for t, _v in self._nodes[lane]:
            if abs(t - nt) < MIN_GAP:
                return
        self._nodes[lane].append((round(nt, 4), round(nv, 4)))
        self._nodes[lane].sort()
        self.update()
