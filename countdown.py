"""倒计日：记录重要日期，支持周期重复。
- /countdown            列表 + 详情（选中一条居中展示：h1 日期、h2 距离）
- /countdown/add        新增（名称 + 日期 + 重复周期）
- /countdown/edit/<id>  修改
- /countdown/del/<id>   删除
重复周期：none（单次）/ day（每天）/ week（每周）/ month（每月）/
year（每年公历）/ lunar（每年农历）。
农历重复用 zhdate 纯算法换算：存入的公历日期先转农历月日，
之后每年再换算回公历；闰月日期在无闰月的年份按同月平月过。
无网络请求，无 SSRF 面。"""

import datetime

import zhdate

from flask import Blueprint, render_template, request, redirect

from db import get_db
from helpers import login_required, msg_page, current_user

bp = Blueprint("countdown", __name__, url_prefix="/countdown")

MAX_ITEMS = 20
REPEATS = [
    ("none", "不重复（单次）"),
    ("day", "每天"),
    ("week", "每周"),
    ("month", "每月"),
    ("year", "每年（公历）"),
    ("lunar", "每年（农历）"),
]
REPEAT_NAMES = dict(REPEATS)


def _parse_date(s):
    """'YYYY-MM-DD' → date 或 None。"""
    s = (s or "").strip()
    try:
        return datetime.date(*(int(x) for x in s.split("-")))
    except (ValueError, TypeError):
        return None


def _mdays(y, m):
    """该年该月的天数。"""
    if m == 12:
        return 31
    return (datetime.date(y + (m == 12), m % 12 + 1, 1) -
            datetime.timedelta(days=1)).day


def _clamp(y, m, d):
    return datetime.date(y, m, min(d, _mdays(y, m)))


def _next_occurrence(target, today, repeat):
    """今天起（含今天）下一次发生的日期；单次项原样返回。"""
    if repeat == "day":
        diff = (today - target).days
        return target if diff <= 0 else target + datetime.timedelta(days=diff)
    if repeat == "week":
        diff = (today - target).days
        if diff <= 0:
            return target
        return target + datetime.timedelta(days=-(-diff // 7) * 7)
    if repeat == "month":
        y, m, d = target.year, target.month, target.day
        while _clamp(y, m, d) < today:
            m += 1
            if m > 12:
                m, y = 1, y + 1
        return _clamp(y, m, d)
    if repeat == "year":
        y = target.year
        while True:
            cand = _clamp(y, target.month, target.day)
            if cand >= today:
                return cand
            y += 1
    if repeat == "lunar":
        return _next_lunar(target, today)
    return target


def _lunar_md(target):
    """公历 date → (农历月, 农历日, 是否闰月)。"""
    z = zhdate.ZhDate.from_datetime(datetime.datetime(target.year,
                                                      target.month,
                                                      target.day))
    return z.lunar_month, z.lunar_day, bool(z.leap_month)


def _lunar_to_solar(y, m, d, leap):
    """农历 (y, m, d[, 闰]) → 公历 date 或 None（该年无此日期）。"""
    try:
        return zhdate.ZhDate(y, m, d, leap).to_datetime().date()
    except (TypeError, ValueError, OverflowError):
        return None


def _next_lunar(target, today):
    """农历每年：把目标日转成农历月日后，从当年起逐年换算回公历。
    闰月生日：先找有该闰月的年份，找不到则退回平月（闰月生日按平月过）。"""
    try:
        lm, ld, leap = _lunar_md(target)
    except (ValueError, OverflowError):
        return target
    y = today.year
    if lm == 12 and ld >= 30:
        # 农历腊月三十：无三十的年份退回廿九（除夕总在腊月最后一天）
        for yy in range(y, y + 40):
            cand = _lunar_to_solar(yy, 12, 30, False)
            if cand is None:
                cand = _lunar_to_solar(yy, 12, 29, False)
            if cand is not None and cand >= today:
                return cand
        return today
    if leap:
        for yy in range(y, y + 40):
            cand = _lunar_to_solar(yy, lm, ld, True)
            if cand is not None and cand >= today:
                return cand
        # 近 40 年没有该闰月：按平月过
        leap = False
    for yy in range(y, y + 40):
        cand = _lunar_to_solar(yy, lm, ld, False)
        if cand is not None and cand >= today:
            return cand
    return today


def _distance(target, today, repeat):
    """返回 (下一次日期, 距离文案, 是否已过)。"""
    nxt = _next_occurrence(target, today, repeat)
    diff = (nxt - today).days
    if repeat == "none":
        if diff > 0:
            return nxt, "还有 %d 天" % diff, False
        if diff == 0:
            return nxt, "就是今天", False
        return nxt, "已过 %d 天" % (-diff), True
    if diff == 0:
        return nxt, "就是今天", False
    return nxt, "还有 %d 天" % diff, False


def _rows(uid):
    return get_db().execute(
        "SELECT id, name, target, repeat FROM countdowns "
        "WHERE user_id = ? ORDER BY id", (uid,)).fetchall()


def _decorate(rows, today):
    """给每行附加 next（下一次日期）与 dist（距离文案）。"""
    out = []
    for r in rows:
        t = _parse_date(r["target"])
        repeat = r["repeat"] or "none"
        if t is None:
            nxt, dist, past = None, "日期无效", True
        else:
            nxt, dist, past = _distance(t, today, repeat)
        out.append({"row": r, "target": t, "repeat": repeat,
                    "next": nxt, "dist": dist, "past": past})
    return out


def _clean(s, limit=40):
    return "".join(ch for ch in (s or "").strip()[:limit]
                   if ch.isprintable())


def _form_args():
    name = _clean(request.form.get("name"))
    d = _parse_date(request.form.get("date"))
    repeat = request.form.get("repeat") or "none"
    if repeat not in REPEAT_NAMES:
        repeat = "none"
    return name, d, repeat


@bp.route("/", strict_slashes=False)
@login_required
def index():
    uid = current_user()["id"]
    today = datetime.date.today()
    items = _decorate(_rows(uid), today)
    pid = request.values.get("pid")
    cur = None
    if pid:
        cur = next((it for it in items if str(it["row"]["id"]) == pid), None)
    elif items:
        cur = items[0]
    edit_item = None
    edit_id = request.values.get("edit")
    if edit_id:
        edit_item = next((it for it in items
                          if str(it["row"]["id"]) == edit_id), None)
    return render_template("countdown/index.html", items=items, cur=cur,
                           edit_item=edit_item, repeats=REPEATS,
                           repeat_names=REPEAT_NAMES,
                           max_items=MAX_ITEMS, today=today)


@bp.route("/add", methods=["POST"])
@login_required
def add():
    uid = current_user()["id"]
    name, d, repeat = _form_args()
    if not name:
        return msg_page("添加失败", ["名称不能为空。"], back="/countdown")
    if d is None:
        return msg_page("添加失败", ["日期格式应为 2026-01-31。"],
                        back="/countdown")
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM countdowns WHERE user_id = ?",
                   (uid,)).fetchone()[0]
    if n >= MAX_ITEMS:
        return msg_page("添加失败", ["最多 %d 条，请先删除一些。" % MAX_ITEMS],
                        back="/countdown")
    db.execute("INSERT INTO countdowns (user_id, name, target, repeat, "
               "created_at) VALUES (?,?,?,?,?)",
               (uid, name, d.strftime("%Y-%m-%d"), repeat,
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    db.commit()
    return redirect("/countdown")


@bp.route("/edit/<int:cid>", methods=["POST"])
@login_required
def edit(cid):
    uid = current_user()["id"]
    name, d, repeat = _form_args()
    if not name or d is None:
        return msg_page("修改失败", ["名称或日期无效。"], back="/countdown")
    db = get_db()
    db.execute("UPDATE countdowns SET name=?, target=?, repeat=? "
               "WHERE id=? AND user_id=?",
               (name, d.strftime("%Y-%m-%d"), repeat, cid, uid))
    db.commit()
    return redirect("/countdown?pid=%d" % cid)


@bp.route("/del/<int:cid>")
@login_required
def delete(cid):
    db = get_db()
    db.execute("DELETE FROM countdowns WHERE id=? AND user_id=?",
               (cid, current_user()["id"]))
    db.commit()
    return redirect("/countdown")
