"""AI 对话工具集：给 Pydantic AI agent 挂真实可用的工具。
工具复用站内模块的接口与防护（浏览的 ssrfguard/robots、RSS 缓存、
天气/词典的固定域名），不另起炉灶。
- 所有工具只返回纯文本，长度受控（模型上下文有限）；
- 失败统一抛 ToolFailed，错误信息回给模型让它调整而不是炸掉整轮生成；
- 涉用户的工具（书库/RSS/常用地点）在生成线程里直接用 sqlite 查，
  不依赖 Flask 请求上下文。"""

import re
import socket
import sqlite3
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup
from pydantic_ai.exceptions import ToolFailed

from browse import (_allowed_by_robots, _browse_cfg, _check_host,
                    _clean_and_linearize, _fetch, _is_self, _normalize_url,
                    _searxng_search)
from db import DB_PATH
from rss import _cached_entries
from tools import _parse_dict, _translate
from weather import _geocode, _show

MAX_WEB_CHARS = 4000      # 网页工具返回的最大字符数
MAX_LIST = 6             # 列表类工具最多条数

_LOCAL_HOSTS = None


def _local_hosts():
    """本机地址集合（含本机 hostname 解析结果），用于生成线程里的套娃判断。"""
    global _LOCAL_HOSTS
    if _LOCAL_HOSTS is None:
        hosts = {"localhost", "localhost.localdomain", "127.0.0.1", "::1"}
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                hosts.add(info[4][0].lower())
        except Exception:
            pass
        _LOCAL_HOSTS = hosts
    return _LOCAL_HOSTS


def _db():
    """生成线程里独立开连接（不依赖 Flask g）。"""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _clip(text, limit=MAX_WEB_CHARS):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…（内容过长已截断）"


# ---- 天气 ----

def weather(city: str) -> str:
    """查询城市当前天气与最近三天预报。输入城市名（支持中文，如 北京、上海）。"""
    city = (city or "").strip()[:40]
    if not city:
        raise ToolFailed("城市名不能为空。")
    try:
        cands = _geocode(city)
    except (requests.exceptions.RequestException, ValueError, KeyError):
        raise ToolFailed("天气接口暂时不可用，请稍后再试。")
    if not cands:
        raise ToolFailed("没有找到这个地名：%s，换个写法试试。" % city)
    c = cands[0]
    view, err = _show(c["name"], c["lat"], c["lon"])
    if err or not view:
        raise ToolFailed("天气接口暂时不可用，请稍后再试。")
    d = view.get("data") or {}
    lines = ["%s（%s）当前天气：%s，气温 %s°C，湿度 %s%%，风速 %s km/h" % (
        c["name"], c.get("region") or "?", d.get("desc") or "?",
        d.get("temp"), d.get("humidity"), d.get("wind"))]
    for day in (d.get("days") or [])[:3]:
        lines.append("%s：%s %s°C ~ %s°C" % (
            day.get("date"), day.get("desc"), day.get("min"), day.get("max")))
    if len(cands) > 1:
        lines.append("同名候选：" + "、".join(x["name"] for x in cands[1:4]))
    return "\n".join(lines)


# ---- 词典 / 翻译 ----

def dictionary(word: str) -> str:
    """查单词释义（英汉/汉英双向）。输入英文或中文词。"""
    word = (word or "").strip()[:60]
    if not word:
        raise ToolFailed("要查的词不能为空。")
    try:
        d = _parse_dict(word)
    except (requests.exceptions.RequestException, ValueError, KeyError):
        raise ToolFailed("词典接口暂时不可用，请稍后再试。")
    if d.get("not_found"):
        raise ToolFailed("词典里没有「%s」。" % word)
    lines = [d["word"]]
    if d.get("phonetic"):
        lines.append(d["phonetic"])
    lines.extend(d.get("senses") or [])
    return "\n".join(lines)


def translate(text: str) -> str:
    """翻译文本：含中文译成英文，否则译成中文。"""
    text = (text or "").strip()[:500]
    if not text:
        raise ToolFailed("要翻译的内容不能为空。")
    try:
        r = _translate(text)
    except (requests.exceptions.RequestException, ValueError, KeyError):
        raise ToolFailed("翻译接口暂时不可用，请稍后再试。")
    out = (r.get("text") or "").strip()
    if not out:
        raise ToolFailed("翻译失败，请稍后再试。")
    return out


# ---- 站内搜索 / 网页浏览 ----

def _hit_url(h):
    """_searxng_search 给页面用的链接是站内代理地址，工具里还原成真实网址。"""
    u = h.get("url") or ""
    prefix = "/browse?url="
    if u.startswith(prefix):
        return unquote(u[len(prefix):])
    return u


def web_search(query: str) -> str:
    """站内搜索（SearXNG），返回标题+摘要+链接列表。"""
    q = (query or "").strip()[:100]
    if not q:
        raise ToolFailed("搜索词不能为空。")
    try:
        hits = _searxng_search(q)
    except (requests.exceptions.RequestException, ValueError):
        raise ToolFailed("搜索接口暂时不可用，请稍后再试。")
    if not hits:
        raise ToolFailed("没有找到与「%s」相关的结果。" % q)
    lines = []
    for h in hits[:MAX_LIST]:
        lines.append("%s\n%s\n%s" % (h["title"], h["snip"], _hit_url(h)))
    return _clip("\n\n".join(lines))


def read_webpage(url: str) -> str:
    """抓取一个网页并返回纯文本正文（与站内网页浏览共用防护：
    ssrfguard 地址校验、robots.txt、禁止本站套娃）。"""
    url = _normalize_url(url)
    if not url:
        raise ToolFailed("网址不能为空。")
    # 套娃拦截：生成线程无请求上下文，_is_self 拿不到当前 Host，
    # 这里显式用本机地址集合判断（浏览路由在请求上下文里仍走自己的逻辑）
    p_host = (urlparse(url).hostname or "").lower()
    if _browse_cfg().get("block_self", True) and (
            _is_self(url) or p_host in _local_hosts()):
        raise ToolFailed("不能通过工具浏览本站自身。")
    if _check_host(url) is False:
        raise ToolFailed("目标地址不可访问（仅支持公网 http/https 地址）。")
    ok, why = _allowed_by_robots(url)
    if not ok:
        raise ToolFailed(why or "目标网站的 robots.txt 禁止抓取。")
    try:
        r, text, ctype = _fetch(url)
    except requests.exceptions.Timeout:
        raise ToolFailed("目标网站响应太慢，抓取超时。")
    except requests.exceptions.RequestException:
        raise ToolFailed("抓取失败，目标地址不可访问。")
    if r.status_code >= 400:
        raise ToolFailed("目标站返回 HTTP %d。" % r.status_code)
    if "html" in (ctype or "") or "xml" in (ctype or "") or not ctype:
        soup = BeautifulSoup(text, "html.parser")
        title, segments = _clean_and_linearize(soup, r.url)
        parts = []
        for seg in segments:
            if seg[0] == "t":
                parts.append(seg[1])
            elif seg[0] == "n":
                parts.append("\n")
            elif seg[0] == "h":
                parts.append("\n" + seg[1] + "\n")
            elif seg[0] == "l":
                parts.append("%s(%s) " % (seg[2], seg[1]))
        body = re.sub(r"\n{3,}", "\n\n", "".join(parts))
        return _clip(("【%s】\n%s" % (title, body)) if title else body)
    if (ctype or "").startswith("text/"):
        return _clip(text)
    raise ToolFailed("内容类型 %s 不支持，仅支持网页与纯文本。" % ctype)


# ---- RSS / 小说 / 常用地点（站内数据）----

def _user_text(con, sql, args, fmt, empty):
    rows = con.execute(sql, args).fetchall()
    if not rows:
        raise ToolFailed(empty)
    return "\n".join(fmt(r) for r in rows[:MAX_LIST])


def feed_items(user_id: int, feed_id: int) -> str:
    """列出某订阅源的最新条目。feed_id 来自 my_feeds。"""
    con = _db()
    try:
        row = con.execute("SELECT title, url FROM rss_feeds "
                          "WHERE id=? AND user_id=?",
                          (feed_id, user_id)).fetchone()
        if row is None:
            raise ToolFailed("没有编号为 %s 的订阅，先用 my_feeds 查编号。" % feed_id)
        entries, err = _cached_entries(row["url"])
        if err or not entries:
            raise ToolFailed("订阅源抓取失败：%s" % (err or "无条目"))
        lines = ["订阅：%s（%s）" % (row["title"], row["url"])]
        for e in entries[:MAX_LIST]:
            pub = ("（%s）" % e["published"]) if e.get("published") else ""
            lines.append("%s%s\n%s" % (e["title"], pub, e.get("link") or ""))
            summ = (e.get("summary") or "").strip()
            if summ:
                lines.append(summ[:200])
        return "\n".join(lines)
    finally:
        con.close()


def user_feeds(user_id: int) -> str:
    con = _db()
    try:
        return _user_text(
            con, "SELECT id, title, url FROM rss_feeds WHERE user_id=? ORDER BY id",
            (user_id,),
            lambda r: "%d. %s\n%s" % (r["id"], r["title"], r["url"]),
            "你还没有订阅任何 RSS 源。")
    finally:
        con.close()


def user_novels(user_id: int) -> str:
    con = _db()
    try:
        return _user_text(
            con, "SELECT id, code, title, char_count FROM novels "
                 "WHERE owner_id=? ORDER BY id DESC", (user_id,),
            lambda r: "%s《%s》约%d字（/n/%s/read）" % (
                r["code"], r["title"], r["char_count"] or 0, r["code"]),
            "你的书库是空的。")
    finally:
        con.close()


def user_places(user_id: int) -> str:
    con = _db()
    try:
        return _user_text(
            con, "SELECT name, region FROM weather_places "
                 "WHERE user_id=? ORDER BY id", (user_id,),
            lambda r: "%s（%s）" % (r["name"], r["region"] or "?"),
            "你没有保存过常用地点。")
    finally:
        con.close()


# ---- 组装 ----

def build_tools(user_id):
    """按本次对话的用户现造工具列表。user_id 为 0（游客）时
    不挂依赖账号数据的工具。返回 pydantic-ai 工具函数列表。"""
    tools = [weather, dictionary, translate, web_search, read_webpage]
    if user_id:
        def my_feeds_t() -> str:
            """列出我订阅的 RSS 源，返回编号、名称与网址。"""
            return user_feeds(user_id)

        def my_novels_t() -> str:
            """列出我书库里的小说，返回编号、书名与字数、阅读路径。"""
            return user_novels(user_id)

        def my_places_t() -> str:
            """列出我保存的常用天气地点。"""
            return user_places(user_id)

        def feed_items_t(feed_id: int) -> str:
            """列出某个 RSS 订阅源的最新条目。feed_id 是 my_feeds 里的编号。"""
            return feed_items(user_id, feed_id)

        tools.extend([my_feeds_t, my_novels_t, my_places_t, feed_items_t])
    return tools