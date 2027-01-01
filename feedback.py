"""意见反馈：登录用户在设置页提交，管理员（config.json admin_users）查看。
内容存 SQLite feedback 表，每条 500 字内，纯文本换行保留。
管理员查看页 12 条/页，可逐条删除。
另有带鉴权的 JSON API（GET /api/feedback、DELETE /api/feedback/<id>）：
密钥存 config.json 的 api_keys.feedback，每次请求热读；供 GitHub Actions
定时把反馈转成 issue。"""

import json

from flask import Blueprint, redirect, request

from db import get_db
from helpers import (api_authorized, confirm_page, current_user, is_admin,
                     msg_page)

bp = Blueprint("feedback", __name__)

# 单条字数上限与查看页每页条数（页面预算）
CONTENT_CAP = 500
PAGE_SIZE = 12


def _admin_check():
    """管理员校验：未登录跳登录页，非管理员提示。返回 None 或响应。"""
    user = current_user()
    if not user:
        return redirect("/login?next=/admin/feedback")
    if not is_admin(user["username"]):
        return msg_page("无权限", ["反馈管理仅限管理员账号。"], back="/")
    return None


@bp.route("/admin/feedback")
def admin_page():
    """管理员查看反馈，12 条/页，新在前。"""
    from flask import render_template
    guard = _admin_check()
    if guard:
        return guard
    db = get_db()
    total = db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
    total_pages = max(1, -(-total // PAGE_SIZE))
    try:
        page = min(max(1, int(request.args.get("page", 1) or 1)), total_pages)
    except ValueError:
        page = 1
    rows = db.execute(
        "SELECT * FROM feedback ORDER BY id DESC LIMIT ? OFFSET ?",
        (PAGE_SIZE, (page - 1) * PAGE_SIZE)).fetchall()
    return render_template("admin/feedback.html", rows=rows, page=page,
                           total_pages=total_pages)


@bp.route("/admin/feedback/<int:fid>/delete")
def admin_delete_page(fid):
    """删除确认页：不可逆操作先确认再执行。"""
    guard = _admin_check()
    if guard:
        return guard
    row = get_db().execute(
        "SELECT id, username FROM feedback WHERE id=?", (fid,)).fetchone()
    if not row:
        return msg_page("删除失败", ["没有这条反馈。"], back="/admin/feedback")
    return confirm_page("删除反馈", "/admin/feedback/%d/delete" % fid,
                        "/admin/feedback",
                        ["确定删除 #%d（%s）吗？删除后不可恢复。"
                         % (fid, row["username"] or "匿名")])


@bp.route("/admin/feedback/<int:fid>/delete", methods=["POST"])
def admin_delete(fid):
    guard = _admin_check()
    if guard:
        return guard
    db = get_db()
    db.execute("DELETE FROM feedback WHERE id=?", (fid,))
    db.commit()
    return redirect("/admin/feedback")


def _api_json(payload, status):
    return json.dumps(payload, ensure_ascii=False), status, \
        {"Content-Type": "application/json"}


@bp.route("/api/feedback", methods=["GET"])
def api_list():
    """带鉴权拉取全部反馈（新在前）：[{id, username, content, created_at}]。"""
    if not api_authorized("feedback"):
        return _api_json({"ok": False, "error": "unauthorized"}, 401)
    db = get_db()
    rows = db.execute(
        "SELECT id, username, content, created_at FROM feedback ORDER BY id DESC"
    ).fetchall()
    return _api_json({"ok": True, "items": [dict(r) for r in rows]}, 200)


@bp.route("/api/feedback/<int:fid>", methods=["DELETE"])
def api_delete(fid):
    """带鉴权删除单条反馈（转成 issue 后调用，腾空反馈箱）。"""
    if not api_authorized("feedback"):
        return _api_json({"ok": False, "error": "unauthorized"}, 401)
    db = get_db()
    cur = db.execute("DELETE FROM feedback WHERE id=?", (fid,))
    db.commit()
    if cur.rowcount == 0:
        return _api_json({"ok": False, "error": "not_found"}, 404)
    return _api_json({"ok": True}, 200)
