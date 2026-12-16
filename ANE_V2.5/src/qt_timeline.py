"""EQ 式速度曲线编辑器 + 播放控制 —— PyQt6 版。

与 timeline.py 的交互语义完全一致：
- 传输控制：|◀ ◀◀ ▶ ▶▶ ▶| + 时码 + 时长 + 读数
- 两条泳道：上星点（青）、下星云（洋红）
- 节点可二维拖动（横向改时间、纵向改速度）
- 双击空白加节点，右键节点删除（至少 2 个，最多 12 个）
- PCHIP 平滑，不是折线；曲线积分后归一化
- IN/OUT 旗标 + FI/FO/BLK 转场把手，可横向拖动
- 点击空白拖动 = 擦洗播放头
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QPainter, QPainterPath, QPen)
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

import qt_marathon as M
from qt_widgets import Pill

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
HEAD = M.ACID


def default_nodes() -> list:
    """默认 S 钟形：两头慢、中间快。时间用 0..1 归一化。"""
    return [(0.0, 0.15), (0.25, 1.0), (0.5, 2.2), (0.75, 1.0), (1.0, 0.15)]


class CurveCanvas(QWidget):
    """曲线画布：负责绘制与鼠标交互。状态存在 TimelineWidget 上。"""

    def __init__(self, timeline: 'TimelineWidget'):
        super().__init__(timeline)
        self.tl = timeline
        self.setMouseTracking(True)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    # ---------- 坐标 ----------
    def _span(self):
        w = max(1, self.width())
        return self.tl.LEFT, max(self.tl.LEFT + 20, w - self.tl.RIGHT)

    def _lane_box(self, lane: str):
        h = max(1, self.height())
        top = self.tl.TOP + 6
        bottom = max(top + 80, h - self.tl.BOTTOM)
        total = bottom - top - self.tl.LANE_GAP
        each = total / 2.0
        if lane == LANE_STAR:
            return top, top + each
        return top + each + self.tl.LANE_GAP, bottom

    def _ybox(self):
        a0, _ = self._lane_box(LANE_STAR)
        _, b1 = self._lane_box(LANE_BG)
        return a0, b1

    def _x(self, t: float) -> float:
        x0, x1 = self._span()
        return x0 + (x1 - x0) * min(1.0, max(0.0, t / max(0.1, self.tl.duration)))

    def _t(self, x: float) -> float:
        x0, x1 = self._span()
        return min(self.tl.duration,
                   max(0.0, (x - x0) / max(1, x1 - x0) * self.tl.duration))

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
        keys = self.tl._nodes[lane]
        if len(keys) < 2:
            return []
        t_in, t_out = self.tl._t_in(), self.tl._t_out()
        xs, vs, ms = _speed_profiled(keys, self.tl.duration, t_in, t_out)
        span = max(1e-6, t_out - t_in)
        x0, x1 = self._span()
        n = max(80, int((x1 - x0) // 2))
        pts = []
        for i in range(n + 1):
            xn = i / n
            v = _pchip_eval(xs, vs, ms, xn)
            t = t_in + span * xn
            pts.append(QPointF(self._x(t), self._vy(v, lane)))
        return pts

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        tl = self.tl
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        p.fillRect(r, QColor('#0D1014'))
        p.setPen(QPen(QColor(GRID), 1))
        p.drawRect(QRectF(r).adjusted(0.5, 0.5, -0.5, -0.5))

        x0, x1 = self._span()
        tl._node_boxes = []
        tl._handle_boxes = []

        gy0, gy1 = self._ybox()
        d = tl.duration

        # 时间刻度
        step = 1.0 if d <= 12 else (2.0 if d <= 30 else 5.0)
        t = 0.0
        p.setFont(M.mono(11))
        while t <= d + 1e-6:
            x = self._x(t)
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(x, tl.TOP), QPointF(x, gy1))
            p.setPen(QColor(M.MUTED_TEXT))
            p.drawText(QRectF(x - 20, r.height() - 17, 40, 15),
                       Qt.AlignmentFlag.AlignCenter, '%g' % t)
            t += step

        t_in, t_out = tl._t_in(), tl._t_out()

        for lane in LANE_ORDER:
            y0, y1 = self._lane_box(lane)
            col = LANE_COLORS[lane]

            # 泳道标签
            p.setFont(M.cjk(13, 'Bold'))
            p.setPen(QColor(col))
            p.drawText(QRectF(4, (y0 + y1) / 2 - 10, 46, 20),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       LANE_NAMES[lane])

            # 1x 基准线
            yb = self._vy(1.0, lane)
            pen = QPen(QColor(GRID_HI), 1)
            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(x0, yb), QPointF(x1, yb))
            p.setFont(M.mono(10))
            p.setPen(QColor(M.MUTED_TEXT))
            p.drawText(QRectF(2, yb - 8, 38, 16),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       '1x')
            p.drawText(QRectF(2, y0 + 1, 38, 14),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       '%gx' % DISPLAY_MAX)
            p.drawText(QRectF(2, y1 - 14, 38, 14),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       '0')

            # 区间外压暗
            xi, xo = self._x(t_in), self._x(t_out)
            if xi > x0:
                p.fillRect(QRectF(x0, y0, xi - x0, y1 - y0), QColor('#07090C'))
            if xo < x1:
                p.fillRect(QRectF(xo, y0, x1 - xo, y1 - y0), QColor('#07090C'))

            # 曲线：填充 + 线
            pts = self._curve_points(lane)
            if len(pts) >= 4:
                fill = QColor('#08191B') if lane == LANE_STAR else QColor('#1C0713')
                poly = QPainterPath()
                poly.moveTo(x0, y1)
                for pt in pts:
                    poly.lineTo(pt)
                poly.lineTo(x1, y1)
                poly.closeSubpath()
                p.fillPath(poly, fill)
                path = QPainterPath()
                path.moveTo(pts[0])
                for pt in pts[1:]:
                    path.lineTo(pt)
                p.setPen(QPen(QColor(col), 2))
                p.drawPath(path)

            # 节点
            for i, (nt, nv) in enumerate(tl._nodes[lane]):
                nx = self._x(nt)
                ny = self._vy(nv, lane)
                sel = (lane == tl._sel_lane and i == tl._sel_idx)
                rad = NODE_R + 1 if sel else NODE_R
                p.setPen(QPen(QColor('#000000'), 1))
                p.setBrush(QColor('#FFFFFF') if sel else QColor(col))
                p.drawEllipse(QPointF(nx, ny), rad, rad)
                if sel:
                    pen = QPen(QColor('#FFFFFF'), 1)
                    pen.setStyle(Qt.PenStyle.DashLine)
                    p.setPen(pen)
                    p.drawLine(QPointF(nx, y0), QPointF(nx, y1))
                tl._node_boxes.append((lane, i, nx, ny))

        # IN / OUT 旗标
        p.setFont(M.mono(10, 'Medium'))
        for key, label, color, is_top in (
                ('motion_in', 'IN', HEAD, True),
                ('motion_out', 'OUT', M.ORANGE, False)):
            x = self._x(tl._h[key])
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(QPointF(x, tl.TOP), QPointF(x, gy1))
            if is_top:
                p.fillRect(QRectF(x - 10, tl.TOP - 2, 20, 14), QColor(color))
                p.setPen(QColor('#000000'))
                p.drawText(QRectF(x - 10, tl.TOP - 2, 20, 14),
                           Qt.AlignmentFlag.AlignCenter, label)
                tl._handle_boxes.append((key, x - 11, tl.TOP - 3, x + 11, tl.TOP + 19))
            else:
                p.fillRect(QRectF(x - 12, gy1 - 12, 24, 14), QColor(color))
                p.setPen(QColor('#000000'))
                p.drawText(QRectF(x - 12, gy1 - 12, 24, 14),
                           Qt.AlignmentFlag.AlignCenter, label)
                tl._handle_boxes.append((key, x - 13, gy1 - 13, x + 13, gy1 + 3))

        # 转场把手
        for key, label, color in (('fade_in', 'FI', M.MAGENTA),
                                  ('fade_out', 'FO', M.CYAN),
                                  ('fade_to_black', 'BLK', M.ACID)):
            x = self._x(tl._h[key])
            pen = QPen(QColor(color), 1)
            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(x, 0), QPointF(x, 12))
            p.fillRect(QRectF(x - 9, 0, 18, 12), QColor(color))
            p.setPen(QColor('#000000'))
            p.setFont(M.mono(9, 'Medium'))
            p.drawText(QRectF(x - 9, 0, 18, 12), Qt.AlignmentFlag.AlignCenter, label)
            tl._handle_boxes.append((key, x - 10, -1, x + 10, 13))

        # 播放头
        x = self._x(tl.position)
        p.setPen(QPen(QColor(HEAD), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, r.height() - tl.BOTTOM))
        p.setBrush(QColor(HEAD))
        p.setPen(Qt.PenStyle.NoPen)
        poly = QPainterPath()
        poly.moveTo(x - 5, 0)
        poly.lineTo(x + 5, 0)
        poly.lineTo(x, 8)
        poly.closeSubpath()
        p.fillPath(poly, QColor(HEAD))
        p.end()

    # ---------- 命中 ----------
    def _hit_node(self, pos):
        best, best_d = None, HIT_R * HIT_R
        for lane, i, nx, ny in self.tl._node_boxes:
            if self._lane_at(ny) != lane:
                continue
            d = (pos.x() - nx) ** 2 + (pos.y() - ny) ** 2
            if d <= best_d:
                best, best_d = (lane, i), d
        return best

    def _hit_handle(self, pos):
        for key, a, b, c_, d_ in self.tl._handle_boxes:
            if a <= pos.x() <= c_ and b <= pos.y() <= d_:
                return key
        return None

    def _in_plot(self, pos):
        x0, x1 = self._span()
        gy0, gy1 = self._ybox()
        return x0 <= pos.x() <= x1 and gy0 <= pos.y() <= gy1

    # ---------- 交互 ----------
    def mousePressEvent(self, e):
        tl = self.tl
        pos = e.position()
        if e.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_node(pos)
            if hit is not None:
                tl._drag_node = hit
                tl._sel_lane, tl._sel_idx = hit
                self.update()
                return
            key = self._hit_handle(pos)
            if key is not None:
                tl._drag_handle = key
                return
            tl._scrubbing = True
            tl.seekRequested.emit(self._t(pos.x()), 'start')
            self.update()
        elif e.button() == Qt.MouseButton.RightButton:
            hit = self._hit_node(pos)
            if hit is not None:
                lane, i = hit
                if len(tl._nodes[lane]) > 2:
                    tl._nodes[lane].pop(i)
                    tl._sel_idx = None
                    self.update()
                    tl._apply()

    def mouseMoveEvent(self, e):
        tl = self.tl
        pos = e.position()
        if tl._drag_node is not None:
            lane, i = tl._drag_node
            nodes = tl._nodes[lane]
            if i >= len(nodes):
                return
            t_in, t_out = tl._t_in(), tl._t_out()
            nt = min(t_out, max(t_in, self._t(pos.x())))
            nv = min(4.0, max(0.05, self._v(pos.y(), lane)))
            if i == 0:
                nt = min(nt, nodes[1][0] - MIN_GAP) if len(nodes) > 1 else nt
            elif i == len(nodes) - 1:
                nt = max(nt, nodes[i - 1][0] + MIN_GAP)
            else:
                nt = min(nodes[i + 1][0] - MIN_GAP,
                         max(nodes[i - 1][0] + MIN_GAP, nt))
            nodes[i] = (round(nt, 4), round(nv, 4))
            tl._set_readout('%s  %.2fx @ %.2fs' % (LANE_NAMES[lane], nv, nt),
                            LANE_COLORS[lane])
            self.update()
            return
        if tl._drag_handle is not None:
            v = min(tl.duration, max(0.0, self._t(pos.x())))
            tl._h[tl._drag_handle] = v
            self.update()
            tl._notify_handles()
            return
        if tl._scrubbing:
            tl.seekRequested.emit(self._t(pos.x()), 'move')

    def mouseReleaseEvent(self, e):
        tl = self.tl
        if tl._drag_node is not None:
            tl._drag_node = None
            tl._apply()
            return
        if tl._drag_handle is not None:
            tl._drag_handle = None
            tl._apply()
            return
        if tl._scrubbing:
            tl._scrubbing = False
            pos = e.position()
            tl.seekRequested.emit(self._t(pos.x()), 'end')
            self.update()

    def mouseDoubleClickEvent(self, e):
        tl = self.tl
        pos = e.position()
        if self._hit_node(pos) is not None or self._hit_handle(pos) is not None:
            return
        lane = self._lane_at(pos.y())
        if lane is None:
            return
        if len(tl._nodes[lane]) >= MAX_NODES:
            return
        t_in, t_out = tl._t_in(), tl._t_out()
        nt = min(t_out, max(t_in, self._t(pos.x())))
        nv = min(4.0, max(0.05, self._v(pos.y(), lane)))
        for t, _v in tl._nodes[lane]:
            if abs(t - nt) < MIN_GAP:
                return
        nodes = tl._nodes[lane]
        nodes.append((round(nt, 4), round(nv, 4)))
        nodes.sort()
        tl._sel_lane = lane
        tl._sel_idx = next((i for i, nd in enumerate(nodes)
                            if abs(nd[0] - round(nt, 4)) < 1e-6), None)
        self.update()
        tl._apply()


class TimelineWidget(QWidget):
    """时间线：传输控制 + 星点/星云两条 EQ 曲线 + 转场把手。"""

    seekRequested = pyqtSignal(float, str)   # t, phase('start'|'move'|'end')
    playPauseRequested = pyqtSignal()
    stepRequested = pyqtSignal(int)
    jumpRequested = pyqtSignal(float)
    changed = pyqtSignal()                   # 曲线或把手改变，需要同步到 settings

    LEFT = 62
    RIGHT = 12
    TOP = 22
    BOTTOM = 18
    LANE_GAP = 8

    def __init__(self, parent=None, duration: float = 6.0, fps: int = 30):
        super().__init__(parent)
        self.duration = max(0.1, float(duration))
        self.fps = max(1, int(fps))
        self.position = 0.0
        self._playing = False
        self._scrubbing = False
        self._drag_node = None
        self._drag_handle = None
        self._sel_lane = 'star'
        self._sel_idx = None
        self._syncing = False
        self.on_seek = None          # 兼容旧式回调
        self._node_boxes = []
        self._handle_boxes = []
        self._nodes = {lane: self._default_in_time() for lane in LANE_ORDER}
        self._h = {
            'motion_in': 0.0,
            'motion_out': self.duration,
            'fade_in': 0.5,
            'fade_out': self.duration,
            'fade_to_black': self.duration,
        }

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        # ---- 顶部传输控制 ----
        top = QWidget()
        top.setFixedHeight(26)
        th = QHBoxLayout(top)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(4)

        def mkbtn(text, cb, width=30, hint=''):
            b = Pill(text=text, color=M.CYAN, solid=False, bg=M.VOID,
                     width=width, height=24, font=M.mono(12, 'Medium'),
                     padx=4)
            b.clicked.connect(cb)
            th.addWidget(b)
            if hint:
                b.setToolTip(hint)
            return b

        mkbtn('|◀', lambda: self.jumpRequested.emit(0.0), 30, '跳到开头')
        mkbtn('◀◀', lambda: self.stepRequested.emit(-1), 30, '上一帧')
        self.play_btn = mkbtn('▶', self.playPauseRequested.emit, 30, '播放/暂停 (空格)')
        self.play_btn.setStyleSheet('')
        mkbtn('▶▶', lambda: self.stepRequested.emit(1), 30, '下一帧')
        mkbtn('▶|', lambda: self.jumpRequested.emit(self.duration), 30, '跳到结尾')

        self.timecode = QLabel('00:00:00:00')
        self.timecode.setFont(M.mono(13, 'Medium'))
        self.timecode.setStyleSheet('color:%s;border:0' % HEAD)
        th.addWidget(self.timecode)

        self.duration_label = QLabel(self._tc(self.duration))
        self.duration_label.setFont(M.mono(11))
        self.duration_label.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        th.addWidget(self.duration_label)

        self.readout = QLabel('')
        self.readout.setFont(M.mono(12, 'Medium'))
        self.readout.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        th.addWidget(self.readout)
        th.addStretch(1)

        hint = QLabel('星点 / 星云 两条曲线 · 拖节点改速度 · 双击加点 · 右键删点')
        hint.setFont(M.cjk(11))
        hint.setStyleSheet('color:%s;border:0' % M.MUTED_TEXT)
        th.addWidget(hint)
        v.addWidget(top)

        # ---- 曲线画布 ----
        self.canvas = CurveCanvas(self)
        v.addWidget(self.canvas, 1)

    # ---------- 颜色提示 ----------
    def _set_readout(self, text, color):
        self.readout.setText(text)
        self.readout.setStyleSheet('color:%s;border:0' % color)

    # ---------- 数据 ----------
    def _default_in_time(self) -> list:
        return [(x * self.duration, v) for x, v in default_nodes()]

    def keys(self, lane: str) -> list:
        return [(round(float(t), 4), round(float(v), 4))
                for t, v in self._nodes[lane]]

    def set_keys(self, lane: str, keys: list):
        pts = sorted((float(t), float(v)) for t, v in keys)
        self._nodes[lane] = pts or self._default_in_time()
        self.canvas.update()

    def _t_in(self):
        return max(0.0, min(self.duration, self._h['motion_in']))

    def _t_out(self):
        return max(self._t_in() + 0.01,
                   min(self.duration, self._h['motion_out']))

    # ---------- 状态 ----------
    def set_duration(self, duration):
        old = max(0.1, self.duration)
        new = max(0.1, float(duration))
        self.duration = new
        self.duration_label.setText(self._tc(new))
        if abs(new - old) > 1e-9:
            k = new / old
            for lane in LANE_ORDER:
                self._nodes[lane] = [(t * k, v) for t, v in self._nodes[lane]]
        for key in self._h:
            self._h[key] = min(new, self._h[key])
        self.canvas.update()

    def set_position(self, t):
        if self._scrubbing:
            return
        self.position = max(0.0, min(self.duration, float(t)))
        self.timecode.setText(self._tc(self.position))
        self.canvas.update()

    def set_playing(self, playing: bool):
        self._playing = bool(playing)
        self.play_btn.set_text('▮▮' if playing else '▶')

    def reload_from_settings(self, s):
        """从 RenderSettings 重新载入曲线与把手。"""
        d = max(0.1, s.duration)
        self._syncing = True
        try:
            self.duration = d
            self._nodes = {lane: self._nodes_from_settings(s, lane)
                           for lane in LANE_ORDER}
            self._sel_idx = None
            self._h = {
                'motion_in': s.motion_in,
                'motion_out': (s.motion_out if s.motion_out > 0 else d),
                'fade_in': s.fade_in,
                'fade_out': (d - s.fade_out if s.fade_out > 0 else d),
                'fade_to_black': (d - s.fade_to_black if s.fade_to_black > 0 else d),
            }
        finally:
            self._syncing = False
        self.duration_label.setText(self._tc(self.duration))
        self.canvas.update()

    def _nodes_from_settings(self, s, lane):
        field = 'bg_speed_keys' if lane == 'bg' else 'speed_keys'
        keys = getattr(s, field, None) or []
        if not keys and lane == 'bg':
            keys = getattr(s, 'speed_keys', None) or []
        if not keys:
            return self._default_in_time()
        try:
            pts = sorted((float(k[0]), float(k[1])) for k in keys)
        except (TypeError, ValueError):
            return self._default_in_time()
        return [(t, min(4.0, max(0.05, v))) for t, v in pts]

    # ---------- 应用 ----------
    def _apply(self):
        if self._syncing:
            return
        self._sync_to_settings()
        self.changed.emit()

    def _sync_to_settings(self):
        """把节点与把手写回 settings 的语义（由 MainWindow 调用）。"""
        return None

    def _notify_handles(self):
        # 拖把手过程中实时刷新预览
        self._sync_to_settings()
        self.changed.emit()

    # ---------- 时码 ----------
    def _tc(self, t: float) -> str:
        t = max(0.0, t)
        hh = int(t // 3600)
        mm = int((t % 3600) // 60)
        ss = int(t % 60)
        fps = max(1, int(self.fps))
        fr = int(round((t - int(t)) * fps))
        if fr >= fps:
            fr = fps - 1
        return '%02d:%02d:%02d:%02d' % (hh, mm, ss, fr)

    # ---------- 预设 ----------
    def apply_preset(self, name, lane=None):
        from ane.renderer import preset_keys
        lanes = (lane,) if lane else LANE_ORDER
        for ln in lanes:
            self._nodes[ln] = preset_keys(name, self.duration, self._t_in(),
                                          self._t_out())
        self._sel_idx = None
        self.canvas.update()
        self._apply()

    def copy_star_to_bg(self):
        self._nodes['bg'] = list(self._nodes['star'])
        self.canvas.update()
        self._apply()
