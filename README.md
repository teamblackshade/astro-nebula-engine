# AstroNebulaEngine

把一张深空天文照片做成动态星空视频的桌面工具。

星云和星点可以各自独立控制运动、缩放、旋转和速度曲线，互不影响。支持 JPG、PNG、TIFF、BMP、FITS 输入，导出 MP4。

## 下载

从 [Releases](https://github.com/teamblackshade/astro-nebula-engine/releases) 下载 `AstroNebulaEngine_V2.5.exe`，双击运行。

## 从源码运行

需要 Python 3.14 和以下依赖：

```bash
pip install numpy opencv-python PyQt6 imageio-ffmpeg
python ANE_V2.5/src/qt_main.py
```

命令行和 MCP 入口分别是 `ANE_V2.5/src/ane_cli.py` 和 `ANE_V2.5/src/ane_mcp.py`。
