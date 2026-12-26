"""浏览器能力测试页（/test）。

功能机浏览器能力参差，提供三组人工测试：
- HTML5/CSS3 能力对照清单（服务端无法真正探测，输出标记探针由用户肉眼确认）；
- 字符容纳宽度测试（+1/+10/-1/-10 调整一行字符数直到恰好不换行）；
- 页面大小上限测试（灌随机字符，逐级调整大小直到浏览器加载失败）。

页面大小测试的防护：
- 仅限已登录注册用户；
- 每个用户每天限测若干次（默认 1 次），一次测试在「达到上限」或
  「相邻请求间隔超过 gap_seconds」时结束；
- 按 IP 额外限流；
- 随机文本在初始化时生成一次 data/test_random.txt，后续只读取文件；
- 成功响应允许缓存（测的是功能机浏览器解析上限），不按 Cookie 区分。

所有数值参数都在 config.json 的 test_size 节（热读，缺省用默认值）。
注意：/test/size 页面按设计超过全站 8KB 单页上限，属于唯一豁免
（该页本身就是用来测浏览器加载上限的）。
"""

import base64
import json
import os
import sqlite3
import tempfile
import time

from flask import Blueprint, make_response, render_template, request

import ratelimit
from db import DB_PATH
from helpers import CONFIG_PATH, client_ip, current_user, msg_page

bp = Blueprint("test", __name__, url_prefix="/test")

RANDOM_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "data", "test_random.txt")

_CFG_DEFAULTS = {
    "max_kb": 5120,          # 单页上限 5MB
    "gap_seconds": 600,      # 相邻请求间隔超过此秒数视为本次测试结束
    "daily_runs": 1,         # 每用户每天可测次数
    "ip_per_minute": 30,     # 每 IP 每分钟 /test/size 请求数
    "cache_seconds": 86400,  # 成功响应允许缓存秒数
}


def _size_cfg():
    out = dict(_CFG_DEFAULTS)
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        sec = cfg.get("test_size") if isinstance(cfg, dict) else None
        if isinstance(sec, dict):
            for k in out:
                v = sec.get(k)
                if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                    out[k] = v
    except (OSError, ValueError):
        pass
    return out


def _ensure_random_file(need_bytes):
    """初始化时生成一次随机文本文件，后续直接读取；文件已够大则复用。"""
    need = (need_bytes + 3) // 4 * 4
    try:
        if os.path.getsize(RANDOM_FILE) >= need:
            return
    except OSError:
        pass
    os.makedirs(os.path.dirname(RANDOM_FILE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(RANDOM_FILE),
                               prefix=".test_random_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            written = 0
            while written < need:
                chunk = os.urandom(3 * 1024 * 1024)
                data = base64.b64encode(chunk)[:need - written]
                f.write(data)
                written += len(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, RANDOM_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _random_text(n):
    """从随机文本文件读取前 n 个字符。"""
    with open(RANDOM_FILE, "rb") as f:
        return f.read(n).decode("ascii")


_ensure_random_file(_size_cfg()["max_kb"] * 1024)


def _consume_run(user_id, now, capped_now, cfg):
    """按日/按次记录页面大小测试。

    返回 (allowed, ended_now)。一次测试在达到上限（capped_now）或
    相邻请求间隔超过 gap_seconds 时结束；结束次数达到 daily_runs 后当天拒绝。
    """
    today = time.strftime("%Y-%m-%d")
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute(
            "SELECT day, runs, last_ts, ended FROM size_test_runs "
            "WHERE user_id=?", (user_id,)).fetchone()
        if row is None or row["day"] != today:
            runs, ended, last_ts = 0, 0, 0.0
        else:
            runs, ended, last_ts = row["runs"], row["ended"], row["last_ts"]

        if runs > 0 and not ended and last_ts and now - last_ts > cfg["gap_seconds"]:
            ended = 1  # 离线超过间隔，视为本次测试结束

        if runs == 0 or ended:
            if runs >= cfg["daily_runs"]:
                con.execute(
                    "INSERT INTO size_test_runs(user_id,day,runs,last_ts,ended) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                    "day=excluded.day, runs=excluded.runs, "
                    "last_ts=excluded.last_ts, ended=excluded.ended",
                    (user_id, today, runs, last_ts, 1))
                con.commit()
                return False, False
            runs += 1
            ended = 1 if capped_now else 0
            con.execute(
                "INSERT INTO size_test_runs(user_id,day,runs,last_ts,ended) "
                "VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "day=excluded.day, runs=excluded.runs, "
                "last_ts=excluded.last_ts, ended=excluded.ended",
                (user_id, today, runs, now, ended))
            con.commit()
            return True, bool(ended)

        ended = 1 if capped_now else 0
        con.execute(
            "UPDATE size_test_runs SET last_ts=?, ended=? WHERE user_id=?",
            (now, ended, user_id))
        con.commit()
        return True, bool(ended)
    finally:
        con.close()


@bp.route("/", strict_slashes=False)
def index():
    return render_template("test/index.html")


@bp.route("/html5")
def html5():
    return render_template("test/html5.html", ua=request.headers.get("User-Agent", ""))


@bp.route("/width")
def width():
    try:
        n = max(1, min(400, int(request.args.get("n", 40))))
    except ValueError:
        n = 40
    return render_template("test/width.html", n=n)


@bp.route("/size")
def size():
    cfg = _size_cfg()
    if not ratelimit.allow("test_size_ip:" + client_ip(), cfg["ip_per_minute"]):
        return msg_page("请求过于频繁",
                        ["页面大小测试请求太快，请稍后再试。"], back="/test"), 429
    user = current_user()
    if not user:
        return msg_page("请先登录",
                        ["页面大小测试仅限注册用户，请登录后再试。"],
                        back="/login"), 403
    try:
        raw_kb = int(request.args.get("kb", 10))
    except ValueError:
        raw_kb = 10
    max_kb = cfg["max_kb"]
    capped = raw_kb > max_kb
    kb = max(1, min(max_kb, raw_kb))
    reached_max = raw_kb >= max_kb
    _ensure_random_file(max_kb * 1024)
    now = time.time()
    allowed, ended_now = _consume_run(user["id"], now, reached_max, cfg)
    if not allowed:
        return msg_page("今日测试次数已用完",
                        ["页面大小测试每个账号每天可测 %d 次，"
                         "本次测试已结束，明天再来。" % cfg["daily_runs"]],
                        back="/test"), 429
    body = _random_text(kb * 1024)
    resp = make_response(render_template(
        "test/size.html", kb=kb, body=body, capped=capped, max_kb=max_kb,
        ended=ended_now, daily_runs=cfg["daily_runs"],
        gap_minutes=max(1, cfg["gap_seconds"] // 60)))
    resp.headers["Cache-Control"] = "public, max-age=%d" % cfg["cache_seconds"]
    return resp
