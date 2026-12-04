"""图片解码、EXIF、旋转/翻转状态与热图缓存（arch §2.4）。

线程模型（arch §1.3）：解码在 QThreadPool（max=4），结果用 Signal 回主线程。
token 机制：新请求让旧 token 失效，结果回来时校验，避免连按方向键串图。
"""

from __future__ import annotations

import io
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageCms, ImageOps
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from app import config, logging_setup, paths
from app.models import BridgeError, ExifInfo, ImageInfo, iso_utc
from app.service import ext_policy

log = logging_setup.get_logger("image")

# 100MP 图要能开（arch T02 验收 8）
Image.MAX_IMAGE_PIXELS = 400_000_000

HEIF_READY = False
try:  # HEIC / HEIF（arch T02 验收 9）
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_READY = True
except Exception as exc:  # noqa: BLE001 - 缺失时不影响其它格式
    log.warning("pillow_heif unavailable: %s", exc)

try:
    import PIL.features as _pil_features

    AVIF_READY = bool(_pil_features.check("avif"))
except Exception:  # noqa: BLE001
    AVIF_READY = False


# --------------------------------------------------------------------- helpers
def _num(value: Any) -> float | None:
    """把 EXIF 里的各种数值形态（IFDRational / tuple / int）转成 float。"""
    if value is None:
        return None
    try:
        if isinstance(value, tuple) and len(value) == 2:
            numerator, denominator = value
            if float(denominator) == 0.0:
                return None
            return float(numerator) / float(denominator)
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _to_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8", errors="ignore").strip("\x00 ").strip()
        except (UnicodeDecodeError, AttributeError):
            return None
    else:
        text = str(value).strip("\x00 ").strip()
    return text or None


def _color_space(img: Image.Image) -> str | None:
    icc = None
    try:
        icc = img.info.get("icc_profile")
    except AttributeError:
        icc = None
    if not icc:
        return None
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        description = ImageCms.getProfileDescription(profile) or ""
        description = description.strip().strip("\x00").strip()
        return description or None
    except Exception:  # noqa: BLE001 - ICC 解析失败不影响显示
        return None


def _format_taken(value: Any) -> str | None:
    """EXIF 拍摄时间 → 展示用字符串（arch §4.3：前端不拼格式）。

    有秒时 `2026-11-30 06:42`，只有日期时 `2026-11-30`，无法解析则原样返回。
    """
    text = _to_str(value)
    if not text:
        return None
    text = text.strip()
    for pattern in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.strptime(text, pattern))
        except ValueError:
            continue
    for pattern in ("%Y:%m:%d", "%Y-%m-%d"):
        try:
            return time.strftime("%Y-%m-%d", time.strptime(text, pattern))
        except ValueError:
            continue
    return text


def _exif_info(img: Image.Image) -> ExifInfo | None:
    try:
        exif = img.getexif()
    except Exception:  # noqa: BLE001
        return None
    if not exif:
        return None

    sub: dict[int, Any] = {}
    try:
        sub = dict(exif.get_ifd(0x8769) or {})
    except Exception:  # noqa: BLE001
        sub = {}

    make = _to_str(exif.get(0x010F))
    model = _to_str(exif.get(0x0110))
    camera = None
    if make and model:
        camera = model if model.lower().startswith(make.lower()) else f"{make} {model}"
    else:
        camera = model or make

    lens = _to_str(sub.get(0xA434) or exif.get(0xA434))
    iso_raw = _num(sub.get(0x8827) or exif.get(0x8827))
    iso = f"ISO {int(round(iso_raw))}" if iso_raw else None

    f_number = _num(sub.get(0x829D) or exif.get(0x829D))
    aperture = None
    if f_number:
        aperture = f"f/{f_number:.1f}".replace(".0", "") if f_number >= 10 else f"f/{f_number:.1f}"

    exposure = _num(sub.get(0x829A) or exif.get(0x829A))
    shutter = None
    if exposure:
        if exposure >= 1.0:
            shutter = f"{exposure:g} s"
        elif exposure > 0.0:
            shutter = f"1/{int(round(1.0 / exposure))} s"

    focal = _num(sub.get(0x920A) or exif.get(0x920A))
    focal_text = f"{focal:.0f} mm" if focal else None

    taken_at = _format_taken(sub.get(0x9003) or exif.get(0x0132))

    info = ExifInfo(
        camera=camera,
        lens=lens,
        iso=iso,
        aperture=aperture,
        shutter=shutter,
        focal=focal_text,
        taken_at=taken_at,
    )
    if not any((camera, lens, iso, aperture, shutter, focal_text, taken_at)):
        return None
    return info


def _orientation(img: Image.Image) -> int:
    try:
        value = img.getexif().get(0x0112, 1)
        return int(value)
    except Exception:  # noqa: BLE001
        return 1


def _has_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA", "PA"):
        return True
    if img.mode == "P" and "transparency" in img.info:
        return True
    return False


def pil_to_qimage(img: Image.Image) -> QImage:
    """PIL → QImage（剪贴板用）。必须 copy，避免引用 Python 缓冲区。"""
    if img.mode == "RGBA":
        data = img.tobytes("raw", "RGBA")
        image = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
        return image.copy()
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    image = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return image.copy()


@dataclass(slots=True)
class RotationState:
    rotation: int = 0          # 0 / 90 / 180 / 270，顺时针
    flipped: bool = False


# ------------------------------------------------------------------ worker
class _DecodeSignals(QObject):
    done = Signal(dict)
    failed = Signal(dict)


class _DecodeTask(QRunnable):
    """后台解码一张图，写出预览 PNG/JPEG 并回报尺寸。"""

    def __init__(self, token: str, path: str, max_edge: int | None, tmp_dir: Path) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.token = token
        self.path = path
        self.max_edge = max_edge
        self.tmp_dir = tmp_dir
        self.signals = _DecodeSignals()

    def run(self) -> None:  # noqa: D401 - QRunnable
        started = time.perf_counter()
        try:
            payload = decode_preview(self.token, self.path, self.max_edge, self.tmp_dir)
            payload["decodeMs"] = int(round((time.perf_counter() - started) * 1000.0))
            self.signals.done.emit(payload)
        except BridgeError as err:
            # token 必须随失败载荷回传，_on_failed 才能丢弃过期失败（P1-6）
            self.signals.failed.emit(
                {
                    "token": self.token,
                    "path": self.path,
                    "code": err.code,
                    "message": err.message,
                }
            )
        except Exception as exc:  # noqa: BLE001 - worker 绝不抛出
            log.exception("decode failed: %s", self.path)
            self.signals.failed.emit(
                {
                    "token": self.token,
                    "path": self.path,
                    "code": "EDECODE",
                    "message": f"无法解码此文件（{type(exc).__name__}）",
                }
            )


# ------------------------------------------------------------------ decode
def decode_preview(token: str, path: str, max_edge: int | None, tmp_dir: Path) -> dict[str, Any]:
    """解码 + EXIF 转正 + 缩放到 max_edge + 落盘 temp。返回 wire 字段。"""
    source = Path(path)
    if not source.exists():
        raise BridgeError("ENOENT", "文件不存在")
    # 扫描层已经挡过一道，这里再挡一次：拖拽 / 命令行 / 上次会话恢复都可能
    # 绕过文件夹扫描直接来解码（B9：设置里关掉 HEIC 就必须真的打不开）。
    if not ext_policy.is_enabled(source.suffix):
        reason = ext_policy.unavailable_reason(source.suffix)
        if reason:
            raise BridgeError("EUNSUPPORTED", reason, reason)

    started = time.perf_counter()
    try:
        handle = Image.open(source)
    except FileNotFoundError as exc:
        raise BridgeError("ENOENT", "文件不存在", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise BridgeError("EDECODE", "无法解码此文件", f"{type(exc).__name__}: {exc}") from exc

    with handle:
        file_width, file_height = handle.size
        file_format = (handle.format or source.suffix.lstrip(".").upper() or "?").upper()
        orientation = _orientation(handle)
        alpha = _has_alpha(handle)
        # 原图尺寸必须取 draft 之前的值，并按 EXIF 方向交换（5-8 会转 90°）
        if orientation in (5, 6, 7, 8):
            natural_width, natural_height = file_height, file_width
        else:
            natural_width, natural_height = file_width, file_height

        # max_edge=None：不降采样/原始像素（共享契约，kind="full" 用）
        target_edge: int | None
        if max_edge is None:
            target_edge = None
        else:
            target_edge = max(
                64, int(min(int(max_edge or config.MAX_DECODE_EDGE), config.MAX_DECODE_EDGE))
            )

        # JPEG 先 draft 到 1/2、1/4、1/8，速度快 3-5 倍（arch R4 ④）
        if target_edge is not None:
            try:
                handle.draft("RGB", (target_edge, target_edge))
            except Exception:  # noqa: BLE001 - 非 JPEG 会忽略
                pass

        try:
            frame = ImageOps.exif_transpose(handle)
        except Exception:  # noqa: BLE001
            frame = handle.copy()

        oriented_width, oriented_height = frame.size
        scale = 1.0
        longest = max(oriented_width, oriented_height)
        if target_edge is not None and longest > target_edge:
            scale = target_edge / float(longest)
        if scale < 1.0:
            resized = (
                max(1, int(round(oriented_width * scale))),
                max(1, int(round(oriented_height * scale))),
            )
            frame = frame.resize(resized, Image.Resampling.LANCZOS)

        display_width, display_height = frame.size
        suffix = ".png" if alpha else ".jpg"
        out_path = tmp_dir / f"preview_{token}{suffix}"
        try:
            tmp_dir.mkdir(parents=True, exist_ok=True)
            if alpha:
                frame.convert("RGBA").save(out_path, "PNG", compress_level=1)
            else:
                frame.convert("RGB").save(
                    out_path, "JPEG", quality=90, subsampling=1, optimize=False
                )
        except OSError as exc:
            raise BridgeError("EIO", "写入预览文件失败", str(exc)) from exc

        elapsed = (time.perf_counter() - started) * 1000.0
        log.info(
            "[image] decode name=%s src=%dx%d dst=%dx%d fmt=%s ms=%.0f token=%s",
            source.name,
            file_width,
            file_height,
            display_width,
            display_height,
            file_format,
            elapsed,
            token,
        )
        return {
            "token": token,
            "path": str(source),
            "url": out_path.resolve().as_uri(),
            "naturalWidth": int(natural_width),
            "naturalHeight": int(natural_height),
            "displayWidth": int(display_width),
            "displayHeight": int(display_height),
            "orientation": int(orientation),
            "downscaled": bool(scale < 1.0),
            "format": file_format,
            "hasAlpha": bool(alpha),
            "decodeMs": int(round(elapsed)),
        }


def read_info(path: str) -> ImageInfo:
    """信息面板用：尺寸 / 体积 / 格式 / 色彩空间 / EXIF。"""
    source = Path(path)
    if not source.exists():
        raise BridgeError("ENOENT", "文件不存在")
    try:
        with Image.open(source) as handle:
            orientation = _orientation(handle)
            try:
                frame = ImageOps.exif_transpose(handle)
                width, height = frame.size
            except Exception:  # noqa: BLE001
                width, height = handle.size
            info = ImageInfo(
                name=source.name,
                path=str(source),
                size_bytes=int(source.stat().st_size),
                width=int(width),
                height=int(height),
                format=(handle.format or source.suffix.lstrip(".").upper()),
                color_space=_color_space(handle),
                exif=_exif_info(handle),
            )
            return info
    except BridgeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BridgeError("EDECODE", "无法读取图片信息", f"{type(exc).__name__}: {exc}") from exc


def read_original_size(path: str) -> dict[str, Any]:
    source = Path(path)
    if not source.exists():
        raise BridgeError("ENOENT", "文件不存在")
    try:
        with Image.open(source) as handle:
            try:
                frame = ImageOps.exif_transpose(handle)
                width, height = frame.size
            except Exception:  # noqa: BLE001
                width, height = handle.size
            return {
                "width": int(width),
                "height": int(height),
                "format": handle.format,
                "mode": handle.mode,
                "hasAlpha": _has_alpha(handle),
            }
    except Exception as exc:  # noqa: BLE001
        raise BridgeError("EDECODE", "无法读取图片尺寸", f"{type(exc).__name__}: {exc}") from exc


# -------------------------------------------------------------------- service
class ImageService(QObject):
    """解码调度 + 旋转状态 + 3 张热图缓存。"""

    decoded = Signal(dict)
    failed = Signal(dict)
    # 载荷为 {"busy": bool, "reason": "decode"|"scan"|"thumb"}（共享契约）
    busyChanged = Signal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(config.DECODE_THREADS)
        self._token_seq = 0
        self._latest_token: str | None = None
        self._tasks: dict[str, _DecodeTask] = {}
        # key = (path, max_edge|None, mtime_ns)；None 表示不降采样/原始像素
        self._cache: OrderedDict[tuple[str, int | None, int], Image.Image] = OrderedDict()
        # worker 线程与主线程都会读写 _cache，整个 check-act 序列必须加锁（P1-8）
        self._cache_lock = threading.RLock()
        self._rotations: dict[str, RotationState] = {}
        self._tmp = paths.temp_dir()
        self._active = 0
        self._busy_counts: dict[str, int] = {}
        self._busy_active = False

    # ------------------------------------------------------------ scheduling
    def next_token(self) -> str:
        self._token_seq += 1
        return f"t{self._token_seq}"

    def request(self, path: str, max_edge: int | None) -> str:
        """请求预览解码；返回 token。旧 token 结果会被丢弃。"""
        token = self.next_token()
        self._latest_token = token
        task = _DecodeTask(token, path, max_edge, self._tmp)
        task.signals.done.connect(self._on_done)
        task.signals.failed.connect(self._on_failed)
        self._tasks[token] = task
        self._active += 1
        if self._active == 1:
            self._set_busy(True, "decode")
        self._pool.start(task)
        return token

    def _on_done(self, payload: dict[str, Any]) -> None:
        token = str(payload.get("token") or "")
        self._tasks.pop(token, None)
        self._release_busy()
        if token != self._latest_token:
            # 过期结果：删临时文件，丢弃（arch R4 ②）
            self._discard_temp(payload.get("url"))
            self._discard_token_temp(token)
            return
        self.decoded.emit(payload)

    def _on_failed(self, payload: dict[str, Any]) -> None:
        token = str(payload.get("token") or "")
        self._tasks.pop(token, None)
        self._release_busy()
        if not token:
            # 兼容旧 worker 载荷：按 path 兜底清理
            path = str(payload.get("path") or "")
            for task_token, task in list(self._tasks.items()):
                if task.path == path:
                    self._tasks.pop(task_token, None)
        if token and token != self._latest_token:
            # 过期失败：只清临时文件，绝不 emit 把错误挂到新图上（P1-6）
            self._discard_temp(payload.get("url"))
            self._discard_token_temp(token)
            log.debug("discard stale decode failure token=%s", token)
            return
        if payload.get("code") not in ("ENOENT",):
            log.warning("decode failed %s: %s", payload.get("path"), payload.get("message"))
        self.failed.emit(payload)

    def _release_busy(self) -> None:
        self._active = max(0, self._active - 1)
        if self._active == 0:
            self._set_busy(False, "decode")

    # --------------------------------------------------------------- busy
    def _set_busy(self, busy: bool, reason: str) -> None:
        """按 reason 计数，只有整体忙闲状态翻转时才 emit，避免互相覆盖。"""
        reason = str(reason or "decode")
        count = max(0, self._busy_counts.get(reason, 0) + (1 if busy else -1))
        self._busy_counts[reason] = count
        active = any(value > 0 for value in self._busy_counts.values())
        if active != self._busy_active:
            self._busy_active = active
            self.busyChanged.emit({"busy": bool(active), "reason": reason})

    def set_busy(self, busy: bool, reason: str = "decode") -> None:
        """供 bridge 在 scanFolder / 缩略图请求前后成对调用（共享契约）。

        reason 取 "decode" / "scan" / "thumb"；bridge 可直接原样转发本信号载荷。
        """
        self._set_busy(bool(busy), reason)

    # ------------------------------------------------------------ temp files
    def _discard_token_temp(self, token: str | None) -> None:
        if not token:
            return
        for suffix in (".png", ".jpg"):
            try:
                (self._tmp / f"preview_{token}{suffix}").unlink(missing_ok=True)
            except OSError:
                pass

    def _discard_temp(self, url: str | None) -> None:
        if not url:
            return
        try:
            from urllib.parse import unquote, urlparse

            parsed = urlparse(url)
            if parsed.scheme != "file":
                return
            path_part = unquote(parsed.path)
            netloc = unquote(parsed.netloc)
            if netloc:
                # UNC: file://server/share/a.png -> //server/share/a.png（P2-09）
                target = Path(f"//{netloc}{path_part}")
            else:
                # 本地 file:///C:/... 或 file:///tmp/...
                if len(path_part) > 2 and path_part[0] == "/" and path_part[2] == ":":
                    path_part = path_part[1:]
                target = Path(path_part)
            target.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def invalidate(self) -> None:
        """让当前所有在途请求作废（切图/关窗时）。"""
        self._latest_token = None

    # -------------------------------------------------------------- rotation
    def rotation_state(self, path: str) -> RotationState:
        return self._rotations.get(path, RotationState())

    def rotate(self, path: str, direction: str) -> RotationState:
        state = self._rotations.get(path, RotationState())
        delta = -90 if str(direction).lower() in ("ccw", "left", "counterclockwise") else 90
        state = RotationState(rotation=(state.rotation + delta) % 360, flipped=state.flipped)
        self._rotations[path] = state
        return state

    def flip(self, path: str) -> RotationState:
        state = self._rotations.get(path, RotationState())
        state = RotationState(rotation=state.rotation, flipped=not state.flipped)
        self._rotations[path] = state
        return state

    def reset_rotation(self, path: str) -> RotationState:
        self._rotations[path] = RotationState()
        return self._rotations[path]

    # ----------------------------------------------------------------- pixels
    def _cache_key(self, path: str, max_edge: int | None) -> tuple[str, int | None, int]:
        """缓存键含解码边长与 mtime：预热 2048 不再覆盖 4096，替换文件不再读旧图。"""
        try:
            mtime_ns = Path(path).stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
        return (path, max_edge, mtime_ns)

    def _cache_get(self, key: tuple[str, int | None, int]) -> Image.Image | None:
        """get + move_to_end 的 check-act 序列整体加锁（P1-8）。"""
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
            return cached

    def _cache_store(self, key: tuple[str, int | None, int], image: Image.Image) -> None:
        with self._cache_lock:
            self._cache[key] = image
            self._cache.move_to_end(key)
            while len(self._cache) > config.IMAGE_CACHE_SIZE:
                self._cache.popitem(last=False)

    def load_upright(
        self, path: str, max_edge: int | None = config.MAX_DECODE_EDGE
    ) -> Image.Image:
        """按 EXIF 转正并限制最大边，供复制/另存用。带 3 张 LRU 缓存。

        共享契约：`max_edge=None` 表示**不降采样**，返回原始像素（导出路径用）。
        """
        if max_edge is None:
            edge: int | None = None
        else:
            try:
                parsed = int(max_edge)
            except (TypeError, ValueError, OverflowError):
                parsed = config.MAX_DECODE_EDGE
            edge = parsed if parsed > 0 else None

        key = self._cache_key(path, edge)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        source = Path(path)
        if not source.exists():
            raise BridgeError("ENOENT", "文件不存在")
        try:
            with Image.open(source) as handle:
                if edge is not None:
                    try:
                        handle.draft("RGB", (edge, edge))
                    except Exception:  # noqa: BLE001 - 非 JPEG 会忽略
                        pass
                frame = ImageOps.exif_transpose(handle)
                frame = frame.copy()
        except Exception as exc:  # noqa: BLE001
            raise BridgeError("EDECODE", "无法解码此文件", f"{type(exc).__name__}: {exc}") from exc

        if edge is not None:
            longest = max(frame.size)
            if longest > edge:
                scale = edge / float(longest)
                frame = frame.resize(
                    (max(1, int(round(frame.width * scale))), max(1, int(round(frame.height * scale)))),
                    Image.Resampling.LANCZOS,
                )
        self._cache_store(key, frame)
        return frame

    def render(
        self,
        path: str,
        rotation: int,
        flipped: bool,
        max_edge: int | None = config.MAX_DECODE_EDGE,
    ) -> Image.Image:
        """应用旋转/翻转后的最终像素；max_edge=None 保留原始像素。"""
        frame = self.load_upright(path, max_edge)
        result = frame
        if rotation % 360:
            # PIL 的 rotate 是逆时针，这里转成顺时针语义
            result = result.rotate(-(rotation % 360), expand=True)
        if flipped:
            result = ImageOps.mirror(result)
        return result

    def shutdown(self) -> None:
        self._pool.waitForDone(1500)
