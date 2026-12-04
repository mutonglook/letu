"""B9 自检：扩展名白名单是否真的跟着设置走。

覆盖四件事：
  1. 默认设置下 HEIC/AVIF 在白名单里、RAW 不在；
  2. `heicEnabled=false` → 文件夹扫描不再返回 .heic，`decode_preview` 抛 EUNSUPPORTED；
  3. `avifEnabled=false` → 同理；
  4. 开关关掉再打开，白名单立刻恢复（不重启、不缓存）。

用法：
    python _selftest/ext_policy_case.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.models import BridgeError  # noqa: E402
from app.service import ext_policy, folder_service, image_service  # noqa: E402

IMAGES = ROOT / "_selftest" / "images"
HEIC = IMAGES / "heic-sample.heic"
AVIF = IMAGES / "gradient.avif"


class Probe:
    """一个假的设置源，模拟用户在设置页里改开关。"""

    def __init__(self) -> None:
        self.values: dict[str, object] = dict(config.DEFAULT_SETTINGS)
        self.values["heicEnabled"] = True
        self.values["avifEnabled"] = True
        self.values["rawEnabled"] = True

    def __call__(self) -> dict[str, object]:
        return self.values


def show(title: str, payload: object) -> None:
    print(f"  {title}: {payload}")


def main() -> int:
    probe = Probe()
    ext_policy.set_source(probe)
    failures: list[str] = []

    print("[1] 默认设置")
    summary = ext_policy.summary()
    show("heic", summary["heic"])
    show("avif", summary["avif"])
    show("raw(恒 false)", summary["raw"])
    show("blocked", summary["blocked"])
    if "heic" not in summary["exts"]:
        failures.append("默认设置下 heic 应在白名单内")
    if "avif" not in summary["exts"]:
        failures.append("默认设置下 avif 应在白名单内")
    for raw_ext in config.RAW_EXTS:
        if raw_ext in summary["exts"]:
            failures.append(f"RAW 恒不应在白名单内：{raw_ext}")

    print("[2] 关掉 HEIC")
    probe.values["heicEnabled"] = False
    summary = ext_policy.summary()
    show("exts 含 heic?", "heic" in summary["exts"])
    show("reason", ext_policy.unavailable_reason("heic-sample.heic"))
    show("is_supported", folder_service.is_supported("heic-sample.heic"))
    if "heic" in summary["exts"] or "heif" in summary["exts"]:
        failures.append("heicEnabled=false 时 heic/heif 仍应在白名单内")
    if folder_service.is_supported("heic-sample.heic"):
        failures.append("heicEnabled=false 时 is_supported 仍返回 True")

    scanned = [item.name for item in folder_service.scan(str(IMAGES), False, None, "name")]
    show("scan 结果", scanned)
    if any(name.lower().endswith((".heic", ".heif")) for name in scanned):
        failures.append("heicEnabled=false 时扫描结果里仍有 heic")

    try:
        folder_service.expand_paths([str(HEIC)], "name")
        failures.append("heicEnabled=false 时 expand_paths 不该成功")
    except BridgeError as err:
        show("expand_paths 错误", {"code": err.code, "message": err.message})
        if err.code != "EUNSUPPORTED":
            failures.append(f"expand_paths 错误码应为 EUNSUPPORTED，实际 {err.code}")

    try:
        image_service.decode_preview("t-heic", str(HEIC), 512, ROOT / "_selftest" / "_tmp")
        failures.append("heicEnabled=false 时 decode_preview 不该成功")
    except BridgeError as err:
        show("decode_preview 错误", {"code": err.code, "message": err.message})
        if err.code != "EUNSUPPORTED":
            failures.append(f"decode_preview 错误码应为 EUNSUPPORTED，实际 {err.code}")

    print("[3] 关掉 AVIF（HEIC 同时关）")
    probe.values["avifEnabled"] = False
    summary = ext_policy.summary()
    show("exts 含 avif?", "avif" in summary["exts"])
    show("reason", ext_policy.unavailable_reason("gradient.avif"))
    if "avif" in summary["exts"]:
        failures.append("avifEnabled=false 时 avif 仍应在白名单内")
    try:
        image_service.decode_preview("t-avif", str(AVIF), 512, ROOT / "_selftest" / "_tmp")
        failures.append("avifEnabled=false 时 decode_preview 不该成功")
    except BridgeError as err:
        show("decode_preview 错误", {"code": err.code, "message": err.message})

    print("[4] 重新打开（应立刻恢复，无需重启）")
    probe.values["heicEnabled"] = True
    probe.values["avifEnabled"] = True
    summary = ext_policy.summary()
    show("exts 含 heic/avif", {"heic": "heic" in summary["exts"], "avif": "avif" in summary["exts"]})
    if "heic" not in summary["exts"] or "avif" not in summary["exts"]:
        failures.append("开关重新打开后白名单没有恢复")
    try:
        payload = image_service.decode_preview(
            "t-heic-ok", str(HEIC), 512, ROOT / "_selftest" / "_tmp"
        )
        show("decode_preview 成功", {"format": payload.get("format"), "w": payload.get("width")})
    except BridgeError as err:
        # 机器上没有 pillow_heif 时这是预期内的，只记录不判失败
        show("decode_preview 跳过", f"{err.code} {err.message}")

    print()
    if failures:
        print("FAIL")
        for item in failures:
            print("  -", item)
        return 1
    print("PASS 白名单已跟随设置")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
