"""服务器与节点列表：申请、审核、分发与同步。

列表唯一来源是 data/servers.json（含角色与简介）。首次缺失时从旧
config.json 的 servers 节迁移。同步配置在 config.json 的 sync 节（热读）：

- sync_paused / syncable / sync_url / accept_applications / local_url

角色只是给服主参考的配置组合（README 有对照表），代码按其语义行事：
- 申请仅在 sync_url 为空且 syncable 为真且 accept_applications 为真时受理；
- syncable 为真时对外提供 GET /api/servers/sync；
- sync_url 非空时每天随机时间拉取上游并校验后覆盖本地列表；
  请求携带自身基址 source，响应带自身的同步源地址 source，
  任一方发现 source 是本机地址即拒绝（防自拉与环路）。
"""

import functools
import json
import os
import random
import sqlite3
import tempfile
import threading
import time
from urllib.parse import urlsplit

import requests
from flask import Blueprint, redirect, render_template, request

from db import DB_PATH, get_db
from helpers import (CONFIG_PATH, current_user, is_admin, msg_page, now_str)

bp = Blueprint("servers", __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SERVERS_FILE = os.path.join(BASE_DIR, "data", "servers.json")

ROLE_LABELS = {
    "root": "主服务器",
    "root_readonly": "只读根",
    "mirror_distributor": "镜像分发节点",
    "mirror_consumer": "纯消费镜像",
    "standalone": "独立实例",
}
ROLES = tuple(ROLE_LABELS)
BROWSE_POLICIES = {
    "strict": "严格（遵守 robots、开启 SSRF 防护与端口白名单）",
    "loose": "宽松（放宽浏览限制）",
    "custom": "自定义（见配置说明）",
}

NAME_MAX = 64
URL_MAX = 256
DESC_MAX = 500
NOTE_MAX = 500
LIST_MAX = 500
FETCH_MAX_BYTES = 1024 * 1024
HTTP_TIMEOUT = 10
SYNC_UA = "NokiaAssistantSync/1.0"
SYNC_INTERVAL = 30

_SYNC_DEFAULTS = {
    "sync_paused": False,
    "syncable": False,
    "sync_url": "",
    "accept_applications": False,
    "local_url": [],
}


# ---- 配置读取（热读）----

def _raw_config():
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        if isinstance(cfg, dict):
            return cfg
    except (OSError, ValueError):
        pass
    return {}


def sync_cfg():
    out = dict(_SYNC_DEFAULTS)
    out["local_url"] = []
    cfg = _raw_config()
    sec = cfg.get("sync") if isinstance(cfg, dict) else None
    if isinstance(sec, dict):
        for k in ("sync_paused", "syncable", "accept_applications"):
            if isinstance(sec.get(k), bool):
                out[k] = sec[k]
        u = sec.get("sync_url")
        if isinstance(u, str):
            out["sync_url"] = u.strip()
        lu = sec.get("local_url")
        if isinstance(lu, list):
            out["local_url"] = [str(x).strip() for x in lu
                                if isinstance(x, str) and x.strip()]
    return out


def accept_enabled(cfg=None):
    """是否受理申请：仅无上游、可分发且开启 accept_applications 时有效。"""
    cfg = cfg or sync_cfg()
    return bool(cfg["accept_applications"] and cfg["syncable"]
                and not cfg["sync_url"])


# ---- URL 工具 ----

def valid_url(u):
    if not isinstance(u, str):
        return False
    u = u.strip()
    if not u or len(u) > URL_MAX:
        return False
    parts = urlsplit(u)
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def normalize_url(u):
    """归一化基址：scheme/host 小写、去尾斜杠、丢 query/fragment；非法返回 ""。"""
    if not isinstance(u, str):
        return ""
    parts = urlsplit(u.strip())
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if scheme not in ("http", "https") or not netloc:
        return ""
    path = parts.path.rstrip("/")
    return "%s://%s%s" % (scheme, netloc, path)


def _is_local_url(u, cfg):
    n = normalize_url(u)
    if not n:
        return False
    return any(normalize_url(x) == n for x in cfg.get("local_url", []))


# ---- 列表存储 data/servers.json ----

def _empty_data():
    return {"version": 1, "updated_at": "", "source": "", "servers": []}


def _entry_norm(item):
    name = item.get("name")
    url = item.get("url")
    role = item.get("role")
    desc = item.get("desc")
    return {
        "name": name.strip() if isinstance(name, str) else "",
        "url": url.strip() if isinstance(url, str) else "",
        "role": role if isinstance(role, str) and role in ROLES else "",
        "desc": desc.strip() if isinstance(desc, str) else "",
    }


def save_data(data):
    os.makedirs(os.path.dirname(SERVERS_FILE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(SERVERS_FILE),
                               prefix=".servers_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, SERVERS_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return data


def _migrate_from_config():
    """旧 config.json 的 servers 键值对迁移为 data/servers.json。"""
    cfg = _raw_config()
    old = cfg.get("servers") if isinstance(cfg, dict) else None
    entries = []
    if isinstance(old, dict):
        for k, v in old.items():
            if isinstance(v, str) and v.strip():
                entries.append({"name": str(k).strip(), "url": v.strip(),
                                "role": "", "desc": ""})
    data = {"version": 1, "updated_at": now_str(), "source": "",
            "servers": entries}
    return save_data(data)


def load_data():
    try:
        with open(SERVERS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = None
    if not isinstance(raw, dict) or not isinstance(raw.get("servers"), list):
        return _migrate_from_config()
    servers = [_entry_norm(x) for x in raw["servers"]
               if isinstance(x, dict) and _entry_norm(x)["name"]]
    return {
        "version": 1,
        "updated_at": raw.get("updated_at") if isinstance(raw.get("updated_at"), str) else "",
        "source": raw.get("source") if isinstance(raw.get("source"), str) else "",
        "servers": servers,
    }


def load_list():
    return load_data()["servers"]


# ---- DB 状态辅助 ----

def _conn():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _kv_get(key):
    con = _conn()
    try:
        row = con.execute("SELECT value FROM sync_state WHERE key=?",
                          (key,)).fetchone()
        return row["value"] if row else ""
    finally:
        con.close()


def _kv_set(key, value):
    con = _conn()
    try:
        con.execute(
            "INSERT INTO sync_state(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value))
        con.commit()
    finally:
        con.close()


def _day_str(now=None):
    return time.strftime("%Y-%m-%d", time.localtime(
        time.time() if now is None else float(now)))


# ---- 申请表单校验 ----

def _compose_desc(browse_policy, config_note, desc):
    parts = []
    if browse_policy in BROWSE_POLICIES:
        parts.append("浏览策略：" + BROWSE_POLICIES[browse_policy])
    if config_note:
        parts.append("配置说明：" + config_note)
    if desc:
        parts.append(desc)
    return "；".join(parts)[:DESC_MAX]


def _validate_application(form, entries):
    """校验申请表单，返回 (fields, err)。"""
    kind = (form.get("kind") or "new").strip()
    if kind not in ("new", "update"):
        return None, "申请类型无效。"
    target_url = (form.get("target_url") or "").strip()
    name = (form.get("name") or "").strip()
    url = (form.get("url") or "").strip()
    role = (form.get("role") or "").strip()
    browse_policy = (form.get("browse_policy") or "").strip()
    config_note = (form.get("config_note") or "").strip()
    desc = (form.get("desc") or "").strip()

    if len(name) > NAME_MAX:
        return None, "名称不能超过 %d 字。" % NAME_MAX
    if url and not valid_url(url):
        return None, "URL 必须是 http/https 地址且不超过 %d 字。" % URL_MAX
    if role and role not in ROLES:
        return None, "角色无效。"
    if browse_policy and browse_policy not in BROWSE_POLICIES:
        return None, "浏览策略无效。"
    if len(config_note) > NOTE_MAX:
        return None, "配置说明不能超过 %d 字。" % NOTE_MAX
    if len(desc) > DESC_MAX:
        return None, "简介不能超过 %d 字。" % DESC_MAX

    if kind == "new":
        if not name or not url or not role:
            return None, "新登记须填写名称、URL 与角色。"
    else:
        if not target_url:
            return None, "更改信息须选择要更改的服务器。"
        norm_target = normalize_url(target_url)
        if not any(normalize_url(e["url"]) == norm_target for e in entries):
            return None, "要更改的服务器不在当前列表中。"
        if not (name or url or role or browse_policy or config_note or desc):
            return None, "更改信息至少填写一项新内容。"
        if not url:
            for e in entries:
                if normalize_url(e["url"]) == norm_target:
                    url = e["url"]
                    break
    return {
        "kind": kind, "target_url": target_url, "name": name, "url": url,
        "role": role, "browse_policy": browse_policy,
        "config_note": config_note, "desc": desc,
    }, ""


# ---- 页面 ----

def _admin_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return redirect("/login")
        if not is_admin(user["username"]):
            return msg_page("无权限", ["仅管理员可管理服务器申请。"],
                            back="/servers")
        return view(*args, **kwargs)
    return wrapped


@bp.route("/servers")
def list_page():
    cfg = sync_cfg()
    user = current_user()
    admin = bool(user and is_admin(user["username"]))
    return render_template("servers.html", servers=load_list(),
                           role_labels=ROLE_LABELS,
                           accept=accept_enabled(cfg), admin=admin)


@bp.route("/servers/migrate")
def migrate():
    return render_template("servers_migrate.html")


@bp.route("/servers/apply", methods=["GET", "POST"])
def apply():
    user = current_user()
    if not user:
        return redirect("/login?next=/servers/apply")
    cfg = sync_cfg()
    if not accept_enabled(cfg):
        return msg_page("不受理申请",
                        ["本服务器当前不接受服务器登记申请。"],
                        back="/servers"), 403
    entries = load_list()
    if request.method == "GET":
        kind = request.args.get("kind") or "new"
        if kind not in ("new", "update"):
            kind = "new"
        return render_template("servers_apply.html", servers=entries,
                               roles=ROLE_LABELS,
                               policies=BROWSE_POLICIES, kind=kind)
    fields, err = _validate_application(request.form, entries)
    if err:
        return msg_page("提交失败", [err], back="/servers/apply"), 400
    db = get_db()
    dup = db.execute(
        "SELECT id FROM server_applications WHERE status='pending' "
        "AND kind=? AND url=? AND target_url=?",
        (fields["kind"], fields["url"], fields["target_url"])).fetchone()
    if dup:
        return msg_page("提交失败", ["该信息的申请尚待审核，请勿重复提交。"],
                        back="/servers/apply"), 400
    db.execute(
        "INSERT INTO server_applications(kind,target_url,name,url,role,"
        "browse_policy,config_note,desc,username,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (fields["kind"], fields["target_url"], fields["name"], fields["url"],
         fields["role"], fields["browse_policy"], fields["config_note"],
         fields["desc"], user["username"], "pending", now_str()))
    db.commit()
    return msg_page("申请已提交",
                    ["请等待管理员审核。审核只核对登记信息，不代表服务器已被官方认证。"],
                    back="/servers")


@bp.route("/servers/admin")
@_admin_required
def admin_page():
    db = get_db()
    apps = db.execute(
        "SELECT * FROM server_applications WHERE status='pending' "
        "ORDER BY id ASC").fetchall()
    decided = db.execute(
        "SELECT * FROM server_applications WHERE status!='pending' "
        "ORDER BY id DESC LIMIT 10").fetchall()
    cfg = sync_cfg()
    last_result = {}
    try:
        last_result = json.loads(_kv_get("last_result") or "{}")
        if not isinstance(last_result, dict):
            last_result = {}
    except ValueError:
        last_result = {}
    return render_template(
        "servers_admin.html", apps=apps, decided=decided,
        role_labels=ROLE_LABELS, policies=BROWSE_POLICIES,
        cfg=cfg, last_sync_day=_kv_get("last_sync_day"),
        last_result=last_result,
        can_sync=bool(cfg["sync_url"] and not cfg["sync_paused"]))


def _apply_approval(db, app_row):
    """同意申请：新登记写入/更新列表，更改按 target_url 更新条目。"""
    data = load_data()
    entries = data["servers"]
    role = app_row["role"]
    desc = _compose_desc(app_row["browse_policy"], app_row["config_note"],
                         app_row["desc"])
    if app_row["kind"] == "new":
        norm = normalize_url(app_row["url"])
        found = None
        for e in entries:
            if normalize_url(e["url"]) == norm:
                found = e
                break
        if found is None:
            entries.append({"name": app_row["name"], "url": app_row["url"],
                            "role": role, "desc": desc})
        else:
            if app_row["name"]:
                found["name"] = app_row["name"]
            if role:
                found["role"] = role
            if desc:
                found["desc"] = desc
    else:
        norm = normalize_url(app_row["target_url"])
        for e in entries:
            if normalize_url(e["url"]) == norm:
                if app_row["name"]:
                    e["name"] = app_row["name"]
                if app_row["url"] and normalize_url(app_row["url"]) != norm:
                    e["url"] = app_row["url"]
                if role:
                    e["role"] = role
                if desc:
                    e["desc"] = desc
                break
    data["servers"] = entries
    save_data(data)


@bp.route("/servers/applications/<int:aid>/approve", methods=["POST"])
@_admin_required
def approve(aid):
    db = get_db()
    row = db.execute("SELECT * FROM server_applications WHERE id=?",
                     (aid,)).fetchone()
    if not row or row["status"] != "pending":
        return msg_page("操作失败", ["申请不存在或已处理。"], back="/servers/admin"), 404
    _apply_approval(db, row)
    db.execute(
        "UPDATE server_applications SET status='approved', decided_at=? "
        "WHERE id=?", (now_str(), aid))
    db.commit()
    return redirect("/servers/admin")


@bp.route("/servers/applications/<int:aid>/reject", methods=["POST"])
@_admin_required
def reject(aid):
    db = get_db()
    row = db.execute("SELECT * FROM server_applications WHERE id=?",
                     (aid,)).fetchone()
    if not row or row["status"] != "pending":
        return msg_page("操作失败", ["申请不存在或已处理。"], back="/servers/admin"), 404
    db.execute(
        "UPDATE server_applications SET status='rejected', decided_at=? "
        "WHERE id=?", (now_str(), aid))
    db.commit()
    return redirect("/servers/admin")


# ---- 同步接口与拉取 ----

def _sync_payload():
    cfg = sync_cfg()
    upstream = cfg["sync_url"]
    if upstream:
        source = upstream
    elif cfg["local_url"]:
        source = cfg["local_url"][0]
    else:
        source = ""
    return {"ok": True, "source": source, "servers": load_list()}


@bp.route("/api/servers/sync")
def api_sync():
    cfg = sync_cfg()
    if not cfg["syncable"]:
        return json.dumps({"ok": False, "error": "not_syncable"}), 404, \
            {"Content-Type": "application/json"}
    source = (request.args.get("source") or "").strip()
    if source and _is_local_url(source, cfg):
        return json.dumps({"ok": False, "error": "self_source"}), 403, \
            {"Content-Type": "application/json"}
    return json.dumps(_sync_payload(), ensure_ascii=False), 200, \
        {"Content-Type": "application/json; charset=utf-8"}


def _valid_entry(item):
    if not isinstance(item, dict):
        return None
    name = item.get("name")
    url = item.get("url")
    role = item.get("role", "")
    desc = item.get("desc", "")
    if not isinstance(name, str) or not name.strip() \
            or len(name.strip()) > NAME_MAX:
        return None
    if not isinstance(url, str) or not valid_url(url):
        return None
    if role is None:
        role = ""
    if not isinstance(role, str) or (role and role not in ROLES):
        return None
    if desc is None:
        desc = ""
    if not isinstance(desc, str) or len(desc) > DESC_MAX:
        return None
    return {"name": name.strip(), "url": url.strip(), "role": role,
            "desc": desc.strip()}


def _mark_attempt(ok, err, now):
    today = _day_str(now)
    _kv_set("last_sync_day", today)
    _kv_set("last_result", json.dumps(
        {"ok": bool(ok), "err": err, "at": float(now), "day": today}))


def sync_once(cfg=None, now=None):
    """立即从 sync_url 拉取列表并校验后覆盖本地；返回 (ok, err)。"""
    cfg = cfg or sync_cfg()
    now = time.time() if now is None else float(now)
    upstream = cfg["sync_url"].strip()
    if not upstream:
        return False, "no_sync_url"
    if cfg["sync_paused"]:
        return False, "paused"
    url = upstream.rstrip("/") + "/api/servers/sync"
    params = {"source": cfg["local_url"][0] if cfg["local_url"] else ""}
    try:
        resp = requests.get(url, params=params, timeout=HTTP_TIMEOUT,
                            headers={"User-Agent": SYNC_UA}, stream=True)
        with resp:
            if resp.status_code != 200:
                err = "http_%d" % resp.status_code
                _mark_attempt(False, err, now)
                return False, err
            chunks = []
            total = 0
            for chunk in resp.iter_content(65536):
                total += len(chunk)
                if total > FETCH_MAX_BYTES:
                    _mark_attempt(False, "too_large", now)
                    return False, "too_large"
                chunks.append(chunk)
    except requests.RequestException:
        _mark_attempt(False, "request_failed", now)
        return False, "request_failed"
    try:
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        _mark_attempt(False, "bad_json", now)
        return False, "bad_json"
    if not isinstance(data, dict):
        _mark_attempt(False, "bad_json", now)
        return False, "bad_json"
    servers = data.get("servers")
    if not isinstance(servers, list) or not servers:
        _mark_attempt(False, "empty_list", now)
        return False, "empty_list"
    if len(servers) > LIST_MAX:
        _mark_attempt(False, "too_many", now)
        return False, "too_many"
    resp_source = data.get("source")
    if not isinstance(resp_source, str):
        resp_source = ""
    resp_source = resp_source.strip()
    if resp_source and _is_local_url(resp_source, cfg):
        _mark_attempt(False, "loop_source", now)
        return False, "loop_source"
    clean = []
    for item in servers:
        e = _valid_entry(item)
        if e is None:
            _mark_attempt(False, "bad_entry", now)
            return False, "bad_entry"
        clean.append(e)
    save_data({"version": 1, "updated_at": now_str(),
               "source": resp_source, "servers": clean})
    _mark_attempt(True, "", now)
    return True, ""


def _day_plan(now):
    """当天随机同步时间（epoch 秒），存 sync_state 同日复用。"""
    today = _day_str(now)
    raw = _kv_get("day_plan")
    try:
        plan = json.loads(raw)
        if isinstance(plan, dict) and plan.get("day") == today \
                and isinstance(plan.get("at"), (int, float)):
            return float(plan["at"])
    except ValueError:
        pass
    midnight = time.mktime(time.strptime(today, "%Y-%m-%d"))
    at = midnight + random.uniform(0, 86400)
    _kv_set("day_plan", json.dumps({"day": today, "at": at}))
    return at


def maybe_sync(now=None):
    """每日随机时间触发同步：到点且今天未同步过才拉取。"""
    now = time.time() if now is None else float(now)
    cfg = sync_cfg()
    if not cfg["sync_url"].strip() or cfg["sync_paused"]:
        return False, "skip"
    today = _day_str(now)
    at = _day_plan(now)
    if now < at:
        return False, "not_due"
    if _kv_get("last_sync_day") == today:
        return False, "done"
    return sync_once(cfg=cfg, now=now)


@bp.route("/servers/sync-now", methods=["POST"])
@_admin_required
def sync_now():
    ok, err = sync_once()
    if ok:
        return msg_page("同步成功", ["列表已从上游更新。"], back="/servers/admin")
    return msg_page("同步未执行", ["原因：%s" % err], back="/servers/admin")


_scheduler_started = False


def start_scheduler():
    """后台守护线程：每天随机时间向 sync_url 同步一次。"""
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    def _loop():
        while True:
            try:
                maybe_sync()
            except Exception:
                pass
            time.sleep(SYNC_INTERVAL)

    threading.Thread(target=_loop, daemon=True, name="servers-sync").start()
