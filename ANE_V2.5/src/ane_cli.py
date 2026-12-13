"""AstroNebulaEngine 命令行入口（无界面）。

用法示例：
  ane render --background bg.png --stars stars.png --out out.mp4 --duration 8
  ane render --preset look.ane.json --out out.mp4 --encoding 无损
  ane probe  --background bg.png --stars stars.png
  ane sample --background bg.png --stars stars.png --times 0,3,6
  ane curves
  ane schema
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import ane_headless as H


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _overrides_from_args(args):
    """把 --set key=value 收集成 dict。"""
    out = {}
    for item in args.set or []:
        if '=' not in item:
            raise H.JobError('--set 需要 key=value 形式，收到：%s' % item)
        key, value = item.split('=', 1)
        key = key.strip()
        value = value.strip()
        # 尝试数字 / 布尔，失败就当字符串
        low = value.lower()
        if low in ('true', 'false'):
            out[key] = low == 'true'
            continue
        try:
            out[key] = int(value)
            continue
        except ValueError:
            pass
        try:
            out[key] = float(value)
            continue
        except ValueError:
            pass
        out[key] = value
    return out


def _progress_printer(enabled):
    if not enabled:
        return None
    state = {'last': -1}

    def show(frac):
        pct = int(max(0.0, min(1.0, frac)) * 100)
        if pct != state['last']:
            state['last'] = pct
            sys.stderr.write('\r导出 %3d%%' % pct)
            sys.stderr.flush()
            if pct >= 100:
                sys.stderr.write('\n')
    return show


def cmd_render(args):
    result = H.render_job(
        background=args.background,
        star_image=args.stars,
        preset=args.preset,
        out=args.out,
        width=args.width,
        height=args.height,
        encoding=args.encoding,
        overrides=_overrides_from_args(args),
        curve=args.curve,
        curve_lane=args.curve_lane,
        progress=_progress_printer(not args.quiet),
    )
    _emit(result)
    return 0


def cmd_probe(args):
    result = H.probe_job(
        background=args.background,
        star_image=args.stars,
        preset=args.preset,
        overrides=_overrides_from_args(args),
        curve=args.curve,
        curve_lane=args.curve_lane,
        width=args.width,
        height=args.height,
    )
    _emit(result)
    return 0


def cmd_sample(args):
    times = None
    if args.times:
        times = [float(t) for t in args.times.split(',') if t.strip()]
    result = H.sample_job(
        background=args.background,
        star_image=args.stars,
        preset=args.preset,
        overrides=_overrides_from_args(args),
        curve=args.curve,
        curve_lane=args.curve_lane,
        times=times,
        width=args.width,
        height=args.height,
        out_dir=args.out_dir,
    )
    _emit(result)
    return 0


def cmd_curves(args):
    _emit(H.curves_job())
    return 0


def cmd_schema(args):
    from ane.renderer import RenderSettings
    fields = {}
    for name, spec in RenderSettings.__dataclass_fields__.items():
        default = spec.default
        if spec.default_factory is not None:
            try:
                default = spec.default_factory()
            except Exception:
                default = None
        fields[name] = {'default': default, 'type': str(spec.type)}
    _emit({
        'settings_fields': fields,
        'encodings': ['compatible', 'rgb_lossless', 'rgb_high_quality'],
        'curve_presets': list(H.SPEED_PRESETS.keys()),
        'curve_lanes': ['star', 'bg', 'both'],
        'framing': ['cover', 'contain', 'stretch'],
        'aspect': ['SOURCE', '16:9', '9:16', '1:1'],
        'resolution': ['SOURCE', 'CUSTOM', '720p', '1080p', '1440p', '2160p'],
    })
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog='ane',
        description='AstroNebulaEngine 无界面命令行：检测星点、渲染、导出 mp4。',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    def add_common(p, need_bg=True):
        if need_bg:
            p.add_argument('--background', '-b', required=True,
                           help='背景（无星）图路径')
            p.add_argument('--stars', '-s', default=None,
                           help='星点图路径；省略则从背景图里检测星点')
        p.add_argument('--preset', '-p', default=None,
                       help='.ane.json 预设路径（会覆盖默认参数）')
        p.add_argument('--set', action='append', metavar='KEY=VALUE',
                       help='覆盖单个渲染参数，可重复，例如 --set duration=8')
        p.add_argument('--curve', default=None,
                       help='速度曲线预设：uniform/slow_start/slow_end/s_curve/snap')
        p.add_argument('--curve-lane', default='both',
                       choices=['star', 'bg', 'both'],
                       help='曲线作用于星点、星云还是两者（默认 both）')
        p.add_argument('--width', type=int, default=None, help='输出宽度（像素）')
        p.add_argument('--height', type=int, default=None, help='输出高度（像素）')

    p_render = sub.add_parser('render', help='渲染并导出 mp4')
    add_common(p_render)
    p_render.add_argument('--out', '-o', required=True,
                          help='输出 mp4 路径（必填，不会自动往图片目录写）')
    p_render.add_argument('--encoding', '-e', default='compatible',
                          help='compatible / rgb_lossless(无损) / rgb_high_quality(高质量)')
    p_render.add_argument('--quiet', action='store_true', help='不打印进度')
    p_render.set_defaults(func=cmd_render)

    p_probe = sub.add_parser('probe', help='只报告星点数与输出规格，不导出')
    add_common(p_probe)
    p_probe.set_defaults(func=cmd_probe)

    p_sample = sub.add_parser('sample', help='渲染几帧静帧 PNG 供确认')
    add_common(p_sample)
    p_sample.add_argument('--times', default=None,
                          help='逗号分隔的时刻（秒），默认首/中/尾')
    p_sample.add_argument('--out-dir', default=None,
                          help='PNG 输出目录；省略则写到系统临时目录')
    p_sample.set_defaults(func=cmd_sample)

    p_curves = sub.add_parser('curves', help='列出速度曲线预设')
    p_curves.set_defaults(func=cmd_curves)

    p_schema = sub.add_parser('schema', help='列出全部可调参数与默认值')
    p_schema.set_defaults(func=cmd_schema)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except H.JobError as exc:
        _emit({'ok': False, 'error': str(exc)})
        return 2
    except KeyboardInterrupt:
        _emit({'ok': False, 'error': '已取消'})
        return 130
    except Exception as exc:  # noqa: BLE001 - 交给 agent 读
        _emit({'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)})
        return 1


if __name__ == '__main__':
    sys.exit(main())
