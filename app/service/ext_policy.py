"""按设置计算「当前生效的扩展名白名单」（T03 B9 / arch §3.3、§4.3 #16~#19）。

问题背景：设置页里 `heicEnabled / avifEnabled / rawEnabled / psdFlattened`
原本只是「存起来」，关掉 HEIC 之后看图页照样能打开 HEIC —— 白名单是
`config.SUPPORTED_EXTS` 这个写死常量。本模块把白名单变成**唯一出口**：

  * `folder_service.is_supported()` / `scan()` / `expand_paths()` 全部改读这里；
  * `image_service.decode_preview()` 在解码前再过一道，避免有人绕过扫描直开；
  * 设置服务每次 `set()` 之后 `settingsChanged` 会广播，本模块不缓存结果，
    每次调用都现算（39 项的字典查表，成本可忽略），所以关掉开关立刻生效，
    不需要重启。

规则表（与设置页「图片处理」分组的四项一一对应）：

| 设置键          | 关闭后从白名单移除          | 说明                          |
| --------------- | --------------------------- | ----------------------------- |
| `heicEnabled`   | heic, heif                  | 含 pillow_heif 缺失的能力降级 |
| `avifEnabled`   | avif                        | 含 Pillow 未编译 AVIF 的情况  |
| `rawEnabled`    | 全部 RAW 扩展               | **恒移除**：本期没有 RAW 解码器 |
| `psdFlattened`  | —（保留 psd/psb）           | 只影响解码方式（合并图层）    |

`rawEnabled` 说明：架构 §6 T02 已明确本期不做 RAW 解码，所以即便用户把开关
打开，RAW 也不进白名单；开关本身留给后续版本，UI 上标注「即将支持」。
"""

from __future__ import annotations

from typing import Callable, Mapping

from app import config, logging_setup

log = logging_setup.get_logger("ext_policy")

# 设置值来源：由 main_window 在 SettingsService 建好后注入。
# 返回 Mappings 即可（`Settings.values` 就是 dict）；未注入时全用默认值。
_source: Callable[[], Mapping[str, object]] | None = None


# --------------------------------------------------------------------- 注册
def set_source(source: Callable[[], Mapping[str, object]] | None) -> None:
    """注入设置值来源（一般是 `lambda: settings.values`）。"""
    global _source
    _source = source


def _values() -> Mapping[str, object]:
    if _source is None:
        return config.DEFAULT_SETTINGS
    try:
        values = _source()
    except Exception:  # noqa: BLE001 - 取不到设置时回落默认，绝不炸扫描
        log.warning("settings source unavailable, fallback to defaults", exc_info=True)
        return config.DEFAULT_SETTINGS
    return values or config.DEFAULT_SETTINGS


def _flag(values: Mapping[str, object], key: str) -> bool:
    raw = values.get(key, config.DEFAULT_SETTINGS.get(key, True))
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------- 能力
def _capability() -> dict[str, bool]:
    """解码器是否真的装上了 —— image_service 在 import 时已探好。"""
    from app.service import image_service  # 延迟导入，避免循环依赖

    return {
        "heif": bool(getattr(image_service, "HEIF_READY", False)),
        "avif": bool(getattr(image_service, "AVIF_READY", False)),
    }


def heic_enabled() -> bool:
    return _flag(_values(), "heicEnabled")


def avif_enabled() -> bool:
    return _flag(_values(), "avifEnabled")


def psd_enabled() -> bool:
    return True  # PSD 走 Pillow 合成图，恒可用；psdFlattened 只改解码方式


# --------------------------------------------------------------------- 白名单
def excluded() -> dict[str, str]:
    """返回 {扩展名: 不可用原因}，供 UI/日志解释「为什么这张图打不开」。"""
    values = _values()
    caps = _capability()
    out: dict[str, str] = {}

    if not _flag(values, "heicEnabled"):
        for ext in config.HEIF_EXTS:
            out[ext] = "HEIC/HEIF 支持已在设置中关闭"
    elif not caps["heif"]:
        for ext in config.HEIF_EXTS:
            out[ext] = "缺少 HEIC 解码组件（pillow_heif）"

    if not _flag(values, "avifEnabled"):
        for ext in config.AVIF_EXTS:
            out[ext] = "AVIF 支持已在设置中关闭"
    elif not caps["avif"]:
        for ext in config.AVIF_EXTS:
            out[ext] = "当前 Pillow 未编译 AVIF 支持"

    # RAW 恒移除：本期没有 RAW 解码器（arch §6 T02 / §10.2）
    for ext in config.RAW_EXTS:
        out[ext] = "本期不支持 RAW 解码"

    if not caps["heif"]:
        for ext in config.HEIF_EXTS:
            out.setdefault(ext, "缺少 HEIC 解码组件（pillow_heif）")

    return out


def active_exts() -> tuple[str, ...]:
    """当前生效的扩展名白名单（小写、无点、去重、保持稳定顺序）。"""
    blocked = excluded()
    seen: set[str] = set()
    ordered: list[str] = []
    for ext in config.SUPPORTED_EXTS:
        low = str(ext).lower().lstrip(".")
        if not low or low in seen or low in blocked:
            continue
        seen.add(low)
        ordered.append(low)
    return tuple(ordered)


def active_set() -> frozenset[str]:
    return frozenset(active_exts())


def is_enabled(name_or_ext: str) -> bool:
    """`name_or_ext` 可以是 `a.HEIC` 也可以是 `heic`。"""
    text = str(name_or_ext or "").strip().lower()
    if not text:
        return False
    ext = text.rsplit(".", 1)[-1].lstrip(".")
    return ext in active_set()


def unavailable_reason(name_or_ext: str) -> str:
    """返回不可用原因；可用时返回空串。"""
    text = str(name_or_ext or "").strip().lower()
    if not text:
        return ""
    ext = text.rsplit(".", 1)[-1].lstrip(".")
    return excluded().get(ext, "")


def is_raw_ext(name_or_ext: str) -> bool:
    ext = str(name_or_ext or "").strip().lower().rsplit(".", 1)[-1].lstrip(".")
    return ext in config.RAW_EXTS


def summary() -> dict[str, object]:
    """给自检 / 日志用的快照。"""
    blocked = excluded()
    return {
        "exts": list(active_exts()),
        "blocked": dict(sorted(blocked.items())),
        "heic": heic_enabled(),
        "avif": avif_enabled(),
        "raw": False,
        "psd": psd_enabled(),
    }
