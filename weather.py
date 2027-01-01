"""天气：Open-Meteo（无密钥，自带地理编码），失败降级 wttr.in 纯 JSON。
- /weather          存了地点时直接展示该地天气；没存过则显示查询页
- /weather/save     查看某地天气时存为常用地点（存名称+经纬度+行政区）
- /weather/del/<id> 删除确认页（GET）+ 执行删除（POST）
- 地理编码 /v1/search 支持中文地名（language=zh 返回中文行政区名）
- wttr.in 降级：?format=j1 拿 JSON，只取当前天气
固定域名硬编码，不把用户输入拼进 URL 主机部分，无 SSRF 面。"""

import requests
from flask import Blueprint, render_template, request, redirect
from flask import g

from db import get_db
from helpers import login_required, msg_page, current_user, confirm_page

bp = Blueprint("weather", __name__, url_prefix="/weather")

TIMEOUT = (6, 15)
UA = "Mozilla/5.0 (Linux; U; Android 4.1) AppleWebKit/534.30 (KHTML, like Gecko)"

MAX_PLACES = 8          # 每个账号最多存的地名数

# WMO 天气代码 → 中文描述（Open-Meteo 的 weather_code）
WMO = {
    0: "晴", 1: "基本晴", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨",
    85: "小阵雪", 86: "阵雪",
    95: "雷阵雨", 96: "雷雨伴冰雹", 99: "强雷雨伴冰雹",
}


def _wmo_desc(code):
    return WMO.get(code, "未知(%s)" % code)


def _clean(q, limit=40):
    q = (q or "").strip()[:limit]
    return "".join(ch for ch in q if ch.isprintable())


def _geocode(q):
    """地名 → [{name,lat,lon,region}]，最多 5 个候选。"""
    r = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                     params={"name": q, "count": 5, "language": "zh",
                             "format": "json"},
                     headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for it in (r.json().get("results") or [])[:5]:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        region = " ".join(x for x in (it.get("admin1"), it.get("country"))
                          if x)
        out.append({"name": name, "lat": it["latitude"],
                    "lon": it["longitude"], "region": region})
    return out


def _forecast(lat, lon):
    """Open-Meteo 当前天气 + 3 天预报 → 字典；异常抛出。"""
    r = requests.get("https://api.open-meteo.com/v1/forecast",
                     params={"latitude": lat, "longitude": lon,
                             "current": "temperature_2m,weather_code,"
                                        "relative_humidity_2m,wind_speed_10m",
                             "daily": "weather_code,temperature_2m_max,"
                                      "temperature_2m_min",
                             "timezone": "auto", "forecast_days": 3},
                     headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    d = r.json()
    cur = d.get("current") or {}
    day = d.get("daily") or {}
    return {
        "temp": cur.get("temperature_2m"),
        "code": cur.get("weather_code"),
        "desc": _wmo_desc(cur.get("weather_code")),
        "humidity": cur.get("relative_humidity_2m"),
        "wind": cur.get("wind_speed_10m"),
        "days": [{"date": (day.get("time") or [])[i],
                  "desc": _wmo_desc((day.get("weather_code") or [])[i]),
                  "max": (day.get("temperature_2m_max") or [])[i],
                  "min": (day.get("temperature_2m_min") or [])[i]}
                 for i in range(min(3, len(day.get("time") or [])))],
    }


def _wttr_fallback(name):
    """Open-Meteo 失败时降级 wttr.in（format=j1 的 JSON）。"""
    r = requests.get("https://wttr.in/" + requests.utils.quote(name),
                     params={"format": "j1"},
                     headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    d = r.json()
    cur = (d.get("current_condition") or [{}])[0]
    desc = ""
    try:
        desc = (cur.get("lang_zh") or [{}])[0].get("value", "")
    except (IndexError, TypeError, AttributeError):
        pass
    return {
        "temp": cur.get("temp_C"), "code": None,
        "desc": desc or cur.get("weatherDesc", [{}])[0].get("value", ""),
        "humidity": cur.get("humidity"), "wind": cur.get("windspeedKmph"),
        "days": [],
    }


def _show(name, lat, lon):
    """展示一个地点：Open-Meteo 失败时降级 wttr.in。返回 (view, error)。"""
    view = {"name": name}
    try:
        view["data"] = _forecast(lat, lon)
        view["source"] = "Open-Meteo"
        return view, None
    except Exception:
        pass
    try:
        view["data"] = _wttr_fallback(name)
        view["source"] = "wttr.in"
        return view, None
    except (requests.exceptions.RequestException, ValueError, KeyError,
            IndexError):
        return None, "天气接口暂时不可用，请稍后再试。"


def _places(uid):
    """该用户的已存地点列表。"""
    return get_db().execute(
        "SELECT id, name, lat, lon, region FROM weather_places "
        "WHERE user_id = ? ORDER BY id", (uid,)).fetchall()


def _parse_place(p):
    """「名称|纬度|经度|行政区」→ dict 或 None。"""
    parts = (p or "").split("|")
    if len(parts) < 3:
        return None
    try:
        lat, lon = float(parts[1]), float(parts[2])
    except ValueError:
        return None
    return {"name": parts[0].strip()[:40], "lat": lat, "lon": lon,
            "region": "|".join(parts[3:]).strip()[:80]}


@bp.route("/", strict_slashes=False)
@login_required
def weather():
    uid = current_user()["id"]
    q = _clean(request.values.get("q"))
    place = request.values.get("p")            # 选中候选的「名称|纬度|经度|行政区」
    pid = request.values.get("pid")             # 已存地点编号
    saved = _places(uid)
    view = None
    error = None
    candidates = None
    show_saved = False                        # 本次是否在展示已存地点
    if pid:
        row = next((r for r in saved if str(r["id"]) == pid), None)
        if not row:
            error = "没有这个已存地点。"
        else:
            try:
                view, error = _show(row["name"], float(row["lat"]),
                                    float(row["lon"]))
            except ValueError:
                error = "地点参数无效，请重新搜索。"
            if view:
                show_saved = True
                view["place_id"] = row["id"]
    elif place:
        d = _parse_place(place)
        if not d:
            error = "地点参数无效，请重新搜索。"
        else:
            view, error = _show(d["name"], d["lat"], d["lon"])
            view = view or None
            if view:
                view["save_args"] = request.values.get("p")
                view["savable"] = True
    elif q:
        try:
            candidates = _geocode(q)
            if not candidates:
                error = "没有找到这个地名，换个写法试试。"
        except requests.exceptions.RequestException:
            error = "地理编码接口暂时不可用，请稍后再试。"
        except (ValueError, KeyError):
            error = "地理编码接口返回异常，请稍后再试。"
        # 只有一个候选时直接展示，少一次跳转（功能机更快）
        if len(candidates or []) == 1:
            c = candidates[0]
            view, error = _show(c["name"], c["lat"], c["lon"])
            if view:
                view["save_args"] = "%s|%s|%s|%s" % (
                    c["name"], c["lat"], c["lon"], c["region"])
                view["savable"] = True
            candidates = None
    elif saved:
        # 进界面直接看第一个已存地点的天气
        p0 = saved[0]
        view, error = _show(p0["name"], float(p0["lat"]), float(p0["lon"]))
        show_saved = True
        if view:
            view["place_id"] = p0["id"]
    if error:
        return msg_page("查询失败", [error], back="/weather")
    return render_template("weather/index.html", q=q, candidates=candidates,
                           view=view, error=None, saved=saved,
                           show_saved=show_saved,
                           max_places=MAX_PLACES)


@bp.route("/save", methods=["POST"])
@login_required
def save_place():
    """把正在查看的地点存为常用（名称|纬度|经度|行政区）。"""
    uid = current_user()["id"]
    d = _parse_place(request.form.get("p"))
    if not d:
        return msg_page("保存失败", ["地点参数无效。"], back="/weather")
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM weather_places WHERE user_id = ?",
                   (uid,)).fetchone()[0]
    if n >= MAX_PLACES:
        return msg_page("保存失败",
                        ["最多保存 %d 个地点，请先删除一些。" % MAX_PLACES],
                        back="/weather")
    dup = db.execute(
        "SELECT id FROM weather_places WHERE user_id = ? AND name = ? "
        "AND lat = ? AND lon = ?", (uid, d["name"], repr(d["lat"]),
                                   repr(d["lon"]))).fetchone()
    if dup:
        return msg_page("保存失败", ["这个地点已经保存过了。"], back="/weather")
    from helpers import now_str
    db.execute("INSERT INTO weather_places (user_id, name, lat, lon, "
               "region, created_at) VALUES (?,?,?,?,?,?)",
               (uid, d["name"], repr(d["lat"]), repr(d["lon"]),
                d["region"], now_str()))
    db.commit()
    return redirect("/weather")


@bp.route("/del/<int:pid>")
@login_required
def del_place_page(pid):
    """删除确认页：不可逆操作先确认再执行。"""
    uid = current_user()["id"]
    row = get_db().execute(
        "SELECT name FROM weather_places WHERE id = ? AND user_id = ?",
        (pid, uid)).fetchone()
    if not row:
        return msg_page("删除失败", ["没有这个已存地点。"], back="/weather")
    return confirm_page("删除地点", "/weather/del/%d" % pid, "/weather",
                        ["确定删除「%s」吗？删除后不可恢复。" % row["name"]])


@bp.route("/del/<int:pid>", methods=["POST"])
@login_required
def del_place(pid):
    """删除一个已存地点。"""
    db = get_db()
    db.execute("DELETE FROM weather_places WHERE id = ? AND user_id = ?",
               (pid, current_user()["id"]))
    db.commit()
    return redirect("/weather")
