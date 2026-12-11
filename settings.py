"""设置页：账号信息与底栏功能显隐。"""

from flask import Blueprint, render_template, request

from db import get_db
from helpers import NAV_FUNCS, current_user, login_required, msg_page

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
    return render_template("settings.html", user=user, items=items)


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
