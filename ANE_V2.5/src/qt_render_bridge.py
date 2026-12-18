"""渲染桥 —— Qt 界面的后台渲染线程与播放时钟。

渲染线程模型（RenderBridge）：
- 一个常驻后台渲染线程（daemon）
- UI 线程只发渲染请求 + 贴图，所有 NumPy/OpenCV 计算在后台
- 结果通过 Qt 信号 frameReady / errorOccurred 回到 UI 线程
- 请求用 threading.Event 唤醒工作线程，播放头由 QTimer 驱动 PlaybackClock

关键约束：
- 渲染线程不能碰 UI 对象，结果只通过信号回传
- 同一时刻只能有一个待处理请求（后来的覆盖先来的）
- 停止标志必须是实例属性（self._stop、self._wakeup），不能是局部变量
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal


class RenderBridge(QObject):
    """后台渲染线程 + 结果回传。

    用法：
        bridge = RenderBridge()
        bridge.set_renderer(renderer)
        bridge.frameReady.connect(self._on_frame)
        bridge.request(t=1.0, size=(960, 540))
    """

    frameReady = pyqtSignal(object, object, object, float)  # final, nebula, star, t
    errorOccurred = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._renderer = None
        self._lock = threading.Lock()
        self._req = None            # (t, size, framing)
        self._wakeup = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._fps = 0.0
        self._frame_times = []

    def set_renderer(self, renderer):
        with self._lock:
            self._renderer = renderer

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def stop(self, wait: bool = True):
        self._stop.set()
        self._wakeup.set()
        if wait and self._thread is not None and self._thread.is_alive():
            try:
                self._thread.join(timeout=2.0)
            except Exception:
                pass

    def request(self, t: float, size: tuple, framing: str | None = None):
        """发一个渲染请求。后来的请求覆盖先来的（不排队，避免延迟堆积）。"""
        with self._lock:
            self._req = (float(t), (int(size[0]), int(size[1])), framing)
        self._wakeup.set()

    @property
    def fps(self) -> float:
        return self._fps

    def _worker(self):
        while not self._stop.is_set():
            self._wakeup.wait(timeout=0.1)
            self._wakeup.clear()
            if self._stop.is_set():
                break
            with self._lock:
                req = self._req
                self._req = None
                renderer = self._renderer
            if req is None or renderer is None:
                continue
            t, size, framing = req
            try:
                t0 = time.perf_counter()
                final, nebula, star = renderer.render_three(t, size, framing=framing)
                dt = time.perf_counter() - t0
                self._frame_times.append(dt)
                if len(self._frame_times) > 20:
                    self._frame_times.pop(0)
                if self._frame_times:
                    avg = sum(self._frame_times) / len(self._frame_times)
                    self._fps = 1.0 / avg if avg > 0 else 0.0
                try:
                    self.frameReady.emit(final, nebula, star, t)
                except RuntimeError:
                    break
            except Exception as exc:
                try:
                    self.errorOccurred.emit('%s: %s' % (type(exc).__name__, exc))
                except RuntimeError:
                    break


class PlaybackClock(QObject):
    """播放时钟：按真实经过时间推进播放头。

    播放时按真实时间走，不按帧数计数；到达 duration 后从头循环。
    """

    tick = pyqtSignal(float)   # 当前时间

    def __init__(self, parent=None, duration: float = 6.0):
        super().__init__(parent)
        self.duration = max(0.1, duration)
        self.position = 0.0
        self.playing = False
        self._last = None
        self._timer = QTimer(self)
        self._timer.setInterval(16)     # ~60fps
        self._timer.timeout.connect(self._advance)

    def set_duration(self, d: float):
        self.duration = max(0.1, float(d))
        self.position = min(self.position, self.duration)

    def play(self):
        if self.playing:
            return
        self.playing = True
        self._last = time.perf_counter()
        self._timer.start()

    def pause(self):
        self.playing = False
        self._timer.stop()

    def seek(self, t: float):
        self.position = max(0.0, min(self.duration, float(t)))
        self._last = time.perf_counter()
        self.tick.emit(self.position)

    def _advance(self):
        if not self.playing:
            return
        now = time.perf_counter()
        dt = now - (self._last or now)
        self._last = now
        self.position += dt
        if self.position >= self.duration:
            self.position = 0.0     # 循环
        self.tick.emit(self.position)
