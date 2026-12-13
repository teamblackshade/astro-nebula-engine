"""MARATHON 视觉系统 —— PyQt6 版。

与 Tk 版（lcars.py）保持完全相同的视觉语言：
- 虚空黑底 + 酸黄绿主导
- 45° 切角面板（chamfer），不是圆角
- 1px 细规则线
- 实心色条 + 宽字距大写 + 右端大号编号
- 等宽读数

**唯一的实质改进**：字体用真实字重实例，不是合成粗体。
Tk 8.6 拿不到 Bahnschrift 的 `SemiBold Condensed` 实例，只能用
`weight='bold'` 让系统合成描边 —— 那是标题看起来发脏的根因。
Qt 的 `setStyleName('SemiBold Condensed')` 能精确选中真实实例。
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QPainter,
                         QPainterPath, QPen, QPolygonF)
from PyQt6.QtWidgets import QSizePolicy, QWidget

# ================= 调色板（与 lcars.py 完全一致）=================
VOID = '#080A0E'        # 虚空黑
PLATE = '#0B0D11'       # 面板深板
PLATE2 = '#11151A'
RULE = '#1E242B'        # 1px 规则线
ACID = '#C2FE0B'        # 招牌酸黄绿
FG = '#E8EDDF'          # 前景读数
MUTED = '#5F6A66'       # 次级文字
MAGENTA = '#EA027E'
CYAN = '#01FFFF'
ORANGE = '#FF5500'
VIOLET = '#3601FB'

# 可读性修正：MUTED 对比度只有 3.53:1，正文需 4.5:1。
# 保留 MUTED 给纯装饰线，新增 MUTED_TEXT 给真实文字。
MUTED_TEXT = '#8A9295'  # 6.25:1，通过 AA

# ================= 字体 =================
F_DISPLAY = 'Bahnschrift'
F_MONO = 'Cascadia Mono'
F_CN = 'Microsoft YaHei UI'


def has_cjk(s: str) -> bool:
    return any('\u4e00' <= ch <= '\u9fff' for ch in (s or ''))


def display(size_px: int, style: str = 'SemiBold Condensed') -> QFont:
    """Bahnschrift 的真实字形实例。

    style 可选（本机实测）：
      Regular, Light, SemiLight, SemiBold, Bold
      Condensed, SemiLight Condensed, Light Condensed,
      SemiBold Condensed, Bold Condensed
      SemiCondensed, SemiLight SemiCondensed, ... Bold SemiCondensed
    """
    f = QFont(F_DISPLAY)
    f.setPixelSize(size_px)
    f.setStyleName(style)
    return f


def mono(size_px: int, weight: str = 'Regular') -> QFont:
    """Cascadia Mono：12 个真实字重可用。"""
    f = QFont(F_MONO)
    f.setPixelSize(size_px)
    f.setStyleName(weight)
    return f


def cjk(size_px: int, weight: str = 'Regular') -> QFont:
    """中文：雅黑只有 Regular / Light / Bold 三档，够用。"""
    f = QFont(F_CN)
    f.setPixelSize(size_px)
    f.setStyleName(weight)
    return f


def ui_font(text: str, size_px: int = 13, bold: bool = True,
            mono_face: bool = False) -> QFont:
    """按文本内容挑字体：中文用雅黑，拉丁用工业窄体 / 等宽。

    与 Tk 版 ui_font 的语义一致，但字号单位是**像素**而非 point，
    避免 DPI 二次缩放。
    """
    if has_cjk(text):
        return cjk(size_px, 'Bold' if bold else 'Regular')
    if mono_face:
        return mono(size_px, 'Medium' if bold else 'Regular')
    return display(size_px, 'SemiBold Condensed' if bold else 'Regular')


def qc(hex_color: str) -> QColor:
    return QColor(hex_color)


def blend(c1: str, c2: str, t: float) -> str:
    """两色线性混合（Tk 无 alpha 时的替身；Qt 有真 alpha，这里保留兼容）。"""
    t = max(0.0, min(1.0, t))
    a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
    return '#%02x%02x%02x' % tuple(int(a[k] + (b[k] - a[k]) * t) for k in range(3))


def with_alpha(hex_color: str, alpha: float) -> QColor:
    """真 alpha（Qt 能直接支持，Tk 不能）。"""
    c = QColor(hex_color)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


# ================= 切角几何 =================

def chamfer_polygon(w: float, h: float, cut: float,
                    corners=(True, True, True, True)) -> QPolygonF:
    """45° 切角矩形。corners = (左上, 右上, 右下, 左下)，True 表示切角。

    与 lcars._chamfer_points 完全相同的几何。
    """
    c = max(0.0, min(float(cut), w / 2.0, h / 2.0))
    tl, tr, br, bl = corners
    pts = []
    pts.append(QPointF(c, 0) if tl else QPointF(0, 0))
    pts.append(QPointF(w - c, 0) if tr else QPointF(w, 0))
    if tr:
        pts.append(QPointF(w, c))
    pts.append(QPointF(w, h - c) if br else QPointF(w, h))
    if br:
        pts.append(QPointF(w - c, h))
    pts.append(QPointF(c, h) if bl else QPointF(0, h))
    if bl:
        pts.append(QPointF(0, h - c))
    return QPolygonF(pts)


def paint_chamfer(p: QPainter, rect: QRectF, cut: float, fill=None,
                  outline=None, bw: float = 1.0,
                  corners=(True, True, True, True)) -> None:
    """在 painter 上画一个切角形。

    Qt 的 QPainter 有原生抗锯齿，不需要 Tk 版那套 4x 超采样 +
    LANCZOS 缩放的位图缓存。这是迁移的净收益之一。
    """
    poly = chamfer_polygon(rect.width(), rect.height(), cut, corners)
    poly.translate(rect.left(), rect.top())
    path = QPainterPath()
    path.addPolygon(poly)
    path.closeSubpath()
    if fill is not None:
        p.fillPath(path, fill if isinstance(fill, QColor) else QColor(fill))
    if outline is not None:
        pen = QPen(outline if isinstance(outline, QColor) else QColor(outline), bw)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


def paint_round(p: QPainter, rect: QRectF, r: float, fill=None,
                outline=None, bw: float = 1.0,
                corners=(True, True, True, True)) -> None:
    """圆角矩形，支持单角控制（与 lcars.aa_round_rect 对应）。"""
    tl, tr, br, bl = corners
    path = QPainterPath()
    x, y, w, h = rect.left(), rect.top(), rect.width(), rect.height()
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    if r <= 0.4:
        path.addRect(rect)
    else:
        path.moveTo(x + (r if tl else 0), y)
        path.lineTo(x + w - (r if tr else 0), y)
        if tr:
            path.quadTo(x + w, y, x + w, y + r)
        path.lineTo(x + w, y + h - (r if br else 0))
        if br:
            path.quadTo(x + w, y + h, x + w - r, y + h)
        path.lineTo(x + (r if bl else 0), y + h)
        if bl:
            path.quadTo(x, y + h, x, y + h - r)
        path.lineTo(x, y + (r if tl else 0))
        if tl:
            path.quadTo(x, y, x + r, y)
        path.closeSubpath()
    if fill is not None:
        p.fillPath(path, fill if isinstance(fill, QColor) else QColor(fill))
    if outline is not None:
        pen = QPen(outline if isinstance(outline, QColor) else QColor(outline), bw)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


# ================= 文本绘制 =================

def tracked_text(p: QPainter, x: float, y: float, text: str, font: QFont,
                 color, track: float = 2.0, anchor_v: str = 'middle') -> float:
    """宽字距文字：逐字符绘制。

    Tk 没有字距控制，只能逐字符画。Qt 有 QFont.setLetterSpacing，
    但逐字符绘制能保证与旧版完全一致的间距，所以保留这个实现。
    返回总宽度。
    """
    p.setFont(font)
    p.setPen(color if isinstance(color, QColor) else QColor(color))
    fm = QFontMetricsF(font)
    total = sum(fm.horizontalAdvance(ch) for ch in text) + track * max(0, len(text) - 1)
    cx = x
    if anchor_v == 'middle':
        baseline = y + fm.ascent() / 2 - fm.descent() / 2
    elif anchor_v == 'top':
        baseline = y + fm.ascent()
    else:
        baseline = y
    for ch in text:
        p.drawText(QPointF(cx, baseline), ch)
        cx += fm.horizontalAdvance(ch) + track
    return total


def text_width(text: str, font: QFont, track: float = 0.0) -> float:
    fm = QFontMetricsF(font)
    w = fm.horizontalAdvance(text)
    if track:
        w += track * max(0, len(text) - 1)
    return w


# ================= 微型装饰 =================

def micro_marks(p: QPainter, x: float, y: float, w: float, h: float,
                color, seed: int = 0) -> None:
    """标题条右侧的条码块（近看有细节）。

    与 lcars.micro_marks 相同的视觉，但用 Qt 原生绘制。
    """
    if w <= 4:
        return
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    col = color if isinstance(color, QColor) else QColor(color)
    p.setBrush(col)
    rnd = seed or 1
    cx = x
    i = 0
    while cx < x + w - 2:
        rnd = (rnd * 1103515245 + 12345) & 0x7FFFFFFF
        bw = 1 + (rnd >> 16) % 3
        gap = 1 + (rnd >> 8) % 3
        bh = h * (0.45 + ((rnd >> 4) % 55) / 100.0)
        p.drawRect(QRectF(cx, y + (h - bh) / 2, min(bw, x + w - cx), bh))
        cx += bw + gap
        i += 1
        if i > 60:
            break
    p.restore()


def tick_ruler(p: QPainter, x: float, y: float, w: float, h: float,
               color, n: int = 0) -> None:
    """刻度尺：主刻度长、次刻度短。"""
    if w <= 4:
        return
    p.save()
    col = color if isinstance(color, QColor) else QColor(color)
    p.setPen(QPen(col, 1))
    if not n:
        n = max(4, int(w / 9))
    step = w / n
    for i in range(n + 1):
        cx = x + i * step
        major = (i % 5 == 0)
        th = h if major else h * 0.55
        p.drawLine(QPointF(cx, y + h - th), QPointF(cx, y + h))
    p.restore()
