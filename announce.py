"""公告板：主页只展示最近一条摘要，完整列表在 /announcements；
管理员（config.json admin_users）在列表页发布/删除。
未登录也能看公告（只读），以此引导登录。
另有带鉴权的 JSON API（POST /api/announce）：密钥存 config.json 的
api_keys.announce，每次请求热读；供 GitHub Actions 发版本日志。"""

import functools
import json

from flask import Blueprint, redirect, render_template, request

from db import get_db
from helpers import api_authorized, current_user, is_admin, login_required, msg_page, now_str

bp = Blueprint("announce", __name__)

# 每页条数与单条字数上限（页面预算）
PAGE_SIZE = 6
CONTENT_CAP = 300


def _list_page(db, page):
    """取第 page 页公告（新在前）。返回 (rows, page, total_pages, total)。"""
    total = db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
    total_pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(1, page), total_pages)
    rows = db.execute(
        "SELECT * FROM announcements ORDER BY id DESC LIMIT ? OFFSET ?",
        (PAGE_SIZE, (page - 1) * PAGE_SIZE)).fetchall()
    return rows, page, total_pages, total


def _latest(db):
    """主页摘要：最新一条公告与公告总数。"""
    total = db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
    row = db.execute(
        "SELECT * FROM announcements ORDER BY id DESC LIMIT 1").fetchone()
    return row, total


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


@bp.route("/announcements")
def list_page():
    """完整公告列表（未登录可读）；管理员在此发布/删除。"""
    try:
        page = max(1, int(request.args.get("page", 1) or 1))
    except ValueError:
        page = 1
    rows, page, total_pages, total = _list_page(get_db(), page)
    user = current_user()
    admin = bool(user and is_admin(user["username"]))
    return render_template("announcements.html", anns=rows, page=page,
                           total_pages=total_pages, total=total, admin=admin)


@bp.route("/api/announce", methods=["POST"])
def api_post():
    """带鉴权的公告发布 API（JSON）：{author?, content}。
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
    author = (data.get("author") or "").strip()[:32] or "系统"
    db = get_db()
    db.execute("INSERT INTO announcements(author,content,created_at) VALUES(?,?,?)",
               (author, content, now_str()))
    db.commit()
    return json.dumps({"ok": True}), 201, {"Content-Type": "application/json"}


@bp.route("/announce/post", methods=["POST"])
@admin_required
def post():
    content = (request.form.get("content") or "").strip()
    if not content:
        return msg_page("发布失败", ["公告内容不能为空。"], back="/announcements")
    if len(content) > CONTENT_CAP:
        return msg_page("发布失败", ["公告不能超过 %d 个字。" % CONTENT_CAP],
                        back="/announcements")
    user = current_user()
    db = get_db()
    db.execute("INSERT INTO announcements(author,content,created_at) VALUES(?,?,?)",
               (user["username"], content, now_str()))
    db.commit()
    return redirect("/announcements")


@bp.route("/announce/<int:aid>/delete", methods=["POST"])
@admin_required
def delete(aid):
    db = get_db()
    db.execute("DELETE FROM announcements WHERE id=?", (aid,))
    db.commit()
    return redirect("/announcements")
