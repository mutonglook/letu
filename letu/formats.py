"""乐图 LeTu — 统一格式引擎。

「支持所有格式」在工程上不是一句承诺，而是一张分层能力表：

    Tier A 原生        本进程内直接解码（Pillow / pillow-heif / rawpy / psd-tools /
                       ezdxf / PyMuPDF / QtSvg）
    Tier B 转换器      借用本机已安装的行业转换器（ODA File Converter、LibreDWG、
                       Ghostscript、UniConvertor）先转成中间格式再解码
    Tier C 降级        只能取到嵌入的预览图/首页，画质受限，但不会打不开
    Tier D 不支持      明确报错并给出"装什么能解决"的指引，绝不静默失败

任何 loader 抛异常都会被上层捕获并继续尝试下一个，因此新增格式只需要往
_LOADERS 里加一行，不用改调用方。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QImageReader, QPainter

TIER_A, TIER_B, TIER_C, TIER_D = "原生", "转换器", "降级", "不支持"


@dataclass
class Loaded:
    """一次加载的结果。pages 为多页/多帧图像（PDF、GIF、TIFF、DXF 多图幅）。"""
    pages: list[QImage]
    format: str
    engine: str
    tier: str = TIER_A
    info: dict = field(default_factory=dict)
    note: str = ""
    vector: str | None = None   # 'svg' 时可用 render_vector 重新栅格化

    @property
    def image(self) -> QImage:
        return self.pages[0] if self.pages else QImage()

    @property
    def page_count(self) -> int:
        return len(self.pages)


# --------------------------------------------------------------------------- 工具
def pil_to_qimage(im) -> QImage:
    from PIL import Image
    if im.mode not in ("RGBA", "RGB"):
        im = im.convert("RGBA")
    if im.mode == "RGB":
        data = im.tobytes("raw", "RGB")
        qimg = QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888)
    else:
        data = im.tobytes("raw", "RGBA")
        qimg = QImage(data, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()


def ndarray_to_qimage(arr) -> QImage:
    import numpy as np
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=-1)
    if arr.shape[2] == 4:
        arr = np.ascontiguousarray(arr[:, :, :3])
    h, w, _ = arr.shape
    return QImage(arr.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


def _fit_scale(img: QImage, max_side: int | None) -> QImage:
    if not max_side:
        return img
    if max(img.width(), img.height()) <= max_side:
        return img
    return img.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


def _which(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


# --------------------------------------------------------------------------- 外部工具探测
ODA_PATTERNS = [
    r"C:\Program Files\ODA\*\ODAFileConverter.exe",
    r"C:\Program Files (x86)\ODA\*\ODAFileConverter.exe",
]
GS_PATTERNS = [
    r"C:\Program Files\gs\*\bin\gswin64c.exe",
    r"C:\Program Files (x86)\gs\*\bin\gswin64c.exe",
]


def _glob_first(patterns) -> str | None:
    import glob
    for pat in patterns:
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            return hits[0]
    return None


def find_oda() -> str | None:
    from .config import settings
    if settings.external.get("oda_converter") and Path(settings.external["oda_converter"]).exists():
        return settings.external["oda_converter"]
    return _glob_first(ODA_PATTERNS) or _which("ODAFileConverter.exe", "ODAFileConverter")


def find_libredwg() -> str | None:
    from .config import settings
    if settings.external.get("libredwg") and Path(settings.external["libredwg"]).exists():
        return settings.external["libredwg"]
    return _which("dwg2dxf", "dwg2dxf.exe")


def find_ghostscript() -> str | None:
    from .config import settings
    if settings.external.get("ghostscript") and Path(settings.external["ghostscript"]).exists():
        return settings.external["ghostscript"]
    return _glob_first(GS_PATTERNS) or _which("gswin64c", "gswin64c.exe", "gs")


def find_uniconvertor() -> str | None:
    from .config import settings
    if settings.external.get("uniconvertor") and Path(settings.external["uniconvertor"]).exists():
        return settings.external["uniconvertor"]
    return _which("uniconvertor", "uniconvertor.exe")


# --------------------------------------------------------------------------- Tier A: 位图
RASTER_EXTS = {
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".apng", ".gif", ".bmp", ".dib", ".webp",
    ".tif", ".tiff", ".ico", ".cur", ".tga", ".pcx", ".ppm", ".pgm", ".pbm", ".pnm",
    ".dds", ".jp2", ".j2k", ".jpx", ".xbm", ".xpm", ".sgi", ".rgb", ".rgba", ".bw",
    ".exr", ".hdr", ".pbm", ".palm", ".mpo", ".wdp", ".hdp", ".jxr",
}


def _load_raster(path: Path, max_side: int | None) -> Loaded:
    from PIL import Image, ImageOps, ImageSequence
    im = Image.open(path)
    frames: list[QImage] = []
    try:
        for i, frame in enumerate(ImageSequence.Iterator(im)):
            if i >= 200:            # 防止异常文件把内存吃干
                break
            f = frame.copy()
            try:
                f = ImageOps.exif_transpose(f)
            except Exception:
                pass
            frames.append(_fit_scale(pil_to_qimage(f), max_side))
    except Exception:
        frames = []
    if not frames:
        frames = [_fit_scale(pil_to_qimage(im), max_side)]

    info = {
        "尺寸": f"{im.width} × {im.height}",
        "颜色模式": im.mode,
        "帧/页": len(frames),
    }
    try:
        info["位深"] = str(im.info.get("bits", "")) or "-"
        if im.info.get("dpi"):
            info["DPI"] = str(tuple(round(d) for d in im.info["dpi"]))
    except Exception:
        pass
    engine = "Pillow"
    return Loaded(frames, im.format or path.suffix.lstrip(".").upper(), engine, TIER_A, info)


def _load_heic(path: Path, max_side: int | None) -> Loaded:
    import pillow_heif
    pillow_heif.register_heif_opener()
    res = _load_raster(path, max_side)
    res.engine = "pillow-heif"
    return res


def _load_raw(path: Path, max_side: int | None) -> Loaded:
    import numpy as np
    import rawpy
    with rawpy.imread(str(path)) as raw:
        rgb = raw.postprocess(use_camera_wb=True, half_size=max_side is not None,
                              no_auto_bright=False, output_bps=8)
    img = ndarray_to_qimage(np.ascontiguousarray(rgb))
    img = _fit_scale(img, max_side)
    h, w = rgb.shape[:2]
    info = {"尺寸": f"{w} × {h}", "解码": "RAW 线性化 + 相机白平衡", "位深": "8bit(显示)"}
    return Loaded([img], path.suffix.lstrip(".").upper(), "rawpy", TIER_A, info)


def _load_cv2(path: Path, max_side: int | None) -> Loaded:
    """EXR/HDR/JXR 等 Pillow 覆盖不到的格式，用 OpenCV 兜底。"""
    import cv2
    import numpy as np
    flags = cv2.IMREAD_ANYDEPTH | cv2.IMREAD_COLOR
    mat = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), flags)
    if mat is None:
        raise RuntimeError("OpenCV 无法解码")
    if mat.dtype != np.uint8:
        mat = cv2.normalize(mat, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    mat = cv2.cvtColor(mat, cv2.COLOR_BGR2RGB)
    img = _fit_scale(ndarray_to_qimage(mat), max_side)
    h, w = mat.shape[:2]
    return Loaded([img], path.suffix.lstrip(".").upper(), "OpenCV", TIER_A,
                  {"尺寸": f"{w} × {h}"})


# --------------------------------------------------------------------------- Tier A: PS
def _load_psd(path: Path, max_side: int | None) -> Loaded:
    from psd_tools import PSDImage
    psd = PSDImage.open(str(path))
    comp = psd.composite()
    if comp is None:
        raise RuntimeError("PSD 没有可合成图层")
    img = _fit_scale(pil_to_qimage(comp), max_side)
    layers = [ly.name for ly in psd.descendants() if getattr(ly, "name", None)]
    info = {
        "尺寸": f"{psd.width} × {psd.height}",
        "颜色模式": str(psd.color_mode).split(".")[-1],
        "图层数": len(layers),
        "图层": "、".join(layers[:12]) + ("…" if len(layers) > 12 else ""),
    }
    note = "" if psd.has_preview() else "该 PSD 未内嵌预览，已按图层实时合成"
    return Loaded([img], "PSD", "psd-tools", TIER_A, info, note)


# --------------------------------------------------------------------------- Tier A: 矢量 / 版式
def _load_svg(path: Path, max_side: int | None) -> Loaded:
    from PySide6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        raise RuntimeError("SVG 解析失败")
    size = renderer.defaultSize()
    side = max_side or 2000
    if size.isEmpty():
        size = QSize(1000, 1000)
    scale = side / max(size.width(), size.height())
    w, h = max(1, int(size.width() * scale)), max(1, int(size.height() * scale))
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(p)
    p.end()
    return Loaded([img], "SVG", "QtSvg", TIER_A,
                  {"矢量尺寸": f"{size.width()} × {size.height()}", "当前栅格": f"{w} × {h}"},
                  vector="svg")


def _render_vector(path: Path, side: int) -> QImage:
    return _load_svg(path, side).image


def _load_pdf(path: Path, max_side: int | None) -> Loaded:
    try:
        import pymupdf as fitz
    except ImportError:      # 旧版 PyMuPDF 只有 fitz 这个名字
        import fitz
    doc = fitz.open(str(path))
    pages: list[QImage] = []
    dpi = 110
    if doc.page_count:
        r = doc[0].rect
        longest = max(r.width, r.height) / 72 * dpi
        if max_side and longest > max_side:
            dpi = max(48, int(dpi * max_side / longest))
    limit = 60
    for i in range(min(doc.page_count, limit)):
        pix = doc[i].get_pixmap(dpi=dpi, alpha=False)
        fmt = QImage.Format.Format_RGB888
        pages.append(QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy())
    info = {"页数": doc.page_count, "渲染 DPI": dpi}
    meta = doc.metadata or {}
    if meta.get("title"):
        info["标题"] = meta["title"]
    total = doc.page_count
    doc.close()
    return Loaded(pages, "PDF", "PyMuPDF", TIER_A, info,
                  note="" if len(pages) == total else f"仅渲染前 {limit} 页")


def _load_dxf(path: Path, max_side: int | None) -> Loaded:
    import ezdxf
    import ezdxf.bbox
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration

    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    side = max_side or 2400
    dpi = int(max(96, min(300, side // 11)))
    pages: list[QImage] = []
    engine = "ezdxf + PyMuPDF"

    # 按图纸实际范围定纸张比例，避免 A3 横向硬套导致大片空白
    try:
        bbox = ezdxf.bbox.extents(list(msp), fast=True)
        w, h = float(bbox.size.x), float(bbox.size.y)
    except Exception:
        w, h = 420.0, 297.0
    if w <= 0 or h <= 0:
        w, h = 420.0, 297.0
    page_w = 420.0
    page_h = max(60.0, min(1200.0, page_w * h / w))

    # 文档信息必须在 close() 之前取，否则拿到的是 "document closed"
    info = {
        "DXF 版本": doc.dxfversion,
        "实体数": len(msp),
        "图层数": len(doc.layers),
        "单位": str(doc.header.get("$INSUNITS", "-")),
    }

    try:
        from ezdxf.addons.drawing.layout import Page
        from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend

        cfg = Configuration(background_policy=BackgroundPolicy.WHITE)
        backend = PyMuPdfBackend()
        Frontend(RenderContext(doc), backend, config=cfg).draw_layout(msp, finalize=True)
        png = backend.get_pixmap_bytes(Page(page_w, page_h), fmt="png", dpi=dpi, alpha=False)
        img = QImage.fromData(png, "PNG")
        if img.isNull():
            raise RuntimeError("CAD 渲染结果为空")
        pages.append(_fit_scale(img, max_side))
    except Exception as primary_exc:
        # 退路：matplotlib 渲染器（如果用户环境装了 matplotlib）
        try:
            from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            fig = plt.figure(figsize=(14, 14 * h / w), dpi=dpi)
            ax = fig.add_axes([0, 0, 1, 1])
            ax.set_axis_off()
            Frontend(RenderContext(doc), MatplotlibBackend(ax),
                     config=Configuration(background_policy=BackgroundPolicy.WHITE)
                     ).draw_layout(msp, finalize=True)
            fig.canvas.draw()
            buf = fig.canvas.rgba_buffer if hasattr(fig.canvas, "rgba_buffer") else fig.canvas.buffer_rgba()
            cw, ch = fig.canvas.get_width_height()
            img = QImage(bytes(buf), cw, ch, QImage.Format.Format_RGBA8888).copy()
            pages.append(_fit_scale(img, side))
            plt.close(fig)
            engine = "ezdxf + matplotlib"
        except Exception as fallback_exc:
            raise RuntimeError(
                f"CAD 渲染失败：{primary_exc}（备用渲染器也不可用：{fallback_exc}）"
            ) from primary_exc

    note = "CAD 图纸按模型空间全图渲染，尺寸标注/颜色按图层设置还原"
    return Loaded(pages, "DXF", engine, TIER_A, info, note)


def _load_dwg(path: Path, max_side: int | None) -> Loaded:
    tmp = Path(tempfile.mkdtemp(prefix="letu_dwg_"))
    try:
        dwg2dxf = find_libredwg()
        if dwg2dxf:
            subprocess.run([dwg2dxf, "-y", "-o", str(tmp / "out.dxf"), str(path)],
                           check=True, capture_output=True, timeout=120)
            res = _load_dxf(tmp / "out.dxf", max_side)
            res.format, res.engine = "DWG", "LibreDWG → ezdxf"
            res.note = "DWG 经 LibreDWG 转换为 DXF 后渲染"
            return res

        oda = find_oda()
        if oda:
            in_dir, out_dir = tmp / "in", tmp / "out"
            in_dir.mkdir(exist_ok=True)
            out_dir.mkdir(exist_ok=True)
            shutil.copy2(path, in_dir / path.name)
            # ODAFileConverter <in> <out> <ver> <type> <recurse> <audit> [filter]
            subprocess.run([oda, str(in_dir), str(out_dir), "ACAD2018", "DXF", "0", "1", "*.DWG"],
                           check=True, capture_output=True, timeout=180)
            dxfs = list(out_dir.glob("*.dxf"))
            if not dxfs:
                raise RuntimeError("ODA 转换未产出 DXF")
            res = _load_dxf(dxfs[0], max_side)
            res.format, res.engine = "DWG", "ODA File Converter → ezdxf"
            res.note = "DWG 经 ODA File Converter 转换为 DXF 后渲染"
            return res

        raise RuntimeError(
            "本机未安装 DWG 转换器。任选其一即可打开 DWG：\n"
            "  · ODA File Converter（免费，Autodesk 官方格式转换器）\n"
            "  · LibreDWG 的 dwg2dxf.exe\n"
            "安装后到「设置 → 外部转换器」指定路径即可。"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _gstiff(path: Path, ext: str, max_side: int | None, dpi: int = 150):
    gs = find_ghostscript()
    if not gs:
        raise RuntimeError(
            f"打开 {ext} 需要 Ghostscript。请安装 Ghostscript（免费）后重试，"
            "或到「设置 → 外部转换器」指定 gswin64c.exe 路径。"
        )
    tmp = Path(tempfile.mkdtemp(prefix="letu_gs_"))
    try:
        out = tmp / "page.png"
        cmd = [gs, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", "-sDEVICE=pngalpha",
               f"-r{dpi}", "-dEPSCrop" if ext in (".eps", ".epsf", ".ps") else "-dUseCropBox",
               f"-sOutputFile={out}", str(path)]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        if not out.exists():
            raise RuntimeError("Ghostscript 未产出图像")
        qimg = QImage(str(out))
        return [_fit_scale(qimg, max_side)], gs
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _load_ai(path: Path, max_side: int | None) -> Loaded:
    # 绝大多数 .ai 同时是 PDF 兼容文件，先按 PDF 走，画质最好
    try:
        res = _load_pdf(path, max_side)
        if res.pages:
            res.format, res.engine = "AI", "PyMuPDF（PDF 兼容层）"
            res.note = "AI 按 PDF 兼容层渲染；若显示空白说明该文件未保留 PDF 兼容数据"
            return res
    except Exception:
        pass
    pages, _ = _gstiff(path, ".ai", max_side, dpi=200)
    return Loaded(pages, "AI", "Ghostscript", TIER_B,
                  {"提示": "按 PostScript 解释渲染"})


def _load_eps(path: Path, max_side: int | None) -> Loaded:
    pages, _ = _gstiff(path, path.suffix.lower(), max_side, dpi=200)
    return Loaded(pages, "EPS/PS", "Ghostscript", TIER_B, {})


def _load_cdr(path: Path, max_side: int | None) -> Loaded:
    try:
        res = _load_pdf(path, max_side)
        if res.pages:
            res.format, res.engine = "CDR", "PyMuPDF（PDF 兼容层）"
            return res
    except Exception:
        pass
    uc = find_uniconvertor()
    if not uc:
        raise RuntimeError(
            "打开 CDR 需要以下任一条件：\n"
            "  · CorelDRAW 导出时勾选「包含 PDF 兼容数据」\n"
            "  · 安装 UniConvertor / LibreOffice Draw 后到「设置」指定路径"
        )
    tmp = Path(tempfile.mkdtemp(prefix="letu_cdr_"))
    try:
        subprocess.run([uc, str(path), str(tmp / "out.svg")], check=True,
                       capture_output=True, timeout=120)
        res = _load_svg(tmp / "out.svg", max_side)
        res.format, res.engine = "CDR", "UniConvertor → SVG"
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _load_emf(path: Path, max_side: int | None) -> Loaded:
    # Qt 的 Windows 平台插件可直接渲染 EMF/WMF
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        raise RuntimeError("EMF/WMF 渲染失败（Qt 平台插件不支持该图元）")
    return Loaded([_fit_scale(img, max_side)], path.suffix.lstrip(".").upper(),
                  "Qt (GDI)", TIER_A, {"尺寸": f"{img.width()} × {img.height()}"})


def _load_office_thumb(path: Path, max_side: int | None) -> Loaded:
    """Office/压缩包类：抽出内嵌缩略图，属于 Tier C 降级。"""
    from PIL import Image
    if path.suffix.lower() in (".docx", ".pptx", ".xlsx"):
        import zipfile
        with zipfile.ZipFile(path) as z:
            for name in ("docProps/thumbnail.jpeg", "docProps/thumbnail.png",
                         "docProps/thumbnail.wmf"):
                if name in z.namelist():
                    data = z.read(name)
                    thumb_dir = Path(tempfile.mkdtemp(prefix="letu_th_"))
                    tmp = thumb_dir / Path(name).name
                    try:
                        tmp.write_bytes(data)
                        if tmp.suffix == ".wmf":
                            res = _load_emf(tmp, max_side)
                        else:
                            res = _load_raster(tmp, max_side)
                    finally:
                        shutil.rmtree(thumb_dir, ignore_errors=True)
                    res.tier, res.engine = TIER_C, "内嵌缩略图"
                    res.note = "仅显示文档内嵌缩略图；需要全文请用 WPS/Office 打开"
                    return res
    raise RuntimeError("该文件没有内嵌缩略图，无法预览")


# --------------------------------------------------------------------------- 注册表
_LOADERS: list[tuple[set[str], callable, str, str]] = [
    (RASTER_EXTS, _load_raster, "位图", TIER_A),
    ({".heic", ".heif", ".hif"}, _load_heic, "HEIC/HEIF", TIER_A),
    ({".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".rw2", ".orf", ".pef", ".srw",
      ".raw", ".3fr", ".erf", ".kdc", ".mrw", ".nrw", ".sr2", ".x3f"}, _load_raw, "相机 RAW", TIER_A),
    ({".psd", ".psb"}, _load_psd, "Photoshop", TIER_A),
    ({".svg", ".svgz"}, _load_svg, "SVG 矢量", TIER_A),
    ({".pdf"}, _load_pdf, "PDF", TIER_A),
    ({".dxf"}, _load_dxf, "CAD DXF", TIER_A),
    ({".dwg", ".dwt"}, _load_dwg, "CAD DWG", TIER_B),
    ({".ai"}, _load_ai, "Illustrator", TIER_B),
    ({".eps", ".epsf", ".ps"}, _load_eps, "EPS/PS", TIER_B),
    ({".cdr", ".cmx"}, _load_cdr, "CorelDRAW", TIER_B),
    ({".emf", ".wmf"}, _load_emf, "Windows 图元", TIER_A),
    ({".exr", ".hdr", ".jxr", ".wdp"}, _load_cv2, "HDR/EXR", TIER_A),
    ({".docx", ".pptx", ".xlsx"}, _load_office_thumb, "Office 缩略图", TIER_C),
]

_ALL_EXTS: set[str] = set()
for exts, *_ in _LOADERS:
    _ALL_EXTS |= exts

# 文件对话框过滤
IMAGE_FILTER = (
    "乐图支持的图片 ("
    + " ".join(f"*{e}" for e in sorted(_ALL_EXTS))
    + ");;所有文件 (*.*)"
)
QUICK_FILTER = (
    "常用图片 (*.jpg *.jpeg *.png *.gif *.webp *.bmp *.tif *.tiff *.heic *.svg);;"
    "设计/CAD (*.psd *.psb *.ai *.eps *.dxf *.dwg *.cdr *.pdf *.svg);;"
    "相机 RAW (*.cr2 *.cr3 *.nef *.arw *.dng *.raf *.rw2 *.orf);;"
    "所有支持格式 (" + " ".join(f"*{e}" for e in sorted(_ALL_EXTS)) + ");;"
    "所有文件 (*.*)"
)

FALLBACK_ICON = {"png", "jpg", "jpeg", "bmp", "gif", "webp", "ico", "tif", "tiff"}


def supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in _ALL_EXTS


_SLOW_EXTS = {".dxf", ".dwg", ".dwt", ".ai", ".eps", ".epsf", ".ps", ".cdr", ".cmx",
              ".docx", ".pptx", ".xlsx", ".svg", ".svgz", ".emf", ".wmf"}


def quick_size(path: str | Path) -> tuple[int, int] | None:
    """只读文件头拿宽高，不整图解码。

    建图库索引时目录里可能有几千个文件，逐个 formats.load() 会把界面卡死
    （PSD/CAD 全解码一次几百毫秒）。拿不到尺寸也不影响索引，只是少一列信息。
    """
    p = Path(path)
    ext = p.suffix.lower()
    if ext in _SLOW_EXTS:
        return None
    try:
        if ext == ".pdf":
            import pymupdf
            with pymupdf.open(str(p)) as doc:
                r = doc[0].rect
                return int(r.width), int(r.height)
        from PIL import Image
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        with Image.open(p) as im:
            return im.size
    except Exception:
        return None


def load(path: str | Path, max_side: int | None = 4096) -> Loaded:
    """统一入口。按注册表匹配扩展名，失败则逐个降级尝试，最终抛出可读错误。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"文件不存在：{p}")
    ext = p.suffix.lower()
    errors: list[str] = []

    handlers = [(fn, label) for exts, fn, label, _ in _LOADERS if ext in exts]
    if not handlers:
        # 未知扩展名：先按文件头嗅探，再试位图与 PDF
        handlers = [(_load_raster, "位图"), (_load_pdf, "PDF")]

    for fn, label in handlers:
        try:
            res = fn(p, max_side)
            if res.pages and not res.pages[0].isNull():
                return res
            errors.append(f"{label}: 解码结果为空")
        except Exception as exc:  # noqa: BLE001 —— 逐个降级是设计意图
            errors.append(f"{label}: {exc}")

    raise RuntimeError(
        f"无法打开「{p.name}」\n\n" + "\n".join(errors[:4])
    )


def read_exif(path: str | Path) -> dict:
    """读取拍摄参数与 GPS。相机厂商的字段名千奇百怪，这里做常见映射。"""
    from PIL import Image, ExifTags
    out: dict[str, str] = {}
    try:
        im = Image.open(path)
        exif = im.getexif()
        if not exif:
            return {"说明": "该图片不含 EXIF 信息"}
        for tag_id, value in exif.items():
            tag = ExifTags.TAGS.get(tag_id, str(tag_id))
            if tag in ("MakerNote", "UserComment", "XPComment"):
                continue
            if isinstance(value, bytes):
                try:
                    value = value.decode("utf-8", "ignore").strip("\x00")
                except Exception:
                    continue
            out[tag] = str(value)
        try:
            gps = exif.get_ifd(0x8825)
            if gps:
                def _dms(v):
                    d, m, s = (float(x) for x in v)
                    return d + m / 60 + s / 3600
                lat = _dms(gps.get(2)) * (-1 if gps.get(1) == "S" else 1)
                lon = _dms(gps.get(4)) * (-1 if gps.get(3) == "W" else 1)
                out["GPS"] = f"{lat:.6f}, {lon:.6f}"
        except Exception:
            pass
    except Exception as exc:
        return {"说明": f"读取 EXIF 失败：{exc}"}
    return out


def gif_frames(path: str | Path, max_side: int | None = 2048) -> list[QImage]:
    from PIL import Image, ImageSequence
    frames: list[QImage] = []
    with Image.open(path) as im:
        for frame in ImageSequence.Iterator(im):
            frames.append(_fit_scale(pil_to_qimage(frame.copy()), max_side))
            if len(frames) >= 500:
                break
    return frames


def format_matrix() -> list[tuple[str, str, str, str]]:
    """给 UI 的格式能力表：(类别, 扩展名, 层级, 依赖/说明)。"""
    rows = []
    for exts, _fn, label, tier in _LOADERS:
        names = " ".join(sorted(e.lstrip(".").upper() for e in exts))
        dep = {
            "CAD DWG": "需 ODA File Converter 或 LibreDWG",
            "Illustrator": "PDF 兼容层优先，缺失时需 Ghostscript",
            "EPS/PS": "需 Ghostscript",
            "CorelDRAW": "需 PDF 兼容数据或 UniConvertor",
            "相机 RAW": "rawpy/libraw",
            "HDR/EXR": "OpenCV",
            "Office 缩略图": "仅内嵌预览图",
        }.get(label, "内置")
        rows.append((label, names, tier, dep))
    return rows


def capability_report() -> dict:
    """运行期真实可用性（不是理论上支持），用于设置页自检。"""
    def probe(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except Exception:
            return False

    return {
        "Pillow": probe("PIL"),
        "HEIC": probe("pillow_heif"),
        "RAW": probe("rawpy"),
        "PSD": probe("psd_tools"),
        "DXF": probe("ezdxf"),
        "PDF/矢量": probe("fitz"),
        "OpenCV": probe("cv2"),
        "OCR": probe("rapidocr_onnxruntime") or probe("rapidocr"),
        "DWG 转换器": bool(find_oda() or find_libredwg()),
        "Ghostscript": bool(find_ghostscript()),
        "UniConvertor": bool(find_uniconvertor()),
    }
