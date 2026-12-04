"""Second verification batch: image cache key/edge, thumbnail indices, annotate helpers."""
from __future__ import annotations
import sys, tempfile, threading, time
from pathlib import Path
from collections import OrderedDict
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from PySide6.QtCore import QCoreApplication
from app.service.image_service import ImageService
from app.service.thumbnail_service import ThumbnailService
from app.service.annotate_service import _hex_to_rgba

app = QCoreApplication.instance() or QCoreApplication(sys.argv)
PASS, FAIL = [], []
def check(name, fn):
    try:
        fn(); PASS.append(name); print("PASS", name)
    except Exception as exc:
        FAIL.append((name, repr(exc))); print("FAIL", name, repr(exc))

def new_image_service():
    svc = ImageService()
    svc._cache = OrderedDict()
    svc._cache_lock = threading.RLock()
    return svc

def t_cache_edge_key():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "big.png"
        Image.new("RGB", (3000, 2000), "red").save(p)
        svc = new_image_service()
        a = svc.load_upright(str(p), max_edge=500)
        b = svc.load_upright(str(p), max_edge=None)
        assert max(a.size) == 500, f"edge 500 -> {a.size}"
        assert max(b.size) == 3000, f"edge None -> {b.size}"
check("P1-5 cache key includes max_edge", t_cache_edge_key)

def t_cache_mtime():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.png"
        Image.new("RGB", (100, 100), "red").save(p)
        svc = new_image_service()
        svc.load_upright(str(p), max_edge=None)
        time.sleep(0.02)
        Image.new("RGB", (100, 100), "blue").save(p)
        b = svc.load_upright(str(p), max_edge=None)
        assert b.getpixel((50, 50))[2] > 200, "stale cache after file replace"
check("P1-5 cache key includes mtime", t_cache_mtime)

def t_annotate_rgb():
    c = _hex_to_rgba("rgb(255, 0, 0)", 1.0)
    assert c[:3] == (255, 0, 0), f"got {c}"
check("P2-03 rgb() parse", t_annotate_rgb)

def t_thumb_indices():
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for i in range(4):
            p = Path(td) / f"t{i}.png"
            Image.new("RGB", (60, 60), (i * 40, 0, 0)).save(p)
            paths.append(str(p))
        svc = ThumbnailService()
        svc._memory[paths[1]] = {
            "size": 32,
            "thumb": {"path": paths[1], "dataUrl": "X", "width": 32, "height": 32, "failed": False},
        }
        seen = []
        svc.chunkReady.connect(lambda payload: seen.append(payload))
        svc.request(paths, 32, 0, 4)
        assert seen, "no chunk emitted"
        cached = seen[0]
        assert cached.get("indices") == [1], f"cached indices wrong: {cached}"
check("P1-7 thumb chunk indices", t_thumb_indices)

print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    for n, e in FAIL: print(" -", n, e)
    sys.exit(1)
