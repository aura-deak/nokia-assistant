"""意见反馈：登录用户提交，管理员（config.json admin_users）查看。
内容存 SQLite feedback 表，每条 500 字内，纯文本换行保留。
管理员查看页 12 条/页，可逐条删除。"""

from flask import Blueprint, redirect, request

from db import get_db
from helpers import current_user, is_admin, login_required, msg_page, now_str

bp = Blueprint("feedback", __name__)

# 单条字数上限与查看页每页条数（页面预算）
CONTENT_CAP = 500
PAGE_SIZE = 12


@bp.route("/feedback")
@login_required
def page():
    """提交页：表单 + 说明。提交后跳提示页。"""
    from flask import render_template
    return render_template("feedback.html", cap=CONTENT_CAP)


@bp.route("/feedback/submit", methods=["POST"])
@login_required
def submit():
    content = (request.form.get("content") or "").strip()
    if not content:
        return msg_page("提交失败", ["反馈内容不能为空。"], back="/feedback")
    if len(content) > CONTENT_CAP:
        return msg_page("提交失败", ["反馈不能超过 %d 个字。" % CONTENT_CAP], back="/feedback")
    user = current_user()
    db = get_db()
    db.execute("INSERT INTO feedback(username,content,created_at) VALUES(?,?,?)",
               (user["username"], content, now_str()))
    db.commit()
    return msg_page("反馈已提交", ["感谢反馈，管理员会尽快查看。"], back="/feedback")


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


@bp.route("/admin/feedback/<int:fid>/delete", methods=["POST"])
def admin_delete(fid):
    guard = _admin_check()
    if guard:
        return guard
    db = get_db()
    db.execute("DELETE FROM feedback WHERE id=?", (fid,))
    db.commit()
    return redirect("/admin/feedback")
