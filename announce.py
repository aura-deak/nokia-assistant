"""公告板：主页展示公告；管理员（config.json admin_users）可发布/删除。
未登录也能看公告（只读），以此引导登录。"""

from flask import Blueprint, redirect, request

from db import get_db
from helpers import current_user, is_admin, login_required, msg_page, now_str

bp = Blueprint("announce", __name__)

# 每页条数与单条字数上限（页面预算）
PAGE_SIZE = 6
CONTENT_CAP = 300


def _list_page(db, page):
    """取第 page 页公告（新在前）。返回 (rows, total_pages)。"""
    total = db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
    total_pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(1, page), total_pages)
    rows = db.execute(
        "SELECT * FROM announcements ORDER BY id DESC LIMIT ? OFFSET ?",
        (PAGE_SIZE, (page - 1) * PAGE_SIZE)).fetchall()
    return rows, page, total_pages


def admin_required(view):
    """管理员专属页面：非管理员给出提示。"""
    import functools
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect("/login")
        if not is_admin(user["username"]):
            return msg_page("无权限", ["公告管理仅限管理员账号。"], back="/")
        return view(*args, **kwargs)
    return wrapped


@bp.route("/announce/post", methods=["POST"])
@admin_required
def post():
    content = (request.form.get("content") or "").strip()
    if not content:
        return msg_page("发布失败", ["公告内容不能为空。"], back="/")
    if len(content) > CONTENT_CAP:
        return msg_page("发布失败", ["公告不能超过 %d 个字。" % CONTENT_CAP], back="/")
    user = current_user()
    db = get_db()
    db.execute("INSERT INTO announcements(author,content,created_at) VALUES(?,?,?)",
               (user["username"], content, now_str()))
    db.commit()
    return redirect("/")


@bp.route("/announce/<int:aid>/delete", methods=["POST"])
@admin_required
def delete(aid):
    db = get_db()
    db.execute("DELETE FROM announcements WHERE id=?", (aid,))
    db.commit()
    return redirect("/")
