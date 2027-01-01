"""公共辅助：登录态、提示页、模板过滤器。"""

import datetime
import functools
import json
import os
import secrets
from flask import session, redirect, url_for, render_template, request
from markupsafe import Markup, escape


def client_ip():
    """取访客 IP；本机经 Cloudflare 隧道时取真实访客地址。"""
    ip = request.remote_addr or "?"
    if ip in ("127.0.0.1", "::1"):
        fwd = (request.headers.get("CF-Connecting-IP")
               or (request.headers.get("X-Forwarded-For") or "").split(",")[0])
        fwd = (fwd or "").strip()[:64]
        if fwd:
            ip = fwd
    return ip


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def current_user():
    """返回 {'id':.., 'username':..} 或 None。登录态存于签名 Cookie。"""
    uid = session.get("uid")
    if not uid:
        return None
    return {"id": uid, "username": session.get("uname", "")}


def login_user(user_id, username):
    """登录：写会话并落一行 sessions 表（会话标识持久化，便于审计与统计）。"""
    import sqlite3
    from db import DB_PATH
    sid = secrets.token_hex(16)
    session["uid"] = user_id
    session["uname"] = username
    session["sid"] = sid
    session.permanent = True
    try:
        con = sqlite3.connect(DB_PATH)
        con.execute(
            "INSERT INTO sessions(sid,user_id,username,created_at) VALUES(?,?,?,?)",
            (sid, user_id, username, now_str()))
        con.commit()
        con.close()
    except Exception:
        pass


def logout_user():
    session.pop("uid", None)
    session.pop("uname", None)
    session.pop("sid", None)


def guest_key():
    """游客身份键：存于签名 Cookie，未登录者的会话靠它区分。"""
    k = session.get("gkey")
    if not k:
        k = secrets.token_hex(16)
        session["gkey"] = k
        session.permanent = True
    return k


CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

# 底栏功能行与「全部功能」页共用：(slug, 名称, 地址)
NAV_FUNCS = [
    ("browse", "浏览", "/browse"),
    ("ai", "AI", "/ai/"),
    ("novel", "小说", "/novel"),
    ("dict", "词典", "/dict"),
    ("weather", "天气", "/weather"),
    ("rss", "RSS", "/rss"),
    ("game", "五子棋", "/game"),
    ("test", "测试", "/test"),
    ("status", "服务状态", "/status"),
    ("countdown", "倒计日", "/countdown"),
]


def load_privileged():
    """读取 config.json 的 privileged_users（用户名列表）。
    每次调用都重新读文件，修改后无需重启即可生效。"""
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError):
        return []
    users = cfg.get("privileged_users") if isinstance(cfg, dict) else None
    return users if isinstance(users, list) else []


def is_privileged(username):
    return username in load_privileged()


def load_admins():
    """读取 config.json 的 admin_users（用户名列表），每次调用重读文件。
    管理员可发布公告；与 privileged_users 相互独立。"""
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError):
        return []
    users = cfg.get("admin_users") if isinstance(cfg, dict) else None
    return users if isinstance(users, list) else []


def is_admin(username):
    return username in load_admins()


def site_identity():
    """页脚身份：部署名（deploy.server_name，缺省「诺基亚助手」）+ 版本号（.version）。"""
    name = ""
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        d = cfg.get("deploy") if isinstance(cfg, dict) else None
        if isinstance(d, dict) and isinstance(d.get("server_name"), str):
            name = d["server_name"].strip()
    except (OSError, ValueError):
        pass
    try:
        from about import _version
        version = _version()
    except Exception:
        version = "dev"
    return {"site_name": name or "诺基亚助手", "version": version}


def api_key(name):
    """读 config.json 的 api_keys.<name>，每次调用重读文件（改完免重启）。"""
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        keys = cfg.get("api_keys")
        if isinstance(keys, dict):
            k = keys.get(name)
            if isinstance(k, str) and k.strip():
                return k.strip()
    except (OSError, ValueError):
        pass
    return ""


def api_authorized(name):
    """校验请求携带的 API 密钥：X-Api-Key 或 Authorization: Bearer。
    未配置该密钥时一律不通过。用 hmac.compare_digest 恒时比较。"""
    import hmac as _hmac
    import re as _re
    expected = api_key(name)
    if not expected:
        return False
    got = (request.headers.get("X-Api-Key") or "").strip()
    if not got:
        auth = (request.headers.get("Authorization") or "").strip()
        m = _re.match(r"(?i)^bearer\s+(.+)$", auth)
        if m:
            got = m.group(1).strip()
    return bool(got) and _hmac.compare_digest(got.encode("utf-8"),
                                              expected.encode("utf-8"))


def login_required(view):
    """页面需要登录；未登录跳登录页并记住来源。"""
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return redirect(url_for("auth.login_page", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def msg_page(title, body_lines, back="/"):
    """统一的纯文本提示页。"""
    return render_template("message.html", title=title,
                           body_lines=body_lines, back=back)


def confirm_page(title, action, cancel, lines=(), button="确认删除"):
    """删除等不可逆操作的二次确认页：确认表单（POST action）+ 取消链接。
    全站无 JS，不可逆操作一律先经本页再执行。"""
    return render_template("confirm.html", title=title, action=action,
                           cancel=cancel, lines=lines, button=button)


def nl2br(text):
    """转义后把换行转成 <br>，用于服务端渲染的文本。
    注意：Markup.replace 会转义参数，须先转回普通 str 再替换。"""
    escaped = str(escape(text or ""))
    return Markup(escaped.replace("\r\n", "\n").replace("\n", "<br>"))


def register_filters(app):
    from mdrender import render as render_markdown
    app.jinja_env.filters["nl2br"] = nl2br
    app.jinja_env.filters["md"] = render_markdown

    @app.context_processor
    def _inject_site_identity():
        return site_identity()
