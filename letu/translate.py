"""乐图 LeTu — 翻译子系统。

引擎插件化：每个引擎只需实现 translate_batch(texts, src, tgt) -> list[str]，
上层（文本/截图/文档/网页/语音）全部复用同一个 Translator 门面，因此新增一个
引擎 = 新增一个类 + 注册一行，其他功能自动获得该引擎。

内置引擎：
    · 谷歌翻译（免密钥，网页接口，量大时会限流）
    · MyMemory（免密钥，兜底）
    · 腾讯云 TMT（需 SecretId/Key，国内速度快、中文质量好）
    · 百度翻译（需 APPID/密钥）
    · DeepL（需 API Key，欧语质量最好）
    · 离线 Argos（需先安装 argostranslate 并下载语言包，断网可用）

术语库在翻译前用占位符替换，翻译后回填，保证专业词不被引擎改写。
"""
from __future__ import annotations

import hashlib
import hmac
import html as html_mod
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from .config import data_dir, settings

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

LANGS: list[tuple[str, str]] = [
    ("auto", "自动检测"), ("zh-CN", "简体中文"), ("zh-TW", "繁体中文"), ("en", "英语"),
    ("ja", "日语"), ("ko", "韩语"), ("fr", "法语"), ("de", "德语"), ("es", "西班牙语"),
    ("ru", "俄语"), ("pt", "葡萄牙语"), ("it", "意大利语"), ("ar", "阿拉伯语"),
    ("th", "泰语"), ("vi", "越南语"), ("id", "印尼语"), ("ms", "马来语"),
    ("tr", "土耳其语"), ("nl", "荷兰语"), ("pl", "波兰语"), ("hi", "印地语"),
    ("uk", "乌克兰语"), ("sv", "瑞典语"), ("he", "希伯来语"),
]
LANG_NAME = dict(LANGS)


def _http(url: str, data: bytes | None = None, headers: dict | None = None,
          timeout: float | None = None) -> bytes:
    hdr = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if headers:
        hdr.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdr,
                                 method="POST" if data is not None else "GET")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout or settings.translate.get("timeout", 12),
                                    context=ctx) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络不可达：{exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise RuntimeError(f"网络超时：{exc}") from exc


# --------------------------------------------------------------------------- 引擎
class Engine:
    name = "base"
    needs_key = False
    max_workers = 4

    def ready(self) -> tuple[bool, str]:
        return True, ""

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        raise NotImplementedError

    def translate_batch(self, texts: list[str], src: str, tgt: str) -> list[str]:
        if not texts:
            return []
        workers = min(self.max_workers, max(1, len(texts)))
        if workers <= 1:
            return [self.translate_one(t, src, tgt) for t in texts]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(lambda t: self.translate_one(t, src, tgt), texts))


class GoogleWebEngine(Engine):
    name = "谷歌翻译（免密钥）"
    max_workers = 4

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        if not text.strip():
            return text
        params = urllib.parse.urlencode({
            "client": "gtx", "sl": "auto" if src == "auto" else src,
            "tl": tgt, "dt": "t", "q": text,
        })
        raw = _http(f"https://translate.googleapis.com/translate_a/single?{params}")
        data = json.loads(raw.decode("utf-8", "ignore"))
        parts = [seg[0] for seg in (data[0] or []) if seg and seg[0]]
        return "".join(parts) or text


class MyMemoryEngine(Engine):
    name = "MyMemory（免密钥兜底）"
    max_workers = 3

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        if not text.strip():
            return text
        pair = f"{'en' if src == 'auto' else src}|{tgt}"
        params = urllib.parse.urlencode({"q": text[:480], "langpair": pair})
        raw = _http(f"https://api.mymemory.translated.net/get?{params}")
        data = json.loads(raw.decode("utf-8", "ignore"))
        return (data.get("responseData") or {}).get("translatedText") or text


class TencentEngine(Engine):
    name = "腾讯云 TMT"
    needs_key = True
    max_workers = 2
    _MAP = {"zh-CN": "zh", "zh-TW": "zh-TW", "en": "en", "ja": "ja", "ko": "ko",
            "fr": "fr", "de": "de", "es": "es", "ru": "ru", "pt": "pt", "it": "it",
            "auto": "auto"}

    def ready(self):
        cid = settings.translate.get("qcloud_secret_id", "").strip()
        key = settings.translate.get("qcloud_secret_key", "").strip()
        return (bool(cid and key), "未配置 SecretId / SecretKey（腾讯云控制台 → 访问管理 → API 密钥）")

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        cid = settings.translate["qcloud_secret_id"].strip()
        ckey = settings.translate["qcloud_secret_key"].strip()
        region = settings.translate.get("qcloud_region") or "ap-guangzhou"
        host, service, action, version = "tmt.tencentcloudapi.com", "tmt", "TextTranslate", "2018-03-21"
        payload = json.dumps({
            "SourceText": text,
            "Source": self._MAP.get(src, src),
            "Target": self._MAP.get(tgt, tgt),
            "ProjectId": 0,
        }, ensure_ascii=False)
        ts = int(time.time())
        date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        ct = "application/json; charset=utf-8"
        # TC3 规范：header 名称小写，值必须与真实请求头一致（TextTranslate）。
        # 以前写成 action.lower()，服务端重建 CanonicalRequest 时值对不上，签名必然失败。
        canonical_headers = f"content-type:{ct}\nhost:{host}\nx-tc-action:{action}\n"
        signed_headers = "content-type;host;x-tc-action"
        hashed_payload = hashlib.sha256(payload.encode()).hexdigest()
        canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{hashed_payload}"
        scope = f"{date}/{service}/tc3_request"
        string_to_sign = (f"TC3-HMAC-SHA256\n{ts}\n{scope}\n"
                          f"{hashlib.sha256(canonical_request.encode()).hexdigest()}")

        def _sign(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode(), hashlib.sha256).digest()

        secret_date = _sign(f"TC3{ckey}".encode(), date)
        secret_service = _sign(secret_date, service)
        secret_signing = _sign(secret_service, "tc3_request")
        signature = hmac.new(secret_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
        auth = (f"TC3-HMAC-SHA256 Credential={cid}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}")
        raw = _http(f"https://{host}", payload.encode(), {
            "Authorization": auth, "Content-Type": ct, "Host": host,
            "X-TC-Action": action, "X-TC-Version": version,
            "X-TC-Timestamp": str(ts), "X-TC-Region": region,
        })
        data = json.loads(raw.decode())
        resp = data.get("Response", {})
        if "Error" in resp:
            raise RuntimeError(resp["Error"].get("Message", "腾讯云返回错误"))
        return resp.get("TargetText") or text


class BaiduEngine(Engine):
    name = "百度翻译"
    needs_key = True
    max_workers = 2
    _MAP = {"zh-CN": "zh", "zh-TW": "cht", "en": "en", "ja": "jp", "ko": "kor",
            "fr": "fra", "de": "de", "es": "spa", "ru": "ru", "pt": "pt", "it": "it",
            "auto": "auto"}

    def ready(self):
        appid = settings.translate.get("baidu_appid", "").strip()
        key = settings.translate.get("baidu_key", "").strip()
        return (bool(appid and key), "未配置百度翻译 APPID / 密钥")

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        appid = settings.translate["baidu_appid"].strip()
        key = settings.translate["baidu_key"].strip()
        salt = str(uuid.uuid4().int)[:10]
        sign = hashlib.md5((appid + text + salt + key).encode()).hexdigest()
        body = urllib.parse.urlencode({
            "q": text, "from": self._MAP.get(src, src), "to": self._MAP.get(tgt, tgt),
            "appid": appid, "salt": salt, "sign": sign,
        }).encode()
        data = json.loads(_http("https://fanyi-api.baidu.com/api/trans/vip/translate",
                                body, {"Content-Type": "application/x-www-form-urlencoded"}
                                ).decode())
        if "error_code" in data:
            raise RuntimeError(f"百度错误 {data['error_code']}: {data.get('error_msg')}")
        return "".join(item["dst"] for item in data.get("trans_result", [])) or text


class DeepLEngine(Engine):
    name = "DeepL"
    needs_key = True
    max_workers = 2

    def ready(self):
        return (bool(settings.translate.get("deepl_key", "").strip()),
                "未配置 DeepL API Key")

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        key = settings.translate["deepl_key"].strip()
        endpoint = ("https://api-free.deepl.com/v2/translate"
                    if key.endswith(":fx") else "https://api.deepl.com/v2/translate")
        tmap = {"zh-CN": "ZH", "zh-TW": "ZH", "en": "EN", "ja": "JA", "ko": "KO"}
        payload = [("text", text), ("target_lang", tmap.get(tgt, tgt.upper()))]
        if src != "auto":
            payload.append(("source_lang", tmap.get(src, src.upper())))
        body = urllib.parse.urlencode(payload).encode()
        data = json.loads(_http(endpoint, body, {
            "Authorization": f"DeepL-Auth-Key {key}",
            "Content-Type": "application/x-www-form-urlencoded",
        }).decode())
        return data["translations"][0]["text"]


class ArgosEngine(Engine):
    """完全离线。需 pip install argostranslate 并下载语言包。"""
    name = "离线引擎 (Argos)"
    max_workers = 1

    def ready(self):
        try:
            import argostranslate.translate  # noqa: F401
            return True, ""
        except Exception:
            return False, ("未安装离线引擎。执行：\n"
                           "  pip install argostranslate\n"
                           "下载语言包后即可断网翻译")

    def translate_one(self, text: str, src: str, tgt: str) -> str:
        from argostranslate import translate as argos
        s = "en" if src == "auto" else src.split("-")[0]
        t = tgt.split("-")[0]
        return argos.translate(text, s, t) or text


ENGINES: list[Engine] = [GoogleWebEngine(), MyMemoryEngine(), TencentEngine(),
                         BaiduEngine(), DeepLEngine(), ArgosEngine()]
ENGINE_NAMES = [e.name for e in ENGINES]


def get_engine(name: str | None = None) -> Engine:
    target = name or settings.translate.get("engine", "google_web")
    for e in ENGINES:
        if e.name == target or target in e.name.lower():
            return e
    for e in ENGINES:
        if not e.needs_key:
            return e
    return ENGINES[0]


# --------------------------------------------------------------------------- 术语库
class Glossary:
    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "glossary.json")
        self.terms: dict[str, str] = {}
        self.load()

    def load(self):
        try:
            if self.path.exists():
                self.terms = json.loads(self.path.read_text("utf-8"))
        except Exception:
            self.terms = {}

    def save(self):
        try:
            self.path.write_text(json.dumps(self.terms, ensure_ascii=False, indent=2), "utf-8")
        except Exception:
            pass

    def protect(self, text: str) -> tuple[str, dict[str, str]]:
        """把术语替换成 ⟦n⟧ 占位符，避开引擎改写。长词优先，避免子串冲突。"""
        mapping: dict[str, str] = {}
        out = text
        for i, (term, target) in enumerate(sorted(self.terms.items(),
                                                  key=lambda kv: -len(kv[0]))):
            if term and term in out:
                token = f"⟦{i}⟧"
                out = out.replace(term, token)
                mapping[token] = target
        return out, mapping

    @staticmethod
    def restore(text: str, mapping: dict[str, str]) -> str:
        out = text
        for token, target in mapping.items():
            out = out.replace(token, target)
            # 部分引擎会把 ⟦ ⟧ 转成别的字符，做一次兼容
            out = out.replace(token.replace("⟦", "[").replace("⟧", "]"), target)
        return out


glossary = Glossary()


# --------------------------------------------------------------------------- 门面
@dataclass
class TranslationResult:
    text: str
    engine: str
    elapsed: float
    source_lang: str = ""


class Translator:
    """门面：选引擎 → 套术语库 → 失败自动换下一个免密钥引擎重试。"""

    def __init__(self, engine: Engine | None = None, fallback: bool = True):
        self.engine = engine or get_engine()
        self.fallback = fallback
        self._cache: dict[tuple[str, str, str, str], str] = {}

    def _fallbacks(self) -> list[Engine]:
        if not self.fallback:
            return []
        out = []
        for e in ENGINES:
            if e.name == self.engine.name or e.needs_key:
                continue
            ok, _why = e.ready()
            if ok:
                out.append(e)
        return out

    def translate(self, text: str, src: str | None = None, tgt: str | None = None,
                  use_glossary: bool | None = None) -> TranslationResult:
        src = src or settings.translate.get("source", "auto")
        tgt = tgt or settings.translate.get("target", "zh-CN")
        start = time.perf_counter()
        if not text.strip():
            return TranslationResult("", self.engine.name, 0.0)
        key = (self.engine.name, src, tgt, text)
        if key in self._cache:
            return TranslationResult(self._cache[key], self.engine.name,
                                     time.perf_counter() - start)

        use_glossary = settings.translate.get("glossary", True) if use_glossary is None else use_glossary
        payload, mapping = glossary.protect(text) if use_glossary else (text, {})
        last_err: Exception | None = None
        for eng in [self.engine, *self._fallbacks()]:
            try:
                out = eng.translate_one(payload, src, tgt)
                if mapping:
                    out = Glossary.restore(out, mapping)
                self._cache[key] = out
                if len(self._cache) > 4000:
                    self._cache.clear()
                return TranslationResult(out, eng.name, time.perf_counter() - start)
            except Exception as exc:   # noqa: BLE001 —— 换引擎重试是设计意图
                last_err = exc
        raise RuntimeError(str(last_err or "所有翻译引擎都不可用"))

    def translate_batch(self, texts: list[str], src: str | None = None,
                        tgt: str | None = None) -> list[str]:
        src = src or settings.translate.get("source", "auto")
        tgt = tgt or settings.translate.get("target", "zh-CN")
        if not texts:
            return []
        use_glossary = settings.translate.get("glossary", True)
        payloads: list[str] = []
        maps: list[dict[str, str]] = []
        for t in texts:
            if not t.strip():
                payloads.append(t)
                maps.append({})
                continue
            p, m = glossary.protect(t) if use_glossary else (t, {})
            payloads.append(p)
            maps.append(m)

        translated = None
        last_err: Exception | None = None
        for eng in [self.engine, *self._fallbacks()]:
            try:
                translated = eng.translate_batch(payloads, src, tgt)
                break
            except Exception as exc:   # noqa: BLE001
                last_err = exc
        if translated is None:
            raise RuntimeError(str(last_err or "所有翻译引擎都不可用"))
        return [Glossary.restore(t, m) if m else t for t, m in zip(translated, maps)]


# --------------------------------------------------------------------------- 文档翻译
def translate_docx(src_path: Path, dst_path: Path, translator: Translator,
                   src: str, tgt: str, bilingual: bool = False) -> int:
    """保留段落样式与表格结构；bilingual=True 时原文段落后追加译文段落。"""
    import copy
    from docx import Document

    doc = Document(str(src_path))
    count = 0

    def handle_paragraphs(paragraphs):
        nonlocal count
        for p in paragraphs:
            raw = p.text
            if not raw.strip():
                continue
            out = translator.translate(raw, src, tgt).text
            count += 1
            if bilingual:
                new_p = copy.deepcopy(p._p)
                p._p.addnext(new_p)
                from docx.text.paragraph import Paragraph
                np = Paragraph(new_p, p._parent)
                for r in list(np.runs)[1:]:
                    r._r.getparent().remove(r._r)
                if np.runs:
                    np.runs[0].text = out
                else:
                    np.add_run(out)
            else:
                if p.runs:
                    p.runs[0].text = out
                    for r in p.runs[1:]:
                        r.text = ""
                else:
                    p.add_run(out)

    handle_paragraphs(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                handle_paragraphs(cell.paragraphs)
    doc.save(str(dst_path))
    return count


def translate_pptx(src_path: Path, dst_path: Path, translator: Translator,
                   src: str, tgt: str) -> int:
    from pptx import Presentation
    prs = Presentation(str(src_path))
    count = 0
    for slide in prs.slides:
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            for para in shape.text_frame.paragraphs:
                raw = "".join(r.text for r in para.runs)
                if not raw.strip():
                    continue
                out = translator.translate(raw, src, tgt).text
                count += 1
                if para.runs:
                    para.runs[0].text = out
                    for r in para.runs[1:]:
                        r.text = ""
                else:
                    para.add_run().text = out
    prs.save(str(dst_path))
    return count


CJK_FONTS = [
    r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\Deng.ttf",
]


def translate_pdf(src_path: Path, dst_path: Path, translator: Translator,
                  src: str, tgt: str) -> int:
    """原位覆盖式翻译：用译文覆盖原文文本块，图片/线条/版式保持不动。

    局限（诚实说明）：译文比原文长时可能溢出原文本框，此时自动缩小字号；
    扫描件（图片型 PDF）需先走 OCR 通道。
    """
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    doc = fitz.open(str(src_path))
    font = None
    font_file = ""
    for cand in CJK_FONTS:
        if Path(cand).exists():
            try:
                font = fitz.Font(fontfile=cand)
                font_file = cand
                break
            except Exception:
                continue
    count = 0
    for page in doc:
        blocks = [b for b in page.get_text("blocks") if b[4].strip()]
        if not blocks:
            continue
        texts = [re.sub(r"\s+", " ", b[4]).strip() for b in blocks]
        outs = translator.translate_batch(texts, src, tgt)
        rects = [fitz.Rect(b[:4]) for b in blocks]

        # 先"涂改"掉原文：这样导出的 PDF 里搜到的就是译文，而不是原文叠译文
        for rect in rects:
            page.add_redact_annot(rect, fill=(1, 1, 1))
        try:
            page.apply_redactions(images=getattr(fitz, "PDF_REDACT_IMAGE_NONE", 0))
        except Exception:
            pass

        if font_file:
            try:
                page.insert_font(fontname="letu", fontfile=font_file)
            except Exception:
                pass

        for rect, out in zip(rects, outs):
            base = max(5.0, min(14.0, rect.height * 0.72))
            ok = False
            size = base
            while size >= 4.5:
                try:
                    rc = page.insert_textbox(
                        rect, out, fontsize=size, color=(0, 0, 0), align=0,
                        fontname="letu" if font_file else "china-s", overlay=True)
                    if rc >= 0:
                        ok = True
                        break
                except Exception:
                    break
                size -= 0.5
            if not ok:   # 实在放不下：允许溢出一点点，也不能是空白
                try:
                    page.insert_text((rect.x0, rect.y1 - 1), out, fontsize=4.5,
                                     color=(0, 0, 0), overlay=True,
                                     fontname="letu" if font_file else "china-s")
                except Exception:
                    pass
            count += 1

    try:
        doc.subset_fonts()   # 只嵌入用到的字形，否则一份 PDF 会大十几兆
    except Exception:
        pass
    doc.save(str(dst_path), incremental=False, garbage=4, deflate=True)
    doc.close()
    return count


# --------------------------------------------------------------------------- 网页翻译
class _TextExtract(HTMLParser):
    SKIP = {"script", "style", "noscript", "code", "pre", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens: list[tuple[str, str]] = []   # ('tag'|'text', value)
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        self.tokens.append(("tag", tag))

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        self.tokens.append(("end", tag))

    def handle_data(self, data):
        if self._skip:
            return
        txt = data.strip()
        if txt:
            self.tokens.append(("text", data))


def fetch_page(url: str) -> str:
    raw = _http(url, timeout=20)
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def translate_page(url: str, translator: Translator, src: str, tgt: str,
                   bilingual: bool = True) -> tuple[str, int]:
    """返回 (可直接显示的 HTML, 翻译段数)。不追求像素级还原，追求"能读、能对照"。"""
    html = fetch_page(url)
    parser = _TextExtract()
    parser.feed(html)
    text_idx = [i for i, (k, v) in enumerate(parser.tokens) if k == "text" and len(v.strip()) > 1]
    segments = [parser.tokens[i][1].strip() for i in text_idx]
    if not segments:
        return "<p>该页面没有可翻译的正文（可能是脚本动态渲染）。</p>", 0
    translated = translator.translate_batch(segments, src, tgt)

    title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = html_mod.escape(re.sub(r"\s+", " ", title_m.group(1)).strip()) if title_m else url

    parts = [f"<h2 style='font-family:Microsoft YaHei'>{title}</h2>",
             f"<p style='color:#888;font-size:9pt'>{html_mod.escape(url)} · 共 {len(segments)} 段</p>",
             "<hr>"]
    for orig, trans in zip(segments, translated):
        parts.append(f"<p style='margin:0 0 2px 0;color:#666;font-size:9pt'>"
                     f"{html_mod.escape(orig)}</p>" if bilingual else "")
        parts.append(f"<p style='margin:0 0 12px 0;font-size:11pt;line-height:1.6'>"
                     f"{html_mod.escape(trans)}</p>")
    return "".join(parts), len(segments)


# --------------------------------------------------------------------------- 语音
#
# 朗读分两条腿：
#   1) 神经网络语音（edge-tts，微软 Azure 同款音色：晓晓 / 云希…）。
#      真人感来自韵律模型本身——有轻重、有停顿、有气息，不是逐字念。
#      需要联网；合成一次就缓存成 mp3，同一句再读是秒开。
#   2) Windows 内置 SAPI（离线兜底）。SAPI 的机械感主要来自"一口气念到底"，
#      所以这里按标点切句、句间插 <break>、语速走 SSML，并且显式挑最自然的
#      中文音色（优先 Huihui，而不是系统默认那个）。
#
# 播放用 MCI（winmm），不引入 QtMultimedia：mp3 交给 Windows 自带解码器，
# 停止 / 查询状态各一条命令，跨线程也安全。

_SPEAK_PROC = None
_SPEAK_LOCK = threading.Lock()
_SPEAK_GEN = 0
_MCI_ALIAS = "letu_tts"

# 每种语言挑一个"最像人"的音色
EDGE_VOICES = {
    "zh-CN": "zh-CN-XiaoxiaoNeural",
    "zh-TW": "zh-TW-HsiaoChenNeural",
    "en": "en-US-AriaNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
    "fr": "fr-FR-DeniseNeural",
    "de": "de-DE-KatjaNeural",
    "es": "es-ES-ElviraNeural",
    "ru": "ru-RU-SvetlanaNeural",
}

# SAPI 音色优先级（越前越自然），系统里没有就顺延
SAPI_PREFER = {
    "zh-CN": ["Huihui", "Xiaoxiao", "Yaoyao", "Kangkang"],
    "zh-TW": ["Hanhan", "Zhiwei", "Yating"],
    "en": ["Zira", "Aria", "Jenny", "David", "Mark"],
    "ja": ["Haruka", "Ayumi", "Ichiro"],
    "ko": ["Heami"],
}

_SENT_RE = re.compile(r"[^。！？!?；;，,、\n]+[。！？!?；;，,、]?")


def _winmm():
    import ctypes
    return ctypes.WinDLL("winmm")


def _mci(cmd: str) -> str:
    """执行一条 MCI 命令，返回错误信息（空串表示成功）。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        err = _winmm().mciSendStringW(cmd, buf, 512, 0)
        if err:
            msg = ctypes.create_unicode_buffer(512)
            _winmm().mciGetErrorStringW(err, msg, 512)
            return msg.value or f"MCI error {err}"
        return buf.value or ""
    except Exception as exc:                     # noqa: BLE001
        return str(exc)


def _stop_mci() -> None:
    _mci(f"stop {_MCI_ALIAS}")
    _mci(f"close {_MCI_ALIAS}")


def _play_mp3(path: str) -> bool:
    _stop_mci()
    err = _mci(f'open "{path}" type mpegvideo alias {_MCI_ALIAS}')
    if err:
        err = _mci(f'open "{path}" alias {_MCI_ALIAS}')
    if err:
        return False
    if _mci(f"play {_MCI_ALIAS}"):
        _stop_mci()
        return False
    return True


def _edge_ready() -> bool:
    try:
        import edge_tts  # noqa: F401
        return True
    except Exception:
        return False


def _tts_dir() -> Path:
    d = data_dir() / "tts"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def _cache_file(text: str, voice: str, rate: int) -> Path:
    key = hashlib.sha1(f"{voice}|{rate}|{text}".encode()).hexdigest()[:20]
    return _tts_dir() / f"{key}.mp3"


def _prune_cache(keep: int = 240) -> None:
    try:
        files = sorted(_tts_dir().glob("*.mp3"), key=lambda f: f.stat().st_mtime)
        for f in files[:-keep]:
            f.unlink(missing_ok=True)
    except Exception:
        pass


def _edge_voice(lang: str) -> str:
    return EDGE_VOICES.get(lang) or EDGE_VOICES.get(lang.split("-")[0], EDGE_VOICES["en"])


def _edge_synthesize(text: str, voice: str, rate: int, path: Path) -> bool:
    """同步合成到 mp3；超时 / 断网返回 False 交给 SAPI。"""
    import asyncio

    async def _run():
        import edge_tts
        # rate 是 -10..10 的档位，一档约 8%
        pct = max(-60, min(80, int(rate) * 8))
        comm = edge_tts.Communicate(text, voice, rate=f"{pct:+d}%")
        await comm.save(str(path))

    try:
        asyncio.run(asyncio.wait_for(_run(), timeout=9))
        return path.exists() and path.stat().st_size > 512
    except Exception:
        return False


def _xml_escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


def sapi_ssml(text: str, lang: str, rate: int) -> str:
    """把文本排成"有呼吸"的 SSML：逗号短停、句号长停、段间再长一点。"""
    body: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            body.append('<break time="320ms"/>')
            continue
        for seg in _SENT_RE.findall(line):
            seg = seg.strip()
            if not seg:
                continue
            body.append(_xml_escape(seg))
            if seg.endswith(("。", "！", "？", ".", "!", "?")):
                body.append('<break time="240ms"/>')
            elif seg.endswith(("；", ";", "：", ":")):
                body.append('<break time="200ms"/>')
            elif seg.endswith(("，", ",", "、")):
                body.append('<break time="110ms"/>')
    pct = max(-40, min(60, int(rate) * 5))
    return ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xml:lang="{lang}"><prosody rate="{pct:+d}%" pitch="+2st">'
            + "".join(body) + "</prosody></speak>")


def _ps_quote(path: str) -> str:
    """PowerShell 单引号字符串里的 ' 要写成 ''。"""
    return str(path).replace("'", "''")


def _sapi_script(xml_path: str, plain_path: str, lang: str, rate: int, volume: int) -> str:
    """拼一段 PowerShell：挑音色 → 设语速音量 → SpeakSsml（失败退普通 Speak 原文）。"""
    prefer = SAPI_PREFER.get(lang) or SAPI_PREFER.get(lang.split("-")[0], ["Zira"])
    names = ",".join(prefer)
    culture = {"zh": "zh-CN", "en": "en-US", "ja": "ja-JP", "ko": "ko-KR"}.get(
        lang.split("-")[0], "en-US")
    # SpeakSsml 失败时绝不能把 $x（整段 SSML XML）交给 Speak()，
    # 否则会把 "speak version 1.0 xmlns ..." 当正文念出来。
    return (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$pref='{names}'.Split(',');"
        "foreach($p in $pref){$v=$s.GetInstalledVoices()|"
        "Where-Object{$_.Enabled -and $_.VoiceInfo.Name -like \"*$p*\"}|"
        "Select-Object -First 1; if($v){$s.SelectVoice($v.VoiceInfo.Name);break}};"
        f"if(-not $v){{try{{$s.SelectVoiceByHints('NotSet','NotSet',0,"
        f"[System.Globalization.CultureInfo]::GetCultureInfo('{culture}'))}}catch{{}}}};"
        f"$s.Rate={max(-10, min(10, int(rate)))};$s.Volume={max(0, min(100, int(volume)))};"
        f"$x=Get-Content -Raw -Encoding UTF8 '{_ps_quote(xml_path)}';"
        f"$p=Get-Content -Raw -Encoding UTF8 '{_ps_quote(plain_path)}';"
        "try{$s.SpeakSsml($x)}catch{$s.Speak($p)}"
    )


def _speak_sapi(text: str, lang: str, rate: int, volume: int) -> bool:
    import subprocess
    import tempfile

    xml = sapi_ssml(text, lang, rate)
    stamp = uuid.uuid4().hex
    tmp = Path(tempfile.gettempdir()) / f"letu_ssml_{stamp}.xml"
    plain = Path(tempfile.gettempdir()) / f"letu_plain_{stamp}.txt"
    try:
        # utf-8-sig：PowerShell 5.1 的 -Encoding UTF8 需要 BOM，否则中文乱码
        tmp.write_text(xml, "utf-8-sig")
        plain.write_text(text, "utf-8-sig")
    except Exception:
        tmp.unlink(missing_ok=True)
        plain.unlink(missing_ok=True)
        return False

    script = _sapi_script(str(tmp), str(plain), lang, rate, volume)

    def _cleanup():
        tmp.unlink(missing_ok=True)
        plain.unlink(missing_ok=True)

    def _run():
        global _SPEAK_PROC
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            _cleanup()
            return
        with _SPEAK_LOCK:
            _SPEAK_PROC = proc
        try:
            proc.wait(timeout=180)
        except Exception:
            # 1200 字的中文可能超过 180 秒。超时必须杀掉 PowerShell，
            # 否则它继续念，stop_speaking / 退出都再也拿不到句柄。
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
        _cleanup()
        with _SPEAK_LOCK:
            if _SPEAK_PROC is proc:
                _SPEAK_PROC = None

    threading.Thread(target=_run, daemon=True).start()
    return True


def _speak_edge(text: str, lang: str, rate: int, gen: int) -> bool:
    voice = _edge_voice(lang)
    path = _cache_file(text, voice, rate)
    if path.exists() and path.stat().st_size > 512:
        with _SPEAK_LOCK:
            if _SPEAK_GEN != gen:
                return True
        return _play_mp3(str(path))

    if not _edge_synthesize(text, voice, rate, path):
        path.unlink(missing_ok=True)
        return False
    _prune_cache()
    with _SPEAK_LOCK:
        if _SPEAK_GEN != gen:      # 用户已经点了下一句，这段就别出声
            return True
    return _play_mp3(str(path))


def speak(text: str, lang: str = "zh-CN", rate: int = 0, volume: int = 100) -> bool:
    """朗读一段文字（非阻塞）。

    优先神经网络语音（真人感），不可用或合成失败时回落 SAPI。两条路都支持
    "再点一次先掐掉上一段"，否则连续查词会几个声音叠在一起。

    朗读时长基本等于文本时长，直接在 GUI 线程跑会冻住界面，所以一律丢后台。
    """
    global _SPEAK_GEN
    text = (text or "").strip()
    if not text:
        return False
    text = text[:1200]
    engine = str(getattr(settings, "speak_engine", "auto") or "auto").lower()

    stop_speaking()
    with _SPEAK_LOCK:
        _SPEAK_GEN += 1
        gen = _SPEAK_GEN

    if engine in ("auto", "neural", "edge") and _edge_ready():
        def _worker():
            if _speak_edge(text, lang, int(rate), gen):
                return
            with _SPEAK_LOCK:
                if _SPEAK_GEN != gen:
                    return
            _speak_sapi(text, lang, int(rate), int(volume))
        threading.Thread(target=_worker, daemon=True).start()
        return True

    return _speak_sapi(text, lang, int(rate), int(volume))


def stop_speaking() -> None:
    """掐掉正在朗读的内容（再次朗读 / 关窗 / 点停止时调用）。"""
    global _SPEAK_PROC, _SPEAK_GEN
    with _SPEAK_LOCK:
        proc = _SPEAK_PROC
        _SPEAK_PROC = None
        # 让还在合成 / 排队播放的 edge worker 立刻作废，否则"停止"之后
        # 它仍会 _play_mp3() 把声音放出来。
        _SPEAK_GEN += 1
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
    _stop_mci()


def is_speaking() -> bool:
    proc = _SPEAK_PROC
    if proc is not None and proc.poll() is None:
        return True
    return "playing" in _mci(f"status {_MCI_ALIAS} mode").lower()




def listen(timeout: float = 6.0) -> str:
    """麦克风语音识别。依赖 SpeechRecognition + PyAudio（可选组件）。"""
    try:
        import speech_recognition as sr
    except Exception as exc:
        raise RuntimeError(
            "语音识别需要可选组件：\n    pip install SpeechRecognition pyaudio\n"
            "（识别本身仍走在线服务；没有网络时可用「朗读」功能做反向练习）"
        ) from exc
    rec = sr.Recognizer()
    with sr.Microphone() as source:
        rec.adjust_for_ambient_noise(source, duration=0.4)
        audio = rec.listen(source, timeout=timeout, phrase_time_limit=timeout)
    return rec.recognize_google(audio, language="zh-CN")
