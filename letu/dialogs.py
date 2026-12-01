"""乐图 LeTu — 独立对话框：识别结果、图片信息、批量处理、重复图。

这些对话框都由主窗口或快捷看图窗口按需弹出，不占主界面常驻空间。
"""
from __future__ import annotations

import csv
import subprocess
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QSlider, QSpinBox, QSplitter, QTabWidget,
                               QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout,
                               QWidget)

from . import formats, library
from .aio import run_async
from .config import APP_NAME, settings
from .frameless import FramelessDialog, TitleStrip


class ExifDialog(FramelessDialog):
    def __init__(self, path: Path, info: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} · 信息 — {path.name}")
        self.resize(560, 680)
        self.body_layout.addWidget(TitleStrip(self, f"图片信息 — {path.name}"))
        root = self.body_layout
        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(["项目", "值"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        rows = [("文件", path.name), ("路径", str(path))]
        try:
            st = path.stat()
            rows += [("大小", library.human_size(st.st_size)),
                     ("修改时间", datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"))]
        except Exception:
            pass
        rows += list(info.items())
        for k, v in rows:
            r = table.rowCount()
            table.insertRow(r)
            table.setItem(r, 0, QTableWidgetItem(str(k)))
            table.setItem(r, 1, QTableWidgetItem(str(v)))
        root.addWidget(table)
        btn = QPushButton("关闭")
        btn.setObjectName("primary")
        btn.clicked.connect(self.accept)
        root.addWidget(btn, alignment=Qt.AlignmentFlag.AlignRight)


class BatchDialog(FramelessDialog):
    def __init__(self, files: list[Path], parent=None):
        super().__init__(parent)
        self.files = files
        self.setWindowTitle(f"{APP_NAME} · 批量处理（{len(files)} 个文件）")
        self.body_layout.addWidget(TitleStrip(self, f"批量处理 · {len(files)} 个文件"))
        self.resize(720, 600)
        root = self.body_layout

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_convert(), "格式转换")
        self.tabs.addTab(self._build_compress(), "压缩体积")
        self.tabs.addTab(self._build_resize(), "调整尺寸")
        self.tabs.addTab(self._build_rename(), "批量改名")
        root.addWidget(self.tabs, 1)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(150)
        root.addWidget(self.log)

        bar = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        bar.addWidget(self.progress, 1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        bar.addWidget(close)
        root.addLayout(bar)

    # ---------- 各功能页 ----------
    def _out_row(self, layout: QFormLayout):
        row = QHBoxLayout()
        self.out_dir = QLineEdit(str(Path(settings.save_dir) / "批量输出"))
        btn = QPushButton("选择…")
        btn.clicked.connect(self._pick_out)
        row.addWidget(self.out_dir, 1)
        row.addWidget(btn)
        w = QWidget()
        w.setLayout(row)
        layout.addRow("输出目录", w)

    def _pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self.out_dir.text())
        if d:
            self.out_dir.setText(d)

    def _build_convert(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.conv_fmt = QComboBox()
        self.conv_fmt.addItems(["png", "jpg", "webp", "bmp", "tiff"])
        self.conv_q = QSpinBox()
        self.conv_q.setRange(50, 100)
        self.conv_q.setValue(92)
        form.addRow("目标格式", self.conv_fmt)
        form.addRow("质量", self.conv_q)
        self._out_row(form)
        btn = QPushButton("开始转换")
        btn.setObjectName("primary")
        btn.clicked.connect(self._do_convert)
        form.addRow(btn)
        return w

    def _build_compress(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.cmp_kb = QSpinBox()
        self.cmp_kb.setRange(30, 20000)
        self.cmp_kb.setValue(300)
        self.cmp_kb.setSuffix(" KB")
        form.addRow("目标体积（每张）", self.cmp_kb)
        self._out_row(form)
        btn = QPushButton("开始压缩")
        btn.setObjectName("primary")
        btn.clicked.connect(self._do_compress)
        form.addRow(btn)
        return w

    def _build_resize(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.rs_side = QSpinBox()
        self.rs_side.setRange(64, 20000)
        self.rs_side.setValue(1920)
        self.rs_keep = QCheckBox("保持比例")
        self.rs_keep.setChecked(True)
        form.addRow("长边像素", self.rs_side)
        form.addRow("", self.rs_keep)
        self._out_row(form)
        btn = QPushButton("开始缩放")
        btn.setObjectName("primary")
        btn.clicked.connect(self._do_resize)
        form.addRow(btn)
        return w

    def _build_rename(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.rn_pattern = QComboBox()
        self.rn_pattern.setEditable(True)
        self.rn_pattern.addItems(["{name}_{nnn}", "{date}_{nnn}", "{parent}_{nnn}",
                                  "IMG_{nnn}"])
        self.rn_start = QSpinBox()
        self.rn_start.setRange(1, 99999)
        form.addRow("命名规则", self.rn_pattern)
        form.addRow("起始序号", self.rn_start)
        tip = QLabel("可用占位符：{name} 原名 · {n}/{nnn} 序号 · {date} 修改日期 · "
                     "{ext} 扩展名 · {parent} 上级目录")
        tip.setObjectName("settingHint")
        tip.setWordWrap(True)
        form.addRow(tip)
        btn = QPushButton("预览改名计划")
        btn.clicked.connect(self._preview_rename)
        form.addRow(btn)
        self.btn_rename = QPushButton("确认执行改名")
        self.btn_rename.setObjectName("primary")
        self.btn_rename.setEnabled(False)
        self.btn_rename.clicked.connect(self._do_rename)
        form.addRow(self.btn_rename)
        return w

    # ---------- 执行 ----------
    def _start(self, label: str):
        self.progress.setVisible(True)
        self.progress.setRange(0, len(self.files))
        self.progress.setValue(0)
        self.log.append(f"— {label} —")

    def _prog(self, i, total, name):
        self.progress.setMaximum(total)
        self.progress.setValue(i)

    def _finish(self, res: library.BatchResult, out_dir: str):
        self.progress.setVisible(False)
        self.log.append(f"成功 {res.ok} 个，失败 {len(res.failed)} 个 → {out_dir}")
        for name, err in res.failed[:10]:
            self.log.append(f"  ✗ {Path(name).name}: {err[:120]}")

    def _do_convert(self):
        out = Path(self.out_dir.text())
        fmt, q = self.conv_fmt.currentText(), self.conv_q.value()
        self._start(f"转换 {len(self.files)} 个文件为 {fmt.upper()}")
        run_async(library.batch_convert, lambda r: self._finish(r, str(out)),
                  self._err, self._prog, self.files, out, fmt, q, with_progress=True)

    def _do_compress(self):
        out = Path(self.out_dir.text())
        kb = self.cmp_kb.value()
        self._start(f"压缩到每张 {kb}KB")
        run_async(library.batch_compress, lambda r: self._finish(r, str(out)),
                  self._err, self._prog, self.files, out, kb, with_progress=True)

    def _do_resize(self):
        out = Path(self.out_dir.text())
        side = self.rs_side.value()
        keep = self.rs_keep.isChecked()
        self._start(f"长边缩放到 {side}px")
        run_async(library.batch_resize, lambda r: self._finish(r, str(out)),
                  self._err, self._prog, self.files, out, side, None, None, keep,
                  with_progress=True)

    def _preview_rename(self):
        plan = library.batch_rename(self.files, self.rn_pattern.currentText(),
                                    self.rn_start.value(), dry_run=True)
        self.log.append(f"— 改名预览：共 {len(plan)} 个将变更 —")
        for src, dst in plan[:40]:
            self.log.append(f"  {src.name}  →  {dst.name}")
        if len(plan) > 40:
            self.log.append(f"  … 其余 {len(plan) - 40} 个省略")
        self.btn_rename.setEnabled(bool(plan))

    def _do_rename(self):
        ret = QMessageBox.question(
            self, "确认改名",
            "改名会直接修改文件名，无法自动撤销。\n建议先确认预览清单无误。\n\n确定执行？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        plan = library.batch_rename(self.files, self.rn_pattern.currentText(),
                                    self.rn_start.value(), dry_run=False)
        self.log.append(f"已改名 {len(plan)} 个文件")
        self.btn_rename.setEnabled(False)

    def _err(self, msg: str):
        self.progress.setVisible(False)
        self.log.append(f"出错：{msg}")


# --------------------------------------------------------------------------- 重复图

class DuplicateDialog(FramelessDialog):
    """只做识别与导出清单，绝不自动删除——删文件是不可逆操作，交给人决定。"""

    def __init__(self, files: list[Path], parent=None):
        super().__init__(parent)
        self.files = files
        self.groups: list[list[Path]] = []
        self.setWindowTitle(f"{APP_NAME} · 查找重复图片")
        self.body_layout.addWidget(TitleStrip(self, "查找重复图片"))
        self.resize(780, 660)
        root = self.body_layout

        top = QHBoxLayout()
        self.threshold = QSlider(Qt.Orientation.Horizontal)
        self.threshold.setRange(0, 16)
        self.threshold.setValue(6)
        self.th_label = QLabel("相似阈值 6（越小越严格）")
        self.threshold.valueChanged.connect(
            lambda v: self.th_label.setText(f"相似阈值 {v}（越小越严格）"))
        self.btn_scan = QPushButton("开始扫描")
        self.btn_scan.setObjectName("primary")
        self.btn_scan.clicked.connect(self.scan)
        top.addWidget(self.th_label)
        top.addWidget(self.threshold, 1)
        top.addWidget(self.btn_scan)
        root.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["组", "文件", "大小"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        note = QLabel("说明：本功能只列出相似分组，不会删除或移动任何文件。"
                      "可导出 CSV 清单，自行决定保留哪张。")
        note.setObjectName("settingHint")
        note.setWordWrap(True)
        root.addWidget(note)

        bar = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("settingHint")
        bar.addWidget(self.status, 1)
        exp = QPushButton("导出 CSV 清单")
        exp.clicked.connect(self.export_csv)
        loc = QPushButton("在资源管理器显示")
        loc.clicked.connect(self.reveal)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        bar.addWidget(exp)
        bar.addWidget(loc)
        bar.addWidget(close)
        root.addLayout(bar)

    def scan(self):
        self.btn_scan.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, len(self.files))
        th = self.threshold.value()

        def prog(i, total, name):
            self.progress.setMaximum(total)
            self.progress.setValue(i)

        def done(groups):
            self.groups = groups
            self.progress.setVisible(False)
            self.btn_scan.setEnabled(True)
            self.table.setRowCount(0)
            for gi, group in enumerate(groups, 1):
                for f in group:
                    r = self.table.rowCount()
                    self.table.insertRow(r)
                    self.table.setItem(r, 0, QTableWidgetItem(str(gi)))
                    self.table.setItem(r, 1, QTableWidgetItem(str(f)))
                    try:
                        self.table.setItem(r, 2, QTableWidgetItem(
                            library.human_size(f.stat().st_size)))
                    except Exception:
                        pass
            self.status.setText(f"发现 {len(groups)} 组相似图片，"
                                f"涉及 {sum(len(g) for g in groups)} 个文件")

        def err(msg):
            self.progress.setVisible(False)
            self.btn_scan.setEnabled(True)
            QMessageBox.warning(self, "扫描失败", msg)

        run_async(library.find_duplicates, done, err, prog,
                  self.files, th, with_progress=True)

    def export_csv(self):
        if not self.groups:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出清单", str(Path(settings.save_dir) / "重复图片清单.csv"),
            "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["组", "文件路径", "大小(字节)", "宽度", "高度"])
            for gi, group in enumerate(self.groups, 1):
                for f in group:
                    try:
                        im = formats.load(f, max_side=64).image
                        wh = (im.width(), im.height())
                    except Exception:
                        wh = ("", "")
                    w.writerow([gi, str(f), f.stat().st_size, *wh])
        self.status.setText(f"已导出到 {path}")

    def reveal(self):
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 1)
        if item:
            subprocess.Popen(["explorer", "/select,", str(Path(item.text()))])


# --------------------------------------------------------------------------- 翻译页
