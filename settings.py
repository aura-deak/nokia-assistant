"""设置页：账号信息与底栏功能显隐。"""

from flask import Blueprint, redirect, render_template, request

import secure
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
    urow = db.execute("SELECT passwd_a FROM users WHERE id=?",
                      (user["id"],)).fetchone()
    passwd_a = (urow["passwd_a"] or "") if urow else ""
    return render_template("settings.html", user=user, items=items,
                           cap=CONTENT_CAP, model_opts=model_opts,
                           pref_model=pref, passwd_set=bool(passwd_a),
                           pwd_locked=secure.is_locked(passwd_a, user["id"]))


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


def _passwd_of(db, uid):
    row = db.execute("SELECT passwd_a FROM users WHERE id=?", (uid,)).fetchone()
    return (row["passwd_a"] or "") if row else ""


def _apply_cipher(db, uid, func):
    """对用户全部 AI 记录（消息正文与会话标题）逐条执行 func 转换。"""
    rows = db.execute("SELECT id, content FROM messages WHERE conv_id IN "
                      "(SELECT id FROM conversations WHERE user_id=?)",
                      (uid,)).fetchall()
    for r in rows:
        db.execute("UPDATE messages SET content=? WHERE id=?",
                   (func(r["content"] or ""), r["id"]))
    rows = db.execute("SELECT id, title FROM conversations WHERE user_id=?",
                      (uid,)).fetchall()
    for r in rows:
        db.execute("UPDATE conversations SET title=? WHERE id=?",
                   (func(r["title"] or ""), r["id"]))


@bp.route("/settings/passwd", methods=["POST"])
@login_required
def passwd_action():
    """隐私密码：设置 / 修改 / 解除 / 解锁（测试功能）。"""
    user = current_user()
    db = get_db()
    uid = user["id"]
    action = request.form.get("do") or ""
    token = _passwd_of(db, uid)
    nxt = request.form.get("next") or "/ai/"
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = "/ai/"

    if action == "unlock":
        if not token:
            return redirect(nxt)
        key = secure.unwrap_key(token, (request.form.get("passwd") or "").strip())
        if key is None:
            return msg_page("密码错误", ["隐私密码不正确。"], back=nxt)
        secure.remember_key(uid, key)
        return redirect(nxt)

    if action in ("set", "change"):
        pw = (request.form.get("passwd") or "").strip()
        if not secure.valid_passwd(pw):
            return msg_page("设置失败", ["隐私密码必须是四位数字。"], back="/settings")
        if action == "set":
            if token:
                return msg_page("设置失败", ["已设置隐私密码，请使用修改。"], back="/settings")
            if pw != (request.form.get("passwd2") or "").strip():
                return msg_page("设置失败", ["两次输入的密码不一致。"], back="/settings")
            key = secure.new_key()
            db.execute("UPDATE users SET passwd_a=? WHERE id=?",
                       (secure.wrap_key(key, pw), uid))
            _apply_cipher(db, uid, lambda v: secure.encrypt_text(key, v))
            db.commit()
            secure.remember_key(uid, key)
            return msg_page("隐私密码已设置",
                            ["AI 聊天记录已加密；20 分钟无操作自动锁定。"],
                            back="/settings")
        if not token:
            return msg_page("修改失败", ["尚未设置隐私密码。"], back="/settings")
        key = secure.unwrap_key(token, (request.form.get("old") or "").strip())
        if key is None:
            return msg_page("密码错误", ["旧密码不正确。"], back="/settings")
        db.execute("UPDATE users SET passwd_a=? WHERE id=?",
                   (secure.wrap_key(key, pw), uid))
        db.commit()
        secure.remember_key(uid, key)
        return msg_page("隐私密码已修改", ["AI 聊天记录继续用原密钥加密。"], back="/settings")

    if action == "clear":
        if not token:
            return msg_page("解除失败", ["尚未设置隐私密码。"], back="/settings")
        key = secure.unwrap_key(token, (request.form.get("passwd") or "").strip())
        if key is None:
            return msg_page("密码错误", ["隐私密码不正确。"], back="/settings")

        def plain(v):
            if not secure.is_encrypted(v):
                return v
            out = secure.decrypt_text(key, v)
            return out if out is not None else v

        _apply_cipher(db, uid, plain)
        db.execute("UPDATE users SET passwd_a='' WHERE id=?", (uid,))
        db.commit()
        secure.forget_key(uid)
        return msg_page("隐私密码已解除", ["AI 聊天记录已恢复明文。"], back="/settings")

    return redirect("/settings")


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
