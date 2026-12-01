"""乐图 LeTu — 图库管理 / 批量处理 / 重复图查找。

图库用 SQLite（单文件、零配置、几十万条也够快），只存元数据不存原图；
缩略图按"文件路径+mtime+尺寸"哈希缓存在 %APPDATA%\\LeTu\\thumbs，
文件一改 mtime 缓存自动失效，不需要手动清理。

批量处理刻意做成"先预览清单、再执行"，改名/覆盖这类不可逆操作在执行前
会二次确认——误操作比功能缺失更让人恼火。
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap

from .config import LIBRARY_DB, sub_dir
from . import formats

THUMB_DIR = sub_dir("thumbs")


# --------------------------------------------------------------------------- 数据库
SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    folder TEXT NOT NULL,
    name TEXT NOT NULL,
    ext TEXT,
    mtime REAL,
    size INTEGER,
    width INTEGER,
    height INTEGER,
    rating INTEGER DEFAULT 0,
    favorite INTEGER DEFAULT 0,
    tags TEXT DEFAULT '',
    dhash TEXT,
    added REAL
);
CREATE INDEX IF NOT EXISTS idx_images_folder ON images(folder);
CREATE INDEX IF NOT EXISTS idx_images_dhash ON images(dhash);
CREATE TABLE IF NOT EXISTS settings_kv (k TEXT PRIMARY KEY, v TEXT);
"""


@dataclass
class ImageRecord:
    id: int
    path: str
    name: str
    ext: str
    mtime: float
    size: int
    width: int
    height: int
    rating: int
    favorite: int
    tags: str

    @property
    def star(self) -> str:
        return "★" * self.rating + "☆" * (5 - self.rating)


class Library:
    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or LIBRARY_DB
        # check_same_thread=False 方便跨线程复用，但 sqlite 连接本身不是线程安全的，
        # 必须自己加锁，否则索引线程和界面线程同时读会抛 "recursive use of cursors"。
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False,
                                    timeout=15)
        self._lock = threading.RLock()
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------- 索引 ----------
    def index_folder(self, folder: str | Path, recursive: bool = True,
                     progress=None) -> int:
        folder = Path(folder)
        with self._lock:
            self.conn.execute("DELETE FROM images WHERE folder=?", (str(folder),))
        files: list[Path] = []
        it = folder.rglob("*") if recursive else folder.glob("*")
        for p in it:
            if p.is_file() and formats.supported(p):
                files.append(p)
        now = time.time()
        rows = []
        for i, p in enumerate(files):
            if progress and i % 20 == 0:
                progress(i, len(files), p.name)
            try:
                st = p.stat()
                size = formats.quick_size(p)
                w, h = size if size else (0, 0)
                rows.append((str(p), str(folder), p.name, p.suffix.lower().lstrip("."),
                             st.st_mtime, st.st_size, w, h, now))
            except Exception:
                continue
        with self._lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO images(path,folder,name,ext,mtime,size,width,height,added)"
                " VALUES (?,?,?,?,?,?,?,?,?)", rows)
            self.conn.commit()
        return len(rows)

    def query(self, folder: str | None = None, keyword: str = "", min_rating: int = 0,
              favorite_only: bool = False, tag: str = "") -> list[ImageRecord]:
        sql = "SELECT id,path,name,ext,mtime,size,width,height,rating,favorite,tags FROM images WHERE 1=1"
        args: list = []
        if folder:
            sql += " AND folder=?"
            args.append(folder)
        if keyword:
            sql += " AND (name LIKE ? OR tags LIKE ?)"
            args += [f"%{keyword}%", f"%{keyword}%"]
        if min_rating:
            sql += " AND rating>=?"
            args.append(min_rating)
        if favorite_only:
            sql += " AND favorite=1"
        if tag:
            sql += " AND tags LIKE ?"
            args.append(f"%{tag}%")
        sql += " ORDER BY name COLLATE NOCASE"
        with self._lock:
            cur = self.conn.execute(sql, args)
            rows = cur.fetchall()
        return [ImageRecord(*row) for row in rows]

    def update(self, path: str, **fields):
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE images SET {sets} WHERE path=?",
                              (*fields.values(), str(path)))
            self.conn.commit()

    def set_rating(self, path: str, rating: int):
        self.update(path, rating=max(0, min(5, rating)))

    def toggle_favorite(self, path: str) -> bool:
        with self._lock:
            cur = self.conn.execute("SELECT favorite FROM images WHERE path=?",
                                    (str(path),))
            row = cur.fetchone()
        fav = 0 if row and row[0] else 1
        self.update(path, **{"favorite": fav})
        return bool(fav)

    def add_tag(self, path: str, tag: str):
        with self._lock:
            cur = self.conn.execute("SELECT tags FROM images WHERE path=?", (str(path),))
            row = cur.fetchone()
        tags = [t for t in (row[0] if row else "").split(",") if t]
        if tag and tag not in tags:
            tags.append(tag)
        self.update(path, tags=",".join(tags))

    def all_tags(self) -> list[str]:
        with self._lock:
            rows = self.conn.execute("SELECT tags FROM images WHERE tags<>''").fetchall()
        seen: dict[str, int] = {}
        for (tags,) in rows:
            for t in tags.split(","):
                t = t.strip()
                if t:
                    seen[t] = seen.get(t, 0) + 1
        return [t for t, _c in sorted(seen.items(), key=lambda kv: -kv[1])]

    def folders(self) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT folder FROM images ORDER BY folder").fetchall()
        return [r[0] for r in rows]

    def close(self):
        with self._lock:
            try:
                self.conn.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- 缩略图
_thumb_mem: dict[str, QPixmap] = {}


def thumbnail_image(path: str | Path, size: int = 132) -> QImage:
    """返回 QImage（可在工作线程调用）。

    QPixmap 只能在 GUI 线程创建，所以后台解码统一走这个函数，
    界面线程再 QPixmap.fromImage()。
    """
    path = Path(path)
    try:
        st = path.stat()
        sig = f"{path}:{st.st_mtime_ns}:{st.st_size}:{size}"
        name = hashlib.md5(sig.encode()).hexdigest() + ".png"
        cache = THUMB_DIR / name
        if cache.exists():
            img = QImage(str(cache))
            if not img.isNull():
                return img
        res = formats.load(path, max_side=size * 2)
        img = res.image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
        try:
            img.save(str(cache), "PNG")
        except Exception:
            pass
        return img
    except Exception:
        return QImage()


def thumbnail(path: str | Path, size: int = 132) -> QPixmap:
    """QPixmap 版本（仅限 GUI 线程调用）。"""
    path = Path(path)
    key = f"{path}|{size}"
    cached = _thumb_mem.get(key)
    if cached is not None:
        return cached
    img = thumbnail_image(path, size)
    if img.isNull():
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        return pm
    pm = QPixmap.fromImage(img)
    _thumb_mem[key] = pm
    if len(_thumb_mem) > 3000:
        _thumb_mem.clear()
    return pm


def clear_thumb_cache() -> int:
    n = 0
    for f in THUMB_DIR.glob("*.png"):
        try:
            f.unlink()
            n += 1
        except Exception:
            pass
    _thumb_mem.clear()
    return n


# --------------------------------------------------------------------------- 重复图
def dhash(path: str | Path, hash_size: int = 8) -> str | None:
    """差值哈希：缩放 → 灰度 → 相邻像素比较。对缩放/轻微压缩不敏感。"""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("L").resize((hash_size + 1, hash_size))
            px = list(im.getdata())
        bits = 0
        idx = 0
        for row in range(hash_size):
            for col in range(hash_size):
                left = px[row * (hash_size + 1) + col]
                right = px[row * (hash_size + 1) + col + 1]
                if left > right:
                    bits |= 1 << idx
                idx += 1
        return f"{bits:016x}"
    except Exception:
        return None


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def find_duplicates(files: list[Path], threshold: int = 6, progress=None
                    ) -> list[list[Path]]:
    hashes: list[tuple[Path, str]] = []
    for i, f in enumerate(files):
        if progress:
            progress(i, len(files), f.name)
        h = dhash(f)
        if h:
            hashes.append((f, h))
    groups: list[list[Path]] = []
    used: set[int] = set()
    for i in range(len(hashes)):
        if i in used:
            continue
        group = [hashes[i][0]]
        for j in range(i + 1, len(hashes)):
            if j in used:
                continue
            if hamming(hashes[i][1], hashes[j][1]) <= threshold:
                group.append(hashes[j][0])
                used.add(j)
        if len(group) > 1:
            used.add(i)
            groups.append(group)
    return groups


# --------------------------------------------------------------------------- 批量处理
@dataclass
class BatchResult:
    ok: int = 0
    failed: list[tuple[str, str]] = None
    outputs: list[str] = None

    def __post_init__(self):
        self.failed = self.failed or []
        self.outputs = self.outputs or []


def _open_pil(path: Path):
    from PIL import Image
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    im = Image.open(path)
    im.load()
    return im


def batch_rename(files: list[Path], pattern: str = "{name}_{nnn}", start: int = 1,
                 dry_run: bool = True) -> list[tuple[Path, Path]]:
    """pattern 支持 {name} {n} {nnn} {date} {ext} {parent}。dry_run=True 只算预览。"""
    plan: list[tuple[Path, Path]] = []
    for i, f in enumerate(files):
        try:
            new_name = pattern.format(
                name=f.stem,
                n=start + i,
                nnn=f"{start + i:03d}",
                date=datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y%m%d"),
                ext=f.suffix.lstrip("."),
                parent=f.parent.name,
            )
            if not new_name.lower().endswith(f.suffix.lower()):
                new_name += f.suffix
            target = f.with_name(new_name)
            if target != f:
                plan.append((f, target))
        except Exception:
            continue
    if dry_run:
        return plan
    done = []
    for src, dst in plan:
        try:
            if dst.exists():
                stem, suffix, k = dst.stem, dst.suffix, 1
                while dst.exists():
                    dst = dst.with_name(f"{stem}({k}){suffix}")
                    k += 1
            src.rename(dst)
            # 返回真正落盘的名字（预览里的目标名可能撞车被加了 (1)），
            # 失败的条目不再算进成功数。
            done.append((src, dst))
        except Exception:
            continue
    return done


def batch_convert(files: list[Path], out_dir: Path, fmt: str = "png",
                  quality: int = 92, progress=None) -> BatchResult:
    res = BatchResult()
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = fmt.lower().lstrip(".")
    from PIL import Image as PILImage
    for i, f in enumerate(files):
        if progress:
            progress(i, len(files), f.name)
        try:
            im = _open_pil(f)
            target = out_dir / f"{f.stem}.{fmt}"
            k = 1
            while target.exists():
                target = out_dir / f"{f.stem}({k}).{fmt}"
                k += 1
            if fmt in ("jpg", "jpeg"):
                if im.mode in ("RGBA", "LA", "P"):
                    bg = im.convert("RGBA")
                    canvas = PILImage.new("RGB", bg.size, (255, 255, 255))
                    canvas.paste(bg, mask=bg.split()[-1])
                    canvas.save(target, "JPEG", quality=quality, optimize=True)
                else:
                    im.convert("RGB").save(target, "JPEG", quality=quality, optimize=True)
            elif fmt == "webp":
                im.save(target, "WEBP", quality=quality)
            else:
                im.save(target, fmt.upper())
            res.outputs.append(str(target))
            res.ok += 1
        except Exception as exc:
            res.failed.append((str(f), str(exc)))
    return res


def batch_resize(files: list[Path], out_dir: Path, max_side: int | None = None,
                 width: int | None = None, height: int | None = None,
                 keep_ratio: bool = True, progress=None) -> BatchResult:
    res = BatchResult()
    out_dir.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    for i, f in enumerate(files):
        if progress:
            progress(i, len(files), f.name)
        try:
            im = _open_pil(f)
            if keep_ratio:
                if max_side:
                    im.thumbnail((max_side, max_side), Image.LANCZOS)
                elif width and height:
                    im.thumbnail((width, height), Image.LANCZOS)
                elif width:
                    im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
                elif height:
                    im = im.resize((round(im.width * height / im.height), height), Image.LANCZOS)
            else:
                im = im.resize((width or im.width, height or im.height), Image.LANCZOS)
            target = out_dir / f.name
            k = 1
            while target.exists():
                target = out_dir / f"{f.stem}({k}){f.suffix}"
                k += 1
            if f.suffix.lower() in (".jpg", ".jpeg"):
                im.convert("RGB").save(target, quality=92, optimize=True)
            else:
                im.save(target)
            res.outputs.append(str(target))
            res.ok += 1
        except Exception as exc:
            res.failed.append((str(f), str(exc)))
    return res


def batch_compress(files: list[Path], out_dir: Path, target_kb: int = 300,
                   progress=None) -> BatchResult:
    """二分找质量系数，逼近目标体积（JPEG 下最常见需求）。"""
    res = BatchResult()
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, f in enumerate(files):
        if progress:
            progress(i, len(files), f.name)
        try:
            im = _open_pil(f)
            if im.mode != "RGB":
                im = im.convert("RGB")
            target = out_dir / f"{f.stem}.jpg"
            k = 1
            while target.exists():
                target = out_dir / f"{f.stem}({k}).jpg"
                k += 1
            # 二分质量系数，并记住"最接近目标体积"的那一次
            # （原来只记 mid，循环结束时落盘的可能反而是最差的一档）
            lo, hi = 10, 95
            best_q, best_gap = 60, None
            last_q = 60
            for _ in range(8):
                mid = (lo + hi) // 2
                im.save(target, "JPEG", quality=mid, optimize=True)
                kb = target.stat().st_size / 1024
                last_q = mid
                gap = abs(kb - target_kb)
                if best_gap is None or gap < best_gap:
                    best_q, best_gap = mid, gap
                if kb > target_kb:
                    hi = mid - 1
                else:
                    lo = mid + 1
                if gap < target_kb * 0.08:
                    break
            if best_q != last_q:
                im.save(target, "JPEG", quality=best_q, optimize=True)
            res.outputs.append(str(target))
            res.ok += 1
        except Exception as exc:
            res.failed.append((str(f), str(exc)))
    return res


def human_size(n: float) -> str:
    if n < 1024:
        return f"{n:.0f} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} TB"
