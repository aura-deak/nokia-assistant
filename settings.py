"""设置页：账号信息、底栏显隐、偏好模型、意见反馈、
隐私密码（测试功能）与数据备份 / 恢复（上传先预览确认再覆盖）/
注销。"""

import io
import json
import os
import secrets
import sqlite3
import zipfile

from flask import (Blueprint, redirect, render_template, request, send_file)

import secure
from aikeys import model_options
from db import DATA_DIR, NOVEL_DIR, get_db
from feedback import CONTENT_CAP
from helpers import (NAV_FUNCS, confirm_page, current_user, login_required,
                     logout_user, msg_page, now_str)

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
    rows = db.execute("SELECT id, name FROM countdowns WHERE user_id=?",
                      (uid,)).fetchall()
    for r in rows:
        db.execute("UPDATE countdowns SET name=? WHERE id=?",
                   (func(r["name"] or ""), r["id"]))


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
                            ["AI 聊天记录与倒计日名称已加密；20 分钟无操作自动锁定。"],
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
        return msg_page("隐私密码已修改", ["AI 聊天记录与倒计日名称继续用原密钥加密。"], back="/settings")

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
        return msg_page("隐私密码已解除", ["AI 聊天记录与倒计日名称已恢复明文。"], back="/settings")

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


def _rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args).fetchall()]


def _wipe_account(db, uid):
    """删除某账号的全部业务数据（含小说文件），不提交。"""
    for r in db.execute("SELECT id FROM novels WHERE owner_id=?", (uid,)).fetchall():
        try:
            os.remove(os.path.join(NOVEL_DIR, "%d.txt" % r["id"]))
        except OSError:
            pass
    db.execute("DELETE FROM messages WHERE conv_id IN "
               "(SELECT id FROM conversations WHERE user_id=?)", (uid,))
    for table, col in (("conversations", "user_id"), ("novels", "owner_id"),
                       ("reading_progress", "user_id"), ("rss_feeds", "user_id"),
                       ("quick_links", "user_id"), ("weather_places", "user_id"),
                       ("countdowns", "user_id"),
                       ("nav_prefs", "user_id"), ("ai_settings", "user_id")):
        db.execute("DELETE FROM %s WHERE %s=?" % (table, col), (uid,))


@bp.route("/settings/backup")
@login_required
def backup():
    """下载账号数据 ZIP（小说原文 + JSON 元数据）。设了隐私密码需先验密。"""
    user = current_user()
    db = get_db()
    uid = user["id"]
    token = _passwd_of(db, uid)
    if token:
        pw = (request.args.get("passwd") or "").strip()
        if secure.unwrap_key(token, pw) is None:
            return msg_page("下载失败", ["隐私密码不正确。"], back="/settings")
    data = {
        "version": 1,
        "conversations": _rows(db, "SELECT * FROM conversations WHERE user_id=?", (uid,)),
        "messages": _rows(db, "SELECT m.* FROM messages m JOIN conversations c "
                              "ON c.id=m.conv_id WHERE c.user_id=?", (uid,)),
        "novels": _rows(db, "SELECT * FROM novels WHERE owner_id=?", (uid,)),
        "reading_progress": _rows(
            db, "SELECT * FROM reading_progress WHERE user_id=?", (uid,)),
        "rss_feeds": _rows(db, "SELECT * FROM rss_feeds WHERE user_id=?", (uid,)),
        "quick_links": _rows(db, "SELECT * FROM quick_links WHERE user_id=?", (uid,)),
        "weather_places": _rows(db, "SELECT * FROM weather_places WHERE user_id=?",
                                (uid,)),
        "countdowns": _rows(db, "SELECT * FROM countdowns WHERE user_id=?",
                            (uid,)),
        "nav_prefs": _rows(db, "SELECT * FROM nav_prefs WHERE user_id=?", (uid,)),
        "ai_settings": _rows(
            db, "SELECT base_url, model, system_prompt, temperature, pref_model "
                "FROM ai_settings WHERE user_id=?", (uid,)),
        "passwd_a": token,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("data.json", json.dumps(data, ensure_ascii=False))
        for n in data["novels"]:
            path = os.path.join(NOVEL_DIR, "%d.txt" % n["id"])
            try:
                with open(path, "rb") as f:
                    zf.writestr("novels/%d.txt" % n["id"], f.read())
            except OSError:
                pass
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name="nokia-backup.zip")


RESTORE_STAGING = "restore_staging"


@bp.route("/settings/restore", methods=["POST"])
@login_required
def restore():
    """恢复第一步：校验密码与文件后暂存，出确认页（覆盖不可逆）。
    确认后经 /settings/restore/confirm 执行覆盖。"""
    user = current_user()
    db = get_db()
    uid = user["id"]
    token = _passwd_of(db, uid)
    if token and secure.unwrap_key(
            token, (request.form.get("passwd") or "").strip()) is None:
        return msg_page("恢复失败", ["隐私密码不正确。"], back="/settings")
    f = request.files.get("file")
    if f is None or not f.filename:
        return msg_page("恢复失败", ["请选择备份 ZIP 文件。"], back="/settings")
    raw = f.read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
        if sum(i.file_size for i in zf.infolist()) > 32 * 1024 * 1024:
            raise ValueError("too large")
        data = json.loads(zf.read("data.json").decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad data")
    except Exception:
        return msg_page("恢复失败", ["备份文件格式不正确或过大。"], back="/settings")
    path = os.path.join(DATA_DIR, "%s.%d.zip" % (RESTORE_STAGING, uid))
    with open(path, "wb") as out:
        out.write(raw)
    return confirm_page("确认恢复",
                        "/settings/restore/confirm", "/settings",
                        ["恢复将覆盖当前账号的全部数据（小说、AI 对话、"
                         "RSS 订阅等），现有数据不可恢复。"],
                        button="确认覆盖恢复")


@bp.route("/settings/restore/confirm", methods=["POST"])
@login_required
def restore_confirm():
    """恢复第二步：确认后读取暂存 ZIP 整账号覆盖。"""
    user = current_user()
    db = get_db()
    uid = user["id"]
    path = os.path.join(DATA_DIR, "%s.%d.zip" % (RESTORE_STAGING, uid))
    if not os.path.exists(path):
        return msg_page("恢复失败", ["没有待恢复的备份，请重新上传。"],
                        back="/settings")
    try:
        zf = zipfile.ZipFile(path)
        data = json.loads(zf.read("data.json").decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad data")
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        return msg_page("恢复失败", ["备份文件已失效，请重新上传。"],
                        back="/settings")

    def pick(name):
        rows = data.get(name) or []
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    created = []
    try:
        _wipe_account(db, uid)
        novel_map = {}
        for n in pick("novels"):
            old = n.get("id")
            code = str(n.get("code") or "")
            if not code:
                continue
            args = (uid, code, str(n.get("title") or "未命名")[:60],
                    int(n.get("size") or 0), int(n.get("char_count") or 0),
                    str(n.get("chapters") or "[]"), int(n.get("views") or 0),
                    str(n.get("created_at") or now_str()))
            insert = ("INSERT INTO novels(owner_id,code,title,size,char_count,"
                      "chapters,views,created_at) VALUES(?,?,?,?,?,?,?,?)")
            try:
                cur = db.execute(insert, args)
            except sqlite3.IntegrityError:          # 共享链接码撞车时换一个
                args = (args[0], secrets.token_hex(6)) + args[2:]
                cur = db.execute(insert, args)
            nid = cur.lastrowid
            novel_map[old] = nid
            path = os.path.join(NOVEL_DIR, "%d.txt" % nid)
            try:
                content = zf.read("novels/%d.txt" % old)
            except KeyError:
                content = b""
            with open(path, "wb") as out:
                out.write(content)
            created.append(path)

        conv_map = {}
        for c in pick("conversations"):
            cur = db.execute(
                "INSERT INTO conversations(user_id,guest_key,title,last_model,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (uid, "", str(c.get("title") or "新会话"),
                 str(c.get("last_model") or ""),
                 str(c.get("created_at") or now_str()),
                 str(c.get("updated_at") or now_str())))
            conv_map[c.get("id")] = cur.lastrowid

        for m in pick("messages"):
            cid = conv_map.get(m.get("conv_id"))
            if cid is None:
                continue
            db.execute("INSERT INTO messages(conv_id,role,content,model,status,"
                       "started_at,created_at) VALUES(?,?,?,?,?,?,?)",
                       (cid, str(m.get("role") or "user")[:16],
                        str(m.get("content") or ""), str(m.get("model") or "")[:64],
                        str(m.get("status") or ""), float(m.get("started_at") or 0),
                        str(m.get("created_at") or now_str())))

        for p in pick("reading_progress"):
            nid = novel_map.get(p.get("novel_id"))
            if nid is None:
                continue
            db.execute("INSERT OR REPLACE INTO reading_progress"
                       "(user_id,novel_id,ci,page,updated_at) VALUES(?,?,?,?,?)",
                       (uid, nid, int(p.get("ci") or 0), int(p.get("page") or 1),
                        str(p.get("updated_at") or now_str())))

        for r in pick("rss_feeds"):
            db.execute("INSERT INTO rss_feeds(user_id,title,url,created_at) "
                       "VALUES(?,?,?,?)",
                       (uid, str(r.get("title") or ""), str(r.get("url") or ""),
                        str(r.get("created_at") or now_str())))
        for r in pick("quick_links"):
            db.execute("INSERT INTO quick_links(user_id,name,url,created_at) "
                       "VALUES(?,?,?,?)",
                       (uid, str(r.get("name") or ""), str(r.get("url") or ""),
                        str(r.get("created_at") or now_str())))
        for r in pick("weather_places"):
            db.execute("INSERT INTO weather_places(user_id,name,lat,lon,region,"
                       "created_at) VALUES(?,?,?,?,?,?)",
                       (uid, str(r.get("name") or ""), str(r.get("lat") or ""),
                        str(r.get("lon") or ""), str(r.get("region") or ""),
                        str(r.get("created_at") or now_str())))
        for r in pick("countdowns"):
            db.execute("INSERT INTO countdowns(user_id,name,target,repeat,"
                       "created_at) VALUES(?,?,?,?,?)",
                       (uid, str(r.get("name") or ""), str(r.get("target") or ""),
                        str(r.get("repeat") or "none"),
                        str(r.get("created_at") or now_str())))

        nav = pick("nav_prefs")
        if nav:
            db.execute("INSERT OR REPLACE INTO nav_prefs(user_id,hidden) VALUES(?,?)",
                       (uid, str(nav[0].get("hidden") or "")))
        ai = pick("ai_settings")
        if ai:
            a = ai[0]
            db.execute("INSERT INTO ai_settings(user_id,base_url,model,system_prompt,"
                       "temperature,pref_model) VALUES(?,?,?,?,?,?)",
                       (uid, str(a.get("base_url") or ""), str(a.get("model") or ""),
                        str(a.get("system_prompt") or "")[:500],
                        str(a.get("temperature") or "0.7"),
                        str(a.get("pref_model") or "")))
        pa = data.get("passwd_a") or ""
        if not isinstance(pa, str) or (pa and not secure.is_encrypted(pa)):
            pa = ""
        db.execute("UPDATE users SET passwd_a=? WHERE id=?", (pa, uid))
        db.commit()
    except Exception:
        db.rollback()
        for path in created:
            try:
                os.remove(path)
            except OSError:
                pass
        return msg_page("恢复失败", ["备份内容有误，请检查文件后重试。"], back="/settings")
    try:
        os.remove(path)
    except OSError:
        pass
    secure.forget_key(uid)
    return msg_page("数据已恢复", ["账号数据已按备份覆盖。"], back="/settings")


@bp.route("/settings/delete", methods=["POST"])
@login_required
def delete_account():
    """注销：确认用户名后删除账号与全部数据。"""
    user = current_user()
    if (request.form.get("confirm") or "").strip() != user["username"]:
        return msg_page("注销失败", ["请输入当前用户名确认。"], back="/settings")
    db = get_db()
    uid = user["id"]
    _wipe_account(db, uid)
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    db.commit()
    secure.forget_key(uid)
    logout_user()
    return msg_page("账号已注销", ["账号与全部数据已删除。"], back="/")
