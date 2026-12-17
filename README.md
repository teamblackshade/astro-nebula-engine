# AstroNebulaEngine

> Space is big. Really big. Your nebula is also big. AstroNebulaEngine moves both. Mostly harmless.

星图粒子引擎：把一张天文照片拆成星云背景层和星点层。两层独立运动，再合成输出视频。

## 核心规则：两层完全分离

```
base  (星云背景图)  ──► bg_*  参数变换 ──┐
                                        ├─► screen 合成 ─► 输出
stars (星点图)      ──► star_* 参数运动 ──┘
```

- 星云层只使用背景图，直接做几何变换。
- 星点层从星点图检测并抠取星点（保留原始尺寸、颜色和 PSF 光晕），按 `star_*` 参数运动。
- 两层用 screen 方式合成。星点运动不修改星云层，反之亦然。
- 预览井始终为纯黑。界面颜色不进入图像区。

## 图层模式

| 模式 | 输入 | 行为 |
|---|---|---|
| 分离模式（推荐） | 背景图 + 星点图 | 两层独立；背景零修改 |
| 单图模式 | 仅一张含星图 | 从该图检测星点 |

载入背景图时，程序自动查找同名星点图。例如 `ic1848-base.png` 对应 `ic1848-stars.png`。找不到星点图时，程序从背景图检测星点。

## 输入格式

| 类型 | 格式 |
|---|---|
| 位图 | JPG、PNG、TIFF、BMP |
| FITS | 未压缩 IMAGE HDU；BITPIX 8/16/32/64/-32/-64；支持 BSCALE、BZERO、BLANK；支持单通道和 RGB 三平面 |

- FITS 按 1–99 百分位映射到 8-bit。NaN 和 inf 置 0。
- 压缩 FITS（如 `.fz`）需要 astropy。未安装 astropy 时，程序报告无法读取。

## 环境与依赖

- Python 3.14（Windows）。本机解释器：`C:\Python314\python.exe`。
- 依赖：numpy、opencv-python、PyQt6、imageio-ffmpeg。
- 不使用 OpenGL。预览使用 QPainter。

```bash
pip install numpy opencv-python PyQt6 imageio-ffmpeg
```

## 运行

```bash
python ANE_V2.5/src/qt_main.py                    # 打开空界面
python ANE_V2.5/src/qt_main.py ic1848-base.png    # 启动并载入背景图
```

- GUI 入口：`ANE_V2.5/src/qt_main.py`（PyQt6）。
- CLI 入口：`ANE_V2.5/src/ane_cli.py` 或 `ANE_V2.5/src/ane.bat`。
- MCP 入口：`ANE_V2.5/src/ane_mcp.py`。
- agent 接入说明：`ANE_V2.5/agents/README.md`。

## 界面

- 顶栏：状态、载入预设、保存预设。
- 工具栏：常驻播放控制（`◀◀`、`▶ 播放` / `■ 暂停`、`▶▶`、时间码）和 `载入星点图`。
- 三个预览井：成品、星云、粒子。拖拽分隔条可调整宽度；每个井可全屏。
- 底部五个检查器页：

| 页签 | 内容 |
|---|---|
| `01 星场` | 阈值、星点上限、半径范围、闪烁、星芒、星芒数 |
| `02 运动` | 星点和星云各 8 个参数滑块；速度矢量盘 |
| `03 时间` | 双泳道 EQ 速度曲线、IN/OUT/FI/FO/BLK 把手、播放控制、时长、裁切模式、粒子 A/B |
| `04 导出` | 裁切、画幅、裁剪方式、分辨率、自定义尺寸、帧率、编码、导出 MP4 |
| `05 蒙版` | 多边形蒙版、权重、撤销、清空 |

- 快捷键：空格播放/暂停；←/→ 逐帧。

## 打包

```bash
python -m PyInstaller ANE_V2.5/build/AstroNebulaEngine_V2.5.spec \
  --noconfirm --distpath dist --workpath build_work\pyi
```

- 产物：`dist/AstroNebulaEngine_V2.5.exe`，约 117 MB。
- exe 通过 GitHub Releases 分发，不入库。

## 目录

```
ANE_V2.5/src/
  qt_main.py             PyQt6 主窗口、五个检查器页、裁切、蒙版、导出
  qt_marathon.py         Marathon 视觉系统、字体和绘制工具
  qt_widgets.py          Block / Pill / Slider / VectorPad / Readout / Bar
  qt_preview.py          预览井（QPainter）
  qt_timeline.py         EQ 速度曲线和传输控制
  qt_render_bridge.py    后台渲染线程和播放时钟
  ane/renderer.py        渲染核心（检测 / 抠像 / 双层变换 / 合成 / 导出）
  ane/io_fits.py         FITS 读取
  ane_headless.py        CLI 与 MCP 共用作业层
  ane_cli.py             CLI
  ane_mcp.py             MCP server
  ane.bat                CLI 包装（固定 Python 3.14）
  main.py 等             旧 Tk 界面（保留参考；不是当前入口）
ANE_V2.5/agents/         agent 接入说明和 mcp.json
ANE_V2.5/build/          PyInstaller spec
build_work/tmp/          诊断和回归脚本（本机）
docs/                    历史设计与进度记录（2026-11）
```
