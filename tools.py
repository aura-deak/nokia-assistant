"""词典与搜索：走免费公开 API，无需密钥。
- 词典：有道 jsonapi（英汉/汉英双向，含音标、词性、释义）
- 翻译：Google gtx（自动识别源语言，中英文互译），失败回退 MyMemory
- 搜索：SearXNG（format=json 的 API，不再抓搜索引擎结果页；
  自托管实例地址由 config.json 的 searxng_url 配置，测试/开发时
  可指向本地 docker 实例）
固定域名硬编码，不把用户输入拼进 URL 主机部分，无 SSRF 面。"""

import json
import os
import re
import time
import requests
from urllib.parse import quote

from flask import Blueprint, render_template, request

from helpers import login_required, msg_page

bp = Blueprint("tools", __name__)

TIMEOUT = (6, 15)
UA = "Mozilla/5.0 (Linux; U; Android 4.1) AppleWebKit/534.30 (KHTML, like Gecko)"

# SearXNG 实例地址：环境变量优先，其次 config.json 的 searxng_url。
_DEFAULT_SEARXNG = "http://127.0.0.1:8888"
_CFG_CACHE = {"ts": 0, "url": None}
_CFG_TTL = 5          # 秒，与 browse 节的做法一致：改完免重启


def _searxng_url():
    env = os.environ.get("SEARXNG_URL")
    if env:
        return env.rstrip("/")
    now = time.time()
    if _CFG_CACHE["url"] is None or now - _CFG_CACHE["ts"] > _CFG_TTL:
        _CFG_CACHE["url"] = _DEFAULT_SEARXNG
        try:
            with open("config.json", encoding="utf-8") as f:
                cfg = json.load(f)
            u = cfg.get("searxng_url")
            if isinstance(u, str) and u.strip():
                _CFG_CACHE["url"] = u.strip().rstrip("/")
        except (OSError, ValueError):
            pass
        _CFG_CACHE["ts"] = now
    return _CFG_CACHE["url"]


def _clean_query(q, limit=60):
    """只允许常见字符（含中文），长度压到 limit，去掉控制字符。"""
    q = (q or "").strip()[:limit]
    return re.sub(r"[\x00-\x1f\x7f]", "", q)


def _flatten_i(items):
    """有道释义 i 字段是 str 与 {'#text':..} 的混合列表，拼成纯文本。"""
    parts = []
    for it in items or []:
        if isinstance(it, str):
            parts.append(it)
        elif isinstance(it, dict):
            parts.append(str(it.get("#text", "")))
    return "".join(parts).strip()


def _parse_dict(word):
    r = requests.get("https://dict.youdao.com/jsonapi", params={"q": word},
                     headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    out = {"word": (data.get("input") or word).strip(),
           "phonetic": "", "senses": [], "not_found": False}
    # ec = 英汉（英文词），ce = 汉英（中文词）
    node = None
    for key in ("ec", "ce"):
        w = (data.get(key) or {}).get("word")
        if w:
            node = w[0]
            break
    if node is None:
        out["not_found"] = True
        return out
    uk = (node.get("ukphone") or "").strip()
    us = (node.get("usphone") or "").strip()
    if uk and us:
        out["phonetic"] = "英 /%s/  美 /%s/" % (uk, us)
    elif uk or us:
        out["phonetic"] = "/%s/" % (uk or us)
    for tr in node.get("trs", [])[:8]:
        first = (tr.get("tr") or [{}])[0]
        text = _flatten_i(first.get("l", {}).get("i", []))
        if text:
            out["senses"].append(text)
    if not out["senses"]:
        out["not_found"] = True
    return out


def _has_cjk(text):
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _translate(text):
    """含中文译英文，否则译中文；gtx 为主，失败回退 MyMemory。"""
    to_en = _has_cjk(text)
    tl = "en" if to_en else "zh-CN"
    # 1) Google gtx（自动识别源语言）
    try:
        r = requests.get("https://translate.googleapis.com/translate_a/single",
                         params={"client": "gtx", "sl": "auto", "tl": tl,
                                 "dt": "t", "q": text},
                         headers={"User-Agent": UA}, timeout=TIMEOUT)
        if r.status_code == 200:
            data = r.json()
            parts = [seg[0] for seg in (data[0] or []) if seg and seg[0]]
            if parts:
                return {"text": "".join(parts), "from": data[2] if len(data) > 2 else ""}
    except (requests.exceptions.RequestException, ValueError, IndexError):
        pass
    # 2) MyMemory 回退
    langpair = ("zh-CN|en" if to_en else "en|zh-CN")
    r = requests.get("https://api.mymemory.translated.net/get",
                     params={"q": text, "langpair": langpair},
                     headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    return {"text": data["responseData"]["translatedText"], "from": "mymemory"}


def _searxng_search(q):
    """走 SearXNG 的 JSON API（format=json），返回前 8 条结果。
    点开结果由网页辅助浏览打开（沿用原维基搜索的出口）。"""
    r = requests.get(_searxng_url() + "/search",
                     params={"q": q, "format": "json", "language": "zh-CN"},
                     headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    hits = []
    for it in data.get("results", [])[:8]:
        title = (it.get("title") or "").strip()
        url = (it.get("url") or "").strip()
        if not title or not url.startswith(("http://", "https://")):
            continue
        snip = re.sub(r"<[^>]+>", "", it.get("content") or "")[:160]
        hits.append({"title": title[:80], "snip": snip,
                     "url": "/browse?url=" + quote(url, safe="")})
    return hits


@bp.route("/dict", methods=["GET", "POST"])
@login_required
def dictionary():
    word = _clean_query(request.values.get("q"), 60)
    trans_in = _clean_query(request.values.get("t"), 500)
    trans = None
    if trans_in:
        try:
            trans = _translate(trans_in)
        except (requests.exceptions.RequestException, ValueError, KeyError):
            trans = {"text": "翻译接口暂时不可用，请稍后再试。", "from": ""}
        trans["in"] = trans_in
    if not word:
        return render_template("tools/dict.html", result=None, word="", trans=trans)
    try:
        result = _parse_dict(word)
    except requests.exceptions.RequestException:
        return msg_page("查询失败", ["词典接口暂时不可用，请稍后再试。"], back="/dict")
    except ValueError:
        return msg_page("查询失败", ["词典接口返回异常，请稍后再试。"], back="/dict")
    if result is None:
        result = {"word": word, "phonetic": "", "senses": [],
                  "not_found": True}
    return render_template("tools/dict.html", result=result, word=word, trans=trans)


@bp.route("/search", methods=["GET", "POST"])
@login_required
def search():
    q = (request.values.get("q") or "").strip()[:100]
    if not q:
        return render_template("tools/search.html", hits=None, q="")
    try:
        hits = _searxng_search(q)
    except requests.exceptions.RequestException:
        return msg_page("搜索失败", ["搜索接口暂时不可用，请稍后再试。"], back="/search")
    except ValueError:
        return msg_page("搜索失败", ["搜索接口返回异常，请稍后再试。"], back="/search")
    return render_template("tools/search.html", hits=hits, q=q)
