"""RSS 阅读器：订阅 feedparser 解析，抓取复用 browse 的
_check_host/_http_get（ssrfguard + robots）防护，条目 HTML 全部剥离，
复用 FETCH_CAP 限长，服务端分页保证单页 8KB。"""

import html
import re
import time
from urllib.parse import urlparse

import feedparser
import requests
from flask import Blueprint, redirect, render_template, request

from browse import FETCH_CAP, _check_host, _allowed_by_robots, _http_get
from db import get_db
from helpers import confirm_page, current_user, login_required, msg_page, now_str
from quota import quota_view

bp = Blueprint("rss", __name__, url_prefix="/rss")

# 单条正文最多存的字符数（服务端；页面另行分页）
SUMMARY_CAP = 800
# 每页条目数（页面预算；条目含摘要，8 条足够小）
PAGE_SIZE = 8
# 每个账号最多订阅数
FEED_LIMIT = 20
# 抓取超时（秒）
FETCH_TIMEOUT = (8, 20)

# 抓取缓存：feed_url -> (条目列表, 错误, ts)
_CACHE = {}
_CACHE_LOCK = None  # 延迟导入 threading
_CACHE_TTL = 600
_CACHE_MAX = 32
# 抓取时顺手记下的源标题，用于「未填名称时自动命名」
_FEED_TITLES = {}

_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
# 汉字之间被标签切开留下的空格：直接去掉（汉字排版不需要词间空格）
_CJK_GAP = re.compile(r"(?<=[一-鿿]) +(?=[一-鿿])")


def _strip_html(s):
    """剥离全部 HTML 标签、反转义实体并压缩空白；转义由模板完成。"""
    s = s or ""
    s = _TAGS.sub(" ", s)
    s = html.unescape(s).replace("\xa0", " ")
    s = _WS.sub(" ", s).strip()
    s = _CJK_GAP.sub("", s)
    return s[:SUMMARY_CAP]


def _fetch_feed(url):
    """抓取并解析一个 RSS 源。返回 (entries, error)。
    entries: [{title, link, summary, published}]"""
    try:
        r = _http_get(url, timeout=FETCH_TIMEOUT, stream=True,
                      headers={"User-Agent": "NokiaAssistantRSS/1.0",
                               "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
                      allow_redirects=True)
        chunks, size = [], 0
        for chunk in r.iter_content(chunk_size=65536):
            chunks.append(chunk)
            size += len(chunk)
            if size >= FETCH_CAP:
                break
        try:
            r.raw.close()
        except Exception:
            pass
        if r.status_code >= 400:
            return None, "目标站返回 HTTP %d。" % r.status_code
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        body = b"".join(chunks)
        # feedparser 自带编码嗅探（HTTP 头 / XML 声明），直接喂字节串
        d = feedparser.parse(body)
        if d.bozo and not d.get("entries"):
            return None, "无法解析为 RSS/Atom 源。"
        if ctype and "html" in ctype:
            return None, "这个网址返回的是网页，不是 RSS 源。"
        out = []
        title = _strip_html(getattr(d.feed, "title", "") or "")[:30]
        if title:
            _FEED_TITLES[url] = title
        for e in d.get("entries") or []:
            title = _strip_html(getattr(e, "title", "")) or "(无标题)"
            link = (getattr(e, "link", "") or "").strip()
            summary = _strip_html(getattr(e, "summary", "")
                                  or getattr(e, "description", ""))
            pub = ""
            try:
                st = e.get("published_parsed") or e.get("updated_parsed")
                if st:
                    pub = time.strftime("%Y-%m-%d %H:%M", st)
            except Exception:
                pass
            if urlparse(link).scheme not in ("http", "https"):
                link = ""
            out.append({"title": title[:100], "link": link,
                        "summary": summary, "published": pub})
        if not out:
            return None, "订阅源没有条目。"
        return out, None
    except requests.exceptions.Timeout:
        return None, "抓取超时，目标站响应太慢。"
    except requests.exceptions.RequestException as ex:
        return None, "抓取失败: " + str(ex)[:120]
    except Exception as ex:  # ssrfguard 等拦截在 _http_get 里抛出
        return None, "目标地址不可访问: " + str(ex)[:120]


def _cached_entries(url):
    """带 TTL 的抓取缓存，减轻对外部站点的请求频率。"""
    global _CACHE_LOCK
    if _CACHE_LOCK is None:
        import threading
        _CACHE_LOCK = threading.Lock()
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(url)
        if hit and now - hit[2] < _CACHE_TTL:
            return hit[0], hit[1]
    entries, err = _fetch_feed(url)
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            oldest = min(_CACHE.items(), key=lambda kv: kv[2][2])[0]
            _CACHE.pop(oldest, None)
        _CACHE[url] = (entries, err, now)
    return entries, err


def _feed_title(url):
    """返回最近一次抓取记下的源标题（无则 None）。"""
    return _FEED_TITLES.get(url)


def _load_feed(fid):
    """按 id 取当前用户的订阅；不存在返回 None。"""
    uid = current_user()["id"]
    row = get_db().execute(
        "SELECT id, title, url FROM rss_feeds WHERE id = ? AND user_id = ?",
        (fid, uid)).fetchone()
    return row


@bp.route("/", strict_slashes=False)
@login_required
def index():
    uid = current_user()["id"]
    rows = get_db().execute(
        "SELECT id, title, url FROM rss_feeds WHERE user_id = ? ORDER BY id",
        (uid,)).fetchall()
    privileged, used, quota = quota_view(current_user(), get_db())
    return render_template("rss/index.html", feeds=rows,
                           total=len(rows), limit=FEED_LIMIT,
                           used_kb=used // 1024,
                           quota_kb=quota // 1024 if quota else 0)


@bp.route("/add", methods=["POST"])
@login_required
def add():
    url = (request.form.get("url") or "").strip()
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url
    if urlparse(url).scheme not in ("http", "https"):
        return msg_page("添加失败", ["网址需以 http:// 或 https:// 开头。"],
                        back="/rss")
    name = (request.form.get("name") or "").strip()
    if len(name) > 30:
        return msg_page("添加失败", ["名称不能超过 30 个字。"], back="/rss")
    if not name:
        # 未填名称：先抓一次拿源标题，失败时提示
        entries, err = _cached_entries(url)
        if err:
            return msg_page("添加失败", ["先验证一下订阅源：%s" % err], back="/rss")
        name = _feed_title(url) or "RSS源"
    uid = current_user()["id"]
    cnt = get_db().execute(
        "SELECT COUNT(*) FROM rss_feeds WHERE user_id = ?", (uid,)).fetchone()[0]
    if cnt >= FEED_LIMIT:
        return msg_page("添加失败",
                        ["每个账号最多订阅 %d 个源，请先删掉一些。" % FEED_LIMIT],
                        back="/rss")
    if not _check_host(url):
        return msg_page("添加失败", ["目标地址不可访问（仅支持公网 http/https 地址）。"],
                        back="/rss")
    ok, why = _allowed_by_robots(url)
    if not ok:
        return msg_page("被 robots.txt 拒绝",
                        [why or "", "出于对网站规则的尊重，不抓取该内容。"], back="/rss")
    # 订阅只计用户主动保存的内容（标题 + 网址文本字节）
    extra = len(name.encode("utf-8")) + len(url.encode("utf-8"))
    privileged, used, quota = quota_view(current_user(), get_db())
    if not privileged and used + extra > quota:
        return msg_page("超出账号容量",
                        ["普通账号总容量为 10MB（10240KB），云小说、AI 对话、RSS 订阅共享。",
                         "当前已用 %dKB，本次订阅还需 %dKB。" % (used // 1024, extra // 1024),
                         "请退订部分源或删除部分旧内容释放空间。"],
                        back="/rss")
    get_db().execute(
        "INSERT INTO rss_feeds (user_id, title, url, created_at) VALUES (?,?,?,?)",
        (uid, name, url, now_str()))
    get_db().commit()
    return redirect("/rss")


@bp.route("/feed/<int:fid>")
@login_required
def feed(fid):
    row = _load_feed(fid)
    if row is None:
        return msg_page("订阅不存在", ["可能已被删除。"], back="/rss")
    entries, err = _cached_entries(row["url"])
    if err:
        return msg_page("抓取失败", [err, '<a href="/rss/feed/%d">重试</a>' % fid],
                        back="/rss")
    try:
        page = max(1, int(request.args.get("page", 1) or 1))
    except ValueError:
        page = 1
    total_pages = max(1, -(-len(entries) // PAGE_SIZE))
    if page > total_pages:
        page = total_pages
    start = (page - 1) * PAGE_SIZE
    items = entries[start:start + PAGE_SIZE]
    return render_template("rss/feed.html", feed=row, items=items,
                           page=page, total_pages=total_pages)


@bp.route("/feed/<int:fid>/delete")
@login_required
def delete_page(fid):
    """退订确认页：不可逆操作先确认再执行。"""
    uid = current_user()["id"]
    row = get_db().execute(
        "SELECT title FROM rss_feeds WHERE id = ? AND user_id = ?",
        (fid, uid)).fetchone()
    if not row:
        return msg_page("退订失败", ["没有这个订阅。"], back="/rss")
    return confirm_page("退订", "/rss/feed/%d/delete" % fid, "/rss",
                        ["确定退订「%s」吗？" % row["title"]])


@bp.route("/feed/<int:fid>/delete", methods=["POST"])
@login_required
def delete(fid):
    uid = current_user()["id"]
    get_db().execute("DELETE FROM rss_feeds WHERE id = ? AND user_id = ?",
                     (fid, uid))
    get_db().commit()
    return redirect("/rss")
