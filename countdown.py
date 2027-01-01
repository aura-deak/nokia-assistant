"""倒计日：记录重要日期，支持周期重复。
- /countdown            主页：全部条目按临近排序一页并列展示
                        （每条居中 h1 名称、h2 距离、p 日期·重复）
- /countdown/new        新增表单页（年月日三个数字框 + 节日预设）
- /countdown/add        新增提交
- /countdown/edit/<id>  修改表单页
- /countdown/update/<id> 修改提交
- /countdown/del/<id>   删除确认页（GET）+ 执行删除（POST）
重复周期：none（单次）/ day（每天）/ week（每周）/ month（每月）/
year（每年公历）/ lunar（每年农历）。
节日重复：下拉选「最近的法定节假日」或库内具体节日（选项从
chinese_calendar 数据现场提取，不硬编码），自带每年重复语义，
选中后日期与重复被忽略、名称可空（默认节日中文名）；
库里已没有未来该节假日时显示「数据库暂无信息」。
农历重复用 zhdate 纯算法换算：存入的公历日期先转农历月日，
之后每年再换算回公历；闰月日期在无闰月的年份按同月平月过。
holiday 特殊项 target 存节日英文键（旧数据空串=最近一个）。
名称支持隐私密码加密（与 AI 聊天同款 secure 密钥）；已锁定时页面
只显示解锁表单。登录用户全部倒计日按临近排序展示在主页。
无网络请求，无 SSRF 面。"""

import datetime

import chinese_calendar
import zhdate

from flask import Blueprint, render_template, request, redirect

from db import get_db
from helpers import login_required, msg_page, current_user, confirm_page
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
REPEAT_NAMES["holiday"] = "节日重复"
# 表单「重复」单选不含 holiday：假期自带重复语义，走节日预设
RADIO_REPEATS = [(k, v) for k, v in REPEATS if k != "holiday"]

# chinese_calendar 节假日英文名 → 中文（仅显示用途；未收录的按英文原文显示）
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
# 节日重复选项：从 chinese_calendar 库数据现场提取（不硬编码节日清单），
# 库内出现过的节日才进下拉框
def _holiday_names():
    """库内出现过的节假日英文名集合。"""
    try:
        return set(v for v in
                   chinese_calendar.constants.holidays.values() if v)
    except Exception:
        return set()


def _holiday_choices():
    """表单下拉选项：空键=最近法定节假日，其余按库内节日名。"""
    names = sorted(_holiday_names())
    return [("", "最近的法定节假日（任一节日）")] + [
        (n, HOLIDAY_ZH.get(n, n)) for n in names]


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
    """节日重复项的 (next, dist, past, 节日名)。
    target_key 空=最近的法定节假日；非空=指定节日。
    库里已没有未来该节假日 / 所有节假日过完时显示「数据库暂无信息」。"""
    h = _next_holiday(today, target_key or "")
    if h is None:
        return None, "数据库暂无信息", False, ""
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
    """给每行附加 next（下一次日期）、dist（距离文案）、name（解密后名称）
    与 date_str（展示用日期行）。节日重复项 target 存节日键，动态计算。"""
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
                        "name": name, "holiday_name": holiday_name,
                        "date_str": (nxt.strftime("%Y-%m-%d")
                                     if nxt else "")})
            continue
        t = _parse_date(r["target"])
        if t is None:
            nxt, dist, past = None, "日期无效", True
        else:
            nxt, dist, past = _distance(t, today, repeat)
        out.append({"row": r, "target": t, "repeat": repeat,
                    "next": nxt, "dist": dist, "past": past,
                    "name": name, "holiday_name": "",
                    "date_str": r["target"] or ""})
    return out


def home_items(user):
    """/countdown 主页条目：登录且未锁定时返回按临近排序的条目，否则空列表。
    排序：未过期的按日期从近到远，已过/无效的排最后。"""
    if not user or _locked(user):
        return []
    today = datetime.date.today()
    items = _decorate(_rows(user["id"]), today, _cd_key(user))
    items.sort(key=lambda it: (it["past"] or it["next"] is None,
                               it["next"] or datetime.date.max))
    return items


def _clean(s, limit=40):
    return "".join(ch for ch in (s or "").strip()[:limit]
                   if ch.isprintable())


def _form_args():
    """解析表单：名称、年月日三个数字框、重复类型、节日预设。
    节日重复选中（holiday 非空且在库内名称集合）时日期与重复被忽略，
    名称可空（落库用节日中文名）。"""
    name = _clean(request.form.get("name"))
    y = request.form.get("year", "").strip()
    m = request.form.get("month", "").strip()
    dd = request.form.get("day", "").strip()
    holiday = (request.form.get("holiday") or "").strip()
    valid = _holiday_names()
    if holiday and holiday not in valid:
        holiday = ""
    if holiday:
        return name, None, "holiday", holiday
    d = _parse_date("%s-%s-%s" % (y or "0", m or "0", dd or "0"))
    repeat = request.form.get("repeat") or "none"
    if repeat not in REPEAT_NAMES or repeat == "holiday":
        repeat = "none"
    return name, d, repeat, ""


def _holiday_label(key):
    """节日键 → 显示名（空键=最近法定节假日）。"""
    return HOLIDAY_ZH.get(key) if key else "法定节假日"


@bp.route("/", strict_slashes=False)
@login_required
def index():
    user = current_user()
    uid = user["id"]
    if _locked(user):
        return render_template("ai/locked.html", next="/countdown/")
    today = datetime.date.today()
    items = home_items(user)
    return render_template("countdown/index.html", items=items,
                           repeat_names=REPEAT_NAMES,
                           max_items=MAX_ITEMS, today=today)


def _render_form(item, title, action, back):
    """添加/修改共用表单页。item 为 None 时是空表单。"""
    return render_template("countdown/form.html", item=item, title=title,
                           action=action, back=back,
                           repeats=RADIO_REPEATS,
                           repeat_names=REPEAT_NAMES,
                           holiday_choices=_holiday_choices(),
                           today=datetime.date.today())


@bp.route("/new")
@login_required
def new_page():
    user = current_user()
    if _locked(user):
        return render_template("ai/locked.html", next="/countdown/new")
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM countdowns WHERE user_id = ?",
                   (user["id"],)).fetchone()[0]
    if n >= MAX_ITEMS:
        return msg_page("添加失败", ["最多 %d 条，请先删除一些。" % MAX_ITEMS],
                        back="/countdown")
    return _render_form(None, "新增倒计日", "/countdown/add", "/countdown")


@bp.route("/add", methods=["POST"])
@login_required
def add():
    user = current_user()
    uid = user["id"]
    name, d, repeat, holiday = _form_args()
    if repeat == "holiday":
        # 节日重复自带名称语义：名称可空，默认用节日中文名
        name = name or _holiday_label(holiday)
    if not name:
        return msg_page("添加失败", ["名称不能为空。"], back="/countdown/new")
    if repeat != "holiday" and d is None:
        return msg_page("添加失败",
                        ["日期无效：年 1900-2100，月 1-12，日 1-31。"],
                        back="/countdown/new")
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM countdowns WHERE user_id = ?",
                   (uid,)).fetchone()[0]
    if n >= MAX_ITEMS:
        return msg_page("添加失败", ["最多 %d 条，请先删除一些。" % MAX_ITEMS],
                        back="/countdown/new")
    key = _cd_key(user)
    target = holiday if repeat == "holiday" else (
        d.strftime("%Y-%m-%d") if d else "")
    db.execute("INSERT INTO countdowns (user_id, name, target, repeat, "
               "created_at) VALUES (?,?,?,?,?)",
               (uid, _enc(key, name), target, repeat,
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    db.commit()
    return redirect("/countdown")


@bp.route("/edit/<int:cid>")
@login_required
def edit_page(cid):
    user = current_user()
    uid = user["id"]
    if _locked(user):
        return render_template("ai/locked.html", next="/countdown")
    row = get_db().execute(
        "SELECT id, name, target, repeat FROM countdowns "
        "WHERE id=? AND user_id=?", (cid, uid)).fetchone()
    if not row:
        return msg_page("修改失败", ["没有这条倒计日。"], back="/countdown")
    key = _cd_key(user)
    item = _decorate([row], datetime.date.today(), key)[0]
    return _render_form(item, "修改倒计日", "/countdown/update/%d" % cid,
                        "/countdown")


@bp.route("/update/<int:cid>", methods=["POST"])
@login_required
def update(cid):
    user = current_user()
    uid = user["id"]
    name, d, repeat, holiday = _form_args()
    if repeat == "holiday":
        name = name or _holiday_label(holiday)
    if not name:
        return msg_page("修改失败", ["名称不能为空。"],
                        back="/countdown/edit/%d" % cid)
    if repeat != "holiday" and d is None:
        return msg_page("修改失败",
                        ["日期无效：年 1900-2100，月 1-12，日 1-31。"],
                        back="/countdown/edit/%d" % cid)
    db = get_db()
    key = _cd_key(user)
    target = holiday if repeat == "holiday" else (
        d.strftime("%Y-%m-%d") if d else "")
    db.execute("UPDATE countdowns SET name=?, target=?, repeat=? "
               "WHERE id=? AND user_id=?",
               (_enc(key, name), target, repeat, cid, uid))
    db.commit()
    return redirect("/countdown")


@bp.route("/del/<int:cid>")
@login_required
def delete_page(cid):
    """删除确认页：不可逆操作先确认再执行。"""
    user = current_user()
    row = get_db().execute(
        "SELECT id, name, target, repeat FROM countdowns "
        "WHERE id=? AND user_id=?", (cid, user["id"])).fetchone()
    if not row:
        return msg_page("删除失败", ["没有这条倒计日。"], back="/countdown")
    key = _cd_key(user)
    name = _dec(key, row["name"])
    return confirm_page("删除倒计日", "/countdown/del/%d" % cid, "/countdown",
                        ["确定删除「%s」吗？删除后不可恢复。" % name])


@bp.route("/del/<int:cid>", methods=["POST"])
@login_required
def delete(cid):
    db = get_db()
    db.execute("DELETE FROM countdowns WHERE id=? AND user_id=?",
               (cid, current_user()["id"]))
    db.commit()
    return redirect("/countdown")
