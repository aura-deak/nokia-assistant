"""设置页：账号信息与底栏功能显隐。"""

from flask import Blueprint, render_template, request

from aikeys import model_options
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
    db = get_db()
    hidden = _hidden(db, user["id"])
    items = [(slug, name, href, slug not in hidden)
             for slug, name, href in NAV_FUNCS]
    row = db.execute("SELECT model, pref_model FROM ai_settings WHERE user_id=?",
                     (user["id"],)).fetchone()
    personal = (row["model"] or "").strip() if row else ""
    pref = (row["pref_model"] or "").strip() if row else ""
    model_opts, _default = model_options(user, personal)
    return render_template("settings.html", user=user, items=items,
                           cap=CONTENT_CAP, model_opts=model_opts,
                           pref_model=pref)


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


@bp.route("/settings/pref_model", methods=["POST"])
@login_required
def save_pref_model():
    user = current_user()
    db = get_db()
    row = db.execute("SELECT model FROM ai_settings WHERE user_id=?",
                     (user["id"],)).fetchone()
    personal = (row["model"] or "").strip() if row else ""
    label = (request.form.get("model") or "").strip()
    opts, _default = model_options(user, personal)
    if label and label not in dict(opts):
        return msg_page("设置失败", ["该模型当前不可用。"], back="/settings")
    db.execute("INSERT OR IGNORE INTO ai_settings(user_id) VALUES(?)", (user["id"],))
    db.execute("UPDATE ai_settings SET pref_model=? WHERE user_id=?",
               (label, user["id"]))
    db.commit()
    return msg_page("偏好模型已保存",
                    ["发起新会话时将自动选中。" if label else "已清除偏好模型。"],
                    back="/settings")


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
