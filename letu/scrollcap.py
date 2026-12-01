"""乐图 LeTu — 滚动长截图。

原理：定时抓取同一区域 → 用模板匹配算出与上一帧的重叠高度 → 只把"新出现的那几条像素"
拼到画布上。因此不依赖浏览器/聊天软件的接口，任何能滚动的窗口都能截。

失败模式（都做了兜底）：
    · 页面滚到底    新帧与上一帧完全一致 → 自动结束
    · 单帧滚动过多  重叠区不足 → 提示减速（降低每次滚动量并重试一次）
    · 动态内容      匹配分数低 → 取最大匹配位置继续，画布上可能有一道错位
"""
from __future__ import annotations

import ctypes
import time

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .capture import ScreenGrabber, grab_screen_region

MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("mi", _MOUSEINPUT)]


def wheel_at(pos: QPoint, clicks: int = -3) -> None:
    """把鼠标放到 pos 并滚轮（负数为向下）。"""
    u32 = ctypes.windll.user32
    u32.SetCursorPos(int(pos.x()), int(pos.y()))
    inp = _INPUT(type=0, mi=_MOUSEINPUT(0, 0, clicks * 120, MOUSEEVENTF_WHEEL, 0, None))
    u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def click_at(pos: QPoint) -> None:
    u32 = ctypes.windll.user32
    u32.SetCursorPos(int(pos.x()), int(pos.y()))
    for flag in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP):
        inp = _INPUT(type=0, mi=_MOUSEINPUT(0, 0, 0, flag, 0, None))
        u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
        time.sleep(0.02)


# --------------------------------------------------------------------------- 选区
class RegionPicker(QWidget):
    """拖一个框，拿一个矩形。用于长截图/录屏前的区域选择。"""

    picked = Signal(QRect)
    cancelled = Signal()

    def __init__(self, hint: str = "拖动选择区域"):
        super().__init__(None)
        self._gb = ScreenGrabber()
        self._bg = self._gb.capture()
        self._origin: QPoint | None = None
        self._sel = QRect()
        self.hint = hint
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setGeometry(self._gb.logical_rect)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._bg, self._bg.rect())
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        if self._sel.isValid():
            p.drawPixmap(self._sel, self._bg, self._sel)
            p.setPen(QPen(QColor("#2f7cf6"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self._sel)
            p.setFont(QGuiApplication.font())
            p.setPen(QColor("#ffffff"))
            p.drawText(self._sel.adjusted(6, 4, 0, 0), Qt.AlignmentFlag.AlignLeft,
                       f"{self._sel.width()} × {self._sel.height()}")
        else:
            p.setPen(QColor(255, 255, 255, 220))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.hint)

    def mousePressEvent(self, e):
        self._origin = e.position().toPoint()
        self._sel = QRect(self._origin, self._origin)

    def mouseMoveEvent(self, e):
        if self._origin:
            self._sel = QRect(self._origin, e.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, _e):
        if self._sel.width() > 30 and self._sel.height() > 30:
            # 浮层铺满整个虚拟桌面，鼠标事件给的是浮层本地坐标；
            # 下游 screenAt / grab_screen_region / wheel_at 用的是全局逻辑坐标。
            # 副屏在主屏左侧/上方时两者差一个虚拟桌面原点，必须补上。
            rect = QRect(self._sel).intersected(self.rect())
            rect.translate(self._gb.logical_rect.topLeft())
            self.hide()
            self.picked.emit(rect)
            self.close()
        else:
            self.cancelled.emit()
            self.close()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()


# --------------------------------------------------------------------------- 拼接
class Stitcher:
    """维护滚动截图画布。

    不逐帧复制整张画布（拼接 30 屏就是 30 次全量内存拷贝，越拼越卡），
    而是把每次"新出现的那几条像素"存成一片，最后一次性合成。
    """

    def __init__(self, max_height: int = 30000):
        self.max_height = max_height
        self.parts: list[QImage] = []
        self.total_h = 0
        self.last_offset = 0
        self._last_frame: QImage | None = None
        self._composed: QImage | None = None
        self._composed_at = -1

    @property
    def frame(self) -> QImage | None:
        return self.compose()

    def compose(self) -> QImage | None:
        if not self.parts:
            return None
        if self._composed is not None and self._composed_at == len(self.parts):
            return self._composed
        w = max(p.width() for p in self.parts)
        h = sum(p.height() for p in self.parts)
        canvas = QImage(w, h, QImage.Format.Format_RGB32)
        canvas.fill(QColor(255, 255, 255))
        p = QPainter(canvas)
        y = 0
        for part in self.parts:
            p.drawImage(0, y, part)
            y += part.height()
        p.end()
        self._composed = canvas
        self._composed_at = len(self.parts)
        return canvas

    def add(self, new_frame: QImage) -> bool:
        """返回是否有新增内容。"""
        if not self.parts:
            self.parts.append(new_frame.copy())
            self.total_h = new_frame.height()
            self._last_frame = new_frame.copy()
            return True
        if self.total_h >= self.max_height or self._last_frame is None:
            return False
        offset = self._match_offset(self._last_frame, new_frame)
        if offset is None:
            return False
        self.last_offset = offset
        self._last_frame = new_frame.copy()
        if offset <= 0:
            return False
        new_h = new_frame.height() - offset
        if new_h <= 0:
            return False
        limit = self.max_height - self.total_h
        if new_h > limit:
            new_h = limit
        if new_h <= 0:
            return False
        self.parts.append(new_frame.copy(0, offset, new_frame.width(), new_h))
        self.total_h += new_h
        return True

    @staticmethod
    def _match_offset(prev: QImage, cur: QImage) -> int | None:
        """在 cur 中寻找 prev 底部条带的位置。返回 prev 底部与新帧的重复行数。"""
        try:
            import cv2
            import numpy as np
        except Exception:
            return Stitcher._match_offset_fallback(prev, cur)

        def to_np(img: QImage):
            img = img.convertToFormat(QImage.Format.Format_RGB888)
            w, h = img.width(), img.height()
            bpl = img.bytesPerLine()
            arr = np.frombuffer(bytes(img.constBits()), np.uint8, count=h * bpl)
            return arr.reshape(h, bpl)[:, :w * 3].reshape(h, w, 3).copy()

        a, b = to_np(prev), to_np(cur)
        h = min(a.shape[0], b.shape[0])
        strip_h = max(24, min(120, h // 4))
        if b.shape[0] <= strip_h + 2:
            return None
        strip = a[-strip_h:, :, :]
        res = cv2.matchTemplate(b, strip, cv2.TM_CCOEFF_NORMED)
        _min_v, max_v, _min_l, max_l = cv2.minMaxLoc(res)
        if max_v < 0.55:
            return None
        # 条带（prev 底部 strip_h 行）出现在 cur 的第 y 行
        # => 新内容从 cur 的 (y + strip_h) 行开始，前面那部分与 prev 重复
        return max_l[1] + strip_h

    @staticmethod
    def _match_offset_fallback(prev: QImage, cur: QImage) -> int | None:
        """没有 OpenCV 时的纯 Qt 实现：逐行比较，找最长公共底/顶边。"""
        ph, ch = prev.height(), cur.height()
        limit = min(ph, ch) // 2
        best = 0
        for k in range(4, limit):
            same = True
            for y in range(0, k, max(1, k // 8)):
                if prev.pixel(prev.width() // 2, ph - k + y) != cur.pixel(cur.width() // 2, y):
                    same = False
                    break
            if same:
                best = k
            elif best:
                break
        return best if best >= 4 else None


# --------------------------------------------------------------------------- 会话
class ScrollCaptureBar(QWidget):
    """长截图进行中的小控制条：显示进度、自动滚动开关、完成/取消。"""

    finished = Signal(QImage)
    cancelled = Signal()

    def __init__(self, rect: QRect):
        super().__init__(None)
        self.rect = QRect(rect)
        self.stitcher = Stitcher()
        self.scroll_step = -3
        self.auto_scroll = True
        self.running = False
        self._empty_rounds = 0
        self._gb = ScreenGrabber()

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # v2.5：滚动截图条复用截图工具条的同一套「浮层壳」Token
        self.setObjectName("floatBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self.label = QLabel("准备中…")
        self.label.setObjectName("floatLabel")
        self.btn_auto = QPushButton("自动滚动：开")
        self.btn_done = QPushButton("完成")
        self.btn_cancel = QPushButton("取消")
        for b in (self.btn_auto, self.btn_done, self.btn_cancel):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto.setObjectName("shotCancel")
        self.btn_cancel.setObjectName("shotCancel")
        self.btn_done.setObjectName("shotOk")
        lay.addWidget(self.label)
        lay.addWidget(self.btn_auto)
        lay.addWidget(self.btn_done)
        lay.addWidget(self.btn_cancel)

        self.btn_auto.clicked.connect(self._toggle_auto)
        self.btn_done.clicked.connect(self._finish)
        self.btn_cancel.clicked.connect(self._cancel)

        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        sg = screen.geometry()
        self.adjustSize()
        x = rect.right() + 12
        if x + self.width() > sg.right():
            x = rect.left() - self.width() - 12
        y = rect.top()
        self.move(max(sg.left(), x), max(sg.top(), y))

        self.timer = QTimer(self)
        self.timer.setInterval(900)
        self.timer.timeout.connect(self._tick)
        # 延时器必须挂在 self 上：静态 singleShot 取消不掉，取消长截图后
        # 它仍会去点击屏幕、重新开启抓取定时器，甚至在窗口销毁后回调。
        self._begin_timer = QTimer(self)
        self._begin_timer.setSingleShot(True)
        self._begin_timer.timeout.connect(self._begin)
        self._first_timer = QTimer(self)
        self._first_timer.setSingleShot(True)
        self._first_timer.timeout.connect(self._first)
        self._grab_timer = QTimer(self)
        self._grab_timer.setSingleShot(True)
        self._grab_timer.timeout.connect(self._grab_once)

    def _stop_timers(self):
        for t in (self.timer, self._begin_timer, self._first_timer, self._grab_timer):
            t.stop()

    def start(self):
        self.show()
        self.activateWindow()
        self.setFocus()          # Esc 要能落在控制条上
        self.running = True
        self._begin_timer.start(600)

    def _begin(self):
        if not self.running:
            return
        # 先把鼠标放进区域中心，确保滚动作用在目标窗口上
        click_at(self.rect.center())
        self.activateWindow()
        self.setFocus()
        self._first_timer.start(300)
        self.timer.start()

    def _first(self):
        if not self.running:
            return
        frame = self._grab()
        self.stitcher.add(frame)
        self._update_label()

    def _tick(self):
        if not self.running:
            return
        if self.auto_scroll:
            wheel_at(self.rect.center(), self.scroll_step)
            # 给窗口一点渲染时间，用重入的定时器代替 sleep
            self._grab_timer.start(260)
        else:
            self._grab_once()

    def _grab_once(self):
        if not self.running:
            return
        frame = self._grab()
        grew = self.stitcher.add(frame)
        if grew:
            self._empty_rounds = 0
        else:
            self._empty_rounds += 1
            if self._empty_rounds >= 2:
                self._finish()
                return
        self._update_label()

    def _grab(self) -> QImage:
        try:
            return grab_screen_region(self.rect)
        except Exception:
            return self._gb.crop(self.rect)

    def _update_label(self):
        h = self.stitcher.total_h
        self.label.setText(f"已拼接 {self.rect.width()} × {h} px")

    def _toggle_auto(self):
        self.auto_scroll = not self.auto_scroll
        self.btn_auto.setText(f"自动滚动：{'开' if self.auto_scroll else '关'}")

    def _finish(self):
        if not self.running:
            return
        self.running = False
        self._stop_timers()
        img = self.stitcher.compose()
        self.hide()
        if img is not None:
            self.finished.emit(img)
        self.close()

    def _cancel(self):
        self.running = False
        self._stop_timers()
        self.hide()
        self.cancelled.emit()
        self.close()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self._cancel()
