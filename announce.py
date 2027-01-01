"""公告板：主页展示最新公告标题与总数，/announcements 列出标题（点开看正文）；
登录/游客打开正文即记为已读，列表标题旁与正文底部显示已读人数；
管理员（config.json admin_users）可发布、编辑、删除公告。
未登录也能看公告（只读），以此引导登录。
另有带鉴权的 JSON API（POST /api/announce）：密钥存 config.json 的
api_keys.announce，每次请求热读；供 GitHub Actions 发版本日志。"""

import functools
import json

from flask import Blueprint, redirect, render_template, request

from db import get_db
from helpers import (api_authorized, confirm_page, current_user, is_admin,
                     msg_page, now_str)

bp = Blueprint("announce", __name__)

# 每页条数与字数上限（页面预算）
PAGE_SIZE = 20
TITLE_CAP = 60
CONTENT_CAP = 300

# 公告分类：letter=给用户的信 normal=普通公告 release=版本更新。
# 旧数据/缺省一律按 normal 处理。
CATEGORIES = ("letter", "normal", "release")
CATEGORY_NAMES = {"letter": "给用户的信", "normal": "普通公告",
                  "release": "版本更新"}


def _norm_category(value):
    """归一化分类；非法值回退 normal（向前兼容旧数据/旧调用）。"""
    v = (value or "").strip().lower()
    return v if v in CATEGORIES else "normal"


def _row_title(row):
    """公告标题；旧公告/未填标题统一退化为「无标题」。"""
    try:
        title = row["title"]
    except (KeyError, IndexError):
        title = ""
    return (title or "").strip() or "无标题"


def _row_category(row):
    """公告分类；旧数据缺列或空值退化为 normal。"""
    try:
        cat = row["category"]
    except (KeyError, IndexError):
        cat = ""
    return _norm_category(cat)


def _list_page(db, page, reader_key=None):
    """取第 page 页公告（新在前）；传 reader_key 时排除该读者已读公告。
    返回 (rows, page, total_pages, total)。"""
    if reader_key:
        where = (" WHERE NOT EXISTS (SELECT 1 FROM announcement_reads r"
                 " WHERE r.announcement_id=announcements.id AND r.reader_key=?)")
        args = (reader_key,)
    else:
        where = ""
        args = ()
    total = db.execute(
        "SELECT COUNT(*) FROM announcements" + where, args).fetchone()[0]
    total_pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(1, page), total_pages)
    rows = db.execute(
        "SELECT * FROM announcements" + where +
        " ORDER BY id DESC LIMIT ? OFFSET ?",
        args + (PAGE_SIZE, (page - 1) * PAGE_SIZE)).fetchall()
    return rows, page, total_pages, total


def _all_announcements(db):
    """全部公告（含已读），新在前，不分页。"""
    return db.execute(
        "SELECT * FROM announcements ORDER BY id DESC").fetchall()


def _unread_all(db, reader_key, categories=None):
    """当前读者（登录用户或游客）的全部未读公告，新在前，不分页。
    传 categories 时只取这些分类（旧库无 category 列时按 normal 处理）。"""
    where = " WHERE NOT EXISTS (SELECT 1 FROM announcement_reads r" \
            " WHERE r.announcement_id=a.id AND r.reader_key=?)"
    args = [reader_key]
    if categories:
        where += " AND COALESCE(a.category,'normal') IN (%s)" % \
            ",".join("?" for _ in categories)
        args += list(categories)
    return db.execute(
        "SELECT * FROM announcements a" + where + " ORDER BY a.id DESC",
        args).fetchall()


def _by_category(db, category):
    """某分类全部公告，新在前，不分页（旧数据缺列按 normal）。"""
    return db.execute(
        "SELECT * FROM announcements WHERE COALESCE(category,'normal')=?"
        " ORDER BY id DESC", (category,)).fetchall()


def _latest_release(db):
    """最新一条版本更新公告，没有则 None。"""
    return db.execute(
        "SELECT * FROM announcements WHERE COALESCE(category,'normal')='release'"
        " ORDER BY id DESC LIMIT 1").fetchone()


def _latest(db, reader_key=None):
    """主页摘要：最新一条公告与公告总数；传 reader_key 时取最新未读。"""
    total = db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
    if reader_key:
        row = db.execute(
            "SELECT * FROM announcements a WHERE NOT EXISTS"
            " (SELECT 1 FROM announcement_reads r WHERE r.announcement_id=a.id"
            " AND r.reader_key=?) ORDER BY a.id DESC LIMIT 1",
            (reader_key,)).fetchone()
    else:
        row = db.execute(
            "SELECT * FROM announcements ORDER BY id DESC LIMIT 1").fetchone()
    return row, total


def _mark_read(db, aid, reader_key):
    """记录已读（同一公告同一读者只计一次）。"""
    db.execute(
        "INSERT OR IGNORE INTO announcement_reads(announcement_id,reader_key,read_at)"
        " VALUES(?,?,?)", (aid, reader_key, now_str()))


def _read_count(db, aid):
    return db.execute(
        "SELECT COUNT(*) FROM announcement_reads WHERE announcement_id=?",
        (aid,)).fetchone()[0]


def _read_counts(db, ids):
    """批量取多篇公告的已读人数 → {id: count}。"""
    ids = [int(i) for i in ids]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        "SELECT announcement_id, COUNT(*) AS n FROM announcement_reads"
        " WHERE announcement_id IN (%s) GROUP BY announcement_id" % marks,
        ids).fetchall()
    return {r["announcement_id"]: r["n"] for r in rows}


def admin_required(view):
    """管理员专属页面：非管理员给出提示。"""
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect("/login")
        if not is_admin(user["username"]):
            return msg_page("无权限", ["公告管理仅限管理员账号。"],
                            back="/announcements")
        return view(*args, **kwargs)
    return wrapped


def _reader_key(user):
    """已读只记登录用户；游客返回 None 不记已读。"""
    if user:
        return "u:%d" % user["id"]
    return None


@bp.route("/announcements")
def list_page():
    """全部公告页：一页分三栏（给用户的信/普通&运维公告/版本更新），
    无论是否已读都列出，已读者标记供页面绿色显示。"""
    db = get_db()
    user = current_user()
    admin = bool(user and is_admin(user["username"]))
    letters = _by_category(db, "letter")
    normals = _by_category(db, "normal")
    releases = _by_category(db, "release")
    titles = {}
    read_ids = set()
    if user:
        reader_key = _reader_key(user)
        rows = db.execute(
            "SELECT announcement_id FROM announcement_reads WHERE reader_key=?",
            (reader_key,)).fetchall()
        read_ids = {r["announcement_id"] for r in rows}
    for r in letters + normals + releases:
        titles[r["id"]] = _row_title(r)
    return render_template("announcements.html",
                           letters=letters, normals=normals,
                           releases=releases, titles=titles,
                           read_ids=read_ids,
                           cats=CATEGORIES, cat_names=CATEGORY_NAMES,
                           page=1, total_pages=1,
                           total=len(letters) + len(normals) + len(releases),
                           admin=admin)


@bp.route("/announcements/manage")
@admin_required
def manage_page():
    """管理员发布/管理页：列出全部公告（含已读）及已读人数。"""
    try:
        page = max(1, int(request.args.get("page", 1) or 1))
    except ValueError:
        page = 1
    db = get_db()
    rows, page, total_pages, total = _list_page(db, page)
    titles = {r["id"]: _row_title(r) for r in rows}
    return render_template("announcements_manage.html", anns=rows,
                           titles=titles, page=page,
                           total_pages=total_pages, total=total)


@bp.route("/announce/<int:aid>")
def detail(aid):
    """公告正文；打开即记为当前读者已读。"""
    db = get_db()
    row = db.execute("SELECT * FROM announcements WHERE id=?", (aid,)).fetchone()
    if row is None:
        return msg_page("公告不存在", ["该公告可能已被删除。"],
                        back="/announcements"), 404
    user = current_user()
    reader_key = _reader_key(user)
    if reader_key:
        _mark_read(db, aid, reader_key)
        db.commit()
    count = _read_count(db, aid)
    admin = bool(user and is_admin(user["username"]))
    return render_template("announce_detail.html", a=row,
                           title=_row_title(row), read_count=count,
                           admin=admin)


@bp.route("/api/announce", methods=["POST"])
def api_post():
    """带鉴权的公告发布 API（JSON）：{title?, author?, content}。
    title 可省略（向后兼容旧调用，退化为无标题）。
    密钥：config.json api_keys.announce；X-Api-Key 或 Bearer 携带。"""
    if not api_authorized("announce"):
        return json.dumps({"ok": False, "error": "unauthorized"}), 401, \
            {"Content-Type": "application/json"}
    try:
        data = json.loads(request.get_data() or b"{}")
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        return json.dumps({"ok": False, "error": "bad_request"}), 400, \
            {"Content-Type": "application/json"}
    content = (data.get("content") or "").strip()
    if not content:
        return json.dumps({"ok": False, "error": "empty_content"}), 400, \
            {"Content-Type": "application/json"}
    if len(content) > CONTENT_CAP:
        return json.dumps({"ok": False, "error": "too_long",
                           "cap": CONTENT_CAP}), 400, \
            {"Content-Type": "application/json"}
    title = (data.get("title") or "").strip()
    if len(title) > TITLE_CAP:
        return json.dumps({"ok": False, "error": "title_too_long",
                           "cap": TITLE_CAP}), 400, \
            {"Content-Type": "application/json"}
    category = _norm_category(data.get("category"))
    author = (data.get("author") or "").strip()[:32] or "系统"
    db = get_db()
    db.execute(
        "INSERT INTO announcements(author,title,content,created_at,category)"
        " VALUES(?,?,?,?,?)", (author, title, content, now_str(), category))
    db.commit()
    return json.dumps({"ok": True}), 201, {"Content-Type": "application/json"}


@bp.route("/announce/post", methods=["POST"])
@admin_required
def post():
    title = (request.form.get("title") or "").strip()
    content = (request.form.get("content") or "").strip()
    if not title:
        return msg_page("发布失败", ["公告标题不能为空。"], back="/announcements")
    if len(title) > TITLE_CAP:
        return msg_page("发布失败", ["公告标题不能超过 %d 个字。" % TITLE_CAP],
                        back="/announcements")
    if not content:
        return msg_page("发布失败", ["公告内容不能为空。"], back="/announcements")
    if len(content) > CONTENT_CAP:
        return msg_page("发布失败", ["公告不能超过 %d 个字。" % CONTENT_CAP],
                        back="/announcements")
    user = current_user()
    category = _norm_category(request.form.get("category"))
    db = get_db()
    db.execute(
        "INSERT INTO announcements(author,title,content,created_at,category)"
        " VALUES(?,?,?,?,?)", (user["username"], title, content,
                               now_str(), category))
    db.commit()
    return redirect("/announcements?cat=%s" % category)


@bp.route("/announce/<int:aid>/edit", methods=["GET", "POST"])
@admin_required
def edit(aid):
    """管理员编辑公告标题与正文（不改作者、创建时间与已读记录）。"""
    db = get_db()
    row = db.execute("SELECT * FROM announcements WHERE id=?", (aid,)).fetchone()
    if row is None:
        return msg_page("公告不存在", ["该公告可能已被删除。"],
                        back="/announcements"), 404
    if request.method == "GET":
        return render_template("announce_edit.html", a=row,
                               title=_row_title(row),
                               title_raw=row["title"] or "",
                               category=_row_category(row),
                               cats=CATEGORIES, cat_names=CATEGORY_NAMES,
                               read_count=_read_count(db, aid))
    title = (request.form.get("title") or "").strip()
    content = (request.form.get("content") or "").strip()
    if len(title) > TITLE_CAP:
        return msg_page("保存失败", ["公告标题不能超过 %d 个字。" % TITLE_CAP],
                        back="/announce/%d/edit" % aid)
    if not content:
        return msg_page("保存失败", ["公告内容不能为空。"],
                        back="/announce/%d/edit" % aid)
    if len(content) > CONTENT_CAP:
        return msg_page("保存失败", ["公告不能超过 %d 个字。" % CONTENT_CAP],
                        back="/announce/%d/edit" % aid)
    category = _norm_category(request.form.get("category"))
    db.execute("UPDATE announcements SET title=?, content=?, category=?"
               " WHERE id=?", (title, content, category, aid))
    db.commit()
    return redirect("/announce/%d" % aid)


@bp.route("/announce/<int:aid>/delete")
@admin_required
def delete_page(aid):
    """删除确认页：不可逆操作先确认再执行。"""
    db = get_db()
    row = db.execute("SELECT title FROM announcements WHERE id=?", (aid,)).fetchone()
    if not row:
        return msg_page("删除失败", ["没有这条公告。"], back="/announcements/manage")
    title = row["title"] or "无标题"
    return confirm_page("删除公告", "/announce/%d/delete" % aid,
                        "/announce/%d" % aid,
                        ["确定删除「%s」吗？已读记录一并删除，不可恢复。" % title])


@bp.route("/announce/<int:aid>/delete", methods=["POST"])
@admin_required
def delete(aid):
    db = get_db()
    db.execute("DELETE FROM announcement_reads WHERE announcement_id=?", (aid,))
    db.execute("DELETE FROM announcements WHERE id=?", (aid,))
    db.commit()
    return redirect("/announcements")
