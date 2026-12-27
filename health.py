"""极简健康页：从 Gatus API 读取各端点最新状态并渲染纯 HTML。"""

import json

import requests
from flask import Blueprint, render_template, request

from helpers import CONFIG_PATH

bp = Blueprint("health", __name__)

PAGE_SIZE = 10
TIMEOUT = 3
MAX_TEXT = 40


def gatus_url():
    """读取 config.json 的 gatus_url（每次请求热读，改动免重启）。"""
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        url = cfg.get("gatus_url") if isinstance(cfg, dict) else None
        if isinstance(url, str):
            return url.strip().rstrip("/")
    except (OSError, ValueError):
        pass
    return ""


def deploy_date():
    """读取 config.json 的 deploy.deploy_date（热读，用于健康页起始日期）。"""
    try:
        with open(CONFIG_PATH, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        d = cfg.get("deploy") if isinstance(cfg, dict) else None
        if isinstance(d, dict) and isinstance(d.get("deploy_date"), str):
            return d["deploy_date"].strip()
    except (OSError, ValueError):
        pass
    return ""


def _short(value, limit=MAX_TEXT):
    text = str(value or "").strip()
    if len(text) > limit:
        return text[:limit - 1] + "…"
    return text or "未知"


def _availability(results):
    """按 results 历史计算可用性百分比（成功次数/有效次数）。"""
    if not isinstance(results, list):
        return ""
    total = 0
    good = 0
    for r in results:
        if not isinstance(r, dict):
            continue
        if "success" in r:
            ok = r.get("success") is True
        elif isinstance(r.get("status"), int):
            ok = r.get("status") == 1
        else:
            continue
        total += 1
        if ok:
            good += 1
    if total == 0:
        return ""
    return "%.1f%%" % (good * 100.0 / total)


def _normalize(item):
    """把一条 Gatus 状态归一化，字段缺失/类型异常时回退默认值。"""
    name = _short(item.get("name") if isinstance(item, dict) else "")
    group = _short(item.get("group") if isinstance(item, dict) else "")
    results = item.get("results") if isinstance(item, dict) else None
    uptime = _availability(results)
    latest = results[-1] if isinstance(results, list) and results else None
    if not isinstance(latest, dict):
        return {"name": name, "group": group, "state": "未知",
                "time": "", "duration": "", "uptime": uptime}
    if "success" in latest:
        ok = latest.get("success") is True
    elif isinstance(latest.get("status"), int):
        ok = latest.get("status") == 1
    else:
        return {"name": name, "group": group, "state": "未知",
                "time": "", "duration": "", "uptime": uptime}
    time_text = str(latest.get("timestamp") or "")[:19].replace("T", " ")
    duration = ""
    raw_dur = latest.get("duration")
    if isinstance(raw_dur, (int, float)) and raw_dur >= 0:
        duration = "%.0fms" % (raw_dur / 1e6)
    return {"name": name, "group": group,
            "state": "正常" if ok else "异常",
            "ok": ok, "time": time_text, "duration": duration,
            "uptime": uptime}


def _fetch_statuses(base_url, timeout=TIMEOUT):
    """请求 Gatus 状态 API；返回 (归一化列表, 错误说明)，失败不抛异常。"""
    if not base_url:
        return None, "未配置 Gatus 地址"
    url = base_url.rstrip("/") + "/api/v1/endpoints/statuses"
    try:
        resp = requests.get(url, timeout=timeout)
    except requests.RequestException:
        return None, "无法连接 Gatus"
    if resp.status_code != 200:
        return None, "Gatus 返回状态码 %d" % resp.status_code
    try:
        data = resp.json()
    except ValueError:
        return None, "Gatus 返回内容无法解析"
    if not isinstance(data, list):
        return None, "Gatus 返回格式异常"
    return [_normalize(item) for item in data], ""


@bp.route("/status")
def status():
    try:
        page = max(1, int(request.args.get("page", 1) or 1))
    except ValueError:
        page = 1
    url = gatus_url()
    items = None
    error = ""
    if not url:
        error = "未配置 Gatus 地址"
    else:
        items, error = _fetch_statuses(url)
    total_pages = 1
    page_items = []
    if items:
        total_pages = max(1, -(-len(items) // PAGE_SIZE))
        page = min(page, total_pages)
        start = (page - 1) * PAGE_SIZE
        page_items = items[start:start + PAGE_SIZE]
    return render_template("status.html", items=page_items, error=error,
                           page=page, total_pages=total_pages,
                           configured=bool(url), deploy_date=deploy_date())
