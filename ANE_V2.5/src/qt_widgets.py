"""MARATHON 控件 —— PyQt6 版。

与 lcars.py 的控件一一对应，视觉完全一致：
- Block     -> 切角面板 + 实心标题条 + 右端编号
- Pill      -> 切角按钮
- Slider    -> 标签 + 读数 + 细轨道 + 方块滑块 + 刻度尺
- SectionTag-> 小节标题（短色块 + 大写标签）
- Readout   -> HUD 读数
- Bar       -> 进度条

相比 Tk 版删掉的东西：
- 4x 超采样位图缓存（Qt 原生抗锯齿）
- 逐控件字体记录（Qt 的 QFont 继承）
- 手工 hover 态（Qt 有 enterEvent/leaveEvent）
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PyQt6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from qt_marathon import (ACID, CYAN, FG, F_CN, F_DISPLAY, F_MONO, MAGENTA,
                         MUTED, MUTED_TEXT, ORANGE, PLATE, PLATE2, RULE, VOID,
                         blend, cjk, display, has_cjk, micro_marks, mono,
                         paint_chamfer, paint_round, qc, text_width, tick_ruler,
                         tracked_text, ui_font)


class Block(QWidget):
    """切角面板 + 实心标题条 + 右端编号。

    与 lcars.Block 相同：
    - 外框 1px 规则线，四角切角
    - 顶部标题条实心强调色，顶部两角切角，底部两角方
    - 标题黑字宽字距大写
    - 右端大号编号
    - 标题下方中文副标签
    """

    HEAD_H = 26

    def __init__(self, parent=None, color=ACID, bg=VOID, thick=1, radius=10,
                 corners=(True, True, True, True), pad=10, title='',
                 index='', subtitle=''):
        super().__init__(parent)
        self._color = color
        self._bg = bg
        self._thick = thick
        self._radius = radius
        self._corners = corners
        self._pad = pad
        self._title = title
        self._index = str(index) if index != '' else ''
        self._subtitle = subtitle
        self._head_h = self.HEAD_H if title else 0
        self.setAutoFillBackground(False)

        # 内容容器：用布局管理，不再手工算 pady
        self._body = QWidget(self)
        self._body.setAutoFillBackground(False)
        top = thick + self._head_h + (20 if subtitle else 4)
        self._body.setContentsMargins(0, 0, 0, 0)

    @property
    def body(self) -> QWidget:
        return self._body

    def set_title(self, title, index='', subtitle=''):
        self._title = title
        self._index = str(index) if index != '' else ''
        self._subtitle = subtitle
        self._head_h = self.HEAD_H if title else 0
        self._layout_body()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout_body()

    def _layout_body(self):
        t = self._thick
        top = t + self._head_h + (20 if self._subtitle else 4)
        self._body.setGeometry(
            t + self._pad, top,
            max(0, self.width() - 2 * (t + self._pad)),
            max(0, self.height() - top - t - self._pad))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        if w < 8 or h < 8:
            return

        # 外描边切角板
        paint_chamfer(p, QRectF(0, 0, w, h), self._radius,
                      fill=None, outline=qc(RULE), bw=1,
                      corners=self._corners)

        # 顶部标题条
        if self._title and self._head_h:
            hh = self._head_h
            hcorners = (self._corners[0], self._corners[1], False, False)
            paint_chamfer(p, QRectF(0, 0, w, hh), self._radius,
                          fill=qc(self._color), outline=None,
                          corners=hcorners)

            # 标题：黑字宽字距大写
            tf = ui_font(self._title, 14, bold=True)
            label = self._title if has_cjk(self._title) else self._title.upper()
            tw = tracked_text(p, 10, hh / 2, label, tf, qc(VOID),
                              track=1.0, anchor_v='middle')

            # 条码块
            if w > 260:
                micro_marks(p, 10 + tw + 14, hh / 2 - 4,
                            min(120, w - tw - 80), 8,
                            color=qc(blend(self._color, VOID, 0.62)),
                            seed=len(self._title))

            # 右端编号（F1 涂装）
            if self._index:
                nf = display(20, 'SemiBold Condensed')
                p.setFont(nf)
                p.setPen(qc(VOID))
                fm = QFontMetricsF(nf)
                iw = fm.horizontalAdvance(self._index)
                p.drawText(QPointF(w - 10 - iw, hh / 2 + fm.ascent() / 2 - 2),
                           self._index)

            # 中文副标签
            if self._subtitle:
                p.setFont(cjk(11))
                p.setPen(qc(MUTED_TEXT))
                p.drawText(QPointF(11, hh + 14), self._subtitle)
        p.end()


class Pill(QWidget):
    """切角按钮：实心 or 描边，hover 提亮。"""

    clicked = pyqtSignal()

    def __init__(self, parent=None, text='', color=ORANGE, bg=VOID,
                 width=100, height=28, solid=True, radius=6,
                 font=None, fg=None, hover=None, padx=12):
        super().__init__(parent)
        self._text = text
        self._color = color
        self._bg = bg
        self._solid = solid
        self._radius = radius
        self._font = font or ui_font(text, 13, bold=True)
        self._fg = fg or (VOID if solid else color)
        self._hover = hover or blend(color, '#ffffff', 0.18)
        self._padx = padx
        self._pressed = False
        self.setFixedHeight(height)
        self.setMinimumWidth(width)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_active(self, active: bool):
        """选中态：实心化。"""
        self._solid = bool(active)
        self._fg = VOID if active else self._color
        self.update()

    def set_text(self, text: str):
        self._text = text
        self.update()

    def enterEvent(self, e):
        self._hovering = True
        self.update()

    def leaveEvent(self, e):
        self._hovering = False
        self._pressed = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(e.position().toPoint()):
                self.clicked.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        hovering = getattr(self, '_hovering', False)

        fill = None
        outline = qc(self._color)
        if self._solid:
            fill = qc(self._hover if hovering else self._color)
            outline = None
        elif hovering:
            fill = qc(blend(self._bg, self._color, 0.14))

        paint_chamfer(p, QRectF(r), self._radius, fill=fill,
                      outline=outline, bw=1,
                      corners=(True, True, True, True))

        p.setFont(self._font)
        p.setPen(qc(self._fg))
        p.drawText(QRectF(r), Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


class SectionTag(QWidget):
    """小节标题：短色块 + 大写标签 + 可选中文副标签。"""

    def __init__(self, parent=None, text='', color=None, cn='', bg=VOID):
        super().__init__(parent)
        self._text = text
        self._color = color or ORANGE
        self._cn = cn
        self._bg = bg
        self.setFixedHeight(18)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        p.fillRect(r, qc(self._bg))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(self._color))
        p.drawRect(QRectF(0, 3, 3, 11))

        label = self._text if has_cjk(self._text) else self._text.upper()
        f = ui_font(self._text, 13, bold=True)
        p.setFont(f)
        p.setPen(qc(self._color))
        fm = QFontMetricsF(f)
        p.drawText(QPointF(9, r.height() / 2 + fm.ascent() / 2 - 2), label)

        if self._cn:
            tw = fm.horizontalAdvance(label)
            p.setFont(cjk(11))
            p.setPen(qc(MUTED_TEXT))
            p.drawText(QPointF(9 + tw + 8, r.height() / 2 + fm.ascent() / 2 - 2),
                       self._cn)
        p.end()


class Slider(QWidget):
    """Marathon 滑条：标签在上、读数在右上（等宽），细轨道 + 方块滑块 + 刻度尺。

    与 lcars.Slider 视觉一致，但：
    - 数值输入用 QLineEdit（原生焦点、选区、右键菜单）
    - 拖动用 mouseMoveEvent（原生）
    - 不需要 Tk 的 bind 链
    """

    valueChanged = pyqtSignal(float)

    def __init__(self, parent=None, label='', low=0.0, high=100.0, step=1.0,
                 default=0.0, color=ACID, bg=VOID, sub='', fmt=None):
        super().__init__(parent)
        self.low, self.high, self.step = low, high, step
        self._color = color
        self._bg = bg
        self._sub = sub
        self._value = default
        self._drag = False
        self._label_text = label
        self._fmt = fmt or (lambda v: ('%d' % int(v)) if float(v).is_integer()
                            else ('%.2f' % v))
        self.setFixedHeight(48)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        # 数值输入框（右上）—— 有可见底板，提示可编辑
        from PyQt6.QtWidgets import QLineEdit
        self._entry = QLineEdit(self)
        self._entry.setText(self._fmt(default))
        self._entry.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._entry.setFont(mono(13, 'Medium'))
        self._entry.setStyleSheet(
            'QLineEdit{background:%s;color:%s;border:none;padding:0 4px;'
            'selection-background-color:%s;selection-color:%s;}'
            'QLineEdit:focus{border:1px solid %s;}'
            % (PLATE2, color, color, VOID, color))
        self._entry.setFixedSize(66, 18)
        self._entry.editingFinished.connect(self._apply_entry)

    def _ratio(self) -> float:
        span = self.high - self.low
        return 0.0 if span <= 0 else (self._value - self.low) / span

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._entry.move(self.width() - 68, 0)

    def value(self) -> float:
        return self._value

    def set_value(self, v: float, fire: bool = False):
        v = max(self.low, min(self.high, float(v)))
        v = round(v / self.step) * self.step if self.step else v
        self._value = v
        self._entry.setText(self._fmt(v))
        self.update()
        if fire:
            self.valueChanged.emit(v)

    def _apply_entry(self):
        try:
            v = float(self._entry.text())
        except (ValueError, TypeError):
            v = self._value
        self.set_value(v, fire=True)

    def _set_from_x(self, x: float):
        w = max(1, self.width())
        frac = max(0.0, min(1.0, x / w))
        self.set_value(self.low + frac * (self.high - self.low), fire=True)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = True
            self._set_from_x(e.position().x())

    def mouseMoveEvent(self, e):
        if self._drag:
            self._set_from_x(e.position().x())

    def mouseReleaseEvent(self, e):
        self._drag = False

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        w = r.width()

        # 标签行（y 0..18）
        label = self._text_label()
        p.setFont(ui_font(label, 13, bold=False))
        p.setPen(qc(FG))
        fm = QFontMetricsF(p.font())
        p.drawText(QPointF(0, fm.ascent() + 1), label)

        # 副标签
        if self._sub:
            lw = fm.horizontalAdvance(label)
            p.setFont(cjk(11))
            p.setPen(qc(MUTED_TEXT))
            p.drawText(QPointF(lw + 8, fm.ascent() + 1), self._sub)

        # 轨道（y 24..26）+ 刻度尺（y 32..37）
        ty = 24
        tick_ruler(p, 0, ty + 8, w, 5, color=qc(RULE))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(RULE))
        p.drawRect(QRectF(0, ty, w, 2))

        x = int(w * self._ratio())
        p.setBrush(qc(self._color))
        p.drawRect(QRectF(0, ty, max(2, x), 2))

        # 方块滑块 + 顶端刻度
        p.drawRect(QRectF(max(0, x - 3), ty - 4, min(6, w - x + 3), 10))
        p.setPen(QPen(qc(self._color), 1))
        p.drawLine(QPointF(max(0, x - 3), ty - 5), QPointF(min(w, x + 3), ty - 5))
        p.end()

    def _text_label(self) -> str:
        return self._label_text

    def set_label(self, text: str):
        self._label_text = text
        self.update()


class Readout(QWidget):
    """HUD 读数：切角框 + 等宽数字。"""

    def __init__(self, parent=None, label='', value='', color=ACID, bg=VOID,
                 width=150, height=44):
        super().__init__(parent)
        self._label = label
        self._value = value
        self._color = color
        self._bg = bg
        self.setFixedSize(width, height)

    def set(self, value=None, label=None):
        if value is not None:
            self._value = value
        if label is not None:
            self._label = label
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()
        paint_chamfer(p, QRectF(r), 6, fill=None, outline=qc(RULE), bw=1)
        if self._label:
            p.setFont(cjk(11))
            p.setPen(qc(MUTED_TEXT))
            p.drawText(QPointF(8, 15), self._label)
        p.setFont(mono(17, 'Medium'))
        p.setPen(qc(self._color))
        fm = QFontMetricsF(p.font())
        p.drawText(QPointF(8, r.height() - 7), self._value)
        p.end()


class Bar(QWidget):
    """细进度条。"""

    def __init__(self, parent=None, color=ACID, bg=RULE, height=2):
        super().__init__(parent)
        self._color = color
        self._bg = bg
        self._frac = 0.0
        self.setFixedHeight(height)

    def set_progress(self, frac: float):
        self._frac = max(0.0, min(1.0, frac))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        r = self.rect()
        p.fillRect(r, qc(self._bg))
        if self._frac > 0:
            p.fillRect(QRectF(0, 0, r.width() * self._frac, r.height()),
                       qc(self._color))
        p.end()


class VectorPad(QWidget):
    """速度矢量盘：拖动圆点同时改方向 (dir_x, dir_y) 与速度。

    与 ui_widgets.VectorPad 的语义一致：
    - 归一化坐标 dx, dy ∈ [-1, 1]
    - speed = min(max_mag, dist * max_mag)
    - 右键清零
    """

    valueChanged = pyqtSignal(float, float, float)   # dx, dy, speed

    PAD = 104
    MARGIN = 12

    def __init__(self, parent=None, max_mag=1.5, color=CYAN, title='方向 ←→ 速度矢量'):
        super().__init__(parent)
        self.max_mag = max_mag
        self.color = color
        self.dir_x = 0.0
        self.dir_y = 0.0
        self.speed = 0.0
        self._drag = False
        self.setFixedSize(self.PAD, self.PAD + 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set(self, dx, dy, speed, fire=False):
        self.dir_x, self.dir_y, self.speed = float(dx), float(dy), float(speed)
        self.update()
        if fire:
            self.valueChanged.emit(self.dir_x, self.dir_y, self.speed)

    def _center(self):
        return self.PAD / 2, self.PAD / 2 + 16

    def _from_pos(self, pos):
        cx, cy = self._center()
        R = self.PAD / 2 - self.MARGIN
        dx = max(-1.0, min(1.0, (pos.x() - cx) / R))
        dy = max(-1.0, min(1.0, -(pos.y() - cy) / R))
        dist = (dx * dx + dy * dy) ** 0.5
        speed = min(self.max_mag, dist * self.max_mag)
        self.set(dx, dy, speed, fire=True)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = True
            self._from_pos(e.position())
        elif e.button() == Qt.MouseButton.RightButton:
            self.set(0.0, 0.0, 0.0, fire=True)

    def mouseMoveEvent(self, e):
        if self._drag:
            self._from_pos(e.position())

    def mouseReleaseEvent(self, e):
        self._drag = False

    def paintEvent(self, e):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect()

        p.setFont(cjk(11, 'Bold'))
        p.setPen(qc(MUTED_TEXT))
        p.drawText(QRectF(0, 0, r.width(), 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   '方向 → 速度矢量')

        cx, cy = self._center()
        R = self.PAD / 2 - self.MARGIN
        # 盘底
        paint_chamfer(p, QRectF(cx - R - 6, cy - R - 6, (R + 6) * 2, (R + 6) * 2),
                      8, fill=qc(PLATE), outline=qc(RULE), bw=1)
        # 十字
        p.setPen(QPen(qc(RULE), 1))
        p.drawLine(QPointF(cx - R, cy), QPointF(cx + R, cy))
        p.drawLine(QPointF(cx, cy - R), QPointF(cx, cy + R))
        # 圆环
        p.setPen(QPen(qc(RULE), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), R * 0.5, R * 0.5)

        hx = cx + self.dir_x * R
        hy = cy - self.dir_y * R
        p.setPen(QPen(qc(self.color), 3))
        p.drawLine(QPointF(cx, cy), QPointF(hx, hy))
        p.setPen(QPen(qc(VOID), 1))
        p.setBrush(qc(self.color))
        p.drawEllipse(QPointF(hx, hy), 7, 7)

        ang = math.degrees(math.atan2(self.dir_y, self.dir_x))
        if ang < 0:
            ang += 360.0
        p.setFont(mono(11))
        p.setPen(qc(self.color))
        p.drawText(QRectF(0, self.PAD + 18, r.width(), 16),
                   Qt.AlignmentFlag.AlignCenter,
                   'θ = %5.1f°   v = %.2f' % (ang, self.speed))
        p.end()
