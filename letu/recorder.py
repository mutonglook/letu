"""乐图 LeTu — 录屏 / GIF 录制。

线程模型（关键约束）：
    QPixmap / QWidget 只能在 GUI 线程碰，所以**抓帧放在 GUI 线程的 QTimer 里**，
    编码（纯 numpy + imageio/cv2）放到 QThread。这样既不会踩 Qt 的线程限制，
    也不会在保存时卡住界面。

两处曾经踩过的坑，这里明确写死：
    1. 每帧必须重新抓屏。早期版本复用同一个 ScreenGrabber 的缓存位图，
       结果录出来是一张静止画面。
    2. 帧不能以 QImage 常驻内存，先转成 numpy（每像素 3 字节）并按内存上限
       自动停止，否则 10 分钟 1080p 能吃掉十几 GB。

输出：
    GIF → imageio（失败回退 Pillow，都不依赖 ffmpeg）
    MP4 → OpenCV VideoWriter
不做音频采集（需要 WASAPI 回环，会引入几十兆多媒体依赖，超出本工具范围）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .capture import grab_screen_region
from .config import settings

MAX_MEMORY_MB = 1600         # 帧缓存上限，超了就自动收尾，避免吃爆内存
GIF_MAX_WIDTH = 960          # GIF 超过这个宽度先缩，否则体积和时间都失控

# 编码线程必须活到 run() 真正返回。控制条一 close() 就会被 deleteLater，
# 如果只把 QThread 存在 self._encoder 上，对象会跟着被回收，
# 触发 "QThread: Destroyed while thread is still running" 直接崩进程。
_ENCODERS: set = set()


@dataclass
class RecordOptions:
    rect: QRect
    fps: int = 12
    fmt: str = "gif"        # gif | mp4
    path: Path | None = None


def _to_numpy(img: QImage):
    import numpy as np
    img = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    arr = np.frombuffer(bytes(img.constBits()), np.uint8, count=h * bpl)
    return arr.reshape(h, bpl)[:, : w * 3].reshape(h, w, 3).copy()


class _EncodeWorker(QThread):
    done = Signal(str)

    def __init__(self, frames: list, opts: RecordOptions, target: Path):
        super().__init__()
        self.frames = frames          # list[np.ndarray] RGB
        self.opts = opts
        self.target = target

    def run(self):
        try:
            path = self._encode()
            self.done.emit(str(path) if path else "")
        except Exception:
            self.done.emit("")

    def _encode(self) -> Path | None:
        frames = self.frames
        if not frames:
            return None
        if self.opts.fmt == "gif":
            fps = max(2, min(self.opts.fps, len(frames)))
            try:
                import imageio.v2 as imageio
                imageio.mimsave(str(self.target), frames, fps=fps, loop=0)
                return self.target
            except Exception:
                from PIL import Image
                imgs = [Image.fromarray(f) for f in frames]
                imgs[0].save(str(self.target), save_all=True, append_images=imgs[1:],
                             duration=int(1000 / fps), loop=0, optimize=True)
                return self.target
        import cv2
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        h, w = frames[0].shape[:2]
        writer = cv2.VideoWriter(str(self.target), fourcc, self.opts.fps, (w, h))
        for f in frames:
            if f.shape[0] != h or f.shape[1] != w:
                f = cv2.resize(f, (w, h))
            writer.write(cv2.cvtColor(f, cv2.COLOR_RGB2BGR))
        writer.release()
        return self.target


class RecorderBar(QWidget):
    """录制中的悬浮控制条：计时、暂停式停止保存、取消。"""

    done = Signal(str)
    cancelled = Signal()

    def __init__(self, opts: RecordOptions):
        super().__init__(None)
        self.opts = opts
        self.frames: list = []
        self.started = False
        self._blink = False
        self._t0 = 0.0
        self._bytes = 0
        self.max_frames = max(1, opts.fps) * 60 * 10     # 最长 10 分钟
        self.max_bytes = MAX_MEMORY_MB * 1024 * 1024

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # v2.5：录屏条复用截图工具条的同一套「浮层壳」Token，不再各写一份色值
        self.setObjectName("floatBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self.dot = QLabel("●")
        self.dot.setObjectName("floatDot")
        self.label = QLabel("00:00")
        self.label.setObjectName("floatLabel")
        self.btn = QPushButton("停止并保存")
        self.btn.setObjectName("shotOk")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn.clicked.connect(self.stop)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("shotCancel")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.cancel)
        lay.addWidget(self.dot)
        lay.addWidget(self.label)
        lay.addWidget(self.btn)
        lay.addWidget(self.btn_cancel)

        r = opts.rect
        screen = QGuiApplication.screenAt(r.center()) or QGuiApplication.primaryScreen()
        self.adjustSize()
        x = r.right() + 10
        if screen and x + self.width() > screen.geometry().right():
            x = max(screen.geometry().left(), r.left() - self.width() - 10)
        y = max(screen.geometry().top() if screen else 0, r.top())
        self.move(x, y)

        self._timer = QTimer(self)
        self._timer.setInterval(max(20, int(1000 / max(1, opts.fps))))
        self._timer.timeout.connect(self._tick)
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._toggle_dot)
        self._encoder: _EncodeWorker | None = None

    def start(self):
        if self.started:
            return
        self.started = True
        self.show()
        self.raise_()
        self._t0 = time.perf_counter()
        self._timer.start()
        self._blink_timer.start(500)

    def _toggle_dot(self):
        self._blink = not self._blink
        # 闪烁仍走同一组 Token，只是明暗两态，不再出现第三套硬编码色
        from .theme import effective
        tk = effective()
        self.dot.setStyleSheet(
            f"color:{tk.float_danger if self._blink else tk.float_dim};font-size:15px;")

    def _tick(self):
        if not self.started:
            return
        if len(self.frames) >= self.max_frames or self._bytes >= self.max_bytes:
            self.label.setText("已达上限，正在保存…")
            self.stop()
            return
        try:
            img = grab_screen_region(self.opts.rect)     # 每帧重新抓，不能复用缓存
            # GIF 只有 256 色，1080p 全屏录 GIF 既糊得看不出细节、体积又爆炸，
            # 先缩到 960 宽：帧内存降到 1/4，能录的时长直接翻几倍。
            if self.opts.fmt == "gif" and img.width() > GIF_MAX_WIDTH:
                img = img.scaledToWidth(GIF_MAX_WIDTH, Qt.TransformationMode.SmoothTransformation)
            arr = _to_numpy(img)
        except Exception:
            return
        self.frames.append(arr)
        self._bytes += arr.nbytes
        sec = int(time.perf_counter() - self._t0)
        self.label.setText(f"{sec // 60:02d}:{sec % 60:02d}")

    def stop(self):
        if not self.started:
            return
        self.started = False
        self._timer.stop()
        self._blink_timer.stop()
        self.btn.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.btn.setText("正在编码…")
        self.btn_cancel.setText("请稍候")
        QGuiApplication.processEvents()

        out_dir = Path(settings.save_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = self.opts.path or (out_dir / f"录屏_{stamp}.{self.opts.fmt}")

        self._encoder = _EncodeWorker(self.frames, self.opts, target)
        self._encoder.done.connect(self._on_encoded)
        _ENCODERS.add(self._encoder)
        # finished 在 run() 返回之后才发，那时才能安全放掉引用
        self._encoder.finished.connect(
            lambda w=self._encoder: _ENCODERS.discard(w))
        self._encoder.start()

    def cancel(self):
        self.started = False
        self._timer.stop()
        self._blink_timer.stop()
        self.frames.clear()
        self.hide()
        self.cancelled.emit()
        self.close()

    def _on_encoded(self, path: str):
        self.frames.clear()
        self.hide()
        if path:
            self.done.emit(path)
        else:
            self.cancelled.emit()
        self.close()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.stop()
