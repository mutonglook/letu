"""端到端验证：录屏与滚动截图真的在"动"。

这两块曾经各有一个致命 bug——
    · 录屏复用首次抓的缓存位图 → 录出来是一张静止画面
    · 滚动截图同样复用缓存 → 永远拼不出第二帧
单测很难发现，因为它们"没报错，只是结果不对"。所以这里造一个会变色的
窗口和一个可滚动窗口，真抓屏、真拼接，最后检查产物是否有多帧/变高。

跑法：python tools/verify_capture.py   （需要可用桌面会话，会短暂占用鼠标）
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRect, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLabel, QScrollArea, QVBoxLayout,  # noqa: E402
                               QWidget)


def wait(app, ms):
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.008)


class ColorCycler(QWidget):
    def __init__(self):
        super().__init__()
        self.i = 0
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setGeometry(80, 80, 320, 220)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._step)
        self.timer.start(90)

    def _step(self):
        self.i += 1
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        c = QColor((self.i * 37) % 255, (self.i * 11) % 255, (self.i * 23) % 255)
        p.fillRect(self.rect(), c)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Microsoft YaHei", 22, QFont.Weight.Bold))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, f"帧 {self.i}")


def test_record(app, out: Path) -> bool:
    from letu.recorder import RecordOptions, RecorderBar

    w = ColorCycler()
    w.show()
    wait(app, 300)
    rect = QRect(w.geometry())

    opts = RecordOptions(rect=rect, fps=8, fmt="gif", path=out / "rec.gif")
    bar = RecorderBar(opts)
    done: dict = {}
    bar.done.connect(lambda p: done.setdefault("path", p))
    bar.cancelled.connect(lambda: done.setdefault("path", ""))
    bar.start()
    wait(app, 1500)          # 录 1.5 秒，约 12 帧
    bar.stop()
    for _ in range(120):     # 等编码线程
        app.processEvents()
        time.sleep(0.05)
        if done:
            break
    w.close()

    path = done.get("path")
    if not path or not Path(path).exists():
        print("✗ 录屏：没有产出文件")
        return False
    from PIL import Image, ImageSequence
    with Image.open(path) as im:
        frames = [f.convert("RGB").copy() for f in ImageSequence.Iterator(im)]
    distinct = len({f.tobytes() for f in frames})
    size_kb = Path(path).stat().st_size / 1024
    ok = len(frames) >= 5 and distinct >= 3
    print(f"{'✓' if ok else '✗'} 录屏：{len(frames)} 帧 / {distinct} 种画面 / "
          f"{size_kb:.0f} KB → {Path(path).name}")
    return ok


def test_scroll(app, out: Path) -> bool:
    from letu.scrollcap import ScrollCaptureBar

    win = QWidget()
    win.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
    win.setGeometry(500, 120, 420, 320)
    lay = QVBoxLayout(win)
    lay.setContentsMargins(0, 0, 0, 0)
    area = QScrollArea()
    area.setWidgetResizable(True)
    body = QWidget()
    v = QVBoxLayout(body)
    for i in range(40):
        lab = QLabel(f"第 {i} 行 —— 滚动截图测试内容 abcdefg {i * 7}")
        lab.setStyleSheet(f"font-size:16pt;color:#{i * 5 % 200 + 30:02x}2030;"
                          "padding:10px;border-bottom:1px solid #ccc;")
        v.addWidget(lab)
    v.addStretch(1)
    area.setWidget(body)
    lay.addWidget(area)
    win.show()
    win.raise_()
    win.activateWindow()
    # 有别的置顶窗口（游戏/播放器）时，滚动会作用到它身上，这里强制到最前
    try:
        import ctypes

        u = ctypes.windll.user32
        u.SetWindowPos(int(win.winId()), -1, 0, 0, 0, 0, 0x0001 | 0x0002)
        u.SetForegroundWindow(int(win.winId()))
    except Exception:
        pass
    wait(app, 700)

    bar = ScrollCaptureBar(QRect(win.geometry()))
    result: dict = {}
    bar.finished.connect(lambda img: result.setdefault("img", img))
    bar.cancelled.connect(lambda: result.setdefault("img", None))
    bar.start()
    single = win.geometry().height()
    for _ in range(260):     # 最多等 ~13 秒
        app.processEvents()
        time.sleep(0.05)
        if result:
            break
    if not result:
        bar._finish()
    win.close()

    img = result.get("img")
    if img is None or img.isNull():
        print("✗ 滚动截图：没有产出图像")
        return False
    ok = img.height() > single * 1.3
    print(f"{'✓' if ok else '✗'} 滚动截图：{img.width()}×{img.height()} "
          f"（单屏高 {single}，增长 {img.height() / single:.1f}×）")
    return ok


def main() -> int:
    app = QApplication(sys.argv)
    out = Path(tempfile.mkdtemp(prefix="letu_cap_"))
    a = test_record(app, out)
    b = test_scroll(app, out)
    print()
    print("录屏与滚动截图验证通过" if a and b else "存在问题，见上")
    return 0 if (a and b) else 1


if __name__ == "__main__":
    sys.exit(main())
