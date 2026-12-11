"""设置页：账号信息与底栏功能显隐。"""

from flask import Blueprint, render_template, request

from db import get_db
from feedback import CONTENT_CAP
from helpers import NAV_FUNCS, current_user, login_required, msg_page, now_str

bp = Blueprint("settings", __name__)


def _hidden(db, uid):
    row = db.execute("SELECT hidden FROM nav_prefs WHERE user_id=?", (uid,)).fetchone()
    if row is None:
        return set()
    return {s for s in (row["hidden"] or "").split(",") if s}


def nav_visible(db, uid):
    """登录用户可见的底栏功能；未设置时返回全集。"""
    hidden = _hidden(db, uid)
    return [f for f in NAV_FUNCS if f[0] not in hidden]


@bp.route("/settings")
@login_required
def settings_page():
    user = current_user()
    hidden = _hidden(get_db(), user["id"])
    items = [(slug, name, href, slug not in hidden)
             for slug, name, href in NAV_FUNCS]
    return render_template("settings.html", user=user, items=items,
                           cap=CONTENT_CAP)


@bp.route("/settings/nav", methods=["POST"])
@login_required
def save_nav():
    user = current_user()
    shown = set(request.form.getlist("show"))
    valid = {slug for slug, _, _ in NAV_FUNCS}
    hidden = sorted(valid - shown)
    db = get_db()
    db.execute("INSERT OR REPLACE INTO nav_prefs(user_id, hidden) VALUES(?, ?)",
               (user["id"], ",".join(hidden)))
    db.commit()
    return msg_page("设置已保存", ["底栏功能已更新。"], back="/settings")


@bp.route("/settings/feedback", methods=["POST"])
@login_required
def feedback_submit():
    content = (request.form.get("content") or "").strip()
    if not content:
        return msg_page("提交失败", ["反馈内容不能为空。"], back="/settings")
    if len(content) > CONTENT_CAP:
        return msg_page("提交失败", ["反馈不能超过 %d 个字。" % CONTENT_CAP],
                        back="/settings")
    user = current_user()
    db = get_db()
    db.execute("INSERT INTO feedback(username,content,created_at) VALUES(?,?,?)",
               (user["username"], content, now_str()))
    db.commit()
    return msg_page("反馈已提交", ["感谢反馈，管理员会尽快查看。"], back="/settings")
