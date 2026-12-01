"""对话框冒烟：所有独立对话框都能构造，且"导出/保存"这类分支不炸。

历史上这里有真实 bug：DuplicateDialog.export_csv 用了没导入的 formats，
点一下就 NameError；这种问题只有真调用才会暴露，所以这里直接调。
v2.0 起结果窗并入 selection.TextResultWindow（无边框自绘阴影），
旧的 ImageResultDialog 已删除，测试同步改口。
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

errors: list[str] = []


def check(name: str, cond: bool, detail: str = ""):
    print(f"{'✓' if cond else '✗'} {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        errors.append(name)


def wait(app, ms):
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.008)


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    from PIL import Image

    from letu import dictionary, theme
    from letu.config import settings
    from letu.dialogs import BatchDialog, DuplicateDialog, ExifDialog
    from letu.selection import DictionaryWindow, TextResultWindow

    theme.apply(app, settings.theme)

    work = Path(tempfile.mkdtemp(prefix="letu_dlg_"))
    for i in range(3):
        Image.new("RGB", (200, 140), (30 + i, 60, 120)).save(work / f"a{i}.png")
    # 两张几乎一样，用来做查重
    Image.new("RGB", (200, 140), (200, 40, 40)).save(work / "dup1.png")
    Image.new("RGB", (200, 140), (200, 40, 41)).save(work / "dup2.png")

    d = TextResultWindow("测试", "原文", "译文", "MyMemory")
    check("结果窗构造", d.ed_top.toPlainText() == "原文" and d.ed_bottom is not None,
          f"{d.width()}×{d.height()}")
    check("结果窗无边框",
          bool(d.windowFlags() & Qt.WindowType.FramelessWindowHint))
    d.resize(500, 400)
    d.show()
    wait(app, 120)
    check("结果窗能绘制", d.isVisible())
    d.close()

    e = ExifDialog(work / "a0.png", {"尺寸": "200 × 140"})
    check("信息窗构造", e.windowTitle().endswith("a0.png"))
    e.close()

    b = BatchDialog(sorted(work.glob("a*.png")))
    check("批处理窗四个标签页", b.tabs.count() == 4, f"{b.tabs.count()} 个")
    b.close()

    # 词典窗构造就会起一个后台查词线程。别让它真的联网：进程退出时线程还活着
    # 曾导致退出码随机变 127，自测结果因此不可信。用假词条等它跑完再还原。
    real_lookup = dictionary.lookup
    dictionary.lookup = lambda w: dictionary.Entry(
        word=w, translation="你好", source="测试")
    try:
        dw = DictionaryWindow("hello")
        check("词典窗构造", dw.windowTitle().endswith("hello"))
        dw.close()
        wait(app, 250)
    finally:
        dictionary.lookup = real_lookup

    files = sorted(work.glob("dup*.png"))
    dup = DuplicateDialog(files)
    check("查重窗构造", dup.threshold.value() > 0)

    # 直接给分组，绕过耗时扫描，验证导出分支（这里曾经 NameError）
    dup.groups = [files]
    target = work / "out.csv"
    orig = QFileDialog.getSaveFileName
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(target), ""))
    try:
        dup.export_csv()
    except Exception as exc:  # noqa: BLE001
        check("查重导出清单", False, f"{type(exc).__name__}: {exc}")
    else:
        text = target.read_text("utf-8-sig") if target.exists() else ""
        check("查重导出清单", target.exists() and "dup1.png" in text,
              f"{len(text.splitlines())} 行")
    finally:
        QFileDialog.getSaveFileName = orig
    dup.close()

    wait(app, 200)
    settings.save()
    # 先等后台线程池收尾，再让顶层窗口逐个 deleteLater，最后才退出。
    # 否则 Qt 在解释器关闭时销毁仍在跑的 QThread，会随机 0xC0000409 崩掉，
    # 表现为自测明明全绿却返回退出码 127。
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(3000)
    for w in (d, e, b, dw, dup):
        w.close()
        w.deleteLater()
    wait(app, 120)

    print()
    if errors:
        print(f"失败 {len(errors)} 项：", "、".join(errors))
        return 1
    print("对话框冒烟测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
