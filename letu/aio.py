"""乐图 LeTu — 极小的异步任务封装（QThreadPool + 信号回调）。

UI 线程只负责显示；OCR、翻译、批量处理、文档解析、缩略图解码全部丢到这里跑。

关键坑（v1.1 修复）：
    直接 signal.connect(python_function) 时接收者不是 QObject，Qt 不会排队投递，
    后台线程 emit 之后回调要么在工作线程里执行（碰 GUI 就崩），要么干脆不执行。
    表现就是"点了识别，结果窗永远不出来"，而且不报错。
    所以这里把回调包成 QObject 槽（_Callback），强制走 QueuedConnection，
    回调一定回到创建它的线程（GUI 线程）执行。
"""
from __future__ import annotations

import traceback

from PySide6.QtCore import (QCoreApplication, QObject, QRunnable, QThreadPool,
                            Signal, Slot)


class _Signals(QObject):
    """任务的信号源。

    ⚠ 必须挂在 QApplication 下（有父对象）：QRunnable 设了 autoDelete 之后，
    它被 C++ 接管，Python 侧的 wrapper 生命周期不由我们控制，无父对象的
    QObject 会在任务执行中途被回收，emit 时抛 "Signal source has been deleted"。
    """

    done = Signal(object)
    error = Signal(str)
    progress = Signal(int, int, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)


class _Callback(QObject):
    """把普通可调用对象包装成 QObject 槽，从而拿到正确的线程亲和性。"""

    def __init__(self, fn, kind: str = "done"):
        super().__init__()
        self._fn = fn
        self._kind = kind

    @Slot(object)
    def call(self, value):
        self._invoke(value)

    @Slot(str)
    def call_str(self, value):
        self._invoke(value)

    @Slot(int, int, str)
    def call_progress(self, index, total, name):
        self._invoke((index, total, name))

    def _invoke(self, value):
        try:
            if self._kind == "progress":
                self._fn(*value)
            else:
                self._fn(value)
        except Exception:
            traceback.print_exc()


class Task(QRunnable):
    def __init__(self, fn, *args, with_progress: bool = False, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        app = QCoreApplication.instance()
        self.signals = _Signals(app if isinstance(app, QObject) else None)
        if with_progress:
            self.kwargs["progress"] = self.signals.progress.emit
        self.setAutoDelete(True)

    def run(self):
        try:
            self.signals.done.emit(self.fn(*self.args, **self.kwargs))
        except Exception as exc:  # noqa: BLE001
            self.signals.error.emit(str(exc) or exc.__class__.__name__)


_POOL = QThreadPool.globalInstance()
_POOL.setMaxThreadCount(max(2, min(6, _POOL.maxThreadCount())))

# 防止 Task / 回调对象在信号投递完成前被 Python GC 回收
_ALIVE: dict[int, tuple] = {}


def run_async(fn, on_done=None, on_error=None, on_progress=None, *args,
              with_progress=False, **kwargs):
    task = Task(fn, *args, with_progress=with_progress, **kwargs)
    keep: list = [task]
    key = id(task)

    if on_done:
        cb = _Callback(on_done, "done")
        keep.append(cb)
        task.signals.done.connect(cb.call)
    if on_error:
        cb = _Callback(on_error, "done")
        keep.append(cb)
        task.signals.error.connect(cb.call_str)
    if on_progress:
        cb = _Callback(on_progress, "progress")
        keep.append(cb)
        task.signals.progress.connect(cb.call_progress)

    release = _Callback(lambda *_a: _ALIVE.pop(key, None), "done")
    keep.append(release)
    task.signals.done.connect(release.call)
    task.signals.error.connect(release.call_str)      # 出错也要释放，否则缓存泄漏

    _ALIVE[key] = tuple(keep)
    _POOL.start(task)
    return task


def shutdown_async(timeout_ms: int = 3000) -> None:
    """退出前等后台任务收尾。

    Qt 在解释器关闭阶段销毁还在跑的 QThread 会触发 0xC0000409（自测里表现为
    明明全部通过却返回退出码 127）。应用退出时统一等一下线程池。
    """
    try:
        if _POOL.waitForDone(timeout_ms):
            _ALIVE.clear()
    except Exception:
        pass
