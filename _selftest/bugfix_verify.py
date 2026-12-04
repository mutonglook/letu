"""Bugfix pass verification — non-GUI smoke tests. Run with .venv python."""
from __future__ import annotations
import json, math, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, paths
from app.models import (Settings, Rect, ViewState, WindowState, RouteGeometry,
                        BridgeError)

PASS = []
FAIL = []

def check(name, fn):
    try:
        fn()
        PASS.append(name)
        print("PASS", name)
    except Exception as exc:
        FAIL.append((name, repr(exc)))
        print("FAIL", name, repr(exc))

# ---- P0-1: broken schemaVersion must not crash ------------------------
def t_bad_schema():
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "settings.json"
        bad.write_text('{"schemaVersion": "abc", "values": {}}', encoding="utf-8")
        s = Settings.load(bad)
        assert s.schema_version == config.SCHEMA_VERSION
check("P0-1 bad schemaVersion -> defaults", t_bad_schema)

def t_bad_json_backup():
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "settings.json"
        bad.write_text("{not json", encoding="utf-8")
        Settings.load(bad)
        assert (Path(td) / "settings.bad.json").exists(), "bad backup missing"
check("P0-1 corrupt json backup", t_bad_json_backup)

def t_infinity():
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "settings.json"
        bad.write_text('{"schemaVersion":1,"values":{"overlayOpacity":Infinity}}', encoding="utf-8")
        s = Settings.load(bad)
        assert math.isfinite(float(s.get("overlayOpacity", 0)))
check("P0-1 Infinity value safe", t_infinity)

# ---- P1-2: save() must raise OSError ----------------------------------
def t_save_raises():
    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "settings.json"
        target.mkdir()  # directory at file path -> os.replace fails
        s = Settings.defaults()
        raised = False
        try:
            s.save(target)
        except OSError:
            raised = True
        assert raised, "save() swallowed OSError"
check("P1-2 save raises on failure", t_save_raises)

# ---- P1-10: window geometry defaults ---------------------------------
def t_geometry_default():
    ws = WindowState.from_wire({"viewer": {"x": 0, "y": 0, "w": 0, "h": 0}})
    g = ws.viewer
    assert g.w > 0 and g.h > 0, f"got {g}"
check("P1-10 zero geometry -> default", t_geometry_default)

# ---- P2-16: dirty wire values -----------------------------------------
def t_dirty_wire():
    r = Rect.from_wire({"x": None, "y": "abc", "w": float("inf"), "h": 2})
    assert isinstance(r.x, int) and math.isfinite(float(r.w))
    v = ViewState.from_wire({"zoom": "bad", "panX": None, "panY": 3})
    assert math.isfinite(v.zoom)
check("P2-16 dirty wire values safe", t_dirty_wire)

# ---- shared contract: BridgeError detail not leaked -------------------
def t_detail_hidden():
    err = BridgeError("EIO", "fail", "/secret/C:/Users/Administrator/x.png")
    assert err.to_wire()["detail"] is None
check("detail not leaked to frontend", t_detail_hidden)

# ---- P1-4: cacheDir override ------------------------------------------
def t_cache_override():
    with tempfile.TemporaryDirectory() as td:
        paths.set_cache_dir_override(td)
        assert str(paths.cache_dir()) == td
        paths.set_cache_dir_override("")
check("P1-4 cache dir override", t_cache_override)

# ---- P1-1: reset page scope -------------------------------------------
def t_reset_page():
    from app.service.settings_service import SettingsService
    from app.models import Settings as S
    svc = SettingsService(S.defaults())
    svc.set("keyOpen", "Ctrl+K", "ui")
    svc.reset("page", "look", with_keys=True) if False else svc.reset("page", "look")
    assert svc._settings.get("keyOpen") == "Ctrl+K", "page reset wiped other page"
check("P1-1 page reset scoped", t_reset_page)

# ---- config: svg removed ----------------------------------------------
def t_svg_removed():
    assert "svg" not in config.IMAGE_EXTS and "SVG" not in config.FORMAT_BADGES
check("P2-07 svg removed", t_svg_removed)

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for n, e in FAIL:
        print(" -", n, e)
    sys.exit(1)
