"""乐图 LeTu — OCR 引擎适配层。

优先 RapidOCR（ONNX Runtime，离线、中英混排效果好、无需另装程序）；
没装则退 Tesseract；都没有就给出明确的安装指引而不是静默失败。
所有引擎统一返回 OCRBlock（文本 + 四点多边形 + 置信度），
坐标是原图像素坐标，翻译覆盖层直接按它定位。
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

# 进模型前的尺寸门限（见 RapidOCREngine._prepare）
_MAX_SIDE = 2200
_MIN_SIDE = 40

_WARM_LOCK = threading.Lock()
_WARMED = False

_LANG_HINT = {
    "ch": ["chinese_cht", "english"],
    "en": ["english"],
    "ja": ["japan"],
    "ko": ["korean"],
    "ru": ["ru"],
    "de": ["german"],
}


@dataclass
class OCRBlock:
    text: str
    box: list[tuple[float, float]]
    score: float = 0.0

    @property
    def rect(self) -> tuple[float, float, float, float]:
        xs = [p[0] for p in self.box]
        ys = [p[1] for p in self.box]
        return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)

    @property
    def center_y(self) -> float:
        return self.rect[1] + self.rect[3] / 2


def qimage_to_numpy(img: QImage, bgr: bool = True):
    """QImage → numpy BGR 数组（引擎输入）。

    早先先转 Format_RGB888 再翻转通道：RGB888 的转换本身是逐像素重排，
    1600×900 就要 13ms，白白占掉总耗时的两三个百分点。换成 RGB32 后，
    小端机器上的内存顺序正好是 B,G,R,A，切片即得 BGR，几乎零成本。
    """
    import numpy as np
    if img.format() != QImage.Format.Format_RGB32:
        img = img.convertToFormat(QImage.Format.Format_RGB32)
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    # constBits() 是 memoryview，直接 frombuffer 可以零拷贝；
    # 之前写 bytes(...) 会先把整张图复制一遍（1600×900 就多花 3ms）
    arr = np.frombuffer(memoryview(img.constBits()), dtype=np.uint8)
    arr = arr[: h * bpl].reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
    # 引擎要求连续内存，且只要 BGR 三通道，这一刀 copy 省不掉
    return np.ascontiguousarray(arr[:, :, :3]) if bgr else \
        np.ascontiguousarray(arr[:, :, 2::-1])


class _Engine:
    name = "none"

    def available(self) -> bool:
        return False

    def run(self, img: QImage, lang: str = "ch") -> list[OCRBlock]:
        raise NotImplementedError


class RapidOCREngine(_Engine):
    name = "RapidOCR (离线)"

    def __init__(self):
        self._engine = None
        self._mode = ""
        self._cache: dict[tuple, list[OCRBlock]] = {}

    def available(self) -> bool:
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True
        except Exception:
            try:
                import rapidocr  # noqa: F401
                return True
            except Exception:
                return False

    def _ensure(self):
        if self._engine is not None:
            return
        with _WARM_LOCK:
            if self._engine is not None:
                return
            try:
                from rapidocr_onnxruntime import RapidOCR
                # 关掉方向分类：截图 / 看图里的文字基本不会倒置，
                # 而 cls 是**每一行**都要多跑一次推理，纯浪费。
                self._engine = RapidOCR(use_angle_cls=False)
                self._mode = "v1"
            except Exception as first_error:
                # v1 构造参数不被该版本接受时再退 v2；v2 未必装了，
                # 不能无条件 import（否则装了 v1 却报 ModuleNotFoundError）。
                try:
                    from rapidocr import RapidOCR
                    self._engine = RapidOCR()
                    self._mode = "v2"
                except Exception:
                    raise RuntimeError(
                        "OCR 引擎初始化失败：请安装 rapidocr-onnxruntime 或 rapidocr"
                    ) from first_error

    @staticmethod
    def _prepare(img: QImage) -> QImage:
        """进模型前的尺寸整形。

        太大：det 只会把短边缩到 736 再算，但原图越大，numpy 拷贝、透视裁剪
        这些"周边开销"越大，4K 截图缩一下能省一半时间且不影响精度。
        太小：十几像素高的小字，放大两倍识别率明显更高（插值比漏字便宜）。
        """
        w, h = img.width(), img.height()
        side = max(w, h)
        if side > _MAX_SIDE:
            k = _MAX_SIDE / side
            return img.scaled(max(1, int(w * k)), max(1, int(h * k)),
                              Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        if min(w, h) < _MIN_SIDE:
            return img.scaled(w * 2, h * 2,
                              Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        return img

    @staticmethod
    def _cache_key(img: QImage, lang: str) -> tuple | None:
        """同一张图重复识别（识别完再翻译、浮窗里来回切）直接命中缓存。"""
        try:
            # 只哈希前 4096 字节会撞车：宽图的首行都不止 4096 字节，
            # 标题栏 / 白边相同的两张图会错误命中旧结果。整块像素做摘要。
            digest = hashlib.blake2b(memoryview(img.constBits()),
                                     digest_size=16).hexdigest()
        except Exception:
            return None
        return (img.width(), img.height(), img.format(), lang, digest)

    def run(self, img: QImage, lang: str = "ch") -> list[OCRBlock]:
        self._ensure()
        key = self._cache_key(img, lang)
        if key is not None and key in self._cache:
            return list(self._cache[key])

        arr = qimage_to_numpy(self._prepare(img))
        blocks: list[OCRBlock] = []
        if self._mode == "v1":
            result, _elapse = self._engine(arr)
            for item in result or []:
                box, text, score = item[0], item[1], float(item[2])
                blocks.append(OCRBlock(str(text), [(float(p[0]), float(p[1])) for p in box], score))
        else:
            out = self._engine(arr)
            boxes = getattr(out, "boxes", None)
            txts = getattr(out, "txts", None)
            scores = getattr(out, "scores", None)
            if boxes is None:
                return []
            for i, box in enumerate(boxes):
                pts = [(float(p[0]), float(p[1])) for p in box]
                blocks.append(OCRBlock(
                    str(txts[i]) if txts is not None else "",
                    pts, float(scores[i]) if scores is not None else 0.0))
        if key is not None:
            if len(self._cache) > 24:
                self._cache.clear()
            self._cache[key] = list(blocks)
        return blocks


class TesseractEngine(_Engine):
    name = "Tesseract"

    def available(self) -> bool:
        try:
            import pytesseract  # noqa: F401
            import shutil
            return bool(shutil.which("tesseract"))
        except Exception:
            return False

    def run(self, img: QImage, lang: str = "ch") -> list[OCRBlock]:
        import pytesseract
        from PIL import Image
        buf = img.convertToFormat(QImage.Format.Format_RGB888)
        w, h = buf.width(), buf.height()
        pil = Image.frombytes("RGB", (w, h), bytes(buf.constBits()),
                              "raw", "RGB", buf.bytesPerLine(), 1)
        langmap = {"ch": "chi_sim+eng", "en": "eng", "ja": "jpn", "ko": "kor"}
        data = pytesseract.image_to_data(pil, lang=langmap.get(lang, "eng"),
                                        output_type=pytesseract.Output.DICT)
        blocks = []
        for i, text in enumerate(data["text"]):
            if not text.strip():
                continue
            x, y, ww, hh = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            conf = float(data["conf"][i] or 0) / 100.0
            blocks.append(OCRBlock(text, [(x, y), (x + ww, y), (x + ww, y + hh), (x, y + hh)], conf))
        return blocks


_ENGINES: list[_Engine] = [RapidOCREngine(), TesseractEngine()]


def available_engines() -> list[str]:
    return [e.name for e in _ENGINES if e.available()]


def get_engine(prefer: str = "auto") -> _Engine | None:
    if prefer and prefer != "auto":
        for e in _ENGINES:
            if prefer.lower() in e.name.lower() and e.available():
                return e
    for e in _ENGINES:
        if e.available():
            return e
    return None


def recognize(img: QImage, lang: str = "ch", prefer: str = "auto") -> list[OCRBlock]:
    eng = get_engine(prefer)
    if eng is None:
        raise RuntimeError(
            "未检测到可用的 OCR 引擎。\n\n"
            "推荐安装内置离线引擎（无需联网、无需额外程序）：\n"
            "    pip install rapidocr-onnxruntime\n"
            "或安装 Tesseract-OCR 并加入 PATH。"
        )
    blocks = eng.run(img, lang)
    return [b for b in blocks if b.text.strip()]


def warmup() -> bool:
    """预热引擎：后台线程调用，把"第一次识别"的模型加载成本提前付掉。

    实测首次调用要 4~5 秒（加载 det/rec 两个 onnx 会话 + 首次推理的算子准备），
    第二次开始只要推理时间。用户点"识别"时再付这笔钱，体验上就是"点了半天没反应"，
    所以程序启动后空闲时先跑一张小白图把它烫热。
    """
    global _WARMED
    if _WARMED:
        return True
    eng = get_engine()
    if eng is None:
        return False
    try:
        if isinstance(eng, RapidOCREngine):
            eng._ensure()
            # 探针图必须"真的有字、且行数够多"：全白图 det 出不了框，rec 会话
            # 就不会跑；只跑一两行也触发不了批处理路径。这两笔初始化成本
            # （实测 2 秒左右）会留到用户第一次识别时才付，看起来就是"卡住"。
            probe = QImage(1200, 760, QImage.Format.Format_RGB32)
            probe.fill(QColor("#ffffff"))
            from PySide6.QtGui import QFont, QPainter, QPen
            painter = QPainter(probe)
            painter.setPen(QPen(QColor("#111111")))
            painter.setFont(QFont("Microsoft YaHei", 20))
            for i in range(10):
                painter.drawText(28, 46 + i * 70,
                                 f"乐图预热带 {i + 1} · warm up the recognizer quickly")
            painter.end()
            eng.run(probe, "ch")
        _WARMED = True
    except Exception:
        pass
    return _WARMED


def blocks_to_text(blocks: list[OCRBlock], layout: bool = True) -> str:
    """按行聚合。同一行内按 x 排序，行间换行——比逐框换行可读得多。"""
    if not blocks:
        return ""
    if not layout:
        return "\n".join(b.text for b in blocks)
    rows: list[list[OCRBlock]] = []
    for b in sorted(blocks, key=lambda b: b.center_y):
        placed = False
        for row in rows:
            ref = row[0]
            h = max(ref.rect[3], b.rect[3], 1)
            if abs(ref.center_y - b.center_y) < h * 0.6:
                row.append(b)
                placed = True
                break
        if not placed:
            rows.append([b])
    lines = []
    for row in rows:
        row.sort(key=lambda b: b.rect[0])
        parts: list[str] = []
        prev: OCRBlock | None = None
        for b in row:
            if prev is not None:
                gap = b.rect[0] - (prev.rect[0] + prev.rect[2])
                if gap > max(4.0, prev.rect[3] * 0.35) and _needs_space(prev.text, b.text):
                    parts.append(" ")
            parts.append(b.text)
            prev = b
        lines.append("".join(parts))
    return "\n".join(lines)


def _needs_space(prev: str, cur: str) -> bool:
    if not prev or not cur:
        return False
    return not (re.search(r"[\u4e00-\u9fff]$", prev) or re.match(r"[\u4e00-\u9fff]", cur))


def translate_blocks(blocks: list[OCRBlock], translator, src: str, tgt: str
                     ) -> list[tuple[OCRBlock, str]]:
    """逐块翻译并保留布局信息，用于"原文上覆盖译文"。"""
    texts = [b.text for b in blocks]
    out = translator.translate_batch(texts, src, tgt)
    return list(zip(blocks, out))
