# AstroNebulaEngine

星图粒子引擎 —— 把一张天文照片拆成**星云背景**和**星点**两层，各自独立运动后再合成，输出动态星空视频。

## 核心架构：两层完全分离

```
base  (星云背景图)  ──► bg_*  参数 warp  ──┐
                                          ├─► screen 合成 ─► 输出
stars (星点图)      ─► star_* 参数运动 ──┘
```

- **背景层**：直接用 base 原图，**不做任何星点减除**。星点层绝不修改背景。
- **星点层**：从 stars 图检测并抠取真实星点 sprite（保留原始尺寸、颜色、PSF 光晕），按 `star_*` 参数运动。
- 合成用加色（screen），黑底区域等于原图。

两种用法：

| 模式 | 导入方式 | 行为 |
|---|---|---|
| 分离模式（推荐） | 背景图 = base，星点图 = stars | 两层完全独立，背景零污染 |
| 单图模式 | 只导入一张含星图 | 从该图检测星点并抠出，运动后原位不留幽灵 |

> 分离模式下，`base` 应当是**不含星点的星云底图**。若把含星图当 base，程序会从它检测星点。

## 环境

- Python 3.14（Windows）
- 依赖：`numpy`、`opencv-python`、`pillow`、`PyOpenGL`、`imageio-ffmpeg`、`tkinterdnd2`

```bash
pip install numpy opencv-python pillow PyOpenGL imageio-ffmpeg tkinterdnd2
```

> **PyOpenGL 必需**：缺失时预览会回退到 CPU 贴图，4K 全屏只有约 17 FPS。装上后全屏走 GPU。

## 运行

```bash
python ANE_V2.5/src/main.py
```

## 打包

```bash
python -m PyInstaller ANE_V2.5/build/AstroNebulaEngine_V2.5.spec \
  --distpath . --workpath ANE_V2.5/build --noconfirm
```

> spec 里用 `collect_all('OpenGL')` 收 PyOpenGL 全部子模块。只写 `hiddenimports=['OpenGL']` 会漏平台后端，打出的 exe 里 GL 静默失效。

可执行文件体积约 110 MB，通过 **Releases** 分发，不入库。

## 目录

```
ANE_V2.5/src/
  main.py            UI 与流程
  ane/renderer.py    渲染核心（检测 / 抠像 / 双层 warp / 合成 / 导出）
  ane/io_fits.py     FITS 读取
  lcars.py           设计系统控件
  ui_widgets.py      预览框、矢量盘等
  timeline.py        时间线
  wgl_preview.py     OpenGL 预览层
build_work/tmp/      诊断与回归测试脚本
docs/                设计与进度文档
预设（请和主程序一起下载）/   导出预设
```

## 预设

`预设（请和主程序一起下载）/` 下按像素数分类（200 万 / 800 万 / 2400 万），各有缩小、放大、水平旋转三组。载入后在导出页生效。

## 测试

```bash
python build_work/tmp/t_regress_separation.py
```

验证两层分离：背景层与 base 逐像素相等、星点原位无黑洞、单图模式无幽灵。
