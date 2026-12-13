"""AstroNebulaEngine MCP server（stdio 传输，零外部依赖）。

协议：JSON-RPC 2.0，UTF-8，一行一条消息，stdout 只写协议消息。

接入方式（opencode / Claude Desktop 等）：
{
  "mcpServers": {
    "astronebula": {
      "command": "C:\\\\Python314\\\\python.exe",
      "args": ["C:\\\\...\\\\ANE_V2.5\\\\src\\\\ane_mcp.py"]
    }
  }
}

工具列表见 tools/list；渲染能力与 CLI 完全一致（共用 ane_headless）。
"""
from __future__ import annotations

import io
import json
import sys
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

PROTOCOL_VERSION = '2025-06-18'
SERVER_NAME = 'astronebula'
SERVER_VERSION = '2.5.0'

# ---------------------------------------------------------------- 工具定义

_COMMON_PROPS = {
    'background': {'type': 'string', 'description': '背景（无星）图路径'},
    'stars': {'type': 'string', 'description': '星点图路径；省略则从背景图检测星点'},
    'preset': {'type': 'string', 'description': '.ane.json 预设路径'},
    'curve': {
        'type': 'string',
        'enum': ['uniform', 'slow_start', 'slow_end', 's_curve', 'snap'],
        'description': '速度曲线预设',
    },
    'curve_lane': {
        'type': 'string',
        'enum': ['star', 'bg', 'both'],
        'description': '曲线作用于星点 / 星云 / 两者，默认 both',
    },
    'width': {'type': 'integer', 'description': '输出宽度（像素）'},
    'height': {'type': 'integer', 'description': '输出高度（像素）'},
    'settings': {
        'type': 'object',
        'description': '覆盖渲染参数，例如 {"duration": 8, "star_speed": 1.2}',
        'additionalProperties': True,
    },
}

TOOLS = [
    {
        'name': 'ane_probe',
        'title': '探测星点与输出规格',
        'description': '不导出，只报告检测到的星点数、输出分辨率、帧数、曲线节点数。'
                       '改参数后先用它确认，避免白跑一次导出。',
        'inputSchema': {
            'type': 'object',
            'properties': dict(_COMMON_PROPS),
            'required': ['background'],
        },
        'annotations': {'readOnlyHint': True},
    },
    {
        'name': 'ane_render',
        'title': '渲染并导出 mp4',
        'description': '按参数渲染整段动画并导出 mp4。返回输出路径、分辨率、帧数、耗时。'
                       '必须显式给出 out，不会自动往图片所在目录写文件。',
        'inputSchema': {
            'type': 'object',
            'properties': {
                **dict(_COMMON_PROPS),
                'out': {'type': 'string',
                        'description': '输出 mp4 路径（必填）'},
                'encoding': {
                    'type': 'string',
                    'enum': ['compatible', 'rgb_lossless', 'rgb_high_quality'],
                    'description': 'compatible=通用 mp4，rgb_lossless=无损，rgb_high_quality=高质量',
                },
            },
            'required': ['background', 'out'],
        },
    },
    {
        'name': 'ane_sample',
        'title': '渲染静帧确认画面',
        'description': '只渲染几个时刻的 PNG 静帧并返回路径，用于在正式导出前确认构图与运动。'
                       '默认写到系统临时目录。',
        'inputSchema': {
            'type': 'object',
            'properties': {
                **dict(_COMMON_PROPS),
                'times': {
                    'type': 'array',
                    'items': {'type': 'number'},
                    'description': '要渲染的时刻（秒）；省略则取首/中/尾',
                },
                'out_dir': {
                    'type': 'string',
                    'description': 'PNG 输出目录；省略则写到系统临时目录',
                },
            },
            'required': ['background'],
        },
        'annotations': {'readOnlyHint': True},
    },
    {
        'name': 'ane_curves',
        'title': '列出速度曲线预设',
        'description': '返回可用的速度曲线预设及其节点数据（归一化 0..1）。',
        'inputSchema': {'type': 'object', 'properties': {}},
        'annotations': {'readOnlyHint': True},
    },
    {
        'name': 'ane_schema',
        'title': '列出全部可调参数',
        'description': '返回 RenderSettings 的所有字段、默认值、可选编码与曲线预设。'
                       'agent 调参前先看这个。',
        'inputSchema': {'type': 'object', 'properties': {}},
        'annotations': {'readOnlyHint': True},
    },
    {
        'name': 'ane_read_preset',
        'title': '读取预设',
        'description': '读取 .ane.json 预设的完整内容。',
        'inputSchema': {
            'type': 'object',
            'properties': {'path': {'type': 'string', 'description': '预设文件路径'}},
            'required': ['path'],
        },
        'annotations': {'readOnlyHint': True},
    },
    {
        'name': 'ane_write_preset',
        'title': '写入预设',
        'description': '把参数写成 .ane.json 预设，之后可直接在 GUI 里加载。',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {'type': 'string', 'description': '要写入的预设路径'},
                'settings': {'type': 'object', 'additionalProperties': True,
                             'description': '渲染参数'},
                'output': {'type': 'object', 'additionalProperties': True,
                           'description': '输出规格：aspect / framing / resolution / fps'},
            },
            'required': ['path'],
        },
    },
]

_TOOL_NAMES = {t['name'] for t in TOOLS}


# ---------------------------------------------------------------- 工具实现

def _schema_payload():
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
    import ane_headless as H
    return {
        'settings_fields': fields,
        'encodings': ['compatible', 'rgb_lossless', 'rgb_high_quality'],
        'curve_presets': list(H.SPEED_PRESETS.keys()),
        'curve_lanes': ['star', 'bg', 'both'],
        'framing': ['cover', 'contain', 'stretch'],
        'aspect': ['SOURCE', '16:9', '9:16', '1:1'],
        'resolution': ['SOURCE', 'CUSTOM', '720p', '1080p', '1440p', '2160p'],
    }


def call_tool(name, args):
    import ane_headless as H

    args = args or {}
    if name == 'ane_probe':
        return H.probe_job(
            background=args['background'],
            star_image=args.get('stars'),
            preset=args.get('preset'),
            overrides=args.get('settings'),
            curve=args.get('curve'),
            curve_lane=args.get('curve_lane', 'both'),
            width=args.get('width'),
            height=args.get('height'),
        )
    if name == 'ane_render':
        return H.render_job(
            background=args['background'],
            star_image=args.get('stars'),
            preset=args.get('preset'),
            out=args.get('out'),
            width=args.get('width'),
            height=args.get('height'),
            encoding=args.get('encoding') or 'compatible',
            overrides=args.get('settings'),
            curve=args.get('curve'),
            curve_lane=args.get('curve_lane', 'both'),
        )
    if name == 'ane_sample':
        return H.sample_job(
            background=args['background'],
            star_image=args.get('stars'),
            preset=args.get('preset'),
            overrides=args.get('settings'),
            curve=args.get('curve'),
            curve_lane=args.get('curve_lane', 'both'),
            times=args.get('times'),
            width=args.get('width') or 640,
            height=args.get('height') or 360,
            out_dir=args.get('out_dir'),
        )
    if name == 'ane_curves':
        return H.curves_job()
    if name == 'ane_schema':
        return _schema_payload()
    if name == 'ane_read_preset':
        settings, output = H.load_preset(args['path'])
        return {'ok': True, 'path': args['path'],
                'render': settings.to_dict(), 'output': output}
    if name == 'ane_write_preset':
        from ane.renderer import RenderSettings
        settings = H.apply_overrides(RenderSettings(), args.get('settings') or {})
        path = H.save_preset(args['path'], settings, args.get('output'))
        return {'ok': True, 'path': path, 'render': settings.to_dict()}
    raise KeyError(name)


# ---------------------------------------------------------------- JSON-RPC

def _write(msg):
    """stdout 只能写协议消息：一行一条，UTF-8，不含内嵌换行。

    额外做一次「可编码性」清洗：Windows 下路径可能带孤立代理字符
    （例如经 PowerShell 传参时被截断的中文），直接 UTF-8 编码会抛
    UnicodeEncodeError 把整个服务端搞崩。这里把不可编码的字符换成
    U+FFFD，保证协议帧永远能写出去。
    """
    text = json.dumps(msg, ensure_ascii=False, separators=(',', ':'))
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        text = text.encode('utf-8', 'replace').decode('utf-8')
    sys.stdout.write(text + '\n')
    sys.stdout.flush()


def _result(msg_id, result):
    _write({'jsonrpc': '2.0', 'id': msg_id, 'result': result})


def _error(msg_id, code, message, data=None):
    err = {'code': code, 'message': message}
    if data is not None:
        err['data'] = data
    _write({'jsonrpc': '2.0', 'id': msg_id, 'error': err})


def _tool_result(payload, is_error=False):
    return {
        'content': [{'type': 'text',
                     'text': json.dumps(payload, ensure_ascii=False, indent=2)}],
        'structuredContent': payload,
        'isError': bool(is_error),
    }


def handle(msg):
    method = msg.get('method')
    msg_id = msg.get('id')
    params = msg.get('params') or {}

    # 通知（无 id）不需要回复
    is_notification = 'id' not in msg

    if method == 'initialize':
        _result(msg_id, {
            'protocolVersion': PROTOCOL_VERSION,
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': SERVER_NAME, 'version': SERVER_VERSION},
        })
        return
    if method == 'notifications/initialized':
        return
    if method == 'ping':
        _result(msg_id, {})
        return
    if method == 'tools/list':
        _result(msg_id, {'tools': TOOLS})
        return
    if method == 'tools/call':
        name = params.get('name')
        if name not in _TOOL_NAMES:
            _error(msg_id, -32602, 'Unknown tool: %s' % name)
            return
        try:
            payload = call_tool(name, params.get('arguments'))
            _result(msg_id, _tool_result(payload))
        except Exception as exc:  # noqa: BLE001 - 报给 agent 让它自己纠正
            payload = {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
            _result(msg_id, _tool_result(payload, is_error=True))
        return

    if is_notification:
        return
    _error(msg_id, -32601, 'Method not found: %s' % method)


def main():
    # 保证 stdout 只承载协议消息。
    # 做法：启动时把真正的 stdout 复制到私有 fd，然后让 fd 1 指向 stderr。
    # 这样即使第三方库（cv2 / numpy / ffmpeg）往 stdout 打印，也不会污染协议帧。
    import os
    proto = sys.stdout
    try:
        proto_fd = sys.stdout.fileno()
        saved = os.dup(proto_fd)
        os.dup2(sys.stderr.fileno(), proto_fd)
        proto = os.fdopen(saved, 'w', encoding='utf-8', newline='\n')
    except Exception:
        # 拿不到 fd 时退回原始 stdout（stdin 仍然可用）
        proto = sys.stdout

    def _emit(msg):
        text = json.dumps(msg, ensure_ascii=False, separators=(',', ':'))
        try:
            text.encode('utf-8')
        except UnicodeEncodeError:
            # 路径里可能带孤立代理字符，不能让它把协议通道搞崩
            text = text.encode('utf-8', 'replace').decode('utf-8')
        proto.write(text + '\n')
        proto.flush()

    # 覆盖模块级 _write，让 handle() 走这条通道
    global _write
    _write = _emit

    stdin = sys.stdin
    # Windows 下 sys.stdin 默认用系统代码页（GBK），从 UTF-8 管道读中文会变成
    # 孤立代理字符。这里强制按 UTF-8 重新包装，否则中文路径全废。
    try:
        stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='utf-8',
                                 errors='replace', newline='\n')
    except Exception:
        stdin = sys.stdin

    while True:
        raw = stdin.readline()
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            _error(None, -32700, 'Parse error', str(exc))
            continue
        if isinstance(msg, list):        # 旧版 batch，逐个处理
            for item in msg:
                if isinstance(item, dict):
                    handle(item)
            continue
        if not isinstance(msg, dict):
            _error(None, -32600, 'Invalid Request')
            continue
        try:
            handle(msg)
        except Exception:                # noqa: BLE001 - 绝不让异常终止循环
            traceback.print_exc(file=sys.stderr)
            if 'id' in msg:
                _error(msg.get('id'), -32603, 'Internal error')


if __name__ == '__main__':
    main()
