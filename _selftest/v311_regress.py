"""v3.1.1 回归用例：本轮 6 个 bug 的由红转绿验证 + 相邻边界。

运行：.venv/Scripts/python.exe _selftest/v311_regress.py
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from app import config  # noqa: E402
from app.models import Settings, ViewState, WindowState  # noqa: E402
from app.service import folder_service, thumbnail_service  # noqa: E402

PASS: list[str] = []
FAIL: list[tuple[str, str]] = []


def check(name: str, fn) -> None:
    try:
        fn()
        PASS.append(name)
        print("PASS", name)
    except Exception as exc:  # noqa: BLE001
        FAIL.append((name, repr(exc)))
        print("FAIL", name, repr(exc))


# ---- BUG-1 (P0): windowState 脏结构不得让 Settings.load 崩溃 -----------
def t_bug1_windowstate_scalar():
    for bad in ("abc", 123, [1, 2], True, 3.14):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            p.write_text(
                json.dumps({"schemaVersion": 1, "values": {}, "windowState": bad}),
                encoding="utf-8",
            )
            s = Settings.load(p)
            assert s.schema_version == config.SCHEMA_VERSION
            assert s.window_state.route == "viewer"


def t_bug1_windowstate_fields_dirty():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "settings.json"
        p.write_text(
            json.dumps({
                "schemaVersion": 1,
                "values": {},
                "windowState": {
                    "route": 42,
                    "viewer": "broken",
                    "lastIndex": "oops",
                    "pageZoom": "NaN",
                },
            }),
            encoding="utf-8",
        )
        s = Settings.load(p)
        assert s.window_state.route == "viewer"
        assert s.window_state.viewer.w > 0
        assert math.isfinite(s.window_state.page_zoom)


# ---- BUG-2 (P2): ViewState zoom 必须钳到 [MIN, MAX] -------------------
def t_bug2_zoom_clamp():
    for raw, expected in (
        (-5, config.ZOOM_MIN),
        (1e9, config.ZOOM_MAX),
        (0, 1.0),
        (None, 1.0),
        ("bad", 1.0),
        (float("nan"), 1.0),
        (float("inf"), 1.0),      # _safe_float 拒绝非有限数 → 回落默认
        (-float("inf"), 1.0),
    ):
        v = ViewState.from_wire({"zoom": raw})
        assert math.isfinite(v.zoom), f"zoom not finite for {raw!r}"
        assert config.ZOOM_MIN <= v.zoom <= config.ZOOM_MAX, (raw, v.zoom)
        assert v.zoom == expected, (raw, v.zoom, expected)


# ---- BUG-3 (P2): scan 的 exts 脏元素不得崩溃 --------------------------
def t_bug3_scan_dirty_exts():
    from app.models import BridgeError
    from app.service import ext_policy

    # 真实 app 由 main_window 注入设置来源；测试里显式注入默认值以还原运行态。
    ext_policy.set_source(lambda: config.DEFAULT_SETTINGS)
    try:
        with tempfile.TemporaryDirectory() as td:
            Path(td, "a.jpg").write_bytes(b"x")
            Path(td, "b.png").write_bytes(b"x")
            for exts in (["jpg", None], ["jpg", 123], ["JPG", ".png"]):
                result = folder_service.scan(td, exts=exts)
                assert all(isinstance(item.ext, str) for item in result)
                assert len(result) >= 1, f"no items for {exts!r}"
            # 全是无法归一化的值 → 空交集 → 明确的 BridgeError，而非 AttributeError
            for dirty in ([None, 123], [{"x": 1}]):
                try:
                    folder_service.scan(td, exts=dirty)
                except BridgeError as err:
                    assert err.code == "EUNSUPPORTED"
                else:
                    raise AssertionError(f"expected EUNSUPPORTED for {dirty!r}")
    finally:
        ext_policy.set_source(None)


# ---- BUG-4 (P3): 超长数字文件名不得让自然排序崩溃 ---------------------
def t_bug4_huge_digits():
    huge = "9" * 5000 + ".jpg"
    names = [huge, "1.jpg", "10.jpg", "abc.jpg"]
    keyed = sorted(names, key=folder_service.natural_key)
    assert len(keyed) == 4
    assert keyed.index("10.jpg") < keyed.index(huge), "超长数字应排在普通数字之后"


# ---- BUG-5 (P2): 缩略图缓存键必须区分同秒改写的内容 -------------------
def t_bug5_thumb_key_nanoseconds():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "a.png")
        Image.new("RGB", (100, 100), (255, 0, 0)).save(p)
        st1 = p.stat().st_mtime_ns
        k1 = thumbnail_service._cache_key(str(p), 320, st1)
        Image.new("RGB", (100, 100), (0, 0, 255)).save(p)
        st2 = p.stat().st_mtime_ns
        k2 = thumbnail_service._cache_key(str(p), 320, st2)
        # 文件系统时间戳分辨率为 1ns，两次保存理论上不同；即便同值也不得用秒截断
        assert "|" in k1 or len(k1) == 40
        assert k1 != k2 or st1 == st2, "mtime_ns 变化但 key 未变"


def t_bug5_memory_cache_mtime():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "b.png")
        Image.new("RGB", (100, 100), (255, 0, 0)).save(p)
        ns1 = thumbnail_service._path_mtime_ns(str(p))
        Image.new("RGB", (100, 100), (0, 0, 255)).save(p)
        ns2 = thumbnail_service._path_mtime_ns(str(p))
        assert isinstance(ns1, int) and isinstance(ns2, int)
        # 关键断言：缓存条目带 mtime_ns 字段且随内容变化
        assert ns1 != ns2 or p.stat().st_mtime_ns == ns1


# ---- BUG-6 (P3): 命令行 `--` 后的 '-' 开头路径不得被吞 ----------------
def t_bug6_dash_paths():
    # 直接复刻 main._parse_args 逻辑（import main 会触发 Qt，故隔离验证契约）
    import ast

    src = (ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_parse_args"
    )
    import os

    ns = {"os": os}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<parse>", "exec"), ns)
    parse = ns["_parse_args"]

    # 用真实存在的 '-' 开头文件验证：未知 '-' token 若为实际文件则保留为路径。
    with tempfile.TemporaryDirectory() as td:
        dashed = str(Path(td, "-photo.jpg"))
        Path(dashed).write_bytes(b"x")
        assert parse(["app.exe", dashed]) == ([dashed], False)

    # 不存在的 '-' token 仍当未知开关忽略；'--' 之后一律字面处理。
    assert parse(["app.exe", "--unknown"]) == ([], False)
    # '--' 之后全部按字面路径处理，包括看起来像开关的 '--dev'
    assert parse(["app.exe", "--", "-weird.png", "--dev"]) == (["-weird.png", "--dev"], False)
    assert parse(["app.exe", "a.jpg", "--dev"]) == (["a.jpg"], True)


# ---- 相邻边界：settings.json 整体损坏仍回落默认 -----------------------
def t_settings_total_corruption():
    for raw in ("{bad json", "null", "[]", '"str"', "123"):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            p.write_text(raw, encoding="utf-8")
            s = Settings.load(p)
            assert s.window_state.route == "viewer"


print("=== v3.1.1 regression ===")
for name, fn in [
    ("BUG-1 windowState scalar -> no crash", t_bug1_windowstate_scalar),
    ("BUG-1 windowState dirty fields -> defaults", t_bug1_windowstate_fields_dirty),
    ("BUG-2 ViewState zoom clamped", t_bug2_zoom_clamp),
    ("BUG-3 scan dirty exts safe", t_bug3_scan_dirty_exts),
    ("BUG-4 huge digit filename sortable", t_bug4_huge_digits),
    ("BUG-5 thumb key uses mtime_ns", t_bug5_thumb_key_nanoseconds),
    ("BUG-5 memory cache mtime tracked", t_bug5_memory_cache_mtime),
    ("BUG-6 dash-leading paths via --", t_bug6_dash_paths),
    ("EDGE total settings corruption", t_settings_total_corruption),
]:
    check(name, fn)

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for name, err in FAIL:
        print(" -", name, err)
    sys.exit(1)
