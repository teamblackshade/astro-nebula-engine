from __future__ import annotations
from dataclasses import asdict, dataclass, field
from typing import Callable
import math
import os
import time
import cv2
import numpy as np

try:
    cv2.ocl.setUseOpenCL(True)
except Exception:
    pass

@dataclass(slots=True)
class RenderSettings:
    duration: 'float' = 6.0
    fps: 'float' = 120.0
    threshold: 'int' = 150
    max_stars: 'int' = 900
    min_radius: 'float' = 2.0
    max_radius: 'float' = 5.0
    star_speed: 'float' = 0.28
    star_dir_x: 'float' = 0.0
    star_dir_y: 'float' = 0.0
    star_dir_z: 'float' = 0.65
    star_rotation: 'float' = 0.0
    star_offset_x: 'float' = 0.0
    star_offset_y: 'float' = 0.0
    star_zoom: 'float' = 0.0
    # 默认不做任何叠加效果：星点就是原图抠出来的真实星光
    twinkle: 'float' = 0.0
    glow: 'float' = 0.0
    # 星芒（衍射星芒）：0 = 关闭；spike_count = 4 或 6 条
    spikes: 'float' = 0.0
    spike_count: 'int' = 4
    bg_speed: 'float' = 0.18
    bg_dir_x: 'float' = 0.0
    bg_dir_y: 'float' = 0.0
    bg_dir_z: 'float' = 0.15
    bg_rotation: 'float' = 0.0
    bg_offset_x: 'float' = 0.0
    bg_offset_y: 'float' = 0.0
    bg_zoom: 'float' = 0.0
    fade: 'float' = 0.5
    framing: 'str' = 'cover'
    loop_motion: 'bool' = False
    seed: 'int' = 2026
    # ---- 动画曲线（时间轴面板）----
    # 运动曲线：motion 从 0 到 1 的推进方式。
    # 默认 smooth = S 曲线（两头慢、中间快），也就是速度上的钟形分布。
    ease_motion: 'str' = 'smooth'
    ease_motion_pow: 'float' = 2.0     # 缓动强度（1=线性，越大越陡）
    # 速度曲线采样：[(时间秒, 速度倍数), ...]，按时间升序。
    # 非空时优先于 ease_motion；曲线积分后归一化，保证整段仍走完 100%。
    # 为空 = 用 ease_motion（旧设置文件仍然可读）。
    # 星点与星云各有自己的一条曲线，可以分开调。
    speed_keys: 'list' = field(default_factory=list)          # 星点
    bg_speed_keys: 'list' = field(default_factory=list)       # 星云（背景）
    # 入点/出点：动画主体在这段区间内推进（占整段的比例）
    motion_in: 'float' = 0.0           # 从整段第几秒开始运动
    motion_out: 'float' = 0.0          # 到整段第几秒停止（0 = 用 duration）
    # 淡入淡出
    fade_in: 'float' = 0.5
    fade_out: 'float' = 0.5
    fade_in_curve: 'str' = 'smooth'
    fade_out_curve: 'str' = 'smooth'
    # 结尾渐黑（转场）：最后 N 秒把画面压到全黑
    fade_to_black: 'float' = 0.0
    fade_to_black_curve: 'str' = 'smooth'
    def to_dict(self) -> 'dict':
        return asdict(self)

    @classmethod
    def from_dict(cls, values: 'dict') -> "'RenderSettings'":
        valid = cls.__dataclass_fields__
        return cls(**{k: v for k, v in values.items() if k in valid})


# ---------------- 缓动曲线 ----------------
EASE_NAMES = ['linear', 'ease_in', 'ease_out', 'ease_in_out', 'smooth', 'hold']


def ease(x: 'float', kind: 'str' = 'linear', power: 'float' = 2.0) -> 'float':
    """把 0..1 的线性进度映射成缓动后的进度。

    linear      匀速
    ease_in     慢起（加速）
    ease_out    快起（减速）
    ease_in_out 两头慢中间快
    smooth      余弦平滑（S 曲线，最自然）
    hold        阶跃（到 1 才跳变，用于硬切）
    """
    x = 0.0 if x < 0 else (1.0 if x > 1 else x)
    p = max(1.0, float(power))
    if kind == 'ease_in':
        return x ** p
    if kind == 'ease_out':
        return 1.0 - (1.0 - x) ** p
    if kind == 'ease_in_out':
        if x < 0.5:
            return 0.5 * (2.0 * x) ** p
        return 1.0 - 0.5 * (2.0 * (1.0 - x)) ** p
    if kind == 'smooth':
        return (1.0 - math.cos(x * math.pi)) / 2.0
    if kind == 'hold':
        return 1.0 if x >= 1.0 else 0.0
    return x


def motion_progress(t: 'float', s: 'RenderSettings', part: 'str' = 'star') -> 'float':
    """动画主体进度：先按入点/出点裁剪区间，再套缓动曲线。

    part='star' 用星点曲线（speed_keys），part='bg' 用星云曲线（bg_speed_keys）。
    speed_keys 非空时改用速度曲线：对速度做积分再归一化到 1.0，
    这样「哪里快」由曲线高度直接决定，整段仍然走完 100%。
    """
    duration = max(0.1, s.duration)
    t_in = max(0.0, min(duration, float(s.motion_in)))
    t_out = float(s.motion_out)
    if t_out <= t_in:
        t_out = duration
    t_out = max(t_in + 0.01, min(duration, t_out))
    span = t_out - t_in
    raw = (t - t_in) / span
    raw = 0.0 if raw < 0 else (1.0 if raw > 1 else raw)
    if s.loop_motion:
        # 往返：0->1->0
        raw = (1.0 - math.cos(raw * math.pi * 2)) / 2.0
        return raw
    field = 'bg_speed_keys' if part == 'bg' else 'speed_keys'
    keys = getattr(s, field, None)
    if not keys and part == 'bg':
        # 星云没有单独曲线时跟随星点（旧设置文件的默认行为）
        keys = getattr(s, 'speed_keys', None)
    if keys:
        return _speed_progress(raw, keys, duration, t_in, t_out)
    return ease(raw, s.ease_motion, s.ease_motion_pow)


# ---------------- 速度曲线 ----------------
SPEED_MIN = 0.05
SPEED_MAX = 4.0
SPEED_LUT_N = 2048


def _speed_nodes(keys: 'list', duration: 'float', t_in: 'float', t_out: 'float'):
    """把 (时间秒, 速度) 节点裁到 [t_in, t_out]，转成归一化区间内的节点。

    返回 (xs, vs)：xs 是 0..1 的归一化时间，vs 是对应速度，按 xs 升序。
    两端自动补齐，保证 x=0 和 x=1 都有定义（否则曲线画不到头）。
    """
    span = max(1e-6, t_out - t_in)
    pts = []
    for k in keys:
        try:
            kt, kv = float(k[0]), float(k[1])
        except (TypeError, IndexError, ValueError):
            continue
        x = (kt - t_in) / span
        v = min(SPEED_MAX, max(SPEED_MIN, kv))
        pts.append((min(1.0, max(0.0, x)), v))
    if not pts:
        return [0.0, 1.0], [1.0, 1.0]
    pts.sort(key=lambda p: p[0])
    if pts[0][0] > 0.0:
        pts.insert(0, (0.0, pts[0][1]))
    if pts[-1][0] < 1.0:
        pts.append((1.0, pts[-1][1]))
    # 合并时间上重合的节点（保留后出现的），避免除零
    merged = [pts[0]]
    for p in pts[1:]:
        if p[0] - merged[-1][0] < 1e-6:
            merged[-1] = (merged[-1][0], p[1])
        else:
            merged.append(p)
    if len(merged) < 2:
        merged = [(0.0, merged[0][1]), (1.0, merged[0][1])]
    return [p[0] for p in merged], [p[1] for p in merged]


def _pchip_slopes(xs: 'list', vs: 'list') -> 'list':
    """单调三次 Hermite（PCHIP）的切线斜率：曲线平滑且不过冲出负速度。"""
    n = len(xs)
    if n < 2:
        return [0.0] * n
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    delta = []
    for i in range(n - 1):
        delta.append((vs[i + 1] - vs[i]) / h[i] if h[i] > 1e-12 else 0.0)
    m = [0.0] * n
    if n == 2:
        m[0] = m[1] = delta[0]
        return m
    m[0] = delta[0]
    m[-1] = delta[-1]
    for i in range(1, n - 1):
        if delta[i - 1] * delta[i] <= 0.0:
            m[i] = 0.0            # 极值点：切线压平，防止过冲
        else:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
    return m


def _pchip_eval(xs: 'list', vs: 'list', ms: 'list', x: 'float') -> 'float':
    """在归一化时间 x 处求 PCHIP 插值。"""
    x = min(1.0, max(0.0, x))
    n = len(xs)
    if n == 0:
        return 1.0
    if n == 1:
        return vs[0]
    if x <= xs[0]:
        return vs[0]
    if x >= xs[-1]:
        return vs[-1]
    lo, hi = 0, n - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    h = xs[hi] - xs[lo]
    if h <= 1e-12:
        return vs[lo]
    t = (x - xs[lo]) / h
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    return (h00 * vs[lo] + h10 * h * ms[lo]
            + h01 * vs[hi] + h11 * h * ms[hi])


def _speed_profiled(keys: 'list', duration: 'float', t_in: 'float', t_out: 'float'):
    """返回 (xs, vs, ms)，供画曲线和积分共用。"""
    xs, vs = _speed_nodes(keys, duration, t_in, t_out)
    ms = _pchip_slopes(xs, vs)
    return xs, vs, ms


def _speed_area_smooth(xs, vs, ms, a: 'float', b: 'float') -> 'float':
    """平滑速度曲线在 [a, b] 上的积分（高斯-勒让德，每段 4 点，精度足够）。"""
    if b <= a:
        return 0.0
    # 4 点 Gauss-Legendre 在 [-1,1] 上的节点与权重
    gx = (-0.8611363115940526, -0.3399810435848563,
          0.3399810435848563, 0.8611363115940526)
    gw = (0.3478548451374538, 0.6521451548625461,
          0.6521451548625461, 0.3478548451374538)
    area = 0.0
    n = len(xs)
    for i in range(n - 1):
        x0, x1 = xs[i], xs[i + 1]
        if x1 <= a or x0 >= b:
            continue
        lo = max(a, x0)
        hi = min(b, x1)
        if hi <= lo:
            continue
        half = 0.5 * (hi - lo)
        mid = 0.5 * (hi + lo)
        for gxi, gwi in zip(gx, gw):
            area += gwi * _pchip_eval(xs, vs, ms, mid + half * gxi) * half
    return area


_SPEED_LUT_CACHE = {}


def _speed_lut(keys: 'list', duration: 'float', t_in: 'float', t_out: 'float'):
    """把速度曲线预先积成 LUT 并缓存，每帧只查表，避免重复积分。"""
    key = (tuple((round(float(k[0]), 6), round(float(k[1]), 6)) for k in keys),
           round(duration, 4), round(t_in, 4), round(t_out, 4))
    hit = _SPEED_LUT_CACHE.get(key)
    if hit is not None:
        return hit
    xs, vs, ms = _speed_profiled(keys, duration, t_in, t_out)
    total = _speed_area_smooth(xs, vs, ms, 0.0, 1.0)
    if total <= 1e-9:
        lut = np.linspace(0.0, 1.0, SPEED_LUT_N, dtype=np.float32)
    else:
        lut = np.empty(SPEED_LUT_N, dtype=np.float32)
        for i in range(SPEED_LUT_N):
            lut[i] = _speed_area_smooth(xs, vs, ms, 0.0, i / (SPEED_LUT_N - 1)) / total
        lut[0] = 0.0
        lut[-1] = 1.0
    if len(_SPEED_LUT_CACHE) > 64:
        _SPEED_LUT_CACHE.clear()
    _SPEED_LUT_CACHE[key] = lut
    return lut


def _speed_progress(raw: 'float', keys: 'list', duration: 'float',
                    t_in: 'float', t_out: 'float') -> 'float':
    """归一化时间 raw(0..1) -> 动画进度(0..1)。"""
    lut = _speed_lut(keys, duration, t_in, t_out)
    x = min(1.0, max(0.0, raw)) * (SPEED_LUT_N - 1)
    i0 = int(x)
    if i0 >= SPEED_LUT_N - 1:
        return 1.0
    f = x - i0
    return float(lut[i0] * (1.0 - f) + lut[i0 + 1] * f)


def speed_at(x: 'float', keys: 'list', duration: 'float',
             t_in: 'float', t_out: 'float') -> 'float':
    """归一化时间处的瞬时速度（画曲线用，平滑插值）。"""
    xs, vs, ms = _speed_profiled(keys, duration, t_in, t_out)
    return _pchip_eval(xs, vs, ms, x)


# ---------------- 速度曲线预设 ----------------
# 归一化时间 0..1 上的速度节点。s_curve 是钟形（两头慢中间快）= 位置上的标准 S。
SPEED_PRESETS = {
    'uniform': [(0.0, 1.0), (1.0, 1.0)],
    'slow_start': [(0.0, 0.25), (0.5, 0.9), (1.0, 2.0)],
    'slow_end': [(0.0, 2.0), (0.5, 0.9), (1.0, 0.25)],
    's_curve': [(0.0, 0.15), (0.25, 1.0), (0.5, 2.2), (0.75, 1.0), (1.0, 0.15)],
    'snap': [(0.0, 0.05), (0.75, 0.05), (0.92, 1.4), (1.0, 3.8)],
}


def preset_keys(name: 'str', duration: 'float', t_in: 'float', t_out: 'float') -> 'list':
    """把预设的归一化关键帧转成绝对时间（秒），供 UI 写入 speed_keys。"""
    pts = SPEED_PRESETS.get(name) or SPEED_PRESETS['uniform']
    span = max(1e-6, t_out - t_in)
    return [(round(t_in + x * span, 4), round(v, 4)) for x, v in pts]


def fade_alpha_at(t: 'float', s: 'RenderSettings') -> 'float':
    """综合淡入、淡出、结尾渐黑后的亮度系数（0..1）。"""
    duration = max(0.1, s.duration)
    a = 1.0
    fi = max(0.0, float(s.fade_in))
    if fi > 0:
        x = min(1.0, max(0.0, t / fi))
        a = min(a, ease(x, s.fade_in_curve))
    fo = max(0.0, float(s.fade_out))
    if fo > 0:
        x = min(1.0, max(0.0, (duration - t) / fo))
        a = min(a, ease(x, s.fade_out_curve))
    fb = max(0.0, float(s.fade_to_black))
    if fb > 0:
        # 最后 fb 秒压到全黑
        x = min(1.0, max(0.0, (duration - t) / fb))
        a = min(a, ease(x, s.fade_to_black_curve))
    return 0.0 if a < 0 else (1.0 if a > 1 else a)


@dataclass(slots=True)
class ParticleCloud:
    xy: 'np.ndarray'
    depth: 'np.ndarray'
    phase: 'np.ndarray'
    energy: 'np.ndarray'
    colors: 'np.ndarray'
    size_factor: 'np.ndarray'
    sprites: 'list' = None
    @classmethod
    def empty(cls) -> "'ParticleCloud'":
        return cls(np.empty((0, 2), np.float32), np.empty(0, np.float32), np.empty(0, np.float32), np.empty(0, np.float32), np.empty((0, 3), np.float32), np.empty(0, np.float32), [])


@dataclass
class MaskRegion:
    points: 'list'
    weight: 'float'


class StarMask:
    '''区域加权蒙版：在指定多边形区域内，把星点提取的亮度权重乘上 weight。

    weight < 1 抑制该区域星点（更少、更暗）；weight > 1 增强（更多、更亮）。
    区域外默认 weight=1（不影响原有行为）。多个区域可叠加（权重相乘）。
    坐标基于分析用图像（render_bgr / 星点图）像素空间。
    '''

    def __init__(self):
        self.regions = []

    def add_region(self, points, weight):
        if len(points) >= 3:
            self.regions.append(MaskRegion(list(points), float(weight)))

    def remove_last(self):
        if self.regions:
            self.regions.pop()

    def clear(self):
        self.regions = []

    def is_empty(self):
        return not self.regions

    def weight_array(self, h, w):
        arr = np.ones((h, w), np.float32)
        if not self.regions:
            return arr
        for reg in self.regions:
            pts = reg.points
            if len(pts) < 3:
                continue
            m = np.zeros((h, w), np.uint8)
            cv2.fillPoly(m, [np.asarray(pts, np.int32).reshape(-1, 1, 2)], 255)
            arr[m.astype(bool)] *= reg.weight
        return arr

    def to_dict(self):
        return {'regions': [{'points': list(r.points), 'weight': float(r.weight)}
                            for r in self.regions]}

    @classmethod
    def from_dict(cls, d):
        obj = cls()
        for r in (d or {}).get('regions', []):
            obj.regions.append(MaskRegion(list(r.get('points', [])), float(r.get('weight', 1.0))))
        return obj


# 输出分辨率预设：标签 → (宽, 高)
# 标签里直接写清楚像素数；选「原图比例」时输出就是这张表的精确尺寸。
RES_PRESETS = [
    ('720p (1280×720)', 1280, 720),
    ('1080p (1920×1080)', 1920, 1080),
    ('1440p (2560×1440)', 2560, 1440),
    ('4K (3840×2160)', 3840, 2160),
    ('8K (7680×4320)', 7680, 4320),
]
RESOLUTION_VALUES = [label for label, _w, _h in RES_PRESETS] + ['SOURCE', 'CUSTOM']

# 帧率预设：常规 + 广电（NTSC 29.97 / PAL 25 / 电影 24 / 23.98）
FPS_VALUES = ['23.98', '24', '25', '29.97', '30', '48', '50', '59.94', '60', '120']

# UI 选项值 → 内部语义。旧预设存的是中文，这里做双向兼容。
ASPECT_ALIASES = {
    '原图比例': 'SOURCE', '16:9 横屏': '16:9', '9:16 竖屏': '9:16', '1:1 方形': '1:1',
}
FRAMING_ALIASES = {
    '裁切填满': 'COVER', '完整显示': 'CONTAIN', '拉伸填满': 'STRETCH',
}
RESOLUTION_ALIASES = {'原图': 'SOURCE', '自定义': 'CUSTOM'}


def norm_aspect(v: 'str') -> 'str':
    return ASPECT_ALIASES.get(v, v)


def norm_framing(v: 'str') -> 'str':
    return FRAMING_ALIASES.get(v, v)


def norm_resolution(v: 'str') -> 'str':
    return RESOLUTION_ALIASES.get(v, v)


def output_size(source_shape: 'tuple[int, int]', resolution: 'str', aspect: 'str',
                custom: 'tuple[int, int] | None' = None) -> 'tuple[int, int]':
    h, w = source_shape
    aspect = norm_aspect(aspect)
    resolution = norm_resolution(resolution)
    ratios = {'SOURCE': w / h, '16:9': 1.7777777777777777, '9:16': 0.5625, '1:1': 1.0}
    ratio = ratios.get(aspect, w / h)
    if resolution == 'CUSTOM':
        if custom and int(custom[0]) > 1 and int(custom[1]) > 1:
            return max(2, int(custom[0]) // 2 * 2), max(2, int(custom[1]) // 2 * 2)
        resolution = 'SOURCE'      # 没填就退回原图
    if resolution == 'SOURCE':
        if aspect == 'SOURCE':
            return w // 2 * 2, h // 2 * 2
        pixels = w * h
        out_h = int(np.sqrt(pixels / ratio))
        out_w = int(out_h * ratio)
    else:
        preset = None
        for label, pw, ph in RES_PRESETS:
            if label == resolution:
                preset = (pw, ph)
                break
        if preset is None:
            preset = (1920, 1080)
        pw, ph = preset
        if aspect == 'SOURCE':
            # 预设就是精确像素，不做二次缩放
            out_w, out_h = pw, ph
        elif ratio >= 1:
            out_h = ph
            out_w = int(round(out_h * ratio))
        else:
            out_w = pw
            out_h = int(round(out_w / ratio))
    return max(2, out_w // 2 * 2), max(2, out_h // 2 * 2)

class NebulaRenderer:
    '''One rendering path shared by preview and export.'''

    def __init__(self, image_bgr: 'np.ndarray', settings: 'RenderSettings', particles: 'ParticleCloud | None'=None, star_image_bgr: 'np.ndarray | None'=None, mask: 'StarMask | None' = None):
        self.source = np.ascontiguousarray(image_bgr)
        self.settings = settings
        self.use_gpu = False  # 首帧自动测速后决定
        self._gpu_checked = False
        if star_image_bgr is not None:
            self.star_source = np.ascontiguousarray(star_image_bgr)
            # 分离模式：base（星云背景）与星点图是两张不同的图。
            # 此时 base 是纯背景，背景层绝不能被星点层修改。
            self._separate_star_source = True
        else:
            self.star_source = self.source
            # 单图模式：这张图既当背景又当星点源。
            # 星点要走，原位必须把星点抠掉，否则留幽灵。
            self._separate_star_source = False
        self.mask = mask
        # 星芒缓存（核函数 + 各尺寸缩放结果 + 逐星成品图）
        self._spike_cache = {}
        self._spike_kernel_cache = {}
        self._spike_star_cache = {}
        # 星点 sprite 的面积平均预滤波结果（缩小很多倍时用，抑制欠采样闪烁）
        self._prefilter_cache = {}
        # 逐星 warp 用的 2x3 矩阵（复用，避免每帧每星都分配）
        self._warp_M = np.zeros((2, 3), np.float32)
        if particles is not None:
            self.particles = particles
            self._sprite_cache = None
            self._sprite_cache_d = None
            self._r_src_arr = None
            self._R_arr = None
            self._sprite_ok = None
            self._delta_cache = None
            self._fitted_cache = None
            self._starless_cache = None
            self._subpix_cache = {}
            return
        self.particles = self.detect_particles()
        self._sprite_cache = None
        self._sprite_cache_d = None
        self._r_src_arr = None
        self._R_arr = None
        self._sprite_ok = None
        self._delta_cache = None
        self._fitted_cache = None
        self._starless_cache = None
        self._subpix_cache = {}

    @staticmethod
    def suggest_threshold(image_bgr: 'np.ndarray', max_stars: 'int' = 900) -> 'int':
        '''按图像内容给一个合适的星点检测阈值。

        固定阈值（比如 150）在很多真实星野里会漏掉大半暗星 —— 那些暗星不参与
        动画、仍然留在背景里，看上去就是「星点没动 / 原位还留着一个一模一样的」。
        这里取「第 N 亮局部极大值」作为阈值（N = max_stars），
        也就是让尽可能多的真星进入动画层，同时不把噪声当星点。
        '''
        try:
            h, w = image_bgr.shape[:2]
            sc = min(1.0, 2200.0 / max(h, w))
            if sc < 1.0:
                small = cv2.resize(image_bgr, (max(1, int(w * sc)), max(1, int(h * sc))),
                                   interpolation=cv2.INTER_AREA)
            else:
                small = image_bgr
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            smooth = cv2.GaussianBlur(gray, (0, 0), 0.65).astype(np.float32)
            maxima = smooth == cv2.dilate(smooth, np.ones((5, 5), np.uint8))
            vals = np.sort(smooth[maxima & (smooth > 4)])[::-1]
            if vals.size < 8:
                return 150
            n = int(max(50, min(int(max_stars), vals.size)))
            v = float(vals[n - 1])
            floor = float(np.median(smooth)) * 2.0 + 12.0
            return int(max(30, min(220, max(v, floor))))
        except Exception:
            return 150

    def detect_particles(self) -> 'ParticleCloud':
        s = self.settings
        source_h, source_w = self.star_source.shape[:2]
        detect_scale = min(1.0, 2200.0 / max(source_h, source_w))
        if detect_scale < 1.0:
            detection_source = cv2.resize(self.star_source, (max(1, int(source_w * detect_scale)), max(1, int(source_h * detect_scale))), interpolation=cv2.INTER_AREA)
        else:
            detection_source = self.star_source
        gray = cv2.cvtColor(detection_source, cv2.COLOR_BGR2GRAY)
        smooth = cv2.GaussianBlur(gray, (0, 0), 0.65).astype(np.float32)
        # ---- 区域蒙版：把星点检测亮度按权重调制（抑制/增强特定区域）----
        if self.mask is not None and not self.mask.is_empty():
            wmap = self.mask.weight_array(source_h, source_w)
            if detect_scale < 1.0:
                wmap = cv2.resize(wmap, (detection_source.shape[1], detection_source.shape[0]),
                                 interpolation=cv2.INTER_LINEAR)
            smooth = smooth * wmap
        maxima = (smooth == cv2.dilate(smooth, np.ones((5, 5), np.uint8))) & (smooth >= s.threshold)
        ys, xs = np.nonzero(maxima)
        if len(xs) == 0 or s.max_stars <= 0:
            return ParticleCloud.empty()
        rng = np.random.default_rng(s.seed)
        values = smooth[ys, xs]
        target = min(int(s.max_stars), len(xs))
        candidate_cap = max(12000, target * 16)
        if len(xs) > candidate_cap:
            bright_count = candidate_cap // 3
            bright = np.argpartition(values, -bright_count)[-bright_count:]
            remaining_mask = np.ones(len(xs), dtype=bool)
            remaining_mask[bright] = False
            remaining = np.flatnonzero(remaining_mask)
            random_part = rng.choice(remaining, candidate_cap - bright_count, replace=False)
            keep = np.concatenate((bright, random_part))
            xs, ys, values = xs[keep], ys[keep], values[keep]
        target = min(target, len(xs))
        tile_size = max(12, int(np.sqrt(gray.shape[0] * gray.shape[1] / max(1, target)) * 0.72))
        tile_x = xs // tile_size
        tile_y = ys // tile_size
        tile_ids = tile_y * (gray.shape[1] // tile_size + 1) + tile_x
        buckets = {}
        for index, tile in enumerate(tile_ids):
            buckets.setdefault(int(tile), []).append(index)
        for bucket in buckets.values():
            rng.shuffle(bucket)
            bucket.sort(key=(lambda i: float(values[i]) + rng.uniform(0, 42)), reverse=True)
        selected = []
        active = list(buckets.values())
        rng.shuffle(active)
        while active and len(selected) < target:
            next_active = []
            rng.shuffle(active)
            for bucket in active:
                if bucket and len(selected) < target:
                    selected.append(bucket.pop(0))
                if bucket:
                    next_active.append(bucket)
            active = next_active
        order = np.asarray(selected, dtype=np.intp)
        xs, ys, values = xs[order], ys[order], values[order]
        xy = np.column_stack((xs / detect_scale, ys / detect_scale)).astype(np.float32)
        depth = rng.uniform(0.72, 1.35, len(xy)).astype(np.float32)
        phase = rng.uniform(0, np.pi * 2, len(xy)).astype(np.float32)
        energy = np.clip(values.astype(np.float32) / 255, 0.25, 1.0)
        sample_x = np.clip(np.rint(xy[:, 0]).astype(np.intp), 0, source_w - 1)
        sample_y = np.clip(np.rint(xy[:, 1]).astype(np.intp), 0, source_h - 1)
        colors = self.star_source[sample_y, sample_x].astype(np.float32)
        colors = np.clip(colors * 0.4 + 153.0, 0, 255)
        # 尺寸抖动收窄到 ≈1：静止时 sprite 按原图 1:1 绘制，形态与原图一致；
        # 之前 0.62~1.08 的随机缩放会让每颗星的显示大小都与原图对不上。
        # 尺寸不再做随机抖动：星点 sprite 本身就是原图的真实大小，
        # 再乘 0.95~1.05 只会让它偏离原图。
        size_factor = np.ones(len(xy), np.float32)
        # 提取每颗星点真正的像素：连同 PSF 暗翼一起抠出来，并做软边羽化，
        # 这样星点形态（核心 + 光晕 + 柔和边缘）和原图一致，不再是一块硬边方块。
        sprites = []
        gray_src = cv2.cvtColor(self.star_source, cv2.COLOR_BGR2GRAY)
        # 星云核心 / 亮斑这类「非星状」候选要剔掉：
        # 半峰半径 r_core 很大 = 光斑铺开一片，不是点状星点。
        # 实测（ic1848 素材）：真星 r_core ≤ 11，星云核心误检 r_core ≥ 34，
        # 两者之间有 23 的空档，阈值很安全。
        # 不剔除的话：纯星云图会被检出几个「星点」，从底图减除时挖出巨大黑洞，
        # 而且这些光斑还会当星点乱飘。
        r_limit = self._star_core_limit()
        keep_mask = np.zeros(len(xy), bool)
        for idx, (px, py) in enumerate(np.rint(xy).astype(np.intp)):
            patch, r_core, R = self._extract_star_sprite(gray_src, self.star_source, px, py)
            if r_core > r_limit:
                continue
            sprites.append((patch, float(r_core), float(R)))
            keep_mask[idx] = True
        if not sprites:
            return ParticleCloud.empty()
        xy = xy[keep_mask]
        depth = depth[keep_mask]
        phase = phase[keep_mask]
        energy = energy[keep_mask]
        colors = colors[keep_mask]
        size_factor = size_factor[keep_mask]
        bg_h, bg_w = self.source.shape[:2]
        if (bg_h, bg_w) != (source_h, source_w):
            xy = xy * np.array([bg_w / source_w, bg_h / source_h], np.float32)
        return ParticleCloud(xy, depth, phase, energy, colors, size_factor, sprites)

    def _star_core_limit(self) -> 'float':
        '''「点状星点」的半峰半径上限（源图像素）。

        星点 PSF 紧致（r_core 几个像素），星云核心/亮斑则铺开几十像素。
        实测（ic1848 素材 3816×2140）：真星 r_core ≤ 11，星云核心误检 r_core ≥ 34，
        中间有 23 的空档；这里取 0.009×短边 ≈ 19，两侧都留了余量，
        高分辨率素材里的真亮星也不会被误杀。
        '''
        h, w = self.star_source.shape[:2]
        return max(14.0, 0.009 * min(h, w))

    @staticmethod
    def _fit(image: 'np.ndarray', width: 'int', height: 'int', mode: 'str') -> 'tuple[np.ndarray, np.ndarray]':
        ih, iw = image.shape[:2]
        if mode == 'stretch':
            sx, sy = width / iw, height / ih
            return cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA), np.array([sx, sy], np.float32)
        scale = min(width / iw, height / ih) if mode == 'contain' else max(width / iw, height / ih)
        nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
        resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        canvas = np.zeros((height, width, 3), np.uint8)
        src_x, src_y = max(0, (nw - width) // 2), max(0, (nh - height) // 2)
        dst_x, dst_y = max(0, (width - nw) // 2), max(0, (height - nh) // 2)
        cw, ch = min(width, nw), min(height, nh)
        canvas[dst_y:dst_y + ch, dst_x:dst_x + cw] = resized[src_y:src_y + ch, src_x:src_x + cw]
        return canvas, np.array([scale, scale], np.float32)

    @staticmethod
    def _estimate_radius(gray: 'np.ndarray', x: 'int', y: 'int', floor_frac: 'float' = 0.5) -> 'float':
        '''估算某峰点处星点的实际半径。

        floor_frac=0.5  → 扫到亮度降到峰值一半（星点「核心」半径，原行为）；
        floor_frac=0.08 → 扫到峰值 8%（含 PSF 暗翼，用于把星点的完整光晕一起抠出来）。
        '''
        h, w = gray.shape[:2]
        x = int(np.clip(x, 0, w - 1))
        y = int(np.clip(y, 0, h - 1))
        peak = int(gray[y, x])
        if peak <= 1:
            return 2.0
        floor = max(1, peak * floor_frac)
        r = 1
        while r < 48:
            nx = x + r
            if nx >= w or int(gray[y, nx]) < floor:
                break
            r += 1
        r2 = 1
        while r2 < 48:
            ny = y + r2
            if ny >= h or int(gray[ny, x]) < floor:
                break
            r2 += 1
        return float(max(r, r2) + 1)

    @staticmethod
    def _extract_star_sprite(gray_src: 'np.ndarray', star_src: 'np.ndarray', px: 'int', py: 'int'):
        '''从原图抠出星点：局部背景减除（色度/亮度抠像），保留拍摄到的真实形态。

        旧做法是乘一个圆形羽化罩（alpha = (R-dist)/feather），等于把每颗星
        强行裁成圆盘——星芒、不规则光晕全被切掉，看起来就像合成的圆点。
        现在改成：
          1. 取一块足够大的方块（含星芒），用外环中位数估局部背景；
          2. 逐通道减去背景 → 剩下的就是星点自身的亮光（颜色保留）；
          3. 只在最外 20% 做羽化，去掉方块硬边，星核和星芒完全不动。

        返回 (patch, r_core, R)：
          patch  = 星点真实亮光（RGB，已减背景）
          r_core = 半峰核心半径（用于显示尺寸映射）
          R      = 抠取半径（含外沿羽化）
        '''
        h, w = gray_src.shape[:2]
        px = int(np.clip(px, 0, w - 1))
        py = int(np.clip(py, 0, h - 1))
        r_core = max(1.0, NebulaRenderer._estimate_radius(gray_src, px, py))
        # 完整 PSF 半径：扫到峰值 8% 处（含 faint wings）
        r_psf = max(r_core, NebulaRenderer._estimate_radius(gray_src, px, py, floor_frac=0.08))
        # 抠取半径给足：星芒通常比 PSF 半径长，切太小会把星芒截断
        R = int(round(max(r_psf * 1.45, r_core * 2.2, 5)))
        R = min(R, 56)
        sw, sh = star_src.shape[1], star_src.shape[0]
        x0, y0 = max(0, px - R), max(0, py - R)
        x1, y1 = min(sw - 1, px + R), min(sh - 1, py + R)
        patch = star_src[y0:y1 + 1, x0:x1 + 1].astype(np.float32)
        ph, pw = patch.shape[:2]
        cy, cx = (py - y0), (px - x0)
        yy, xx = np.mgrid[0:ph, 0:pw]
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        # 局部背景：稳健平面拟合。
        # 直接对外环做最小二乘，暗星自己的光晕会被平面「吃掉」→ 抠出来的
        # sprite 接近空 → 暗星留在背景里不动（看着就像原位留了个星）。
        # 这里把外环分成 4 个象限、各取中位数（星芒落在哪个象限都不影响中位数），
        # 再用这 4 个稳健点拟合平面。
        ring = dist >= 0.85 * R
        if int(ring.sum()) < 12:
            ring = dist >= 0.7 * R
        if patch.ndim == 3:
            quads = []
            for sxq in (-1, 1):
                for syq in (-1, 1):
                    m = ring & (np.sign(xx - cx) == sxq) & (np.sign(yy - cy) == syq)
                    if int(m.sum()) >= 2:
                        quads.append((float(xx[m].mean()), float(yy[m].mean()),
                                      np.median(patch[m], axis=0).astype(np.float32)))
            if len(quads) >= 3:
                A = np.array([[1.0, q[0], q[1]] for q in quads], np.float32)
                B = np.array([q[2] for q in quads], np.float32)
                coeff, *_ = np.linalg.lstsq(A, B, rcond=None)
                plane = (coeff[0][None, None, :]
                         + coeff[1][None, None, :] * xx[:, :, None]
                         + coeff[2][None, None, :] * yy[:, :, None])
                sig = np.clip(patch - plane, 0.0, 255.0)
            else:
                bg = np.median(patch[ring], axis=0).astype(np.float32)
                sig = np.clip(patch - bg[None, None, :], 0.0, 255.0)
        else:
            bg = float(np.median(patch[ring]))
            sig = np.clip(patch - bg, 0.0, 255.0)
        # 只在最外 1.2px 羽化去掉方块硬边。
        # 之前按 R 的 20% 羽化（半径 13 的星就是 2.6px 渐隐），
        # 星点边缘看着像蒙了一层雾，很「不实」。现在只切最外一圈。
        feather = 1.2
        alpha = np.clip((R - 0.2 - dist) / feather, 0.0, 1.0)
        if sig.ndim == 3:
            alpha = alpha[:, :, None]
        return (sig * alpha).astype(np.uint8), float(r_core), float(R)

    def _get_starless(self):
        '''返回星云背景层。

        架构原则：星点层与星云层完全独立、互不影响。
          - 分离模式（base 与星点图是两张图）：base 是纯星云背景，
            **一个像素都不动**。历史上这里做「背景 = base − Σsprite」，
            对分离用法就是凭空挖洞：base 里根本没有那些星，
            静止时 sprite 加回抵消看不出来，星点一动黑洞就裸露。
          - 单图模式（同一张图既当背景又当星点源）：星点要能走，
            原位必须把星点抠掉，否则留下幽灵星。这里只扣「点状真星」，
            星云核心那类非星状候选已在检测阶段剔除，不会误伤星云。
        '''
        sprites = self.particles.sprites or []
        if self._separate_star_source or not sprites:
            # 分离模式：背景 = base 原样
            return self.source
        # 单图模式：逐星精确减除（sprite 来自同一张图，坐标一一对应）
        src = self.source
        key = (id(src), id(sprites))
        if self._starless_cache is not None and self._starless_cache[0] == key:
            return self._starless_cache[1]
        bg_h, bg_w = src.shape[:2]
        out = src.astype(np.int16)
        for (x, y), (patch, r_core, R) in zip(self.particles.xy, sprites):
            px, py = int(round(x)), int(round(y))
            x0, y0 = max(0, px - int(R)), max(0, py - int(R))
            x1, y1 = min(bg_w, px + int(R) + 1), min(bg_h, py + int(R) + 1)
            if x1 <= x0 or y1 <= y0:
                continue
            sub = patch[:y1 - y0, :x1 - x0].astype(np.int16)
            out[y0:y1, x0:x1] = np.clip(out[y0:y1, x0:x1] - sub, 0, 255)
        self._starless_cache = (key, out.astype(np.uint8))
        return self._starless_cache[1]

    def _gpu_bench(self, fitted: 'np.ndarray') -> None:
        '''OpenCL 路径在这个负载上是负优化，直接关闭。

        实测（RTX 5080 Laptop + 1100x733 warp）：CPU 0.77ms，UMat 4.26ms。
        原因：每次 warpAffine 都要把图上传显存再下载回来，PCIe 往返
        远贵于这块小图的计算本身。保留测量代码便于将来换大图时复查。
        '''
        self._gpu_checked = True
        self.use_gpu = False
        return
        # --- 以下为历史测量代码，保留备查 ---
        if not cv2.ocl.haveOpenCL():
            return
        try:
            matrix = cv2.getRotationMatrix2D((fitted.shape[1] / 2, fitted.shape[0] / 2), 0.0, 1.0)
            t0 = time.perf_counter()
            for _ in range(3):
                cv2.warpAffine(fitted, matrix, (fitted.shape[1], fitted.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
            cpu_ms = (time.perf_counter() - t0) / 3 * 1000
            src_u = cv2.UMat(fitted)
            cv2.UMat.get(cv2.warpAffine(src_u, matrix, (fitted.shape[1], fitted.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101))  # warmup
            t0 = time.perf_counter()
            for _ in range(3):
                out = cv2.warpAffine(src_u, matrix, (fitted.shape[1], fitted.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
                cv2.UMat.get(out)
            gpu_ms = (time.perf_counter() - t0) / 3 * 1000
            self.use_gpu = gpu_ms < cpu_ms * 0.9  # 至少快 10% 才值得来回拷贝
        except Exception:
            self.use_gpu = False

    def _warp_matrix(self, width: 'int', height: 'int', motion: 'float') -> 'np.ndarray':
        '''背景图的 warp 矩阵（平移 + 缩放 + 旋转），成品与星点裁切共用同一套。'''
        s = self.settings
        dx = s.bg_offset_x + s.bg_dir_x * s.bg_speed * motion * width * 0.28
        dy = -s.bg_offset_y - s.bg_dir_y * s.bg_speed * motion * height * 0.28
        zoom = max(0.15, 1 + s.bg_zoom + s.bg_dir_z * s.bg_speed * motion * 0.95)
        angle = s.bg_rotation * motion
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, zoom)
        matrix[:, 2] += dx, dy
        return matrix

    def _photo_rect(self, width: 'int', height: 'int', fit_scale: 'np.ndarray',
                    framing: 'str | None', motion: 'float') -> 'tuple[int, int, int, int]':
        '''底图在画面里实际占据的范围（fit + warp 之后的轴对齐包围盒）。

        星点只允许画在这个范围里；否则 contain 布局下会画到上下黑边里
        （也就是「星点超出底图」）。
        '''
        mode = framing or self.settings.framing
        ih, iw = self.source.shape[:2]
        if mode == 'contain':
            nw = max(1, int(round(iw * float(fit_scale[0]))))
            nh = max(1, int(round(ih * float(fit_scale[1]))))
            dx = (width - nw) // 2
            dy = (height - nh) // 2
            x0, y0, x1, y1 = dx, dy, dx + nw, dy + nh
        else:
            x0, y0, x1, y1 = 0, 0, width, height
        m = self._warp_matrix(width, height, motion)
        corners = np.array([[x0, y0, 1.0], [x1, y0, 1.0],
                            [x0, y1, 1.0], [x1, y1, 1.0]], np.float32)
        out = corners @ m.T
        return (int(np.floor(out[:, 0].min())), int(np.floor(out[:, 1].min())),
                int(np.ceil(out[:, 0].max())), int(np.ceil(out[:, 1].max())))

    @staticmethod
    def _clip_to_photo(layer: 'np.ndarray', rect: 'tuple[int, int, int, int]',
                       fade: 'int' = 6) -> None:
        '''把星点层限制在底图矩形内：外面清零，边缘几像素渐隐避免硬切。'''
        h, w = layer.shape[:2]
        x0, y0, x1, y1 = rect
        # 底图铺满画面时无需裁剪（cover / stretch）
        if x0 <= 0 and y0 <= 0 and x1 >= w and y1 >= h:
            return
        x0c, x1c = max(0, min(w, x0)), max(0, min(w, x1))
        y0c, y1c = max(0, min(h, y0)), max(0, min(h, y1))
        if x1c <= x0c or y1c <= y0c:
            layer[:] = 0
            return
        if x0c > 0:
            layer[:, :x0c] = 0
        if x1c < w:
            layer[:, x1c:] = 0
        if y0c > 0:
            layer[:y0c] = 0
        if y1c < h:
            layer[y1c:] = 0
        f = int(min(fade, (x1c - x0c) // 2, (y1c - y0c) // 2))
        if f <= 1:
            return
        ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)
        sub = layer[y0c:y0c + f].astype(np.float32)
        sub *= ramp[:, None, None]
        layer[y0c:y0c + f] = sub.astype(np.uint8)
        sub = layer[y1c - f:y1c].astype(np.float32)
        sub *= ramp[::-1][:, None, None]
        layer[y1c - f:y1c] = sub.astype(np.uint8)
        sub = layer[:, x0c:x0c + f].astype(np.float32)
        sub *= ramp[None, :, None]
        layer[:, x0c:x0c + f] = sub.astype(np.uint8)
        sub = layer[:, x1c - f:x1c].astype(np.float32)
        sub *= ramp[::-1][None, :, None]
        layer[:, x1c - f:x1c] = sub.astype(np.uint8)

    def _warp_base(self, t: 'float', width: 'int', height: 'int', framing: 'str | None'=None):
        '''把背景图 fit + 按运动 warp 一次，结果被成品/星云/粒子三层共用。'''
        s = self.settings
        framing = framing or s.framing
        motion = motion_progress(t, s, 'bg')
        base_src = self._get_starless()
        key = (id(base_src), width, height, framing)
        if self._fitted_cache is not None and self._fitted_cache[0] == key:
            fitted, fit_scale = self._fitted_cache[1]
        else:
            fitted, fit_scale = self._fit(base_src, width, height, framing)
            self._fitted_cache = (key, (fitted, fit_scale))
            if not self._gpu_checked:
                self._gpu_bench(fitted)
        matrix = self._warp_matrix(width, height, motion)
        if self.use_gpu:
            try:
                out_u = cv2.warpAffine(cv2.UMat(fitted), matrix, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
                frame = cv2.UMat.get(out_u)
            except Exception:
                self.use_gpu = False
                frame = cv2.warpAffine(fitted, matrix, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        else:
            frame = cv2.warpAffine(fitted, matrix, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        return frame, fit_scale, motion

    def _compute_points(self, width: 'int', height: 'int', fit_scale: 'np.ndarray', motion: 'float'):
        s = self.settings
        p = self.particles
        center_src = np.array([self.source.shape[1] / 2, self.source.shape[0] / 2], np.float32)
        bg_w, bg_h = self.source.shape[1], self.source.shape[0]
        star_w, star_h = self.star_source.shape[1], self.star_source.shape[0]
        xy = p.xy * np.array([bg_w / star_w, bg_h / star_h], np.float32) if (bg_w, bg_h) != (star_w, star_h) else p.xy
        points = (xy - center_src) * fit_scale + np.array([width / 2, height / 2], np.float32)
        initial_zoom = max(0.1, 1.0 + s.star_zoom)
        points = (points - (width / 2, height / 2)) * initial_zoom + (width / 2, height / 2)
        theta = np.deg2rad(-s.star_rotation * motion)
        c, sn = np.cos(theta), np.sin(theta)
        centered = points - (width / 2, height / 2)
        points = centered @ np.array([[c, sn], [-sn, c]], np.float32) + (width / 2, height / 2)
        z = np.clip(p.depth - s.star_dir_z * s.star_speed * motion * 0.9, 0.18, 2.8)
        perspective = p.depth / z
        points = (points - (width / 2, height / 2)) * perspective[:, None] + (width / 2, height / 2)
        points[:, 0] += s.star_dir_x * s.star_speed * motion * width * 0.38
        points[:, 1] -= s.star_dir_y * s.star_speed * motion * height * 0.38
        points[:, 0] += s.star_offset_x * fit_scale[0]
        points[:, 1] -= s.star_offset_y * fit_scale[1]
        return points, perspective, initial_zoom

    @staticmethod
    def _apply_fade(frame, t, s, duration):
        # 统一走 fade_alpha_at：淡入 / 淡出 / 结尾渐黑三条曲线取最小值
        alpha = fade_alpha_at(t, s)
        if alpha < 0.999:
            frame = cv2.convertScaleAbs(frame, alpha=alpha)
        return frame

    @staticmethod
    def _covers_frame(rect: 'tuple[int, int, int, int]', width: 'int', height: 'int') -> 'bool':
        '''星点矩形是否覆盖整帧。是的话星点可以直接画到底图上（无边缘渐隐需求）。'''
        return rect[0] <= 0 and rect[1] <= 0 and rect[2] >= width and rect[3] >= height

    def render(self, t: 'float', size: 'tuple[int, int]', star_size_scale: 'float'=1.0, delta: 'bool'=False, particle_only: 'bool'=False, skip_particles: 'bool'=False, framing: 'str | None'=None) -> 'np.ndarray':
        width, height = size
        s = self.settings
        if delta:
            return self._extract_delta(width, height, framing)
        duration = max(0.1, s.duration)
        motion = motion_progress(t, s, 'star')
        if particle_only:
            _, fit_scale = self._fit(np.zeros_like(self.source), width, height, framing or s.framing)
            # 调用方（全屏预览）会跨线程消费这一帧，不能复用缓冲
            frame = np.zeros((height, width, 3), np.uint8)
            if len(self.particles.xy) and not skip_particles:
                points, perspective, iz = self._compute_points(width, height, fit_scale, motion)
                self._draw_sprites(frame, points, perspective, iz, fit_scale, star_size_scale, t)
                # 星点不得超出底图范围（contain 布局下会画到黑边）
                self._clip_to_photo(frame, self._photo_rect(
                    width, height, fit_scale, framing,
                    motion_progress(t, s, 'bg')))
            return self._apply_fade(frame, t, s, duration)
        frame, fit_scale, motion_bg = self._warp_base(t, width, height, framing)
        if len(self.particles.xy) and not skip_particles:
            points, perspective, iz = self._compute_points(width, height, fit_scale, motion)
            # 底图矩形取决于背景自己的运动曲线，不是星点的
            rect = self._photo_rect(width, height, fit_scale, framing, motion_bg)
            if self._covers_frame(rect, width, height):
                # 星点是饱和加（黑底区域等于原图），底图铺满画面时
                # 可以直接把星点画进背景，省掉「清零整层 + 整帧 add」：
                #   旧路径 = zeros_like(1.5ms) + 星点 + 整帧 add(1.65ms)
                #   新路径 = 星点直接落到底图（逐像素结果完全一致）
                self._draw_sprites(frame, points, perspective, iz, fit_scale,
                                   star_size_scale, t)
            else:
                # contain 留边：星点要在底图矩形边缘渐隐，必须独立成层再合成
                stars = np.zeros_like(frame)
                self._draw_sprites(stars, points, perspective, iz, fit_scale,
                                   star_size_scale, t)
                self._clip_to_photo(stars, rect)
                frame = self._screen_over(frame, stars)
        return self._apply_fade(frame, t, s, duration)

    def fade_alpha(self, t: 'float') -> 'float':
        '''当前时刻的亮度系数（淡入/淡出/渐黑综合），供 GPU 显示层使用。'''
        return fade_alpha_at(t, self.settings)

    def render_three(self, t: 'float', size: 'tuple[int, int]', framing: 'str | None'=None, fade_in_gpu: 'bool'=False):
        '''一次计算背景与星点位置，返回 (成品, 星云, 粒子) 三层，供三窗口预览共用。

        fade_in_gpu=True 时不在 CPU 上乘 alpha（8-bit 暗部只有 0/1/2 几个值，
        淡入会一跳一跳），而是把原始帧返回，由 GL shader 用浮点做淡入。
        '''
        width, height = size
        s = self.settings
        duration = max(0.1, s.duration)
        motion = motion_progress(t, s, 'star')
        base, fit_scale, motion_bg = self._warp_base(t, width, height, framing)
        nebula = base
        if len(self.particles.xy):
            points, perspective, iz = self._compute_points(width, height, fit_scale, motion)
            rect = self._photo_rect(width, height, fit_scale, framing, motion_bg)
            # 预览需要独立的「粒子层」，且这层会跨线程交给 UI 贴图/上传纹理，
            # 所以不能复用缓冲（渲染线程写下一帧时 UI 可能还在读）。
            stars = np.zeros_like(base)
            self._draw_sprites(stars, points, perspective, iz, fit_scale, 1.0, t)
            self._clip_to_photo(stars, rect)
            final = self._screen_over(base, stars)
            particle = stars
        else:
            final = base
            particle = np.zeros_like(base)
        if fade_in_gpu:
            return final, nebula, particle
        return (self._apply_fade(final, t, s, duration),
                self._apply_fade(nebula, t, s, duration),
                self._apply_fade(particle, t, s, duration))

    @staticmethod
    def _screen_over(base: 'np.ndarray', layer: 'np.ndarray') -> 'np.ndarray':
        '''星点是发光体：加色合成（单次 SIMD 饱和加）。黑底区域等于原图，数学上最接近真实星空。'''
        return cv2.add(base, layer)

    @staticmethod
    def _spike_kernel(count: int = 4, length: int = 64, width: float = 1.3) -> 'np.ndarray':
        '''生成星芒核（float32, 0..1），**按显示像素**生成。

        之前是固定 97px 的源核再缩放，缩到屏幕上光线宽度不足 1px，
        看起来就是几团模糊的「X」——很抽象。
        现在按目标显示尺寸直接生成：
          length = 星芒总长（显示像素）
          width  = 光线根部宽度（显示像素，默认 1.3px）
        角向高斯 + 径向 1/(1+r) 衰减 → 细、直、向外自然收尖。
        '''
        n = int(max(9, length)) * 2 + 1
        c = n // 2
        yy, xx = np.mgrid[0:n, 0:n]
        dx = xx - c
        dy = yy - c
        r = np.hypot(dx, dy)
        ang = np.arctan2(dy, dx)
        k = max(2, int(count))
        w = max(0.75, float(width)) / c
        rays = np.zeros((n, n), np.float32)
        for i in range(k):
            a0 = 2.0 * np.pi * i / k
            d = np.abs(np.arctan2(np.sin(ang - a0), np.cos(ang - a0)))
            rays = np.maximum(rays, np.exp(-(d / w) ** 2))
        rad = 1.0 / (1.0 + 2.4 * r / c)
        kern = rays * rad
        core = np.exp(-(r / max(1.1, c * 0.10)) ** 2)
        kern = np.maximum(kern, core * 0.9)
        kern[r > c] = 0.0
        return kern.astype(np.float32)

    def _draw_sprites(self, frame: 'np.ndarray', points: 'np.ndarray', perspective: 'np.ndarray', initial_zoom: 'float', fit_scale: 'np.ndarray', star_size_scale: 'float', t: 'float') -> None:
        '''用真实星点 sprite（原始尺寸 + 颜色）以 screen 方式叠加到画面上。'''
        s = self.settings
        p = self.particles
        sprites = p.sprites or []
        if len(sprites) != len(points):
            return
        bg_w, bg_h = self.source.shape[1], self.source.shape[0]
        sw, sh = self.star_source.shape[1], self.star_source.shape[0]
        sscale = ((bg_w / sw) + (bg_h / sh)) * 0.5 if sw and sh else 1.0
        render_scale = float(min(fit_scale))
        # 显示半径下限：不足 1.15px（约 2.3px 直径）时，星点的能量会在相邻几个
        # 像素之间反复跳动，预览尺度下峰值能抖 50%+，肉眼就是「星点抖动」。
        # 这个下限只影响本来就很小的暗星，不会放大正常星点。
        min_r = max(1.15, s.min_radius * render_scale * 0.5)
        max_r = max(min_r + 1.0, s.max_radius * 4.0)
        n = len(points)
        fh, fw = frame.shape[:2]
        if self._sprite_cache is None or len(self._sprite_cache) != n:
            self._sprite_cache = [None] * n
            self._sprite_cache_d = [None] * n
        # ---- 向量化：所有星点的显示半径 / 亚像素偏移 / 亮度一次算完 ----
        if self._r_src_arr is None or len(self._r_src_arr) != n:
            self._r_src_arr = np.array([sp[1] for sp in sprites], np.float32)
            self._R_arr = np.array([sp[2] for sp in sprites], np.float32)
            self._sprite_ok = np.array([sp[0].size > 0 for sp in sprites], bool) & (self._r_src_arr > 0) & (self._R_arr > 0)
        r_src = self._r_src_arr
        R_arr = self._R_arr
        disp = np.clip(r_src * (sscale * render_scale * initial_zoom * star_size_scale) * perspective * p.size_factor, min_r, max_r)
        # 连续尺寸：量化到 1/32 像素。
        # 旧实现用 round(disp) 取整，d 从 1 跳到 2 时 sprite 面积翻 4 倍、
        # 实测单星总亮度从 485 跳到 2462（5 倍）——肉眼就是"星点突然冒出来"。
        # 1/8 像素仍然会让星核亮度在格点处跳 4~11%（看着像抖动），
        # 1/32 像素把跳变压到 1% 上下。相邻帧尺寸几乎不变，缓存照样命中。
        qd = np.rint(disp * 32.0) * 0.03125
        # 显示盒要覆盖整颗星（核心 + 暗翼）：k = qd / r_core，实际半径 = R * k。
        # half 额外留 亚像素余量(0.25) + 插值余量(1)。
        k_vec = qd / np.maximum(r_src, 1e-6)
        halves = np.ceil(R_arr * k_vec + 0.26).astype(np.int32) + 1
        xs = np.floor(points[:, 0]).astype(np.int32)
        ys = np.floor(points[:, 1]).astype(np.int32)
        # 亚像素偏移：保留连续浮点，不要量化。
        # 旧实现量化到 1/4 像素，星点每帧跳 0.25px，星芯峰值就在 4~11% 之间
        # 跳（看起来就是「抖动」）。这里直接用浮点偏移，warpAffine 自己做双线性。
        fx_off = points[:, 0] - xs
        fy_off = points[:, 1] - ys
        phase = p.phase if len(p.phase) >= n else np.zeros(n, np.float32)
        # 星点 sprite 里已经是原图的真实亮度，不能再乘 energy 二次压暗
        # （否则暗星比原图更暗，看起来就不像原图了）。闪烁只作为可选的叠加效果。
        alphas = np.clip(1.0 + s.twinkle * 0.5 * np.sin(phase + t * 3.0), 0.0, 1.5).astype(np.float32)
        visible = (self._sprite_ok & (xs + halves >= 0) & (xs - halves <= fw)
                   & (ys + halves >= 0) & (ys - halves <= fh))
        # 星芒：0 = 关闭；只对亮星生效（暗星本来没有衍射星芒）
        spike_strength = float(getattr(s, 'spikes', 0.0))
        spike_on = spike_strength > 0.002
        spike_count = max(2, int(getattr(s, 'spike_count', 4)))
        # 循环体里把 numpy 标量索引换成 Python list：每颗星要读 7 个标量，
        # numpy 标量索引每次都要走一次类型转换，900 颗星累积约 0.5ms。
        # 预转 list 后循环体从 5.33ms 降到 4.86ms（实测）。
        _qd = qd.tolist()
        _r_src = r_src.tolist()
        _halves = halves.tolist()
        _xs = xs.tolist()
        _ys = ys.tolist()
        _fx = fx_off.tolist()
        _fy = fy_off.tolist()
        _alphas = alphas.tolist()
        _disp = disp.tolist()
        _patch = [sp[0] for sp in sprites]
        _patch_shape = [p.shape for p in _patch]
        _warp = cv2.warpAffine
        _add = cv2.add
        _scale = cv2.convertScaleAbs
        _M = self._warp_M
        for i in np.nonzero(visible)[0].tolist():
            patch = _patch[i]
            half = _halves[i]
            size = half + half
            k = _qd[i] / max(1e-6, _r_src[i])
            # 缩小很多倍时先做一次面积平均预滤波（按星缓存，只算一次），抑制欠采样闪烁。
            src_patch = patch
            kk = k
            if k < 0.5:
                pre = 4 if k < 0.25 else 2
                pk_key = (i, pre)
                psmall = self._prefilter_cache.get(pk_key)
                if psmall is None:
                    psmall = cv2.resize(patch, (max(1, patch.shape[1] // pre),
                                                max(1, patch.shape[0] // pre)),
                                        cv2.INTER_AREA)
                    if len(self._prefilter_cache) > 4096:
                        self._prefilter_cache.clear()
                    self._prefilter_cache[pk_key] = psmall
                src_patch = psmall
                kk = k * pre
            # 缩放 + 亚像素位移合成一次 warp：
            # 旧实现是「建体 warp + 通量换算 + 亚像素 warp + 合成」= 每颗星每帧 4 次
            # OpenCV 调用，900 颗星就是 3600 次调用，UI 线程直接被拖死。
            # 现在只 1 次 warp（k 连续、不量化）+ 1 次合成。
            fx = _fx[i]
            fy = _fy[i]
            # 复用同一个 2x3 矩阵，避免每颗星都新建 numpy 数组
            Marr = _M
            Marr[0, 0] = kk; Marr[0, 1] = 0.0
            Marr[0, 2] = half + fx - kk * src_patch.shape[1] * 0.5
            Marr[1, 0] = 0.0; Marr[1, 1] = kk
            Marr[1, 2] = half + fy - kk * src_patch.shape[0] * 0.5
            body = _warp(src_patch, Marr, (size, size), cv2.INTER_LINEAR,
                         cv2.BORDER_CONSTANT, 0)
            x0, y0 = _xs[i] - half, _ys[i] - half
            fx0, fy0 = (x0 if x0 > 0 else 0), (y0 if y0 > 0 else 0)
            fx1, fy1 = (fw if x0 + size > fw else x0 + size), (fh if y0 + size > fh else y0 + size)
            if fx1 <= fx0 or fy1 <= fy0:
                continue
            sx0, sy0 = fx0 - x0, fy0 - y0
            part = body[sy0:sy0 + (fy1 - fy0), sx0:sx0 + (fx1 - fx0)]
            alpha = _alphas[i]
            if alpha < 0.999:
                part = _scale(part, alpha=alpha)
            region = frame[fy0:fy1, fx0:fx1]
            # 星点层是黑底，screen 叠加黑底 = 直接写入；用 SIMD 饱和加，重叠处自然增亮
            # 位置参数比关键字参数快约 40%（cv2 参数解析开销），900 颗星累积明显
            _add(region, part, region)
            # ---- 星芒（可选）：只给亮星加 ----
            if spike_on:
                pk = float(patch.max()) / 255.0
                a_sp = spike_strength * max(0.0, (pk - 0.40) / 0.60) ** 2 * 0.85
                if a_sp > 0.012:
                    # 星芒长度 ≈ 核心显示半径 × 12（衍射条纹比星点本体长很多）
                    # 长度量化到 4px：否则景深动画每帧都变长 → 每颗星每帧重建核（巨慢）
                    sl = int(min(240, max(10, round(_disp[i] * 12.0))))
                    sl = ((sl + 3) // 4) * 4
                    if sl % 2 == 0:
                        sl += 1
                    # 核按显示尺寸生成 → 光线宽度是真实的 ~1.3px，不会糊成一团
                    ckey = (i, sl)
                    sp_img = self._spike_star_cache.get(ckey)
                    if sp_img is None:
                        kkey = (spike_count, sl)
                        sk = self._spike_cache.get(kkey)
                        if sk is None:
                            sk = NebulaRenderer._spike_kernel(spike_count, sl, 1.3)
                            if len(self._spike_cache) > 64:
                                self._spike_cache.clear()
                            self._spike_cache[kkey] = sk
                        # 星芒颜色取该星最亮像素（同一束光）
                        pidx = np.unravel_index(int(np.argmax(patch.sum(2))), patch.shape[:2])
                        col = patch[pidx].astype(np.float32)
                        cmax = max(1.0, float(col.max()))
                        col = col / cmax * 255.0
                        sp_img = np.clip(sk[:, :, None] * (col[None, None, :] * a_sp),
                                         0, 255).astype(np.uint8)
                        if len(self._spike_star_cache) > 4096:
                            self._spike_star_cache.clear()
                        self._spike_star_cache[ckey] = sp_img
                    hx0 = _xs[i] - sl // 2
                    hy0 = _ys[i] - sl // 2
                    gx0, gy0 = (hx0 if hx0 > 0 else 0), (hy0 if hy0 > 0 else 0)
                    gx1, gy1 = (fw if hx0 + sl > fw else hx0 + sl), (fh if hy0 + sl > fh else hy0 + sl)
                    if gx1 > gx0 and gy1 > gy0:
                        ox2, oy2 = gx0 - hx0, gy0 - hy0
                        spart = sp_img[oy2:oy2 + (gy1 - gy0), ox2:ox2 + (gx1 - gx0)]
                        reg2 = frame[gy0:gy1, gx0:gx1]
                        _add(reg2, spart, reg2)

    def _extract_delta(self, width: 'int', height: 'int', framing: 'str | None'=None) -> 'np.ndarray':
        '''Δ 视图：把已识别的星点从背景里扣出来（背景减除后的星点提取）。'''
        s = self.settings
        framing = framing or s.framing
        cache_key = (width, height, id(self.particles.sprites), framing)
        if getattr(self, '_delta_cache', None) is not None and self._delta_cache[0] == cache_key:
            return self._delta_cache[1]
        if self.star_source.shape[:2] == self.source.shape[:2] and np.array_equal(self.star_source, self.source):
            ksize = max(3, int(min(self.star_source.shape[:2]) * 0.02) | 1)
            background = cv2.GaussianBlur(self.star_source, (ksize, ksize), 0)
        else:
            background = self.source
        delta = self.star_source.astype(np.float32) - background.astype(np.float32)
        delta = np.clip(delta, 0, 255).astype(np.uint8)
        if len(self.particles.xy):
            mask = np.zeros(self.star_source.shape[:2], np.uint8)
            for (px, py), sprite in zip(np.rint(self.particles.xy).astype(np.intp), (self.particles.sprites or [])):
                _, r_core, R = sprite
                rr = max(2, int(round(R * 1.4)))
                cv2.circle(mask, (int(px), int(py)), rr, 255, -1)
            delta = cv2.bitwise_and(delta, delta, mask=mask)
        fitted, _ = self._fit(delta, width, height, framing)
        self._delta_cache = (cache_key, fitted)
        return fitted


def _render_clones(renderer: 'NebulaRenderer', count: 'int') -> 'list':
    '''为并行渲染复制渲染器：星点数据与背景缓存只读共享，逐星缓存各自独立。'''
    clones = [renderer]
    if count <= 1:
        return clones
    star = renderer.star_source if renderer._separate_star_source else None
    for _ in range(count - 1):
        clone = NebulaRenderer(renderer.source, renderer.settings,
                               particles=renderer.particles,
                               star_image_bgr=star, mask=renderer.mask)
        # 星点减除结果与 fit 结果只依赖源图，可以安全共享（只读）
        clone._starless_cache = renderer._starless_cache
        clone._fitted_cache = renderer._fitted_cache
        clones.append(clone)
    return clones


def _pipeline_export(renderer: 'NebulaRenderer', size: 'tuple[int, int]', total: 'int', fps: 'int',
                     cancelled: 'Callable[[], bool]', progress: 'Callable[[float], None]',
                     write_frame: 'Callable[[np.ndarray], None]', window: int = 8) -> 'None':
    '''渲染与编码流水线化：渲染线程产出帧，写线程按顺序喂给编码器。

    旧实现是「渲染一帧 → 阻塞写一帧 → 再渲染」，两段完全串行。
    实测 1080p 渲染 10.3ms + 编码 9.2ms，流水线后 9.3ms（约 2x）。
    帧必须按顺序写入，所以用 ready 字典 + 条件变量做重排。
    '''
    import threading

    # 渲染线程数：OpenCV 内部已多线程，线程太多反而互相抢核。
    # 实测（24 核，端到端导出含编码）3 线程最优：1080p 8.2ms、4K 22.7ms
    # （2 线程 10.1ms；1 线程 12.5ms；4 线程反而 13.3ms——抢核）。
    # 注意 window 不是越大越好：窗口越大，ready 里堆积的 6MB 帧越多，
    # 内存带宽和缓存压力反而拖慢渲染（window=24 比 12 慢 22%）。
    cores = os.cpu_count() or 4
    workers = min(3, max(1, cores // 2))
    clones = _render_clones(renderer, workers)

    cond = threading.Condition()
    ready = {}
    next_write = 0
    next_claim = 0
    stopped = False
    failure = []

    def render_worker(rr):
        nonlocal next_claim, stopped
        while True:
            with cond:
                # 只在「还有活可干、但窗口已满」时等待。
                # 注意不能把 next_claim >= total 写进等待条件——那样帧全部分完后
                # 线程会进入 wait()，而此时写线程已经退出，永远等不到 notify。
                while not stopped and next_claim < total and next_claim - next_write >= window:
                    cond.wait()
                if stopped or next_claim >= total:
                    return
                index = next_claim
                next_claim += 1
            if cancelled():
                with cond:
                    stopped = True
                    cond.notify_all()
                return
            try:
                frame = rr.render(index / fps, size)
            except Exception as exc:          # noqa: BLE001 - 交给主线程抛出
                with cond:
                    failure.append(exc)
                    stopped = True
                    cond.notify_all()
                return
            with cond:
                ready[index] = frame
                cond.notify_all()

    def writer():
        nonlocal next_write, stopped
        while next_write < total:
            with cond:
                while not stopped and next_write not in ready:
                    cond.wait()
                if stopped:
                    return
                frame = ready.pop(next_write)
                index = next_write
                next_write += 1
                cond.notify_all()
            try:
                write_frame(frame)
            except Exception as exc:          # noqa: BLE001 - 交给主线程抛出
                # 必须置 stopped 并唤醒渲染线程，否则它们会永远阻塞在 cond.wait()
                with cond:
                    failure.append(exc)
                    stopped = True
                    cond.notify_all()
                return
            if index % max(1, int(fps // 5)) == 0:
                progress((index + 1) / total)

    threads = [threading.Thread(target=render_worker, args=(rr,), daemon=True) for rr in clones]
    for th in threads:
        th.start()
    wt = threading.Thread(target=writer, daemon=True)
    wt.start()
    try:
        for th in threads:
            th.join()
        wt.join()
        # 先报真实失败（写/渲染异常），再区分「取消」与「未完成」
        if failure:
            raise failure[0]
        if next_write < total:
            raise InterruptedError('导出已取消')
    except BaseException:
        with cond:
            stopped = True
            cond.notify_all()
        raise


def export_video(renderer: 'NebulaRenderer', path: 'str', size: 'tuple[int, int]', fps: 'int', cancelled: 'Callable[[], bool]', progress: 'Callable[[float], None]', encoding: 'str'='rgb_lossless') -> 'None':
    if encoding not in {'compatible', 'rgb_lossless', 'rgb_high_quality'}:
        raise ValueError(f'未知视频编码模式: {encoding}')
    if encoding in {'rgb_lossless', 'rgb_high_quality'}:
        if encoding == 'rgb_lossless':
            _export_rgb(renderer, path, size, fps, cancelled, progress, crf=0)
            return
        _export_rgb(renderer, path, size, fps, cancelled, progress, crf=16)
        return
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'mp4v'), fps, size)
    if not writer.isOpened():
        raise RuntimeError('无法初始化 MP4 编码器，请确认输出目录可写。')
    total = max(1, round(renderer.settings.duration * fps))
    try:
        _pipeline_export(renderer, size, total, fps, cancelled, progress, writer.write)
        progress(1.0)
    finally:
        writer.release()

def _export_rgb(renderer: 'NebulaRenderer', path: 'str', size: 'tuple[int, int]', fps: 'int', cancelled: 'Callable[[], bool]', progress: 'Callable[[float], None]', crf: 'int') -> 'None':
    import subprocess
    import tempfile
    import imageio_ffmpeg
    # crf=0 是无损：preset 只影响速度与文件大小，不影响画质。
    # 高质量档 veryfast 反而又快又小（实测 5.9ms/0.6MB vs 10.3ms/0.7MB）。
    if crf == 0:
        # 无损档：4K 下编码是瓶颈（medium 40.5ms vs 渲染 18ms），
        # 换 ultrafast 可提速 1.55x（40.5→26.1ms），代价是文件大 62%。
        # 1080p 下渲染才是瓶颈（9.4ms），medium 已经够快，保留小体积。
        preset = 'ultrafast' if size[0] * size[1] >= 2560 * 1440 else 'medium'
    else:
        preset = 'veryfast'
    command = [imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'bgr24', '-video_size', f'{size[0]}x{size[1]}', '-framerate', str(fps), '-i', 'pipe:0', '-an', '-c:v', 'libx264rgb', '-crf', str(crf), '-preset', preset, '-movflags', '+faststart', path]
    total = max(1, round(renderer.settings.duration * fps))
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors)

        def write_frame(frame):
            if frame.shape != (size[1], size[0], 3) or frame.dtype != np.uint8:
                raise RuntimeError('渲染画面尺寸或格式不正确，无法导出。')
            # 用 memoryview 免拷贝直传：frame.tobytes() 会复制 6MB 且拷贝期间持有 GIL，
            # 实测 1080p 下比 memoryview 慢 4.5ms/帧（12.73 vs 8.23 ms）。
            process.stdin.write(memoryview(frame).cast('B'))

        try:
            _pipeline_export(renderer, size, total, fps, cancelled, progress, write_frame)
            process.stdin.close()
            if process.wait() != 0:
                errors.seek(0)
                detail = errors.read().decode('utf-8', errors='replace').strip()
                raise RuntimeError(f'RGB MP4 导出失败：{detail or "编码器异常退出"}')
            progress(1.0)
        except BaseException:
            if process.poll() is None:
                process.terminate()
            process.wait()
            raise
        finally:
            try:
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
            except (BrokenPipeError, OSError):
                pass

# WARNING: Decompyle incomplete
