"""AstroNebulaEngine 无界面作业执行层。

CLI 和 MCP 都调用这里，保证两条路径行为完全一致。
不依赖 tkinter，可以纯 headless 跑（只 import ane.renderer）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import numpy as np
import cv2

from ane.renderer import (NebulaRenderer, RenderSettings, StarMask, export_video,
                          output_size, norm_aspect, norm_framing, norm_resolution,
                          preset_keys, SPEED_PRESETS, motion_progress)

ENCODING_ALIASES = {
    'compatible': 'compatible',
    '兼容': 'compatible',
    '兼容mp4': 'compatible',
    'lossless': 'rgb_lossless',
    'rgb_lossless': 'rgb_lossless',
    '无损': 'rgb_lossless',
    'high': 'rgb_high_quality',
    'hq': 'rgb_high_quality',
    'rgb_high_quality': 'rgb_high_quality',
    '高质量': 'rgb_high_quality',
}

CURVE_ALIASES = {
    'uniform': 'uniform', '匀速': 'uniform',
    'slow_start': 'slow_start', '慢起': 'slow_start',
    'slow_end': 'slow_end', '慢停': 'slow_end',
    's_curve': 's_curve', 'scurve': 's_curve', 's曲线': 's_curve', 's 曲线': 's_curve',
    'snap': 'snap', '快切': 'snap',
}


class JobError(Exception):
    """作业参数或执行错误（对 agent 可读）。"""


def _safe_text(value):
    """把可能含孤立代理字符的字符串清洗成可安全编码的文本。

    Windows 下从命令行/管道传进来的中文路径有时会被截断成孤立代理字符，
    直接写进 JSON 会在 UTF-8 编码时抛 UnicodeEncodeError。
    """
    try:
        str(value).encode('utf-8')
        return str(value)
    except UnicodeEncodeError:
        return str(value).encode('utf-8', 'replace').decode('utf-8')


def read_image(path):
    """读图；路径含中文时 cv2.imread 会失败，统一走 imdecode。"""
    p = Path(path)
    if not p.is_file():
        raise JobError('图片不存在：%s（如果路径含中文，请确认命令行传参没有截断）'
                       % _safe_text(path))
    ext = p.suffix.lower()
    if ext in ('.fits', '.fit', '.fts'):
        try:
            from ane.io_fits import load_fits_to_bgr
            return load_fits_to_bgr(str(p))
        except Exception as exc:
            raise JobError('无法读取 FITS：%s' % _safe_text(exc))
    data = np.fromfile(str(p), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise JobError('无法解码图片：%s' % _safe_text(path))
    return img


def resolve_encoding(name):
    if name is None:
        return 'compatible'
    key = str(name).strip().lower().replace(' ', '')
    got = ENCODING_ALIASES.get(key)
    if got is None:
        raise JobError('未知编码模式：%s（可用：compatible / rgb_lossless / rgb_high_quality）'
                       % name)
    return got


def resolve_curve(name):
    if name is None:
        return None
    key = str(name).strip().lower().replace(' ', '')
    got = CURVE_ALIASES.get(key)
    if got is None:
        raise JobError('未知曲线预设：%s（可用：%s）' % (name, ' / '.join(SPEED_PRESETS)))
    return got


def load_preset(path):
    """读 .ane.json 预设，返回 (RenderSettings, output_dict)。"""
    p = Path(path)
    if not p.is_file():
        raise JobError('预设不存在：%s' % path)
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except Exception as exc:
        raise JobError('预设不是合法 JSON：%s' % exc)
    render = data.get('render', data)
    if not isinstance(render, dict):
        raise JobError('预设缺少 render 段')
    return RenderSettings.from_dict(render), dict(data.get('output') or {})


def save_preset(path, settings, output=None):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'format_version': 2,
        'render': settings.to_dict(),
        'output': output or {},
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return str(p)


def apply_overrides(settings, overrides):
    """把点号路径的参数覆盖进 settings，例如 {'duration': 8, 'star_speed': 1.2}。"""
    if not overrides:
        return settings
    valid = set(settings.__dataclass_fields__)
    for key, value in overrides.items():
        if key not in valid:
            raise JobError('未知参数：%s' % key)
        current = getattr(settings, key)
        try:
            if isinstance(current, bool):
                setattr(settings, key, bool(value))
            elif isinstance(current, int) and not isinstance(current, bool):
                setattr(settings, key, int(value))
            elif isinstance(current, float):
                setattr(settings, key, float(value))
            elif isinstance(current, list):
                setattr(settings, key, value)
            else:
                setattr(settings, key, value)
        except (TypeError, ValueError) as exc:
            raise JobError('参数 %s 的值不合法：%s' % (key, exc))
    return settings


def apply_curve_preset(settings, lane, name):
    """把曲线预设写进 settings（lane: star / bg / both）。"""
    preset = resolve_curve(name)
    if preset is None:
        return settings
    t_in = max(0.0, min(settings.duration, settings.motion_in))
    t_out = settings.motion_out if settings.motion_out > t_in else settings.duration
    keys = preset_keys(preset, settings.duration, t_in, t_out)
    if lane in ('star', 'both'):
        settings.speed_keys = list(keys)
    if lane in ('bg', 'both'):
        settings.bg_speed_keys = list(keys)
    return settings


def resolve_size(settings, source_shape, output_spec):
    """按 output 段 + settings.framing 决定输出分辨率。"""
    spec = output_spec or {}
    aspect = spec.get('aspect') or 'SOURCE'
    resolution = spec.get('resolution') or 'SOURCE'
    custom = None
    cw, ch = spec.get('custom_w'), spec.get('custom_h')
    try:
        if cw and ch:
            custom = (int(float(cw)), int(float(ch)))
    except (TypeError, ValueError):
        custom = None
    w, h = output_size(source_shape, str(resolution), str(aspect), custom)
    return (int(w), int(h))


def describe(settings, size, encoding, stars, frames):
    return {
        'duration': round(settings.duration, 3),
        'fps': settings.fps,
        'size': [size[0], size[1]],
        'encoding': encoding,
        'stars': stars,
        'frames': frames,
    }


def render_job(background, star_image=None, preset=None, out=None,
               width=None, height=None, encoding='compatible',
               overrides=None, curve=None, curve_lane='both',
               output_spec=None, progress=None, cancel=None):
    """一次完整的无界面导出。

    返回 dict：{ok, out, size, frames, elapsed, stars, encoding}
    """
    if preset:
        settings, preset_output = load_preset(preset)
        output_spec = output_spec or preset_output
    else:
        settings = RenderSettings()
        output_spec = output_spec or {}

    apply_overrides(settings, overrides)
    apply_curve_preset(settings, curve_lane, curve)
    enc = resolve_encoding(encoding)

    bg = read_image(background)
    star = read_image(star_image) if star_image else None

    if width and height:
        size = (int(width), int(height))
    else:
        size = resolve_size(settings, bg.shape[:2], output_spec)

    fps = float(settings.fps or 30)
    total = max(1, round(settings.duration * fps))

    renderer = NebulaRenderer(bg, settings, star_image_bgr=star)
    star_count = len(renderer.particles.xy)

    if not out:
        raise JobError(
            '必须用 out 指定输出 mp4 路径。'
            '（不会自动往图片所在目录写文件，避免污染桌面/项目目录）')
    out = str(Path(out))
    Path(out).parent.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    export_video(renderer, out, size, fps,
                 cancel or (lambda: False),
                 progress or (lambda frac: None),
                 encoding=enc)
    elapsed = time.perf_counter() - started

    return {
        'ok': True,
        'out': out,
        'size': [size[0], size[1]],
        'frames': total,
        'elapsed': round(elapsed, 2),
        'ms_per_frame': round(elapsed / total * 1000, 2),
        'stars': star_count,
        'encoding': enc,
        'file_mb': round(os.path.getsize(out) / 1e6, 2) if os.path.exists(out) else 0.0,
    }


def probe_job(background, star_image=None, preset=None, overrides=None,
              curve=None, curve_lane='both', output_spec=None,
              width=None, height=None):
    """不导出，只报告检测到的星点数与输出规格（agent 用来确认参数）。"""
    if preset:
        settings, preset_output = load_preset(preset)
        output_spec = output_spec or preset_output
    else:
        settings = RenderSettings()
        output_spec = output_spec or {}
    apply_overrides(settings, overrides)
    apply_curve_preset(settings, curve_lane, curve)

    bg = read_image(background)
    star = read_image(star_image) if star_image else None
    if width and height:
        size = (int(width), int(height))
    else:
        size = resolve_size(settings, bg.shape[:2], output_spec)

    renderer = NebulaRenderer(bg, settings, star_image_bgr=star)
    stars = len(renderer.particles.xy)
    return {
        'ok': True,
        'source_size': [int(bg.shape[1]), int(bg.shape[0])],
        'output_size': [size[0], size[1]],
        'stars': stars,
        'duration': round(settings.duration, 3),
        'fps': settings.fps,
        'frames': max(1, round(settings.duration * (settings.fps or 30))),
        'framing': settings.framing,
        'star_curve_nodes': len(settings.speed_keys),
        'bg_curve_nodes': len(settings.bg_speed_keys),
        'speed_keys': settings.speed_keys,
        'bg_speed_keys': settings.bg_speed_keys,
    }


def sample_job(background, star_image=None, preset=None, overrides=None,
               curve=None, curve_lane='both', times=None, width=640, height=360,
               out_dir=None):
    """渲染指定时刻的静帧，返回 PNG 路径列表（agent 用来肉眼确认画面）。

    out_dir 省略时写到系统临时目录，绝不往图片所在目录写文件。
    """
    if preset:
        settings, _ = load_preset(preset)
    else:
        settings = RenderSettings()
    apply_overrides(settings, overrides)
    apply_curve_preset(settings, curve_lane, curve)

    bg = read_image(background)
    star = read_image(star_image) if star_image else None
    renderer = NebulaRenderer(bg, settings, star_image_bgr=star)

    if not times:
        times = [0.0, settings.duration / 2.0, max(0.0, settings.duration - 0.01)]
    if out_dir:
        target = Path(out_dir)
    else:
        import tempfile
        target = Path(tempfile.gettempdir()) / 'ane_frames'
    target.mkdir(parents=True, exist_ok=True)

    paths = []
    for i, t in enumerate(times):
        t = max(0.0, min(settings.duration, float(t)))
        frame = renderer.render(t, (int(width), int(height)))
        p = target / ('frame_%02d_%.2fs.png' % (i, t))
        ok, buf = cv2.imencode('.png', frame)
        if not ok:
            raise JobError('PNG 编码失败')
        buf.tofile(str(p))
        paths.append(str(p))
    return {
        'ok': True,
        'frames': paths,
        'out_dir': str(target),
        'times': [float(t) for t in times],
        'size': [int(width), int(height)],
        'progress': [round(motion_progress(float(t), settings, 'star'), 4) for t in times],
        'bg_progress': [round(motion_progress(float(t), settings, 'bg'), 4) for t in times],
    }


def curves_job():
    """列出可用的曲线预设，供 agent 发现。"""
    return {
        'ok': True,
        'presets': {name: pts for name, pts in SPEED_PRESETS.items()},
        'lanes': {'star': '星点', 'bg': '星云'},
    }
