"""倒计日：记录重要日期，支持周期重复。
- /countdown            列表 + 详情（选中一条居中展示：h1 日期、h2 距离）
- /countdown/add        新增（名称 + 日期 + 重复周期）
- /countdown/edit/<id>  修改
- /countdown/del/<id>   删除
重复周期：none（单次）/ day（每天）/ week（每周）/ month（每月）/
year（每年公历）/ lunar（每年农历）/ holiday（法定节假日特殊项）。
农历重复用 zhdate 纯算法换算：存入的公历日期先转农历月日，
之后每年再换算回公历；闰月日期在无闰月的年份按同月平月过。
holiday 项 target 存空串，动态计算「离下一个法定节假日开始日」的天数
（chinese_calendar 库，数据随包更新）。
名称支持隐私密码加密（与 AI 聊天同款 secure 密钥）；已锁定时页面
只显示解锁表单。无网络请求，无 SSRF 面。"""

import datetime

import chinese_calendar
import zhdate

from flask import Blueprint, render_template, request, redirect

from db import get_db
from helpers import login_required, msg_page, current_user
import secure

bp = Blueprint("countdown", __name__, url_prefix="/countdown")

MAX_ITEMS = 20
REPEATS = [
    ("none", "不重复（单次）"),
    ("day", "每天"),
    ("week", "每周"),
    ("month", "每月"),
    ("year", "每年（公历）"),
    ("lunar", "每年（农历）"),
    ("holiday", "法定节假日（特殊）"),
]
REPEAT_NAMES = dict(REPEATS)

# chinese_calendar 节假日英文名 → 中文（Anti-Fascist 70th Day 按纪念日处理）
HOLIDAY_ZH = {
    "New Year's Day": "元旦",
    "Spring Festival": "春节",
    "Tomb-sweeping Day": "清明节",
    "Labour Day": "劳动节",
    "Dragon Boat Festival": "端午节",
    "Mid-autumn Festival": "中秋节",
    "National Day": "国庆节",
    "Anti-Fascist 70th Day": "抗战胜利纪念日",
}
# 表单可选的具体节日（target 列存英文键，空串=最近一个节假日）
HOLIDAY_CHOICES = [("",
                    "最近的一个（任一节日）")] + [
    (k, v) for k, v in HOLIDAY_ZH.items()
    if k != "Anti-Fascist 70th Day"]
# 锁定/解锁文案里指代倒计日的提示语
LOCKED_NOTE = "倒计日名称已加密。"


def _passwd_a(user):
    """用户设置隐私密码后存的是包裹密钥（passwd_ 开头），否则空串。"""
    if not user:
        return ""
    row = get_db().execute("SELECT passwd_a FROM users WHERE id=?",
                           (user["id"],)).fetchone()
    return (row["passwd_a"] or "") if row else ""


def _locked(user):
    return bool(user) and secure.is_locked(_passwd_a(user), user["id"])


def _cd_key(user):
    """当前解锁中的加密密钥；未设隐私密码返回 None（保持明文）。"""
    if not user or not _passwd_a(user):
        return None
    return secure.cached_key(user["id"])


def _dec(key, value):
    """读路径透明解密：非密文原样返回，密钥缺失时标注不可读。"""
    if key is None or not secure.is_encrypted(value):
        return value
    out = secure.decrypt_text(key, value)
    return out if out is not None else "[无法解密]"


def _enc(key, value):
    """写路径透明加密：未设置隐私密码时保持明文。"""
    if key is None:
        return value
    return secure.encrypt_text(key, value)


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


def _next_holiday(today, which=""):
    """今天起（含今天）下一个法定假期的 (开始日, 中文名)。
    which 为节日英文键（如 'Spring Festival'）时只找该节日；
    空串取最近一个。chinese_calendar 数据只到未来约一年。"""
    end = today + datetime.timedelta(days=350)
    try:
        days = chinese_calendar.get_holidays(today, end, include_weekends=False)
    except (NotImplementedError, ValueError):
        # 窗口跨出数据覆盖年份时按年分段重试
        days = []
        for y in range(today.year, end.year + 1):
            try:
                d0 = max(today, datetime.date(y, 1, 1))
                d1 = min(end, datetime.date(y, 12, 31))
                if d0 <= d1:
                    days.extend(chinese_calendar.get_holidays(
                        d0, d1, include_weekends=False))
            except (NotImplementedError, ValueError):
                continue
    for d in days:
        try:
            _, name = chinese_calendar.get_holiday_detail(d)
        except (NotImplementedError, ValueError):
            name = None
        if which and name != which:
            continue
        return d, HOLIDAY_ZH.get(name, "法定节假日")
    return None


def _holiday_item(target_key, today):
    """节假日特殊项的 (next, dist, past, 节日名)。
    target_key 空=最近一个节假日；非空=指定节日。"""
    h = _next_holiday(today, target_key or "")
    if h is None:
        return None, "节假日数据暂缺（需更新 chinese_calendar）", False, ""
    d, name = h
    diff = (d - today).days
    if diff == 0:
        return d, "假期开始（今天）", False, name
    return d, "还有 %d 天" % diff, False, name


def _rows(uid):
    return get_db().execute(
        "SELECT id, name, target, repeat FROM countdowns "
        "WHERE user_id = ? ORDER BY id", (uid,)).fetchall()


def _decorate(rows, today, key=None):
    """给每行附加 next（下一次日期）、dist（距离文案）、name（解密后名称）。
    holiday 项 target 为空，动态计算离下一个法定节假日的天数。"""
    out = []
    for r in rows:
        repeat = r["repeat"] or "none"
        name = _dec(key, r["name"])
        holiday_name = ""
        if repeat == "holiday":
            nxt, dist, past, holiday_name = _holiday_item(
                r["target"] or "", today)
            out.append({"row": r, "target": None, "repeat": repeat,
                        "next": nxt, "dist": dist, "past": past,
                        "name": name, "holiday_name": holiday_name})
            continue
        t = _parse_date(r["target"])
        if t is None:
            nxt, dist, past = None, "日期无效", True
        else:
            nxt, dist, past = _distance(t, today, repeat)
        out.append({"row": r, "target": t, "repeat": repeat,
                    "next": nxt, "dist": dist, "past": past,
                    "name": name, "holiday_name": ""})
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
    holiday = request.form.get("holiday") or ""
    if holiday not in HOLIDAY_ZH:
        holiday = ""
    return name, d, repeat, holiday


@bp.route("/", strict_slashes=False)
@login_required
def index():
    user = current_user()
    uid = user["id"]
    if _locked(user):
        return render_template("ai/locked.html", next="/countdown/")
    today = datetime.date.today()
    items = _decorate(_rows(uid), today, _cd_key(user))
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
                           holiday_choices=HOLIDAY_CHOICES,
                           max_items=MAX_ITEMS, today=today)


@bp.route("/add", methods=["POST"])
@login_required
def add():
    user = current_user()
    uid = user["id"]
    name, d, repeat, holiday = _form_args()
    if not name:
        return msg_page("添加失败", ["名称不能为空。"], back="/countdown")
    if repeat != "holiday" and d is None:
        return msg_page("添加失败", ["日期格式应为 2026-01-31。"],
                        back="/countdown")
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM countdowns WHERE user_id = ?",
                   (uid,)).fetchone()[0]
    if n >= MAX_ITEMS:
        return msg_page("添加失败", ["最多 %d 条，请先删除一些。" % MAX_ITEMS],
                        back="/countdown")
    key = _cd_key(user)
    target = holiday if repeat == "holiday" else (
        d.strftime("%Y-%m-%d") if d else "")
    db.execute("INSERT INTO countdowns (user_id, name, target, repeat, "
               "created_at) VALUES (?,?,?,?,?)",
               (uid, _enc(key, name), target, repeat,
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    db.commit()
    return redirect("/countdown")


@bp.route("/edit/<int:cid>", methods=["POST"])
@login_required
def edit(cid):
    user = current_user()
    uid = user["id"]
    name, d, repeat, holiday = _form_args()
    if not name or (repeat != "holiday" and d is None):
        return msg_page("修改失败", ["名称或日期无效。"], back="/countdown")
    db = get_db()
    key = _cd_key(user)
    target = holiday if repeat == "holiday" else (
        d.strftime("%Y-%m-%d") if d else "")
    db.execute("UPDATE countdowns SET name=?, target=?, repeat=? "
               "WHERE id=? AND user_id=?",
               (_enc(key, name), target, repeat, cid, uid))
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
