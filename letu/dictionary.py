"""乐图 LeTu — 选词查词典。

三级兜底，按"快 → 全 → 兜得住"排列：

1. **本地词库**（可选）：`%APPDATA%\\LeTu\\ecdict.csv`（ECDICT 开源英汉词典，
   ~70 万词条）。有它就能离线查，且直接给中文释义。没装也能用，只是走下一级。
2. **在线词典**：dictionaryapi.dev，免密钥，给英英释义 + 音标 + 例句。
3. **翻译兜底**：把词丢给已有翻译引擎，至少能给出中文意思，不会"查不到"。

对中文词条：先用翻译引擎转成英文再查，同时把中文原词显示出来，
因为本地/在线英汉资源都是英文为键。

所有网络请求都带超时，且只在后台线程调用（`lookup` 是阻塞函数）。
"""
from __future__ import annotations

import csv
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import data_dir

CACHE_FILE = data_dir() / "dict_cache.json"
ECDICT_FILE = data_dir() / "ecdict.csv"
UA = "LeTu/2.0 (dictionary lookup)"
TIMEOUT = 6

_CJK = re.compile(r"[\u3400-\u9fff]")


@dataclass
class Sense:
    pos: str = ""
    text: str = ""


@dataclass
class Entry:
    word: str
    phonetic: str = ""
    senses: list[Sense] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    translation: str = ""      # 中文释义（本地词库 / 翻译兜底）
    source: str = ""           # 来源说明，显示在界面上
    note: str = ""             # 查不到时的提示

    def is_empty(self) -> bool:
        return not (self.senses or self.translation or self.examples)


# ---------------------------------------------------------------- 缓存
_cache: dict[str, dict] = {}


def _load_cache() -> None:
    global _cache
    if _cache:
        return
    try:
        if CACHE_FILE.exists():
            raw = json.loads(CACHE_FILE.read_text("utf-8"))
            if isinstance(raw, dict):
                _cache = raw
    except Exception:
        _cache = {}


def _save_cache() -> None:
    try:
        # 只留最近 300 条，别让缓存文件无限长
        items = list(_cache.items())[-300:]
        CACHE_FILE.write_text(json.dumps(dict(items), ensure_ascii=False), "utf-8")
    except Exception:
        pass


def _entry_to_dict(e: Entry) -> dict:
    return {
        "word": e.word, "phonetic": e.phonetic,
        "senses": [[s.pos, s.text] for s in e.senses],
        "examples": e.examples, "translation": e.translation,
        "source": e.source, "note": e.note,
    }


def _dict_to_entry(d: dict) -> Entry:
    return Entry(
        word=d.get("word", ""), phonetic=d.get("phonetic", ""),
        senses=[Sense(p, t) for p, t in d.get("senses", [])],
        examples=d.get("examples", []), translation=d.get("translation", ""),
        source=d.get("source", ""), note=d.get("note", ""),
    )


# ---------------------------------------------------------------- 本地词库
def local_available() -> bool:
    return ECDICT_FILE.exists() and ECDICT_FILE.stat().st_size > 1024


def _local_lookup(word: str) -> Entry | None:
    """在 ECDICT 里线性扫一遍。

    ECDICT 有 70 万行，整表读进内存要一两百 MB，对看图软件来说太重；
    逐行扫一遍在本机实测 0.3~0.8 秒，只在用户主动查词时发生，可以接受。
    """
    if not local_available():
        return None
    key = word.strip().lower()
    if not key:
        return None
    try:
        with open(ECDICT_FILE, encoding="utf-8", errors="ignore", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if (row.get("word") or "").strip().lower() != key:
                    continue
                e = Entry(word=row.get("word", word), source="本地词库 ECDICT")
                e.phonetic = (row.get("phonetic") or "").strip()
                trans = (row.get("translation") or "").strip()
                if trans:
                    e.translation = trans.replace("\\n", "\n")
                definition = (row.get("definition") or "").strip()
                if definition:
                    for line in definition.split("\\n"):
                        line = line.strip()
                        if line:
                            e.senses.append(Sense("", line))
                return e
    except Exception:
        return None
    return None


# ---------------------------------------------------------------- 在线词典
def _online_lookup(word: str) -> Entry | None:
    url = ("https://api.dictionaryapi.dev/api/v2/entries/en/"
           + urllib.parse.quote(word.strip()))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = json.loads(resp.read().decode("utf-8", "ignore"))
    except Exception:
        return None
    if not isinstance(raw, list) or not raw:
        return None
    first = raw[0] if isinstance(raw[0], dict) else {}
    e = Entry(word=first.get("word", word), source="在线词典 dictionaryapi.dev")
    e.phonetic = (first.get("phonetic") or "").strip()
    if not e.phonetic:
        for ph in first.get("phonetics", []) or []:
            if isinstance(ph, dict) and ph.get("text"):
                e.phonetic = ph["text"]
                break
    for m in first.get("meanings", []) or []:
        pos = (m.get("partOfSpeech") or "").strip()
        for d in (m.get("definitions") or [])[:3]:
            text = (d.get("definition") or "").strip()
            if text:
                e.senses.append(Sense(pos, text))
            ex = (d.get("example") or "").strip()
            if ex and len(e.examples) < 3:
                e.examples.append(ex)
    return e if not e.is_empty() else None


# ---------------------------------------------------------------- 翻译兜底
def _translate_fallback(word: str) -> Entry:
    from . import translate as tr

    src, tgt = ("en", "zh-CN") if not _CJK.search(word) else ("zh-CN", "en")
    e = Entry(word=word, source="翻译引擎")
    try:
        translator = tr.Translator()
        # Translator 是门面类，只有 translate()；translate_one() 属于各引擎。
        # 以前这里调用不存在的方法，中文查词 / 断网兜底必然抛 AttributeError。
        out = translator.translate(word, src, tgt).text
        out = (out or "").strip()
        if out and out.lower() != word.lower():
            if src == "en":
                e.translation = out
            else:
                e.translation = f"英文：{out}"
                e.senses.append(Sense("", "中文原词没有本地词库，以上是它的英文对应"))
    except Exception as exc:
        e.note = f"翻译兜底也失败了：{exc}"
    if e.is_empty() and not e.note:
        e.note = "没查到这个词，可能是拼写错误，或者需要联网。"
    return e


# ---------------------------------------------------------------- 对外接口
def lookup(word: str) -> Entry:
    """查词（阻塞）。必须在后台线程调用。"""
    word = (word or "").strip().strip(".,;:!?()[]{}<>\"'“”‘’")
    if not word:
        return Entry(word="", note="没有选中任何单词")
    if len(word) > 40 or len(word.split()) > 3:
        return Entry(word=word, note="选中的内容太长了，选一个词或短语再查")

    _load_cache()
    key = word.lower()
    if key in _cache:
        return _dict_to_entry(_cache[key])

    entry: Entry | None = None
    if _CJK.search(word):
        # 中文 → 先翻成英文，再拿英文去查英英释义，两边都展示
        entry = _translate_fallback(word)
        eng_guess = (entry.translation or "").replace("英文：", "").strip()
        if eng_guess and not _CJK.search(eng_guess) and " " not in eng_guess:
            extra = _local_lookup(eng_guess) or _online_lookup(eng_guess)
            if extra:
                entry.phonetic = extra.phonetic
                entry.senses.extend(extra.senses[:3])
                entry.examples = extra.examples
                entry.source = f"翻译 + {extra.source}"
    else:
        entry = _local_lookup(word) or _online_lookup(word) or _translate_fallback(word)

    if not entry.is_empty():
        _cache[key] = _entry_to_dict(entry)
        _save_cache()
    return entry


def render_text(entry: Entry) -> str:
    """把词条排成纯文本（结果窗用，不搞花哨排版）。"""
    lines = [entry.word]
    if entry.phonetic:
        lines.append(f"/{entry.phonetic.strip('/')}/")
    lines.append("")
    if entry.translation:
        lines.append("【中文】")
        lines.append(entry.translation)
        lines.append("")
    if entry.senses:
        lines.append("【释义】")
        for s in entry.senses[:8]:
            lines.append(f"{s.pos + '  ' if s.pos else ''}{s.text}")
        lines.append("")
    if entry.examples:
        lines.append("【例句】")
        for ex in entry.examples[:3]:
            lines.append(f"· {ex}")
        lines.append("")
    if entry.note:
        lines.append(entry.note)
    if entry.source:
        lines.append(f"— 来源：{entry.source}")
    return "\n".join(lines).strip()


def install_hint() -> str:
    """本地词库缺失时给出的说明（不自动下载，避免偷偷联网拉几十兆）。"""
    return (f"想要离线查词，可以把 ECDICT 的 ecdict.csv 放到：\n{ECDICT_FILE}\n"
            "（开源英汉词典，约 70 万词条；不放也能用，会自动走在线词典。）")
