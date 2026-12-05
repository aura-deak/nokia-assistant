"""公告板：主页展示公告；管理员（config.json admin_users）可发布/删除。
未登录也能看公告（只读），以此引导登录。
另有带鉴权的 JSON API（POST /api/announce）：密钥存 config.json 的
api_keys.announce，每次请求热读；供 GitHub Actions 发版本日志。"""

import functools
import json

from flask import Blueprint, redirect, request

from db import get_db
from helpers import CONFIG_PATH, current_user, is_admin, login_required, msg_page, now_str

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
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect("/login")
        if not is_admin(user["username"]):
            return msg_page("无权限", ["公告管理仅限管理员账号。"], back="/")
        return view(*args, **kwargs)
    return wrapped


def _api_key(name):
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


def _authorized(name):
    """校验请求携带的密钥：X-Api-Key 或 Authorization: Bearer。"""
    expected = _api_key(name)
    if not expected:
        return False
    got = request.headers.get("X-Api-Key", "").strip()
    if not got:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            got = auth[7:].strip()
    return bool(got) and _consteq(got, expected)


def _consteq(a, b):
    """恒时比较，避免时序侧信道。"""
    import hmac
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


@bp.route("/api/announce", methods=["POST"])
def api_post():
    """带鉴权的公告发布 API（JSON）：{author?, content}。
    密钥：config.json api_keys.announce；X-Api-Key 或 Bearer 携带。"""
    if not _authorized("announce"):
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
