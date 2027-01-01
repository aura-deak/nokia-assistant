"""诺基亚助手 · 功能机浏览器友好的动态网站（Flask）。
所有动态内容由服务端渲染，页面输出为最简 HTML（无 CSS/JS）。"""

import datetime
import os
import secrets

from flask import Flask, render_template, request, session, redirect, url_for

from db import init_db, get_db, close_db
from helpers import (client_ip, current_user, is_admin, msg_page,
                     register_filters, NAV_FUNCS)
import auth
import browse
import aichat
import novels
import tools
import weather
import rss
import announce
import feedback
import game
import devtools
import about
import features
import settings
import servers
import health
import countdown
import ratelimit

# 活跃度记录：每个用户最多 5 分钟落一次库，避免高频写
_SEEN_TTL = 300
_SEEN_MEMO = {}


def _touch_last_seen(uid):
    """节流更新 users.last_seen_at（约 5 分钟一次），供 /admin/stats 展示。"""
    import time as _t
    now = _t.time()
    ts = _SEEN_MEMO.get(uid)
    if ts is not None and now - ts < _SEEN_TTL:
        return
    _SEEN_MEMO[uid] = now
    try:
        db = get_db()
        db.execute("UPDATE users SET last_seen_at=? WHERE id=?",
                   (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), uid))
        db.commit()
    except Exception:
        pass


def _day(days_ago):
    """N 天前那天的 0 点，格式与 last_seen_at/created_at 一致（分钟精度字符串比较）。"""
    d = datetime.date.today() - datetime.timedelta(days=days_ago)
    return d.strftime("%Y-%m-%d") + " 00:00"


def create_app():
    app = Flask(__name__)
    base = os.path.dirname(os.path.abspath(__file__))
    key_path = os.path.join(base, "secret.key")
    key = (os.environ.get("SECRET_KEY") or "").strip()
    if not key and os.path.exists(key_path):
        key = open(key_path).read().strip()
    if len(key) < 64:                # 缺失或强度不足：重新生成 32 字节随机密钥
        key = secrets.token_hex(32)
        with open(key_path, "w") as f:
            f.write(key)
    try:
        os.chmod(key_path, 0o600)    # 密钥文件仅本人可读
    except OSError:
        pass
    app.config.update(
        SECRET_KEY=key,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # 每次请求都续期 30 天会话 cookie：功能机/网关下随机「掉登录」
        # 的主因之一是 cookie 到期前未续期
        SESSION_REFRESH_EACH_REQUEST=True,
        PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30,
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
        JSON_AS_ASCII=False,
    )
    init_db()
    app.teardown_appcontext(close_db)
    register_filters(app)
    from aikeys import model_display
    app.jinja_env.filters["aidisplay"] = model_display

    app.register_blueprint(auth.bp)
    app.register_blueprint(browse.bp)
    app.register_blueprint(aichat.bp)
    app.register_blueprint(novels.bp)
    app.register_blueprint(tools.bp)
    app.register_blueprint(weather.bp)
    app.register_blueprint(rss.bp)
    app.register_blueprint(announce.bp)
    app.register_blueprint(feedback.bp)
    app.register_blueprint(game.bp)
    app.register_blueprint(devtools.bp)
    app.register_blueprint(about.bp)
    app.register_blueprint(features.bp)
    app.register_blueprint(settings.bp)
    app.register_blueprint(servers.bp)
    app.register_blueprint(health.bp)
    app.register_blueprint(countdown.bp)
    servers.start_scheduler()

    @app.route("/")
    def index():
        db = get_db()
        user = current_user()
        cd_items = countdown.home_items(user)
        for it in cd_items:
            it["repeat_label"] = countdown.REPEAT_NAMES.get(
                it["repeat"], "")
        reader_key = announce._reader_key(user)
        if reader_key:
            letters = announce._unread_all(db, reader_key,
                                           categories=("letter",))
            normals = announce._unread_all(db, reader_key,
                                           categories=("normal",))
        else:
            letters = db.execute(
                "SELECT * FROM announcements"
                " WHERE COALESCE(category,'normal')='letter'"
                " ORDER BY id DESC").fetchall()
            normals = db.execute(
                "SELECT * FROM announcements"
                " WHERE COALESCE(category,'normal')='normal'"
                " ORDER BY id DESC").fetchall()
        titles = {}
        for r in letters + normals:
            titles[r["id"]] = announce._row_title(r)
        release = announce._latest_release(db)
        if reader_key and release is not None:
            read = db.execute(
                "SELECT 1 FROM announcement_reads WHERE announcement_id=?"
                " AND reader_key=?", (release["id"], reader_key)).fetchone()
            if read:
                release = None
        return render_template("index.html", user=user,
                               letters=letters, normals=normals,
                               titles=titles, release=release,
                               release_title=(announce._row_title(release)
                                              if release else ""),
                               cd_items=countdown.home_items(user))

    @app.route("/admin/stats")
    def admin_stats():
        """管理员统计页：用户数、近 1/7/30 天活跃、注册时间与最近活跃列表。"""
        user = current_user()
        if not user:
            return redirect("/login?next=/admin/stats")
        if not is_admin(user["username"]):
            return msg_page("无权限", ["统计页仅管理员可见。"], back="/")
        db = get_db()
        try:
            page = max(1, int(request.args.get("page", 1) or 1))
        except ValueError:
            page = 1
        stats = db.execute(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN last_seen_at >= ? THEN 1 ELSE 0 END) AS d1,"
            " SUM(CASE WHEN last_seen_at >= ? THEN 1 ELSE 0 END) AS d7,"
            " SUM(CASE WHEN last_seen_at >= ? THEN 1 ELSE 0 END) AS d30"
            " FROM users",
            (_day(0), _day(7), _day(30))).fetchone()
        PAGE = 12
        total = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_pages = max(1, -(-total // PAGE))
        page = min(page, total_pages)
        users = db.execute(
            "SELECT username, created_at, last_seen_at FROM users "
            "ORDER BY last_seen_at DESC, id DESC LIMIT ? OFFSET ?",
            (PAGE, (page - 1) * PAGE)).fetchall()
        return render_template("admin/stats.html", stats=stats, users=users,
                               page=page, total_pages=total_pages)

    @app.context_processor
    def inject_user():
        user = current_user()
        funcs = NAV_FUNCS
        if user:
            try:
                funcs = settings.nav_visible(get_db(), user["id"])
            except Exception:
                funcs = NAV_FUNCS
        return {"g_user": user, "nav_funcs": funcs}

    @app.before_request
    def rate_limit_guard():
        """IP + 用户名双维度限流（60 秒滑动窗口）+ 用户活跃度记录。"""
        if request.endpoint in (None, "static"):
            return None
        ip = client_ip()
        uname = ""
        user = current_user()
        if user:
            uname = user["username"]
            _touch_last_seen(user["id"])
        elif request.method == "POST" and request.endpoint in ("auth.login_page",
                                                               "auth.register"):
            uname = (request.form.get("username") or "").strip()[:32]
        ok, dim = ratelimit.check(ip, uname or None)
        if not ok:
            label = "IP" if dim == "ip" else "账号"
            return msg_page("请求过于频繁",
                            ["触发了%s限流，请稍后再试。" % label], back="/"), 429
        return None

    @app.after_request
    def no_cache(resp):
        # 页面大小测试页测的是浏览器解析上限，允许传输层缓存
        if request.endpoint == "test.size" and resp.status_code == 200:
            return resp
        # 功能机代理可能缓存页面；聊天状态需要手动刷新可见，必须禁缓存
        resp.headers["Cache-Control"] = "no-store, max-age=0"
        # 提示网关：响应内容随 Cookie 不同而不同，禁止按 URL 复用缓存页
        # （随机「掉登录」的常见根因是网关复用了缓存下来的未登录页面）
        vary = resp.headers.get("Vary")
        if vary:
            if "Cookie" not in vary:
                resp.headers["Vary"] = vary + ", Cookie"
        else:
            resp.headers["Vary"] = "Cookie"
        return resp

    @app.errorhandler(404)
    def not_found(_e):
        from helpers import msg_page
        return msg_page("页面不存在", ["请从主页重新进入。"], back="/"), 404

    @app.errorhandler(413)
    def too_large(_e):
        from helpers import msg_page
        return msg_page("内容过大", ["上传的文件超出限制（16MB）。"], back="/"), 413

    @app.errorhandler(500)
    def server_error(e):
        from helpers import msg_page
        detail = "%s: %s" % (type(e).__name__, e) if e else "请返回重试。"
        return msg_page("服务器开小差了", [detail[:200], "请返回重试。"],
                        back="/"), 500

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port, threaded=True)
