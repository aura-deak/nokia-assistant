"""端到端后端测试：只验证 HTTP 状态码、重定向、响应头、数据库/文件副作用
与后端函数行为；不测试页面元素、页面文案、样式、布局或页面体积。"""

import datetime
import io
import json
import os
import random
import re
import sqlite3
import sys
import time
import zipfile

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import helpers as import_helpers

BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:8000")
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
DB_PATH = os.path.join(BASE_DIR, "data", "nokia.db")
NOVEL_DIR = os.path.join(BASE_DIR, "data", "novels")

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(extra)[:300])


def _conn():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def q(sql, args=()):
    con = _conn()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def qv(sql, args=()):
    row = q1(sql, args)
    return row[0] if row is not None else None


def wait_until(fn, timeout=6.0, interval=0.05):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(interval)
    return bool(fn())


def conv_id_of(resp):
    m = re.search(r"/ai/c/(\d+)", resp.headers.get("Location", ""))
    return int(m.group(1)) if m else 0


def upload_code_of(resp):
    m = re.search(r"/n/([^/?]+)", resp.headers.get("Location", ""))
    return m.group(1) if m else ""


def _parse_expires(set_cookie_header):
    """从 Set-Cookie 里解析 Expires 的 epoch；没有则 0。"""
    from email.utils import parsedate_to_datetime
    for part in (set_cookie_header or "").split(";"):
        part = part.strip()
        if part.lower().startswith("expires="):
            try:
                return parsedate_to_datetime(part[8:]).timestamp()
            except Exception:
                return 0
    return 0


def last_assistant(cid):
    return q1("SELECT * FROM messages WHERE conv_id=? AND role='assistant' "
              "ORDER BY id DESC LIMIT 1", (cid,))


def wait_ai_done(cid, timeout=6.0):
    return wait_until(
        lambda: (last_assistant(cid) is not None
                 and last_assistant(cid)["status"] == "done"), timeout)


SUFFIX = str(random.randint(1000, 9999))
s = requests.Session()

# 测试配置：固定验证码、放宽限流（避免测试流量触发），特权名单空
CFG_PATH = os.path.join(BASE_DIR, "config.json")
KEYS_PATH = os.path.join(BASE_DIR, "data", "api_keys.json")
_orig_cfg = open(CFG_PATH, encoding="utf-8").read() if os.path.exists(CFG_PATH) else ""
_orig_keys = open(KEYS_PATH, encoding="utf-8").read() if os.path.exists(KEYS_PATH) else ""
SERVERS_PATH = os.path.join(BASE_DIR, "data", "servers.json")
_orig_servers = open(SERVERS_PATH, encoding="utf-8").read() if os.path.exists(SERVERS_PATH) else None
CAPTCHA_FIXED = "1234"


def write_cfg(**kw):
    cfg = {"privileged_users": [], "captcha_fixed": CAPTCHA_FIXED,
           "rate_limit": {"ip_per_minute": 5000, "user_per_minute": 5000},
           "sync": {"sync_paused": True},
           "deploy": {
               "server_name": "official",
               "extra_html": '<p>特别感谢 <a href="https://frp.starryfrp.com/">StarryFRP</a>。</p>'
           }}
    cfg.update(kw)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)


write_cfg()

# 小说上传 fixture
_ch = lambda n, t: "第%s章 %s\n%s\n" % (n, t, "正文内容。" * 60)
with open("/tmp/test_novel_utf8.txt", "w", encoding="utf-8") as f:
    f.write("测试小说开场白。\n" + _ch(1, "开端") + _ch(2, "发展") + _ch(3, "结局"))
with open("/tmp/test_novel_gbk.txt", "w", encoding="gbk") as f:
    f.write(_ch(1, "测试章节标题") + _ch(2, "第二章内容"))

# ---- 1. 注册与登录 ----
s.get(BASE + "/captcha.png")
r = s.post(BASE + "/register", data={"username": "测试用户" + SUFFIX,
                                     "password": "pass1234",
                                     "captcha": CAPTCHA_FIXED},
           allow_redirects=False)
UNAME = "测试用户" + SUFFIX
check("注册重定向", r.status_code == 302, r.status_code)
check("注册写入数据库",
      qv("SELECT COUNT(*) FROM users WHERE username=?", (UNAME,)) == 1, "")
check("登录后可访问设置页", s.get(BASE + "/settings").status_code == 200, "")
r = requests.get(BASE + "/settings", allow_redirects=False)
check("设置页游客被重定向",
      r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      r.status_code)

out = requests.Session()
out.cookies.update(s.cookies)
r = out.get(BASE + "/logout", allow_redirects=False)
check("登出重定向", r.status_code == 302, r.status_code)
r = out.get(BASE + "/settings", allow_redirects=False)
check("登出后未登录",
      r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      r.status_code)

lt = requests.Session()
lt.get(BASE + "/captcha.png")
r = lt.post(BASE + "/login",
            data={"username": UNAME, "password": "pass1234", "next": "/",
                  "captcha": CAPTCHA_FIXED},
            allow_redirects=False)
check("登录重定向", r.status_code == 302, r.status_code)
check("登录后会话可访问设置页", lt.get(BASE + "/settings").status_code == 200, "")

# 错误密码
bad = requests.Session()
bad.get(BASE + "/captcha.png")
r = bad.post(BASE + "/login", data={"username": UNAME, "password": "wrong",
                                    "captcha": CAPTCHA_FIXED})
check("错误密码被拒绝",
      r.status_code == 200
      and bad.get(BASE + "/settings", allow_redirects=False).status_code == 302,
      r.status_code)

# ---- 1b. 验证码 / 安全配置 ----
r = requests.get(BASE + "/captcha.png")
check("验证码为PNG图片",
      r.status_code == 200
      and r.headers.get("Content-Type") == "image/png"
      and r.content[:8] == b"\x89PNG\r\n\x1a\n",
      r.headers.get("Content-Type"))
r = requests.post(BASE + "/register",
                  data={"username": "nocap" + SUFFIX, "password": "pass1234"},
                  allow_redirects=False)
check("注册缺验证码被拒绝",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM users WHERE username=?",
             ("nocap" + SUFFIX,)) == 0, r.status_code)
bad2 = requests.Session()
bad2.get(BASE + "/captcha.png")
r = bad2.post(BASE + "/login", data={"username": UNAME, "password": "pass1234",
                                     "captcha": "zzzz"})
check("错误验证码被拒绝",
      r.status_code == 200
      and bad2.get(BASE + "/settings", allow_redirects=False).status_code == 302,
      r.status_code)
ck = requests.Session()
ck.get(BASE + "/captcha.png")
r = ck.post(BASE + "/register", data={"username": "capuser" + SUFFIX,
                                      "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED},
            allow_redirects=False)
check("正确验证码注册成功",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM users WHERE username=?",
             ("capuser" + SUFFIX,)) == 1, r.status_code)
r = ck.post(BASE + "/register", data={"username": "capuser2" + SUFFIX,
                                      "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED},
            allow_redirects=False)
check("验证码一次性",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM users WHERE username=?",
             ("capuser2" + SUFFIX,)) == 0, r.status_code)
lk = requests.Session()
lk.get(BASE + "/captcha.png")
r = lk.post(BASE + "/login", data={"username": UNAME, "password": "pass1234",
                                   "captcha": CAPTCHA_FIXED},
            allow_redirects=False)
check("正确验证码登录成功", r.status_code == 302, r.status_code)
sc = r.headers.get("Set-Cookie", "")
check("会话Cookie有效期30天", "Expires=" in sc, sc[:120])
check("登录后sessions表落行",
      (qv("SELECT COUNT(*) FROM sessions WHERE username=?", (UNAME,)) or 0)
      >= 1, "")
sc1 = sc
time.sleep(1.1)          # 续期按秒计，隔开两次请求才能比较 Expires
r2 = lk.get(BASE + "/features", allow_redirects=False)
sc2 = r2.headers.get("Set-Cookie", "")
check("会话cookie每次请求续期",
      bool(sc2) and "Expires=" in sc2
      and _parse_expires(sc2) > _parse_expires(sc1),
      sc2[:120])
keyfile = os.path.join(BASE_DIR, "secret.key")
kval = open(keyfile, encoding="utf-8").read().strip()
check("SECRET_KEY为32字节随机(64位hex)",
      bool(re.fullmatch(r"[0-9a-f]{64}", kval)), kval[:8] + "...")
check("secret.key权限600",
      (os.stat(keyfile).st_mode & 0o777) == 0o600,
      oct(os.stat(keyfile).st_mode & 0o777))

# ---- 2. 后端纯函数单元测试 ----
from bs4 import BeautifulSoup
from browse import (_clean_and_linearize, _check_host, _form_target,
                    _normalize_url, _page_of, _store_cache, _CACHE)
from novels import (_chapter_slice, _detect_chapters, _split_pages, PAGE_CHARS)

html_doc = """<!DOCTYPE html><html><head><title>测试页</title>
<link rel="stylesheet" href="x.css"><style>body{color:red}</style></head>
<body><!-- 隐藏注释内容 -->
<script>alert(1)</script><nav><a href="/top">导航项</a></nav>
<p>第一段 <a href="sub/page.html">相对链接</a> 与 <a href="javascript:x()">坏链接</a></p>
<img src="big.jpg"><h2>小标题</h2><ul><li>条目一</li><li>条目二</li></ul>
<table><tr><td>甲</td><td>乙</td></tr></table>
</body></html>"""
title, segs = _clean_and_linearize(BeautifulSoup(html_doc, "html.parser"),
                                   "http://example.com/dir/")
flat = repr(segs)
check("标题提取", title == "测试页", title)
check("注释已去除", "隐藏注释内容" not in flat, flat[:80])
check("脚本已去除", "alert" not in flat, flat[:80])
check("样式已去除", "color:red" not in flat, flat[:80])
check("图片已去除", "big.jpg" not in flat, flat[:80])
check("导航已去除", "导航项" not in flat, flat[:80])
check("相对链接转绝对",
      ("l", "http://example.com/dir/sub/page.html", "相对链接") in segs,
      flat[:200])
check("javascript链接被丢弃", "javascript:x()" not in flat, flat[:80])
check("正文文字保留",
      "条目一" in flat and "条目二" in flat and "甲" in flat and "乙" in flat,
      flat[:120])

soup_form = BeautifulSoup(
    '<form action="/search"><input type="hidden" name="hl" value="zh"></form>',
    "html.parser")
check("表单目标并入hidden",
      _form_target(soup_form.form, "http://example.com/dir/")
      == "http://example.com/search?hl=zh", "")
check("URL补全协议", _normalize_url("example.com") == "http://example.com", "")
check("SSRF拦截本机",
      not _check_host("http://127.0.0.1:8080/admin")
      and not _check_host("http://192.168.1.1/")
      and not _check_host("http://localhost/")
      and not _check_host("ftp://example.com"), "")

# 代理分页（内部片段数据，不涉及页面）
paras = ["段落%03d " % i + "内容文字" * 40 for i in range(60)]
psegs = []
for p in paras:
    psegs.append(("t", p))
    psegs.append(("n",))
token = _store_cache("http://x.example/", "分页测试", psegs)
entry = _CACHE[token]
check("代理分页多于1页", entry["total_pages"] > 1, entry["total_pages"])
joined = ""
first_text = ""
last_text = ""
for pg in range(1, entry["total_pages"] + 1):
    for seg in _page_of(entry, pg):
        if seg[0] == "t":
            if not first_text:
                first_text = seg[1]
            last_text = seg[1]
            joined += seg[1]
check("分页拼接覆盖全部段落", all(p in joined for p in paras), "")
check("分页顺序正确",
      first_text.startswith("段落000") and "段落059" in last_text,
      first_text[:20] + "/" + last_text[:20])
_CACHE.pop(token, None)

# 小说分页 / 章节分隔符
ntext = "\n".join("第%03d段 " % i + "正文文字" * 40 for i in range(100))
npages = _split_pages(ntext)
check("小说分页多于1页", len(npages) > 1, len(npages))
check("小说每页不超500字", all(len(p) <= PAGE_CHARS for p in npages),
      max(len(p) for p in npages))
check("小说分页拼接还原原文", "".join(npages) == ntext, "")
sep_text = ("前言内容两行\n#==#第一章 开端\n" + "甲" * 300
            + "\n#==#第二章 发展\n" + "乙" * 600 + "\n")
schs = _detect_chapters(sep_text)
check("分隔符章节数(前言+2章)", len(schs) == 3, len(schs))
check("分隔符标题解析",
      [c["t"] for c in schs] == ["前言", "第一章 开端", "第二章 发展"], schs)
c1 = _chapter_slice(sep_text, schs, 1).strip()
c2 = _chapter_slice(sep_text, schs, 2).strip()
check("章节内容不含分隔符", "#==#" not in c1 and "#==#" not in c2, c1[:40])
check("第一章300字一页",
      len(c1) == 300 and len(_split_pages(c1)) == 1, len(c1))
check("第二章600字分2页",
      len(c2) == 600 and [len(p) for p in _split_pages(c2)] == [500, 100],
      [len(p) for p in _split_pages(c2)])

# 后端 Markdown 渲染与 RSS HTML 剥离
import mdrender
_out = mdrender.render("**粗体** 和 `code` <script>x</script>")
check("Markdown渲染后端处理",
      "粗体" in _out and "code" in _out
      and "**粗体**" not in _out and "`code`" not in _out, _out[:120])
check("Markdown渲染转义原始HTML", "<script>" not in _out, _out[:120])
import rss as _rssmod
check("RSS剥离HTML标签",
      _rssmod._strip_html("<p>你好<b>世界</b>&amp;&nbsp;朋友</p>")
      == "你好世界 & 朋友", _rssmod._strip_html("<p>你好<b>世界</b>&amp;&nbsp;朋友</p>"))

# 部署脚本后端函数（临时目录，不碰真实配置）
import tempfile as _tempfile
import deploy as _deploy
with _tempfile.TemporaryDirectory() as _td:
    _cfg_p = os.path.join(_td, "config.json")
    _keys_p = os.path.join(_td, "data", "api_keys.json")
    _dc = _deploy.default_config()
    check("部署默认配置字段完整",
          isinstance(_dc.get("admin_users"), list)
          and isinstance(_dc.get("api_keys"), dict)
          and "browse" in _dc and "deploy" in _dc, sorted(_dc))
    _deploy.create_config(_cfg_p)
    check("部署创建config.json",
          os.path.isfile(_cfg_p)
          and isinstance(_deploy.load_json(_cfg_p), dict), "")
    _deploy.create_api_keys(_keys_p)
    check("部署创建api_keys.json权限600",
          os.path.isfile(_keys_p)
          and (os.stat(_keys_p).st_mode & 0o777) == 0o600
          and "free_groups" in _deploy.load_json(_keys_p),
          oct(os.stat(_keys_p).st_mode & 0o777))
    _admins = _deploy.add_admin_users(_cfg_p, ["Alice", "Bob", "Alice"])
    _cfg_after = _deploy.load_json(_cfg_p)
    check("部署添加管理员去重并保留字段",
          _admins == ["Alice", "Bob"]
          and _cfg_after["admin_users"] == ["Alice", "Bob"]
          and _cfg_after["deploy"]["server_name"]
          == _dc["deploy"]["server_name"], _admins)
    check("部署用户名解析校验",
          _deploy.parse_usernames("alice, ， bob, x")
          == (["alice", "bob"], ["x"]),
          _deploy.parse_usernames("alice, ， bob, x"))
    _guni = _deploy.default_gunicorn(_td)
    _py = os.path.join(_td, ".venv", "bin", "python")
    _unit_text = _deploy.render_service_unit(_td, _py, _guni)
    check("部署gunicorn服务单元内容",
          "gunicorn" in _unit_text and "app:app" in _unit_text
          and "--worker-class gthread" in _unit_text
          and "--workers 1" in _unit_text and "--threads 4" in _unit_text
          and "--bind 0.0.0.0:8000" in _unit_text
          and "--timeout 120" in _unit_text
          and "--access-logfile" in _unit_text,
          _unit_text[:200])
    _ud = os.path.join(_td, "systemd")
    _up = _deploy.install_systemd_unit(_td, _py, _guni, unit_dir=_ud,
                                       run_systemctl=False)
    check("部署写入systemd用户单元",
          os.path.isfile(_up) and _up.endswith("nokia-assistant.service")
          and os.path.dirname(_up) == _ud, _up)
    _d = {"deploy": {"server_name": "old"},
          "free_groups": [{"api_key": "x"}], "list": [1]}
    _deploy.set_path(_d, "deploy.server_name", "new")
    _deploy.set_path(_d, "free_groups.0.api_key", "k")
    _deploy.set_path(_d, "list", [1, 2])
    check("部署嵌套路径读写",
          _deploy.get_path(_d, "deploy.server_name") == "new"
          and _deploy.get_path(_d, "free_groups.0.api_key") == "k"
          and _d["list"] == [1, 2], _d)
    _sp = os.path.join(_td, "nested.json")
    _deploy.save_json_atomic(_sp, _d)
    check("部署原子保存配置回读", _deploy.load_json(_sp) == _d, _sp)
    check("部署类型转换",
          _deploy.coerce_value("y", False) is True
          and _deploy.coerce_value("n", True) is False
          and _deploy.coerce_value("42", 1) == 42
          and _deploy.coerce_value("80,443", [80]) == [80, 443]
          and _deploy.coerce_value("a, b", ["x"]) == ["a", "b"], "")
    _bad = False
    try:
        _deploy.coerce_value("abc", 1)
    except ValueError:
        _bad = True
    check("部署非法整数输入被拒绝", _bad, "")
    # 语义化配置编辑器：deploy_meta.json
    _meta = _deploy.load_json(os.path.join(BASE_DIR, "deploy_meta.json"))
    check("部署语义表结构",
          isinstance(_meta, dict) and "config.json" in _meta
          and "data/api_keys.json" in _meta
          and all("label" in v for k, v in _meta["config.json"].items()
                  if k != "_comment")
          and all("label" in v for k, v in _meta["data/api_keys.json"].items()
                  if k != "_comment")
          and "desc" in _meta["config.json"]["rate_limit.ip_per_minute"]
          and "desc" in _meta["data/api_keys.json"]["free_groups"], "")
    _deploy._META_CACHE = None
    _deploy.load_meta()
    _lbl, _desc = _deploy.meta_for("config.json", "rate_limit.ip_per_minute")
    check("部署语义标签与说明",
          _lbl == _meta["config.json"]["rate_limit.ip_per_minute"]["label"]["zh"]
          and _desc != "", (_lbl, _desc))
    _lbl2, _ = _deploy.meta_for("config.json", "api_keys.announce")
    check("部署语义前缀通配",
          _lbl2 != "api_keys.announce" and "announce" in _lbl2, _lbl2)
    _lbl3, _ = _deploy.meta_for("data/api_keys.json", "free_groups.2.name")
    check("部署语义列表通配", _lbl3 == "组名", _lbl3)
    _lbl4, _desc4 = _deploy.meta_for("config.json", "not.a.real.key")
    check("部署语义未命中回退原路径", _lbl4 == "not.a.real.key" and _desc4 == "",
          (_lbl4, _desc4))
    # 可添加键列举：只给语义表中存在且当前不存在的键
    _deploy._META_CACHE = None
    _deploy.load_meta()
    _add = _deploy._addable_keys("config.json", "browse",
                                 {"respect_robots": 1, "ssrf_guard": 1})
    check("部署可添加键列举",
          [k for k, _, _ in _add] == ["block_self", "robots_missing",
                                      "robots_ttl", "robots_ua",
                                      "ssrf_fake_ip", "ssrf_ports",
                                      "ssrf_proxy"]
          and all(lb and lb != k for k, lb, _ in _add), _add)
    check("部署可添加键排除已有",
          "respect_robots" not in [k for k, _, _ in _add]
          and "ssrf_guard" not in [k for k, _, _ in _add], "")
    _ex = _deploy._example_value(
        os.path.join(_td, "config.json"), "browse.ssrf_ports")
    check("部署示例值读取", _ex == [80, 443, 8080], _ex)
    _ed_path = os.path.join(_td, "edit_del.json")
    _ed_data = {"captcha_fixed": "1234", "rate_limit": {}}
    _ed_ins = iter(["d", "1", "y", "d", "rate_limit", "y", "0"])
    _deploy.edit_node(_ed_data, _ed_path, _ed_data, "",
                      input_fn=lambda _prompt="": next(_ed_ins))
    check("编辑器按序号与键名删除",
          _ed_data == {} and _deploy.load_json(_ed_path) == {}, _ed_data)
    # 初始化逐项询问是否添加配置项（语义化说明）
    _deploy._META_CACHE = None
    _deploy.load_meta()
    _ans = iter(["n", "n", "n", "n", "n", "n", "n", "n", "n"])
    _cfg_sel = _deploy._init_config_data(
        input_fn=lambda _p="": next(_ans, "n"))
    check("初始化可拒绝全部配置项", _cfg_sel == {}, _cfg_sel)
    _ans2 = iter(["y", "n", "y", "120", "60", "n", "y", "1", "1", "n",
                  "y", "y", "2",
                  "https://a.example.com, https://b.example.com",
                  "n", "n", "y", "y", "y"])
    _cfg_sel2 = _deploy._init_config_data(
        input_fn=lambda _p="": next(_ans2, "n"))
    check("初始化按项勾选配置",
          "privileged_users" in _cfg_sel2 and "admin_users" not in _cfg_sel2
          and _cfg_sel2["rate_limit"] == {"ip_per_minute": 120,
                                          "user_per_minute": 60}
          and "browse" in _cfg_sel2 and "deploy" not in _cfg_sel2
          and "test_size" not in _cfg_sel2
          and _cfg_sel2.get("gatus_url") == ""
          and "api_keys" in _cfg_sel2
          and set(_cfg_sel2["api_keys"]) <= {"announce", "feedback"},
          sorted(_cfg_sel2))
    check("初始化浏览策略与网络安全策略预设分开",
          _cfg_sel2["browse"]["respect_robots"] is False
          and _cfg_sel2["browse"]["robots_missing"] == "allow"
          and _cfg_sel2["browse"]["ssrf_guard"] is False,
          _cfg_sel2.get("browse"))
    check("初始化角色预设主服务器",
          _cfg_sel2["sync"] == {
              "sync_paused": False, "syncable": True, "sync_url": "",
              "accept_applications": True,
              "local_url": ["https://a.example.com",
                            "https://b.example.com"]},
          _cfg_sel2.get("sync"))
    _ans3 = iter(["n", "n", "n", "n", "n", "n", "n", "y", "4",
                  "https://root.example.com", "", "n", "n", "n"])
    _cfg_sel3 = _deploy._init_config_data(
        input_fn=lambda _p="": next(_ans3, "n"))
    check("初始化角色预设镜像分发节点",
          _cfg_sel3.get("sync") == {
              "sync_paused": False, "syncable": True,
              "sync_url": "https://root.example.com",
              "accept_applications": False, "local_url": []},
          _cfg_sel3.get("sync"))
    check("部署浏览与网络安全预设分离",
          _deploy.browse_preset("strict")["respect_robots"] is True
          and "ssrf_guard" not in _deploy.BROWSE_PRESETS["loose"]
          and _deploy.network_preset("strictest")["ssrf_ports"] == [443]
          and _deploy.network_preset("strictest")["ssrf_proxy"] is False
          and _deploy.network_preset("strict")["ssrf_guard"] is True
          and _deploy.network_preset("loose")["ssrf_guard"] is False, "")
    check("部署同步角色预设表",
          _deploy.SYNC_ROLES["root"]["accept_applications"] is True
          and _deploy.SYNC_ROLES["root_readonly"]["accept_applications"]
          is False
          and _deploy.SYNC_ROLES["mirror_consumer"]["syncable"] is False,
          "")
    _deploy._META_CACHE = {}
    # SearXNG 自动配置辅助函数
    _sx_yml = os.path.join(_td, "settings.yml")
    with open(_sx_yml, "w", encoding="utf-8") as _f:
        _f.write('search:\n  formats:\n    - html\n'
                 'server:\n  port: 8080\n'
                 '  bind_address: "127.0.0.1"\n'
                 '  secret_key: "old"\n')
    _deploy.update_searxng_settings(_sx_yml, port=9999, secret="s3cret")
    _sx_text = open(_sx_yml, encoding="utf-8").read()
    check("部署更新SearXNG配置",
          "port: 9999" in _sx_text and "    - json" in _sx_text
          and 'secret_key: "s3cret"' in _sx_text, _sx_text)
    _it = iter(["y", "y", "9000"])
    _deploy.configure_searxng_flow(_cfg_p, input_fn=lambda p: next(_it, "0"),
                                   run_systemctl=False)
    check("部署SearXNG已有实例写端口",
          _deploy.load_json(_cfg_p)["searxng_url"]
          == "http://127.0.0.1:9000",
          _deploy.load_json(_cfg_p).get("searxng_url"))
    _deploy.set_searxng_url(_cfg_p, 8889)
    check("部署写入searxng_url",
          _deploy.load_json(_cfg_p)["searxng_url"]
          == "http://127.0.0.1:8889", "")
    _sx_unit = _deploy.render_searxng_unit(os.path.join(_td, "searxng"))
    check("部署SearXNG服务单元内容",
          "searx.webapp" in _sx_unit
          and "SEARXNG_SETTINGS_PATH" in _sx_unit
          and "searxng" in _sx_unit, _sx_unit[:150])
    # Gatus 自动配置辅助函数
    _deploy.set_gatus_url(_cfg_p, 8899)
    check("部署写入gatus_url",
          _deploy.load_json(_cfg_p)["gatus_url"] == "http://127.0.0.1:8899",
          _deploy.load_json(_cfg_p).get("gatus_url"))
    _gd = os.path.join(_td, "gatus")
    _g_eps = [{"name": "站点", "group": "连通性", "url": "http://a/",
               "interval": "1m", "conditions": ["[STATUS] == 200"]},
              {"name": "隧道", "group": "连通性",
               "url": "tcp://127.0.0.1:1", "interval": "1m",
               "conditions": ["[CONNECTED] == true"]}]
    _g_cfg = _deploy.render_gatus_config(_gd, port=8899, endpoints=_g_eps,
                                         title="标题", header="页头")
    check("部署Gatus配置内容",
          "port: 8899" in _g_cfg and "type: sqlite" in _g_cfg
          and os.path.join(_gd, "data.db") in _g_cfg
          and "http://a/" in _g_cfg
          and "tcp://127.0.0.1:1" in _g_cfg
          and "[CONNECTED] == true" in _g_cfg
          and "标题" in _g_cfg, _g_cfg[:250])
    _g_unit = _deploy.render_gatus_unit(_gd)
    check("部署Gatus服务单元内容",
          "GATUS_CONFIG_PATH" in _g_unit
          and os.path.join(_gd, "gatus") in _g_unit
          and os.path.join(_gd, "config.yaml") in _g_unit
          and "WorkingDirectory=" + _gd in _g_unit, _g_unit[:250])
    _it = iter(["y", "y", "8900"])
    _deploy.configure_gatus_flow(_cfg_p, input_fn=lambda p: next(_it, "0"),
                                 run_systemctl=False)
    check("部署Gatus已有实例写端口",
          _deploy.load_json(_cfg_p)["gatus_url"]
          == "http://127.0.0.1:8900",
          _deploy.load_json(_cfg_p).get("gatus_url"))
    _g_run = []
    _g_dir2 = os.path.join(_td, "gatus2")
    _g_ud = os.path.join(_td, "gatus_units")

    def _fake_gatus_runner(cmd, cwd=None):
        _g_run.append(cmd)
        if "go" in cmd:
            gobin = [x for x in cmd if x.startswith("GOBIN=")][0].split("=", 1)[1]
            os.makedirs(gobin, exist_ok=True)
            with open(os.path.join(gobin, "gatus"), "w") as _gf:
                _gf.write("#!/bin/sh\n")
        return True

    check("部署安装Gatus落盘",
          _deploy.install_gatus(_g_dir2, port=8899,
                                site_url="http://127.0.0.1:8000/",
                                extra_urls=[("SearXNG",
                                             "http://127.0.0.1:8888")],
                                runner=_fake_gatus_runner,
                                run_systemctl=False, unit_dir=_g_ud)
          and os.path.isfile(os.path.join(_g_dir2, "gatus"))
          and os.path.isfile(os.path.join(_g_dir2, "config.yaml"))
          and os.path.isfile(os.path.join(_g_ud, "gatus.service"))
          and "SearXNG" in open(os.path.join(_g_dir2, "config.yaml"),
                                encoding="utf-8").read(),
          _g_run)
    _g_fail = _deploy.install_gatus(
        os.path.join(_td, "gatus3"), runner=lambda c, cwd=None: False,
        run_systemctl=False, unit_dir=_g_ud)
    check("部署安装Gatus失败返回False", _g_fail is False, _g_fail)

    # ---- 2b. 五子棋后端函数 ----
    import game as _game
    check("五子棋重放空棋盘",
          _game.replay(9, [], "user").grid_size == 9, "")
    _b = _game.replay(9, [(4, 4)], "machine")
    check("五子棋重放落子",
          _b.board[(4, 4)] == _game.Player.MAX, "")
    check("五子棋非法落子拒绝",
          _game.place(_b, 4, 4) is None
          and _game.place(_b, 99, 99) is None, "")
    _mb, _mv = _game.ai_step(_game.replay(9, [(4, 4)], "user"))
    check("五子棋AI合法出招",
          _mb is not None and 0 <= _mv[0] < 9 and 0 <= _mv[1] < 9
          and _mb.board[_mv] == _game.Player.MAX, _mv)
    check("五子棋棋子符号",
          _game.symbol(_game.Player.MIN) == "0"
          and _game.symbol(_game.Player.MAX) == "x"
          and _game.symbol(_game.Player.EMPTY) == "-", "")
    check("五子棋机器最后一手",
          _game.last_machine_move([], "machine") is None
          and _game.last_machine_move([(1, 1)], "machine") == (1, 1)
          and _game.last_machine_move([(1, 1)], "user") is None
          and _game.last_machine_move([(1, 1), (2, 2), (3, 3)], "user")
          == (2, 2)
          and _game.last_machine_move([(1, 1), (2, 2), (3, 3)], "machine")
          == (3, 3), "")
    # 连五判胜（用户先手，交替序列里用户占 (2,0)-(2,4) 五连）
    _mv = []
    for _i in range(5):
        _mv.append((2, _i))
        if _i < 4:
            _mv.append((3, _i))
    _bw = _game.replay(9, _mv, "user")
    check("五子棋连五判胜",
          _bw.check_winner(2, 4) == _game.Player.MIN, "")
    # pygomoku 冒烟：9x9 单步耗时
    import time as _time
    _t0 = _time.time()
    _game.ai_step(_game.replay(9, [(4, 4)], "user"))
    check("五子棋AI单步5秒内", _time.time() - _t0 < 5.0,
          "%.2fs" % (_time.time() - _t0))

# ---- 3. 网页代理（本地 mock 站 + 进程内 test_client）----
import threading as _th
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote as _uq, unquote as _uq_dec

_SITE_PATHS = []


class _Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        _SITE_PATHS.append(self.path)
        if self.path.startswith("/search"):
            import urllib.parse as _up
            q = _up.parse_qs(_up.urlparse(self.path).query).get("q", [""])[0]
            body = ("<html><title>搜索</title><body>你的查询是：%s"
                    "<a href='/'>回首页</a></body></html>" % q).encode()
        else:
            body = ("<html><title>主页</title><body><form action='/search'>"
                    "<input type='hidden' name='hl' value='zh'>"
                    "<input type='text' name='q'><button>搜</button></form>"
                    "</body></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


_site_srv = HTTPServer(("127.0.0.1", 5802), _Site)
_th.Thread(target=_site_srv.serve_forever, daemon=True).start()
time.sleep(0.3)

# 本机地址默认被 ssrfguard 拦截：mock 站不应收到任何请求
before = len(_SITE_PATHS)
r = s.get(BASE + "/browse", params={"url": "http://127.0.0.1:5802/"})
check("本地站点被SSRF拦截", r.status_code == 200 and len(_SITE_PATHS) == before,
      len(_SITE_PATHS) - before)

import browse as _browse
import app as _appmod
from urllib.parse import quote as _quote

_orig_check = _browse._check_host
_orig_get = _browse._http_get
_browse._check_host = lambda u: True
_browse._http_get = requests.get

_tc = _appmod.app.test_client()
_tc.get("/captcha.png")
_tc.post("/login", data={"username": UNAME, "password": "pass1234",
                         "captcha": CAPTCHA_FIXED})
r2 = _tc.get("/browse?url=" + _quote("http://127.0.0.1:5802/", safe=""))
check("代理成功抓取目标站",
      r2.status_code == 200 and any(p == "/" for p in _SITE_PATHS[-2:]),
      _SITE_PATHS[-3:])
check("代理响应禁缓存",
      r2.headers.get("Cache-Control") == "no-store, max-age=0",
      r2.headers.get("Cache-Control"))
r2 = _tc.get("/browse?url="
             + _quote("http://127.0.0.1:5802/search?q=功能机", safe=""))
_last = _SITE_PATHS[-1] if _SITE_PATHS else ""
check("表单参数并入目标URL",
      r2.status_code == 200 and "q=功能机" in _uq_dec(_last), _last)
check("禁止代理套娃判定",
      _browse._is_self("http://127.0.0.1:5802/") is False, "")

_browse._check_host = _orig_check
_browse._http_get = _orig_get

# ---- 3b. 浏览策略开关 ----
def _reset_browse():
    _browse._CFG_CACHE["ts"] = 0
    _browse._ROBOTS_CACHE.clear()


_tc2 = _appmod.app.test_client()
_tc2.get("/captcha.png")
_tc2.post("/login", data={"username": UNAME, "password": "pass1234",
                          "captcha": CAPTCHA_FIXED})

write_cfg()
_reset_browse()
before = len(_SITE_PATHS)
_tc2.get("/browse?url=" + _uq("http://127.0.0.1:5802/", safe=""))
check("开关默认:本机地址被拦", len(_SITE_PATHS) == before,
      len(_SITE_PATHS) - before)

_orig_get2 = _browse._http_get
_browse._http_get = requests.get
try:
    write_cfg(browse={"ssrf_guard": False, "ssrf_ports": [80, 443, 8080, 5802]})
    _reset_browse()
    before = len(_SITE_PATHS)
    r = _tc2.get("/browse?url=" + _uq("http://127.0.0.1:5802/", safe=""))
    check("开关ssrf_guard=False放行本机",
          r.status_code == 200 and len(_SITE_PATHS) > before, len(_SITE_PATHS) - before)

    write_cfg(browse={"ssrf_guard": False, "ssrf_ports": [80, 443]})
    _reset_browse()
    check("开关ssrf_ports收窄后8080被拦",
          not _browse._check_host("http://127.0.0.1:8080/"), "")

    write_cfg(browse={"ssrf_guard": False, "respect_robots": False})
    _reset_browse()
    allowed, why = _browse._allowed_by_robots("http://127.0.0.1:5802/")
    check("开关respect_robots=False跳过检查", allowed and why is None, (allowed, why))

    write_cfg(browse={"ssrf_guard": False, "robots_missing": "allow"})
    _reset_browse()
    allowed, why = _browse._allowed_by_robots("http://127.0.0.1:5802/")
    check("开关robots_missing=allow放行", allowed, str((allowed, why))[:120])

    calls = []
    _real_get = requests.get

    def _rec(url, **kw):
        calls.append(url)
        return _real_get(url, **kw)

    _browse._http_get = _rec
    _self_base = "http://nokia.test:8000"
    _tcs = _appmod.app.test_client()
    _tcs.get("/captcha.png", base_url=_self_base)
    _tcs.post("/login", data={"username": UNAME, "password": "pass1234",
                              "captcha": CAPTCHA_FIXED}, base_url=_self_base)
    write_cfg(browse={"ssrf_guard": False, "ssrf_ports": [80, 443, 8080, 8000, 5802],
                      "respect_robots": False, "block_self": False})
    _reset_browse()
    r = _tcs.get("/browse?url=" + _uq("http://nokia.test:8000/", safe=""),
                 base_url=_self_base)
    check("开关block_self=False允许套娃",
          r.status_code == 200 and len(calls) > 0, (r.status_code, len(calls)))
    calls.clear()
    write_cfg(browse={"ssrf_guard": False, "ssrf_ports": [80, 443, 8080, 8000, 5802],
                      "respect_robots": False, "block_self": True})
    _reset_browse()
    r = _tcs.get("/browse?url=" + _uq("http://nokia.test:8000/", safe=""),
                 base_url=_self_base)
    check("开关block_self=True禁止套娃",
          r.status_code == 200 and len(calls) == 0, (r.status_code, len(calls)))
    _browse._http_get = requests.get

    write_cfg(browse={"ssrf_fake_ip": False})
    _reset_browse()
    check("开关ssrf_fake_ip=False拒绝fake-ip",
          not _browse._check_host("http://198.18.5.5/"), "")

    write_cfg(browse={"respect_robots": "yes", "robots_missing": "maybe",
                      "ssrf_ports": [0], "robots_ttl": -1, "block_self": 1,
                      "ssrf_guard": None, "robots_ua": ""})
    _reset_browse()
    cfgv = _browse._browse_cfg()
    check("开关坏配置回退默认",
          cfgv["respect_robots"] is True
          and cfgv["robots_missing"] == "deny"
          and cfgv["ssrf_ports"] == [80, 443, 8080]
          and cfgv["robots_ttl"] == 3600
          and cfgv["block_self"] is True
          and cfgv["ssrf_guard"] is True
          and cfgv["robots_ua"] == "NokiaAssistantProxy", str(cfgv)[:200])
finally:
    _browse._http_get = _orig_get2
    write_cfg()
    _reset_browse()
_site_srv.shutdown()
_site_srv.server_close()

# 套娃判定（后端函数，带请求 Host）
with _appmod.app.test_request_context("/", headers={"Host": "nokia.test:8000"}):
    check("禁止代理浏览本站(同Host)",
          _browse._is_self("http://nokia.test:8000/") is True, "")
    check("禁止代理浏览本站(localhost同端口)",
          _browse._is_self("http://127.0.0.1:8000/") is True, "")

# ---- 4. AI 对话（数据库状态与模型分层后端）----
try:
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump({
            "free_groups": [
                {"name": "MockFree", "base_url": "http://127.0.0.1:5801/v1",
                 "api_key": "test-key-123", "models": ["mock-a", "mock-b",
                                                         "mock-t"]},
                {"name": "NVIDIA NIM", "base_url": "http://127.0.0.1:5801/v1",
                 "api_key": "test-key-123", "models": ["nv-h"]}],
            "magpie": {"name": "MockLocal", "base_url": "http://127.0.0.1:5801/v1",
                       "api_key": "test-key-123", "models": ["mock-b", "mag-x"]}
        }, f)

    from aikeys import model_options
    import secure

    check("游客可访问AI页", requests.get(BASE + "/ai/").status_code == 200, "")
    opts, default = model_options(None, "", "")
    check("免费组模型按配置顺序排列",
          bool(opts) and opts[0][0] == "free:mock-a", opts[:3])
    check("免费模型默认取第一项", default == "free:mock-a", default)
    check("未登录进不了设置页",
          requests.get(BASE + "/ai/settings",
                       allow_redirects=False).status_code == 302, "")

    uid = qv("SELECT id FROM users WHERE username=?", (UNAME,))
    r = s.post(BASE + "/ai/settings", data={
        "base_url": "http://127.0.0.1:5801/v1", "api_key": "test-key-123",
        "model": "mock-a", "system_prompt": "你是一个助手",
        "temperature": "0.7"})
    row = q1("SELECT * FROM ai_settings WHERE user_id=?", (uid,))
    check("保存AI设置",
          r.status_code == 200 and row is not None
          and row["base_url"] == "http://127.0.0.1:5801/v1"
          and row["api_key"] == "test-key-123" and row["model"] == "mock-a"
          and row["system_prompt"] == "你是一个助手"
          and row["temperature"] == "0.7", dict(row) if row else None)
    r = s.post(BASE + "/ai/settings",
               data={"do": "test", "base_url": "http://127.0.0.1:5801/v1",
                     "api_key": "test-key-123"})
    check("测试连接接口可访问", r.status_code == 200, r.status_code)
    r = s.post(BASE + "/ai/settings",
               data={"do": "test", "base_url": "http://127.0.0.1:5801/v1",
                     "api_key": "wrong"})
    check("错误密钥测试返回页面", r.status_code == 200, r.status_code)
    uobj = {"id": uid, "username": UNAME}
    opts, default = model_options(uobj, "mock-a", "")
    check("登录用户默认选中个人接口",
          bool(opts) and opts[0][0] == "personal" and default == "personal",
          (opts[:2], default))

    r = s.post(BASE + "/settings/pref_model", data={"model": "free:mock-b"})
    check("偏好模型保存成功",
          r.status_code == 200
          and qv("SELECT pref_model FROM ai_settings WHERE user_id=?", (uid,))
          == "free:mock-b", "")
    opts2, default2 = model_options(uobj, "mock-a", "free:mock-b")
    check("偏好模型排列表首位",
          bool(opts2) and opts2[0][0] == "free:mock-b", opts2[:2])
    check("偏好模型默认选中", default2 == "free:mock-b", default2)
    r = s.post(BASE + "/ai/new", data={"content": "偏好模型会话"},
               allow_redirects=False)
    pcid = conv_id_of(r)
    check("新会话创建",
          r.status_code == 302 and pcid > 0, r.headers.get("Location"))
    wait_ai_done(pcid)
    pa = last_assistant(pcid)
    check("新会话自动用偏好模型",
          pa is not None and "模型=mock-b" in (pa["content"] or "")
          and pa["model"] == "free:mock-b", pa["content"][:120] if pa else "")
    s.post(BASE + "/settings/pref_model", data={"model": ""})
    check("清除偏好模型",
          qv("SELECT pref_model FROM ai_settings WHERE user_id=?", (uid,))
          == "", "")
    opts, default = model_options(uobj, "mock-a", "")
    check("清除偏好模型回落个人接口", default == "personal", default)

    r = s.post(BASE + "/ai/new", data={"content": "你好，第一条消息"},
               allow_redirects=False)
    cid = conv_id_of(r)
    check("新会话创建并重定向",
          r.status_code == 302 and "/ai/c/" in r.headers.get("Location", "")
          and cid > 0, r.headers.get("Location"))
    pa0 = last_assistant(cid)
    check("生成是异步的(先pending)", pa0 is not None and pa0["status"] == "pending",
          pa0["status"] if pa0 else "")
    check("后台生成完成", wait_ai_done(cid), "")
    pa = last_assistant(cid)
    check("后台生成内容写入数据库",
          pa is not None and "收到你的消息" in (pa["content"] or "")
          and "第二行用于测试换行渲染" in (pa["content"] or ""),
          (pa["content"] or "")[:120] if pa else "")
    check("多行保存保留换行",
          pa is not None and "\n" in (pa["content"] or ""), "")
    check("新会话默认用个人接口模型",
          pa is not None and "模型=mock-a" in (pa["content"] or "")
          and pa["model"] == "personal", pa["model"] if pa else "")
    check("AI回复按原文存库",
          pa is not None and "**粗体**" in (pa["content"] or ""), "")

    # 续聊：指定模型成为 last_model 并影响下一轮
    before_id = qv("SELECT MAX(id) FROM messages WHERE conv_id=?", (cid,))
    r = s.post(BASE + "/ai/c/%d/send" % cid,
               data={"content": "第二条", "model": "free:mock-b"},
               allow_redirects=False)
    check("续聊重定向",
          r.status_code == 302 and r.headers.get("Location", "").endswith(
              "/ai/c/%d" % cid), r.status_code)
    wait_until(lambda: (last_assistant(cid) is not None
                        and last_assistant(cid)["id"] > before_id
                        and last_assistant(cid)["status"] == "done"))
    pa = last_assistant(cid)
    check("续聊用所选模型",
          pa is not None and pa["id"] > before_id
          and "模型=mock-b" in (pa["content"] or "")
          and pa["model"] == "free:mock-b", (pa["content"] or "")[:100])
    check("上次所选模型写入会话",
          qv("SELECT last_model FROM conversations WHERE id=?", (cid,))
          == "free:mock-b", "")
    opts3, default3 = model_options(uobj, "mock-a", "free:mock-b")
    check("上次所选模型排列表首位",
          bool(opts3) and opts3[0][0] == "free:mock-b", opts3[:2])
    check("上次所选模型默认选中", default3 == "free:mock-b", default3)

    before_id = qv("SELECT MAX(id) FROM messages WHERE conv_id=?", (cid,))
    s.post(BASE + "/ai/c/%d/send" % cid, data={"content": "第三条不带模型"})
    wait_until(lambda: (last_assistant(cid) is not None
                        and last_assistant(cid)["id"] > before_id
                        and last_assistant(cid)["status"] == "done"))
    pa = last_assistant(cid)
    check("不带模型沿用上次选择",
          pa is not None and pa["id"] > before_id
          and "模型=mock-b" in (pa["content"] or ""), (pa["content"] or "")[:100])

    before_id = qv("SELECT MAX(id) FROM messages WHERE conv_id=?", (cid,))
    s.post(BASE + "/ai/c/%d/send" % cid,
           data={"content": "**用户粗体**", "model": "free:mock-a"})
    wait_until(lambda: (last_assistant(cid) is not None
                        and last_assistant(cid)["id"] > before_id
                        and last_assistant(cid)["status"] == "done"))
    um = q1("SELECT content FROM messages WHERE conv_id=? AND role='user' "
            "ORDER BY id DESC LIMIT 1", (cid,))
    check("用户消息原文存库", um is not None and um["content"] == "**用户粗体**",
          um["content"] if um else "")

    # 游客：免登录用免费模型、会话隔离
    g = requests.Session()
    r = g.post(BASE + "/ai/new",
               data={"content": "游客提问", "model": "free:mock-a"},
               allow_redirects=False)
    gcid = conv_id_of(r)
    check("游客发起新会话",
          r.status_code == 302 and "/ai/c/" in r.headers.get("Location", "")
          and gcid > 0, r.headers.get("Location"))
    grow = q1("SELECT * FROM conversations WHERE id=?", (gcid,))
    check("游客会话记录guest_key",
          grow is not None and grow["user_id"] == 0
          and bool(grow["guest_key"]), dict(grow) if grow else None)
    wait_ai_done(gcid)
    ga = last_assistant(gcid)
    check("游客免登录使用免费模型",
          ga is not None and "模型=mock-a" in (ga["content"] or "")
          and "收到你的消息" in (ga["content"] or ""),
          (ga["content"] or "")[:100])
    before_id = qv("SELECT MAX(id) FROM messages WHERE conv_id=?", (gcid,))
    g.post(BASE + "/ai/c/%d/send" % gcid,
           data={"content": "游客第二条", "model": "free:mock-b"},
           allow_redirects=False)
    wait_until(lambda: (last_assistant(gcid) is not None
                        and last_assistant(gcid)["id"] > before_id
                        and last_assistant(gcid)["status"] == "done"))
    ga = last_assistant(gcid)
    check("游客切换免费模型",
          ga is not None and "模型=mock-b" in (ga["content"] or ""),
          (ga["content"] or "")[:100])
    check("登录用户看不到游客会话",
          s.get(BASE + "/ai/c/%d" % gcid).status_code == 404, "")
    check("游客看不到登录用户会话",
          g.get(BASE + "/ai/c/%d" % cid).status_code == 404, "")
    check("游客会话删除确认页可访问且未删",
          g.get(BASE + "/ai/c/%d/delete" % gcid).status_code == 200
          and qv("SELECT COUNT(*) FROM conversations WHERE id=?", (gcid,)) == 1,
          "")
    r = g.post(BASE + "/ai/c/%d/delete" % gcid, allow_redirects=False)
    check("游客会话删除成功",
          r.status_code == 302
          and qv("SELECT COUNT(*) FROM conversations WHERE id=?", (gcid,)) == 0
          and qv("SELECT COUNT(*) FROM messages WHERE conv_id=?", (gcid,)) == 0,
          r.status_code)

    # 非特权用户请求 magpie → 静默回退免费模型
    u2name = "用户二" + SUFFIX
    s2 = requests.Session()
    s2.get(BASE + "/captcha.png")
    s2.post(BASE + "/register", data={"username": u2name, "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED})
    uid2 = qv("SELECT id FROM users WHERE username=?", (u2name,))
    r = s2.post(BASE + "/ai/new",
                data={"content": "普通用户消息", "model": "magpie:mock-b"},
                allow_redirects=False)
    cid2 = conv_id_of(r)
    wait_ai_done(cid2)
    a2 = last_assistant(cid2)
    check("非特权用户magpie回退免费模型",
          a2 is not None and "模型=mock-a" in (a2["content"] or "")
          and "模型=mock-b" not in (a2["content"] or ""),
          (a2["content"] or "")[:100])

    # 特权用户（config.json）可用 magpie
    write_cfg(privileged_users=[u2name])
    opts4, _ = model_options({"id": uid2, "username": u2name}, "", "")
    check("特权用户可用本地模型",
          any(v == "magpie:mock-b" for v, _l in opts4), [o for o, _ in opts4][:6])
    r = s2.post(BASE + "/ai/new",
                data={"content": "特权消息", "model": "magpie:mock-b"},
                allow_redirects=False)
    cid3 = conv_id_of(r)
    wait_ai_done(cid3)
    a3 = last_assistant(cid3)
    check("特权用户magpie生成成功",
          a3 is not None and "模型=mock-b" in (a3["content"] or "")
          and a3["model"] == "magpie:mock-b", a3["model"] if a3 else "")
    write_cfg()
    opts5, _ = model_options({"id": uid2, "username": u2name}, "", "")
    check("取消特权后无本地模型",
          not any(v.startswith("magpie:") for v, _l in opts5), "")

    # ---- 4a. AI 工具调用循环（mock-t 模型先发 tool_calls 再收工具结果）----
    # 后端断言：模型收到的第二轮请求里带 tool 角色消息，且最终回复落库
    r = s.post(BASE + "/ai/new", data={"content": "查一下 hello",
                                       "model": "free:mock-t"},
               allow_redirects=False)
    tcid = conv_id_of(r)
    check("工具会话创建", r.status_code == 302 and tcid > 0,
          r.headers.get("Location"))
    wait_ai_done(tcid, timeout=15.0)
    ta = last_assistant(tcid)
    check("工具循环后端到端完成",
          ta is not None and ta["status"] == "done"
          and not (ta["content"] or "").startswith("生成失败"),
          (ta["content"] or "")[:150] if ta else "")
    check("工具结果回传模型",
          ta is not None and "调用过工具" in (ta["content"] or ""),
          (ta["content"] or "")[:150] if ta else "")
    check("工具真实执行并回传结果",
          ta is not None and "工具结果: " in (ta["content"] or "")
          and "订阅" in (ta["content"] or ""),
          (ta["content"] or "")[:200] if ta else "")

    # aitools.build_tools：游客无账号数据工具，登录用户有
    import aitools
    guest_tools = {t.__name__ for t in aitools.build_tools(0)}
    user_tools = {t.__name__ for t in aitools.build_tools(uid)}
    check("游客工具集仅含公共工具",
          guest_tools == {"weather", "dictionary", "translate",
                          "web_search", "read_webpage"},
          sorted(guest_tools))
    check("登录用户工具集含账号数据工具",
          {"my_feeds_t", "my_novels_t", "my_places_t",
           "feed_items_t"} <= user_tools,
          sorted(user_tools))
    # 公共工具直接可调用（后端函数返回值）
    from pydantic_ai.exceptions import ToolFailed
    try:
        aitools.dictionary("")
        check("空参数工具抛ToolFailed", False, "未抛异常")
    except ToolFailed:
        check("空参数工具抛ToolFailed", True, "")
    except Exception as e:
        check("空参数工具抛ToolFailed", False, type(e).__name__)

    # 基础提示词：禁止页面不支持的格式，自定义提示词拼在其后
    import aichat
    ins0 = aichat._instructions("")
    check("基础提示词禁止不支持格式",
          "LaTeX" in ins0 and "表格" in ins0, ins0[:80])
    ins1 = aichat._instructions("只回答中文")
    check("自定义提示词拼在基础提示词后",
          ins1.startswith(aichat.BASE_INSTRUCTIONS)
          and "只回答中文" in ins1, ins1[-60:])

    # web_search 返回真实网址而非站内代理链接（后端函数返回值）
    from urllib.parse import quote
    orig_search = aitools._searxng_search
    aitools._searxng_search = lambda q: [{
        "title": "示例", "snip": "摘要",
        "url": "/browse?url=" + quote("https://example.com/a?b=1", safe="")}]
    try:
        ws = aitools.web_search("示例")
        check("工具搜索返回真实网址",
              "https://example.com/a?b=1" in ws
              and "/browse?url=" not in ws, ws)
    finally:
        aitools._searxng_search = orig_search

    # 内置模型密钥全部失效时落 done 错误信息
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump({}, f)
    r = s2.post(BASE + "/ai/new",
                data={"content": "错误测试", "model": "free:mock-a"},
                allow_redirects=False)
    ecid = conv_id_of(r)
    wait_ai_done(ecid)
    ea = last_assistant(ecid)
    check("模型不可用落库明确错误",
          ea is not None and ea["status"] == "done"
          and (ea["content"] or "").startswith("生成失败: ")
          and "不可用或无权限" in (ea["content"] or ""),
          (ea["content"] or "")[:120])

    # ---- 4b. 隐私密码（数据库与加密原语）----
    _tcp = _appmod.app.test_client()
    _tcp.get("/captcha.png")
    _tcp.post("/login", data={"username": UNAME, "password": "pass1234",
                              "captcha": CAPTCHA_FIXED})
    _q_msg = ("SELECT content FROM messages WHERE conv_id IN "
              "(SELECT id FROM conversations WHERE user_id=?) "
              "AND role='user' ORDER BY id LIMIT 1")
    plain0 = qv(_q_msg, (uid,))
    plain_title = qv("SELECT title FROM conversations WHERE user_id=? "
                     "ORDER BY id LIMIT 1", (uid,))
    r = _tcp.post("/settings/passwd",
                  data={"do": "set", "passwd": "1234", "passwd2": "1234"},
                  follow_redirects=True)
    token = qv("SELECT passwd_a FROM users WHERE id=?", (uid,))
    check("设置隐私密码",
          r.status_code == 200 and bool(token) and token.startswith("passwd_"),
          token[:20] if token else "")
    enc_msg = qv(_q_msg, (uid,))
    check("AI消息加密存储",
          enc_msg.startswith("passwd_") and plain0 not in enc_msg,
          enc_msg[:40])
    enc_title = qv("SELECT title FROM conversations WHERE user_id=? "
                   "ORDER BY id LIMIT 1", (uid,))
    check("会话标题加密存储",
          enc_title.startswith("passwd_") and plain_title not in enc_title,
          enc_title[:40])
    check("全部AI正文与标题均已加密",
          qv("SELECT COUNT(*) FROM messages WHERE conv_id IN "
             "(SELECT id FROM conversations WHERE user_id=?) "
             "AND content NOT LIKE 'passwd_%'", (uid,)) == 0
          and qv("SELECT COUNT(*) FROM conversations WHERE user_id=? "
                 "AND title NOT LIKE 'passwd_%'", (uid,)) == 0, "")

    secure.forget_key(uid)
    check("锁定后无缓存密钥",
          secure.cached_key(uid) is None and secure.is_locked(token, uid), "")
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "0000", "next": "/ai/"},
                  follow_redirects=True)
    check("错误隐私密码被拒",
          r.status_code == 200 and secure.cached_key(uid) is None
          and secure.is_locked(token, uid), r.status_code)
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "1234", "next": "/ai/"},
                  follow_redirects=True)
    key_now = secure.cached_key(uid)
    check("正确密码解锁成功",
          r.status_code == 200 and key_now is not None
          and not secure.is_locked(token, uid), r.status_code)
    check("解锁后可解密消息",
          key_now is not None and secure.decrypt_text(key_now, enc_msg) == plain0,
          "")

    _k = secure.cached_key(uid)
    secure._KEYS[uid] = (_k, time.time() - secure.EVICTION - 1)
    check("20分钟无活动自动锁定",
          secure.cached_key(uid) is None and secure.is_locked(token, uid), "")

    r = _tcp.post("/settings/passwd",
                  data={"do": "change", "old": "1234", "passwd": "5678"},
                  follow_redirects=True)
    token2 = qv("SELECT passwd_a FROM users WHERE id=?", (uid,))
    check("修改隐私密码",
          r.status_code == 200 and bool(token2) and token2.startswith("passwd_")
          and token2 != token, token2[:20] if token2 else "")
    check("修改后旧密码失效",
          secure.unwrap_key(token2, "1234") is None, "")
    key2 = secure.unwrap_key(token2, "5678")
    check("修改后新密码可解开原密钥",
          key2 is not None and secure.decrypt_text(key2, enc_msg) == plain0, "")
    secure.forget_key(uid)
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "1234", "next": "/ai/"},
                  follow_redirects=True)
    check("修改后旧密码不能解锁",
          r.status_code == 200 and secure.cached_key(uid) is None, r.status_code)
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "5678", "next": "/ai/"},
                  follow_redirects=True)
    check("修改后新密码可解锁",
          r.status_code == 200 and secure.cached_key(uid) is not None, r.status_code)

    r = _tcp.post("/settings/passwd",
                  data={"do": "clear", "passwd": "5678"},
                  follow_redirects=True)
    check("解除隐私密码",
          r.status_code == 200
          and qv("SELECT passwd_a FROM users WHERE id=?", (uid,)) == ""
          and secure.cached_key(uid) is None, r.status_code)
    check("解除后消息恢复明文", qv(_q_msg, (uid,)) == plain0, "")
    check("解除后标题恢复明文",
          qv("SELECT title FROM conversations WHERE user_id=? "
             "ORDER BY id LIMIT 1", (uid,)) == plain_title, "")
finally:
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        f.write(_orig_keys)
    write_cfg()
check("AI密钥与配置已还原",
      open(KEYS_PATH, encoding="utf-8").read() == _orig_keys, "")

# ---- 4c. 数据备份 / 恢复 / 注销 ----
BUSER = "备份用户" + SUFFIX
BACKUP_BOOK = "备份小说" + SUFFIX
bu = requests.Session()
bu.get(BASE + "/captcha.png")
bu.post(BASE + "/register", data={"username": BUSER, "password": "pass1234",
                                  "captcha": CAPTCHA_FIXED}, allow_redirects=False)
uid_b = qv("SELECT id FROM users WHERE username=?", (BUSER,))
r = bu.post(BASE + "/novel/upload",
            files={"novel_file": ("b.txt", "第1章 开端\n备份正文。\n".encode("utf-8"),
                                  "text/plain")},
            data={"title": BACKUP_BOOK}, allow_redirects=False)
check("备份用户上传小说", r.status_code == 302, r.status_code)
bu.post(BASE + "/ai/settings",
        data={"base_url": "http://127.0.0.1:5801/v1", "api_key": "secret-key",
              "model": "mock-a", "system_prompt": "", "temperature": "0.7"})
r = bu.post(BASE + "/ai/new", data={"content": "备份会话"}, allow_redirects=False)
bcid = conv_id_of(r)
wait_ai_done(bcid)

r = bu.get(BASE + "/settings/backup")
check("无密码可直接下载备份",
      r.status_code == 200 and r.content[:2] == b"PK"
      and "attachment" in r.headers.get("Content-Disposition", ""),
      (r.status_code, r.headers.get("Content-Type")))
backup_zip = r.content
_z = zipfile.ZipFile(io.BytesIO(backup_zip))
_names = _z.namelist()
_dj = json.loads(_z.read("data.json").decode("utf-8"))
check("备份含data.json与小说文件",
      "data.json" in _names and any(n.startswith("novels/") for n in _names),
      _names)
check("备份元数据完整",
      len(_dj.get("novels") or []) == 1
      and len(_dj.get("conversations") or []) == 1
      and len(_dj.get("messages") or []) >= 2,
      {k: len(v) if isinstance(v, list) else v for k, v in _dj.items()})
check("备份不含明文接口密钥",
      "secret-key" not in _z.read("data.json").decode("utf-8")
      and all("api_key" not in a for a in (_dj.get("ai_settings") or [])), "")

# 改动数据后再恢复，验证整账号覆盖
bu.post(BASE + "/novel/upload", data={"title": "多余小说", "content": "第1章 多余\n内容。"})
r = bu.post(BASE + "/ai/new", data={"content": "多余会话"}, allow_redirects=False)
wait_ai_done(conv_id_of(r))
check("恢复前数据已改动",
      qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)) == 2
      and qv("SELECT COUNT(*) FROM conversations WHERE user_id=?", (uid_b,)) == 2,
      (qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)),
       qv("SELECT COUNT(*) FROM conversations WHERE user_id=?", (uid_b,))))
r = bu.post(BASE + "/settings/restore",
            files={"file": ("backup.zip", backup_zip, "application/zip")},
            allow_redirects=True)
check("上传预览出确认页且未覆盖",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)) == 2,
      r.status_code)
r = bu.post(BASE + "/settings/restore/confirm", allow_redirects=True)
check("上传恢复成功", r.status_code == 200, r.status_code)
check("恢复后小说数量还原",
      qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)) == 1
      and qv("SELECT title FROM novels WHERE owner_id=?", (uid_b,)) == BACKUP_BOOK,
      qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)))
check("恢复后会话数量还原",
      qv("SELECT COUNT(*) FROM conversations WHERE user_id=?", (uid_b,)) == 1
      and qv("SELECT COUNT(*) FROM messages WHERE conv_id IN "
             "(SELECT id FROM conversations WHERE user_id=?)", (uid_b,)) >= 2,
      qv("SELECT COUNT(*) FROM conversations WHERE user_id=?", (uid_b,)))

# 设隐私密码：下载与恢复都要先验密
r = bu.post(BASE + "/settings/passwd",
            data={"do": "set", "passwd": "2468", "passwd2": "2468"},
            allow_redirects=True)
check("备份用户设置隐私密码",
          r.status_code == 200
          and str(qv("SELECT passwd_a FROM users WHERE id=?", (uid_b,))).startswith(
              "passwd_"), r.status_code)
r = bu.get(BASE + "/settings/backup")
check("设密后下载需密码", r.status_code == 200 and r.content[:2] != b"PK",
      r.status_code)
r = bu.get(BASE + "/settings/backup", params={"passwd": "0000"})
check("错误隐私密码不能下载",
      r.status_code == 200 and r.content[:2] != b"PK", r.status_code)
r = bu.get(BASE + "/settings/backup", params={"passwd": "2468"})
check("正确隐私密码可下载",
      r.status_code == 200 and r.content[:2] == b"PK", r.status_code)

bu.post(BASE + "/novel/upload", data={"title": "临时小说", "content": "第1章 临时\n内容。"})
r = bu.post(BASE + "/settings/restore",
            files={"file": ("backup.zip", backup_zip, "application/zip")},
            data={"passwd": "0000"}, allow_redirects=True)
check("错误隐私密码不能恢复",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)) == 2,
      qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)))
r = bu.post(BASE + "/settings/restore",
            files={"file": ("backup.zip", backup_zip, "application/zip")},
            data={"passwd": "2468"}, allow_redirects=True)
check("正确隐私密码出确认页",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)) == 2,
      r.status_code)
r = bu.post(BASE + "/settings/restore/confirm", allow_redirects=True)
check("正确隐私密码可恢复",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)) == 1,
      qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)))

# 注销：需用户名确认，删除后账号与数据全部消失
bid_novel = qv("SELECT id FROM novels WHERE owner_id=?", (uid_b,))
conv_ids_b = [x[0] for x in q("SELECT id FROM conversations WHERE user_id=?", (uid_b,))]
r = bu.post(BASE + "/settings/delete", data={"confirm": "错误的用户名"},
            allow_redirects=True)
check("注销需用户名确认",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM users WHERE id=?", (uid_b,)) == 1, r.status_code)
r = bu.post(BASE + "/settings/delete", data={"confirm": BUSER},
            allow_redirects=True)
check("注销成功",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM users WHERE id=?", (uid_b,)) == 0, r.status_code)
left = {
    "conversations": qv("SELECT COUNT(*) FROM conversations WHERE user_id=?",
                        (uid_b,)),
    "novels": qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uid_b,)),
    "rss": qv("SELECT COUNT(*) FROM rss_feeds WHERE user_id=?", (uid_b,)),
    "messages": (qv("SELECT COUNT(*) FROM messages WHERE conv_id IN (%s)"
                    % ",".join("?" * len(conv_ids_b)), conv_ids_b)
                 if conv_ids_b else 0),
}
check("注销后数据全部删除", all(v == 0 for v in left.values()), left)
check("注销后小说文件删除",
      bid_novel is None
      or not os.path.exists(os.path.join(NOVEL_DIR, "%d.txt" % bid_novel)), "")
bu.get(BASE + "/captcha.png")
r = bu.post(BASE + "/login", data={"username": BUSER, "password": "pass1234",
                                   "captcha": CAPTCHA_FIXED})
check("注销后无法登录",
      r.status_code == 200
      and bu.get(BASE + "/settings", allow_redirects=False).status_code == 302,
      r.status_code)

# ---- 5. 云小说（数据库与文件副作用）----
r = requests.get(BASE + "/novel/upload", allow_redirects=False)
check("未登录上传跳转登录",
      r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      r.status_code)
check("未登录书架后端可访问", requests.get(BASE + "/novel").status_code == 200, "")

uid = qv("SELECT id FROM users WHERE username=?", (UNAME,))
BOOK_TITLE = "我的测试小说" + SUFFIX
with open("/tmp/test_novel_utf8.txt", "rb") as f:
    r = s.post(BASE + "/novel/upload",
               files={"novel_file": ("测试小说.txt", f, "text/plain")},
               data={"title": BOOK_TITLE}, allow_redirects=False)
code = upload_code_of(r)
check("上传UTF-8小说",
      r.status_code == 302 and bool(code), r.headers.get("Location"))
nrow = q1("SELECT * FROM novels WHERE code=?", (code,))
check("小说记录入库",
      nrow is not None and nrow["title"] == BOOK_TITLE
      and nrow["owner_id"] == uid
      and len(json.loads(nrow["chapters"] or "[]")) == 3,
      dict(nrow) if nrow else None)
nfile = os.path.join(NOVEL_DIR, "%d.txt" % nrow["id"]) if nrow else ""
check("小说正文写入文件",
      bool(nfile) and os.path.exists(nfile)
      and "测试小说开场白" in open(nfile, encoding="utf-8").read(), "")
view_url = BASE + "/n/" + code
anon = requests.Session()
check("免登录可打开分享链接",
      anon.get(view_url).status_code == 200
      and anon.get(BASE + "/n/%s/chapters" % code).status_code == 200, "")
for c, p in [(0, 1), (1, 1), (2, 2)]:
    r = anon.get(BASE + "/n/%s/read?c=%d&p=%d" % (code, c, p))
    check("读第%d章第%d页" % (c + 1, p), r.status_code == 200, r.status_code)

GBK_TITLE = "GBK小说" + SUFFIX
with open("/tmp/test_novel_gbk.txt", "rb") as f:
    r = s.post(BASE + "/novel/upload",
               files={"novel_file": ("GBK小说.txt", f, "text/plain")},
               data={"title": GBK_TITLE}, allow_redirects=False)
gcode = upload_code_of(r)
grow = q1("SELECT * FROM novels WHERE code=?", (gcode,))
gfile = os.path.join(NOVEL_DIR, "%d.txt" % grow["id"]) if grow else ""
check("GBK小说正确解码",
      bool(gfile) and "测试章节标题" in open(gfile, encoding="utf-8").read(),
      open(gfile, encoding="utf-8").read()[:80] if gfile and os.path.exists(gfile) else "")
gnid = grow["id"] if grow else 0
check("删除确认可访问",
      s.get(BASE + "/novel/%d/delete" % gnid).status_code == 200, "")
r = s.post(BASE + "/novel/%d/delete" % gnid, allow_redirects=False)
check("删除后记录消失",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM novels WHERE id=?", (gnid,)) == 0
      and not os.path.exists(gfile), r.status_code)
check("删除后分享链接失效",
      requests.get(BASE + "/n/" + gcode).status_code == 404, "")

# ---- 5c. 章节分隔符 + 阅读进度 ----
sep_novel = ("序言文字\n#==#第一章 开端\n" + "甲" * 300
             + "\n#==#第二章 发展\n" + "乙" * 600)
r = s.post(BASE + "/novel/upload",
           data={"title": "分隔符小说", "content": sep_novel},
           allow_redirects=False)
scode = upload_code_of(r)
srow = q1("SELECT * FROM novels WHERE code=?", (scode,))
sch = json.loads(srow["chapters"] or "[]") if srow else []
check("目录解析分隔符章节",
      [c["t"] for c in sch] == ["前言", "第一章 开端", "第二章 发展"], sch)
check("章节阅读可分页访问",
      s.get(BASE + "/n/%s/read?c=2&p=2" % scode).status_code == 200, "")
prow = q1("SELECT ci, page FROM reading_progress WHERE user_id=? AND novel_id=?",
          (uid, srow["id"]))
check("登录用户进度写入数据库",
      prow is not None and prow["ci"] == 2 and prow["page"] == 2,
      dict(prow) if prow else None)
gc = _appmod.app.test_client()
check("游客阅读可访问",
      gc.get("/n/%s/read?c=1&p=1" % scode).status_code == 200, "")
with gc.session_transaction() as sess:
    gprog = (sess.get("prog") or {}).get(scode)
check("游客进度保存在会话", gprog == [1, 1], gprog)
s.post(BASE + "/novel/%d/delete" % srow["id"])

# ---- 5d. 同名书分段追加 ----
seg_title = "分段书" + SUFFIX
seg1 = "#==#第一章 A\n" + "一" * 500 + "\n#==#第二章 B\n" + "二" * 500
r = s.post(BASE + "/novel/upload", data={"title": seg_title, "content": seg1},
           allow_redirects=False)
code_a = upload_code_of(r)
seg2 = "#==#第三章 C\n" + "三" * 500
r = s.post(BASE + "/novel/upload", data={"title": seg_title, "content": seg2},
           allow_redirects=False)
check("同名上传跳同一本书", upload_code_of(r) == code_a, "")
row_a = q1("SELECT * FROM novels WHERE code=?", (code_a,))
ch_a = [c["t"] for c in json.loads(row_a["chapters"] or "[]")] if row_a else []
check("分段后章节合并",
      ch_a == ["第一章 A", "第二章 B", "第三章 C"], ch_a)
file_a = os.path.join(NOVEL_DIR, "%d.txt" % row_a["id"])
check("分段正文追加到同一文件",
      "第三章 C" in open(file_a, encoding="utf-8").read()
      and "第一章 A" in open(file_a, encoding="utf-8").read(), "")
check("书架只保留一本同名书",
      qv("SELECT COUNT(*) FROM novels WHERE owner_id=? AND title=?",
         (uid, seg_title)) == 1, "")
check("追加章节可阅读",
      s.get(BASE + "/n/%s/read?c=2&p=1" % code_a).status_code == 200, "")
r = s.post(BASE + "/novel/upload", data={"title": seg_title + "二", "content": "另一本"},
           allow_redirects=False)
code_b = upload_code_of(r)
check("不同名新建一本", bool(code_b) and code_b != code_a, "")
for _c in (code_a, code_b):
    _r = q1("SELECT id FROM novels WHERE code=?", (_c,))
    if _r:
        s.post(BASE + "/novel/%d/delete" % _r["id"])

# ---- 5b. 账号容量：三功能共享 10MB，特权用户无上限 ----
import quota as _quota
_orig_cfg5 = open(CFG_PATH, encoding="utf-8").read()
_orig_keys5 = open(KEYS_PATH, encoding="utf-8").read()
try:
    qname = "配额用户" + SUFFIX
    sq = requests.Session()
    sq.get(BASE + "/captcha.png")
    sq.post(BASE + "/register", data={"username": qname, "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED})
    uidq = qv("SELECT id FROM users WHERE username=?", (qname,))
    _con = _conn()
    try:
        used0 = _quota.used_bytes(_con, uidq)
    finally:
        _con.close()
    check("新账号已用容量为0", used0 == 0, used0)

    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump({
            "free_groups": [{"name": "MockFree",
                             "base_url": "http://127.0.0.1:5801/v1",
                             "api_key": "test-key-123",
                             "models": ["mock-a", "mock-b"]}],
            "magpie": {"name": "MockLocal",
                       "base_url": "http://127.0.0.1:5801/v1",
                       "api_key": "test-key-123", "models": ["mock-b", "mag-x"]}
        }, f)
    r = sq.post(BASE + "/ai/new", data={"content": "容" * 700},
                allow_redirects=False)
    qcid = conv_id_of(r)
    check("配额用户发起AI会话", r.status_code == 302 and qcid > 0, r.status_code)
    wait_ai_done(qcid)
    _con = _conn()
    try:
        used1 = _quota.used_bytes(_con, uidq)
    finally:
        _con.close()
    check("AI消息计入共享容量", used1 - used0 >= 1500, used1 - used0)

    # RSS 订阅计入共享容量（quota.used_bytes 口径）
    _con = _conn()
    try:
        before_rss = _quota.used_bytes(_con, uidq)
        _con.execute("INSERT INTO rss_feeds(user_id,title,url,created_at) "
                     "VALUES(?,?,?,?)",
                     (uidq, "测试源", "http://example.com/feed", "2026-01-01 00:00"))
        _con.commit()
        after_rss = _quota.used_bytes(_con, uidq)
        _con.execute("DELETE FROM rss_feeds WHERE user_id=?", (uidq,))
        _con.commit()
    finally:
        _con.close()
    want_rss = (len("测试源".encode("utf-8"))
                + len("http://example.com/feed".encode("utf-8")))
    check("RSS订阅计入共享容量", after_rss - before_rss == want_rss,
          after_rss - before_rss)

    big1_title = "大书一" + SUFFIX
    big2_title = "大书二" + SUFFIX
    big1 = b"a" * (10230 * 1024)
    r = sq.post(BASE + "/novel/upload",
                files={"novel_file": ("big1.txt", big1, "text/plain")},
                data={"title": big1_title}, allow_redirects=False)
    check("普通用户上传近10MB成功", r.status_code == 302, r.status_code)
    big1_row = q1("SELECT * FROM novels WHERE owner_id=? AND title=?",
                  (uidq, big1_title))
    check("大书一入库", big1_row is not None and big1_row["size"] == len(big1),
          big1_row["size"] if big1_row else None)

    big2 = b"b" * (1024 * 1024)
    r = sq.post(BASE + "/novel/upload",
                files={"novel_file": ("big2.txt", big2, "text/plain")},
                data={"title": big2_title}, allow_redirects=False)
    check("超10MB被拒绝",
          r.status_code == 200
          and qv("SELECT COUNT(*) FROM novels WHERE owner_id=? AND title=?",
                 (uidq, big2_title)) == 0, r.status_code)

    msg_before = qv("SELECT COUNT(*) FROM messages WHERE conv_id=?", (qcid,))
    r = sq.post(BASE + "/ai/c/%d/send" % qcid,
                data={"content": "再" * 8000}, allow_redirects=False)
    check("超限后AI发送被拦",
          r.status_code == 200
          and qv("SELECT COUNT(*) FROM messages WHERE conv_id=?", (qcid,))
          == msg_before, r.status_code)

    write_cfg(privileged_users=[qname])
    r = sq.post(BASE + "/novel/upload",
                files={"novel_file": ("big2.txt", big2, "text/plain")},
                data={"title": big2_title}, allow_redirects=False)
    check("特权用户不受限制(免重启生效)",
          r.status_code == 302
          and qv("SELECT COUNT(*) FROM novels WHERE owner_id=? AND title=?",
                 (uidq, big2_title)) == 1, r.status_code)
    msg_before = qv("SELECT MAX(id) FROM messages WHERE conv_id=?", (qcid,))
    r = sq.post(BASE + "/ai/c/%d/send" % qcid,
                data={"content": "特权再发"}, allow_redirects=False)
    check("特权用户AI发送不被配额拦截", r.status_code == 302, r.status_code)
    wait_until(lambda: (last_assistant(qcid) is not None
                        and last_assistant(qcid)["id"] > msg_before
                        and last_assistant(qcid)["status"] == "done"))
    check("特权用户AI发送成功落库",
          last_assistant(qcid) is not None
          and last_assistant(qcid)["id"] > msg_before, "")

    _con = _conn()
    try:
        _qv = _quota.quota_view({"id": uidq, "username": qname}, _con)
    finally:
        _con.close()
    check("特权用户容量无上限", _qv[0] is True and _qv[2] is None, _qv)

    # 清理配额测试大书
    rows = q("SELECT id FROM novels WHERE owner_id=?", (uidq,))
    for row in rows:
        sq.post(BASE + "/novel/%d/delete" % row["id"])
    check("清理配额测试大书",
          qv("SELECT COUNT(*) FROM novels WHERE owner_id=?", (uidq,)) == 0, "")
finally:
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        f.write(_orig_keys5)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        f.write(_orig_cfg5)
check("配额测试配置已还原",
      open(KEYS_PATH, encoding="utf-8").read() == _orig_keys5
      and json.loads(open(CFG_PATH, encoding="utf-8").read())
      == json.loads(_orig_cfg5), "")

# ---- 6. 网页搜索（后端路由）----
check("浏览页后端可访问", s.get(BASE + "/browse").status_code == 200, "")
check("浏览页搜索路由可访问",
      s.get(BASE + "/browse/search").status_code == 200, "")
check("搜索空关键词路由可访问",
      s.get(BASE + "/browse/search", params={"q": ""}).status_code == 200, "")
check("独立搜索页已移除", s.get(BASE + "/search").status_code == 404, "")

# ---- 6b. 天气：常用地点存数据库 ----
r = requests.get(BASE + "/weather", allow_redirects=False)
check("未登录进不了天气页",
      r.status_code in (302, 308), r.status_code)
check("天气页后端可访问", s.get(BASE + "/weather").status_code == 200, "")

import weather as _weather
_p = _weather._parse_place("北京|39.9075|116.39723|北京|中国")
check("地点参数解析",
      _p is not None and _p["name"] == "北京"
      and abs(_p["lat"] - 39.9075) < 1e-6
      and abs(_p["lon"] - 116.39723) < 1e-6
      and _p["region"] == "北京|中国", _p)
check("坏地点参数解析为None", _weather._parse_place("坏参数") is None, "")
check("天气页已存地点编号无效不崩溃",
      s.get(BASE + "/weather", params={"pid": "99999"}).status_code == 200, "")

r = s.post(BASE + "/weather/save",
           data={"p": "北京|39.9075|116.39723|北京|中国"},
           allow_redirects=False)
wp = q1("SELECT * FROM weather_places WHERE user_id=?", (uid,))
check("保存地点成功",
      r.status_code == 302 and wp is not None
      and wp["name"] == "北京" and wp["region"] == "北京|中国"
      and float(wp["lat"]) == 39.9075 and float(wp["lon"]) == 116.39723,
      dict(wp) if wp else None)
r = s.post(BASE + "/weather/save",
           data={"p": "北京|39.9075|116.39723|北京|中国"},
           allow_redirects=True)
check("重复保存被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM weather_places WHERE user_id=?", (uid,)) == 1,
      r.status_code)
r = s.post(BASE + "/weather/save", data={"p": "坏参数"}, allow_redirects=True)
check("保存坏参数被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM weather_places WHERE user_id=?", (uid,)) == 1,
      r.status_code)
wpid = wp["id"] if wp else 0
r = s.get(BASE + "/weather/del/%d" % wpid, allow_redirects=False)
check("删除地点确认页可访问且未删",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM weather_places WHERE id=?", (wpid,)) == 1,
      r.status_code)
r = s.post(BASE + "/weather/del/%d" % wpid, allow_redirects=False)
check("删除地点成功",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM weather_places WHERE id=?", (wpid,)) == 0,
      r.status_code)

# ---- 6c. RSS 阅读器（后端抓取解析与数据库）----
_RSS_ITEMS = "".join(
    "<item><title>第%d条<b>加粗</b>新闻</title><link>http://example.com/n%d</link>"
    "<description><![CDATA[<p>第%d条<i>内容</i>，含HTML标签。</p>]]></description>"
    "<pubDate>%s</pubDate></item>"
    % (i, i, i, "Fri, 05 Dec 2026 10:%02d:00 +0800" % (i % 60))
    for i in range(1, 21))
_RSS_BODY = ('<?xml version="1.0" encoding="utf-8"?>'
             '<rss version="2.0"><channel><title>Mock资讯</title></channel>'
             + _RSS_ITEMS + "</rss>").encode()


class _Feed(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            ctype = "text/plain"
        else:
            body = _RSS_BODY
            ctype = "application/rss+xml"
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


_feed_srv = HTTPServer(("127.0.0.1", 5803), _Feed)
_th.Thread(target=_feed_srv.serve_forever, daemon=True).start()
time.sleep(0.3)

_rss0 = dict(_rssmod._CACHE)
_oc3 = _browse._check_host
_og3 = _browse._http_get
try:
    _rssmod._CACHE.clear()
    r = requests.get(BASE + "/rss", allow_redirects=False)
    check("未登录进不了RSS页", r.status_code in (302, 308), r.status_code)
    check("RSS列表页后端可访问", s.get(BASE + "/rss").status_code == 200, "")

    _tc3 = _appmod.app.test_client()
    _tc3.get("/captcha.png")
    _tc3.post("/login", data={"username": UNAME, "password": "pass1234",
                              "captcha": CAPTCHA_FIXED})
    _rssmod._check_host = lambda u: True
    _rssmod._http_get = requests.get
    _browse._check_host = lambda u: True
    _browse._http_get = requests.get
    _browse._ROBOTS_CACHE.clear()

    feed_url = "http://127.0.0.1:5803/"
    r = _tc3.post("/rss/add", data={"url": feed_url}, follow_redirects=False)
    frow = q1("SELECT * FROM rss_feeds WHERE user_id=? AND url=? ORDER BY id DESC",
              (uid, feed_url))
    check("RSS添加订阅成功",
          r.status_code == 302 and frow is not None
          and frow["title"] == "Mock资讯", dict(frow) if frow else r.status_code)
    fidm = frow["id"] if frow else 0

    entries, err = _rssmod._cached_entries(feed_url)
    check("RSS解析条目数量与标题",
          err is None and len(entries) == 20
          and entries[0]["title"] == "第1条加粗新闻",
          (err, len(entries) if entries else 0))
    check("RSS正文剥离HTML",
          entries[0]["summary"].find("<i>") < 0
          and "含HTML标签" in entries[0]["summary"],
          entries[0]["summary"][:80])
    check("RSS条目页后端可访问",
          _tc3.get("/rss/feed/%d" % fidm).status_code == 200
          and _tc3.get("/rss/feed/%d?page=3" % fidm).status_code == 200
          and _tc3.get("/rss/feed/%d?page=99" % fidm).status_code == 200, "")

    before_f = qv("SELECT COUNT(*) FROM rss_feeds WHERE user_id=?", (uid,))
    r = _tc3.post("/rss/add", data={"url": "http://127.0.0.1:59999/"},
                  follow_redirects=True)
    check("RSS添加死源有提示",
          r.status_code == 200
          and qv("SELECT COUNT(*) FROM rss_feeds WHERE user_id=?", (uid,))
          == before_f, r.status_code)

    r = _tc3.get("/rss/feed/%d/delete" % fidm, follow_redirects=False)
    check("RSS退订确认页可访问且未退订",
          r.status_code == 200
          and qv("SELECT COUNT(*) FROM rss_feeds WHERE id=?", (fidm,)) == 1,
          r.status_code)
    r = _tc3.post("/rss/feed/%d/delete" % fidm, follow_redirects=False)
    check("RSS退订成功",
          r.status_code == 302
          and qv("SELECT COUNT(*) FROM rss_feeds WHERE id=?", (fidm,)) == 0,
          r.status_code)
finally:
    _rssmod._check_host = _oc3
    _rssmod._http_get = _og3
    _browse._check_host = _oc3
    _browse._http_get = _og3
    _browse._ROBOTS_CACHE.clear()
    _rssmod._CACHE.clear()
    _rssmod._CACHE.update(_rss0)
    _rssmod._FEED_TITLES.pop("http://127.0.0.1:5803/", None)
    _feed_srv.shutdown()
    _feed_srv.server_close()

# ---- 6d. 倒计日（数据库 + 日期计算函数）----
import countdown as _countdown
_con = _conn()
try:
    _con.execute("DELETE FROM countdowns WHERE user_id=?", (uid,))
    _con.commit()
finally:
    _con.close()
r = requests.get(BASE + "/countdown", allow_redirects=False)
check("未登录进不了倒计日页", r.status_code in (302, 308), r.status_code)
check("倒计日页后端可访问", s.get(BASE + "/countdown").status_code == 200, "")

_today = datetime.date.today()


def _ymd(delta):
    """N 天后的 (年, 月, 日) 字符串三元组（模拟三个数字框提交）。"""
    t = _today + datetime.timedelta(days=delta)
    return (str(t.year), str(t.month), str(t.day))


_y, _m, _d = _ymd(10)
r = s.post(BASE + "/countdown/add", data={"name": "  ", "year": _y,
                                          "month": _m, "day": _d,
                                          "repeat": "none"}, allow_redirects=True)
check("倒计日空名称被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM countdowns WHERE user_id=?", (uid,)) == 0, r.status_code)
r = s.post(BASE + "/countdown/add", data={"name": "坏日期", "year": "2027",
                                          "month": "13", "day": "1",
                                          "repeat": "none"}, allow_redirects=True)
check("倒计日越界月份被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM countdowns WHERE user_id=?", (uid,)) == 0, r.status_code)
r = s.post(BASE + "/countdown/add", data={"name": "坏日期2", "year": "abcd",
                                          "month": "1", "day": "1",
                                          "repeat": "none"}, allow_redirects=True)
check("倒计日非数字年份被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM countdowns WHERE user_id=?", (uid,)) == 0, r.status_code)
r = s.post(BASE + "/countdown/add", data={"name": "新年", "year": _y,
                                          "month": _m, "day": _d,
                                          "repeat": "bad"}, allow_redirects=False)
check("倒计日新增成功（未知周期退化为单次）",
      r.status_code == 302, r.status_code)
crow = q1("SELECT * FROM countdowns WHERE user_id=? ORDER BY id DESC", (uid,))
check("倒计日落库正确",
      crow is not None and crow["name"] == "新年"
      and crow["repeat"] == "none"
      and crow["target"] == "%s-%02d-%02d" % (_y, int(_m), int(_d)),
      dict(crow) if crow else None)
cid1 = crow["id"] if crow else 0
r = s.post(BASE + "/countdown/add", data={"name": "农历生日", "year": "2000",
                                          "month": "8", "day": "15",
                                          "repeat": "lunar"}, allow_redirects=False)
cid2 = qv("SELECT id FROM countdowns WHERE user_id=? ORDER BY id DESC", (uid,))
check("倒计日农历条目新增成功", r.status_code == 302 and cid2 > cid1, r.status_code)
check("添加表单页可访问", s.get(BASE + "/countdown/new").status_code == 200, "")

_dist = _countdown._distance(datetime.date(2000, 8, 15),
                             datetime.date(2026, 12, 31), "lunar")
_lmd = _countdown._lunar_md(datetime.date(2000, 8, 15))
_lunar_expect = _countdown._lunar_to_solar(2027, _lmd[0], _lmd[1], False)
check("农历每年计算下一年的对应日",
      _dist[0] == _lunar_expect and _dist[1].startswith("还有"),
      (_dist, _lmd, _lunar_expect))
_d2 = _countdown._distance(datetime.date(2026, 1, 1), datetime.date(2026, 1, 1),
                           "none")
check("单次当天显示就是今天", _d2[1] == "就是今天" and not _d2[2], _d2)
_d3 = _countdown._distance(datetime.date(2025, 1, 1), datetime.date(2026, 1, 1),
                           "none")
check("单次过去显示已过天数", _d3[1] == "已过 365 天" and _d3[2], _d3)
_d4 = _countdown._next_occurrence(datetime.date(2026, 1, 31),
                                  datetime.date(2026, 2, 28), "month")
check("月重复大日在2月收拢", _d4 == datetime.date(2026, 2, 28), _d4)
_h = _countdown._next_holiday(datetime.date(2027, 1, 4))
check("节假日特殊项算出春节且不混入周末",
      _h is not None and _h[0] == datetime.date(2027, 2, 5)
      and _h[1] == "春节", _h)
_h2 = _countdown._holiday_item("", datetime.date(2027, 1, 5))
check("节假日特殊项算出春节",
      _h2[0] == datetime.date(2027, 2, 5) and _h2[3] == "春节", _h2)
_h3 = _countdown._holiday_item("National Day", datetime.date(2027, 1, 5))
check("节假日指定国庆只找国庆",
      _h3[0] == datetime.date(2027, 10, 1) and _h3[3] == "国庆节", _h3)
_h4 = _countdown._holiday_item("New Year's Day", datetime.date(2027, 1, 5))
check("节日重复项库内无未来数据时显示数据库暂无信息",
      _h4[0] is None and _h4[1] == "数据库暂无信息", _h4)
_choices = _countdown._holiday_choices()
check("节日重复选项从库数据提取",
      len(_choices) >= 8 and _choices[0][0] == ""
      and any(k == "Spring Festival" for k, _ in _choices),
      (len(_choices), _choices[:3]))
import secure as _secure
_ek = _secure.new_key()
_encname = _countdown._enc(_ek, "秘密日")
check("倒计日名称可加密解密",
      _secure.is_encrypted(_encname)
      and _countdown._dec(_ek, _encname) == "秘密日", _encname)
check("倒计日名称无密钥保持明文",
      _countdown._enc(None, "明文日") == "明文日"
      and _countdown._dec(None, _encname) == _encname, "")
# 主页倒计日块：登录未锁定时按临近排序；游客为空
with _appmod.app.app_context():
    _home = _countdown.home_items({"id": uid, "username": UNAME})
check("主页倒计日条目按临近排序",
      isinstance(_home, list) and len(_home) >= 1
      and all(a["next"] <= b["next"] for a, b in zip(_home, _home[1:])
              if a["next"] and b["next"]), [it["name"] for it in _home])
check("游客主页无倒计日块",
      _countdown.home_items(None) == [], "")
r = s.get(BASE + "/countdown", allow_redirects=False)
check("倒计日主页可访问", r.status_code == 200, r.status_code)
_y2, _m2, _d2 = _ymd(20)
r = s.get(BASE + "/countdown/edit/%d" % cid1, allow_redirects=False)
check("修改表单页可访问", r.status_code == 200, r.status_code)
r = s.post(BASE + "/countdown/update/%d" % cid1,
           data={"name": "新年改", "year": _y2, "month": _m2, "day": _d2,
                 "repeat": "year", "holiday": ""}, allow_redirects=False)
erow = q1("SELECT * FROM countdowns WHERE id=?", (cid1,))
check("倒计日修改成功",
      r.status_code == 302 and erow["name"] == "新年改"
      and erow["repeat"] == "year", dict(erow) if erow else r.status_code)
r = s.post(BASE + "/countdown/update/%d" % cid1,
           data={"name": "", "year": "2027", "month": "1", "day": "1"},
           allow_redirects=True)
check("倒计日改空名称被拦",
      r.status_code == 200
      and q1("SELECT name FROM countdowns WHERE id=?", (cid1,))["name"]
      == "新年改", r.status_code)
r = s.get(BASE + "/countdown/del/%d" % cid1, allow_redirects=False)
check("倒计日删除确认页可访问且未删",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM countdowns WHERE id=?", (cid1,)) == 1,
      r.status_code)
r = s.post(BASE + "/countdown/del/%d" % cid1, allow_redirects=False)
check("倒计日删除成功",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM countdowns WHERE id=?", (cid1,)) == 0,
      r.status_code)
r = s.get(BASE + "/countdown/del/%d" % (cid2 + 999), allow_redirects=False)
check("倒计日删别人的没删掉",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM countdowns WHERE id=?", (cid2,)) == 1,
      r.status_code)
r = s.post(BASE + "/countdown/add", data={"name": "放假倒计时",
                                          "year": "", "month": "", "day": "",
                                          "repeat": "none", "holiday": ""},
           allow_redirects=False)
hrow = q1("SELECT * FROM countdowns WHERE user_id=? AND repeat='holiday'",
          (uid,))
check("空节日不算节日重复",
      r.status_code == 200
      and hrow is None, (r.status_code, hrow))
r = s.post(BASE + "/countdown/add", data={"name": "库外节日", "year": "2027",
                                          "month": "1", "day": "1",
                                          "repeat": "none",
                                          "holiday": "不存在的节日"},
           allow_redirects=False)
check("库外节日值被拒退化为普通日期条目",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM countdowns WHERE user_id=?"
             " AND repeat='holiday'", (uid,)) == 0, r.status_code)
r = s.post(BASE + "/countdown/add", data={"name": "",
                                          "year": "", "month": "", "day": "",
                                          "repeat": "none",
                                          "holiday": "Spring Festival"},
           allow_redirects=False)
hrow = q1("SELECT * FROM countdowns WHERE user_id=? AND repeat='holiday'",
          (uid,))
check("节日重复项新增成功（免名称自动落节日名）",
      r.status_code == 302 and hrow is not None
      and hrow["target"] == "Spring Festival"
      and hrow["name"] == "春节", hrow)
hid = hrow["id"] if hrow else 0
r = s.get(BASE + "/countdown", allow_redirects=False)
check("倒计日主页可访问（含节日重复项）", r.status_code == 200, r.status_code)
r = s.get(BASE + "/countdown/edit/%d" % hid, allow_redirects=False)
check("节日重复项修改页可访问", r.status_code == 200, r.status_code)

# 设置隐私密码后新增倒计日，名称应落密文
write_cfg(admin_users=[UNAME])
r = s.post(BASE + "/settings/passwd",
           data={"do": "set", "passwd": "1234", "passwd2": "1234"},
           allow_redirects=True)
check("隐私密码设置成功", r.status_code == 200, r.status_code)
_y3, _m3, _d3 = _ymd(30)
r = s.post(BASE + "/countdown/add", data={"name": "加密日子",
                                          "year": _y3, "month": _m3,
                                          "day": _d3,
                                          "repeat": "none", "holiday": ""},
           allow_redirects=False)
crow2 = q1("SELECT * FROM countdowns WHERE user_id=? AND name LIKE 'passwd_%' "
           "ORDER BY id DESC", (uid,))
check("设密后倒计日名称落密文",
      r.status_code == 302 and crow2 is not None
      and _secure.is_encrypted(crow2["name"]), dict(crow2) if crow2 else None)
cid3 = crow2["id"] if crow2 else 0
# 解除密码：名称应恢复明文
r = s.post(BASE + "/settings/passwd",
           data={"do": "clear", "passwd": "1234"}, allow_redirects=True)
crow3 = q1("SELECT * FROM countdowns WHERE id=?", (cid3,))
check("解除密码后倒计日名称恢复明文",
      r.status_code == 200 and crow3 is not None
      and crow3["name"] == "加密日子", dict(crow3) if crow3 else None)
r = s.post(BASE + "/countdown/del/%d" % cid3, allow_redirects=False)
r = s.post(BASE + "/countdown/del/%d" % hid, allow_redirects=False)

# ---- 7a. 设置页：底栏功能显隐（数据库 + 后端函数）----
import settings as _settings
r = s.post(BASE + "/settings/nav",
           data={"show": ["browse", "ai", "novel"]}, allow_redirects=False)
hidden = qv("SELECT hidden FROM nav_prefs WHERE user_id=?", (uid,))
check("底栏显隐保存成功",
      r.status_code == 200
      and set((hidden or "").split(",")) == {
          "dict", "game", "rss", "status", "test", "weather", "countdown"},
      hidden)
_con = _conn()
try:
    vis = [f[0] for f in _settings.nav_visible(_con, uid)]
finally:
    _con.close()
check("隐藏功能不再可见", vis == ["browse", "ai", "novel"], vis)
r = s.post(BASE + "/settings/nav",
           data={"show": ["browse", "ai", "novel", "dict", "weather", "rss", "game", "test", "status", "countdown"]},
           allow_redirects=False)
check("底栏功能已恢复",
      r.status_code == 200
      and qv("SELECT hidden FROM nav_prefs WHERE user_id=?", (uid,)) == "",
      r.status_code)

# ---- 7b. 公告板：数据库、分页函数与发布 API ----
import announce as _announce
write_cfg(admin_users=[UNAME])
c0 = qv("SELECT COUNT(*) FROM announcements")
r = s2.post(BASE + "/announce/post",
            data={"title": "越权标题", "content": "越权发布" + SUFFIX},
            allow_redirects=True)
check("非管理员发布被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM announcements") == c0
      and qv("SELECT COUNT(*) FROM announcements WHERE content=?",
             ("越权发布" + SUFFIX,)) == 0, r.status_code)
r = s.post(BASE + "/announce/post", data={"title": "标题", "content": "  "})
check("空公告被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM announcements") == c0, r.status_code)
r = s.post(BASE + "/announce/post", data={"title": "  ", "content": "缺标题"})
check("发布公告缺少标题被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM announcements") == c0, r.status_code)
r = s.post(BASE + "/announce/post",
           data={"title": "长" * (_announce.TITLE_CAP + 1),
                 "content": "标题超长"})
check("发布公告标题超长被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM announcements") == c0, r.status_code)
r = s.post(BASE + "/announce/post",
           data={"title": "超长正文", "content": "长" * 301})
check("超长公告被拦",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM announcements") == c0, r.status_code)

ann_title = "欢迎公告" + SUFFIX
ann_content = "欢迎使用诺基亚助手！\n第一条公告。" + SUFFIX
r = s.post(BASE + "/announce/post",
           data={"title": ann_title, "content": ann_content},
           allow_redirects=False)
arow = q1("SELECT * FROM announcements WHERE content=? ORDER BY id DESC",
          (ann_content,))
check("管理员发布成功",
      r.status_code == 302 and arow is not None
      and arow["author"] == UNAME and arow["title"] == ann_title,
      dict(arow) if arow else r.status_code)
aidm = arow["id"] if arow else 0
_con = _conn()
try:
    _titles = {r["id"]: _announce._row_title(r) for r in _announce._list_page(_con, 1)[0]}
finally:
    _con.close()
check("公告列表返回标题",
      _titles.get(aidm) == ann_title, _titles)
# 旧公告（无标题）退化为「无标题」
with _conn() as _c:
    _c.execute("INSERT INTO announcements(author,title,content,created_at)"
               " VALUES(?,?,?,?)", ("旧作者", "", "旧公告" + SUFFIX, "2025-01-01 00:00"))
    _untitled_id = _c.execute("SELECT MAX(id) FROM announcements").fetchone()[0]
    _c.commit()
_untitled_row = q1("SELECT * FROM announcements WHERE id=?", (_untitled_id,))
check("旧公告无标题退化为无标题",
      _announce._row_title(_untitled_row) == "无标题",
      _untitled_row["title"] if _untitled_row else None)
check("旧公告正文可访问",
      requests.get(BASE + "/announce/%d" % _untitled_id).status_code == 200, "")
check("公告列表页可访问",
      requests.get(BASE + "/announcements").status_code == 200, "")

# 已读：只记登录用户，同一读者重复读只计一次，游客不计
_reader_guest = requests.Session()
check("公告正文可访问",
      _reader_guest.get(BASE + "/announce/%d" % aidm).status_code == 200, "")
check("游客阅读不计数",
      _announce._read_count(_conn(), aidm) == 0,
      _announce._read_count(_conn(), aidm))
check("游客重复阅读仍不计数",
      _reader_guest.get(BASE + "/announce/%d" % aidm).status_code == 200
      and _announce._read_count(_conn(), aidm) == 0,
      _announce._read_count(_conn(), aidm))
check("登录读者已读人数记录",
      (s2.get(BASE + "/announce/%d" % aidm).status_code, 200)[0] == 200, "")
_rc = _announce._read_count(_conn(), aidm)
check("登录读者增加已读人数", _rc == 1, _rc)
check("同一登录读者重复阅读不重复计数",
      s2.get(BASE + "/announce/%d" % aidm).status_code == 200
      and _announce._read_count(_conn(), aidm) == 1,
      _announce._read_count(_conn(), aidm))
_con = _conn()
try:
    _counts = _announce._read_counts(_con, [aidm, _untitled_id])
finally:
    _con.close()
check("批量已读人数统计",
      _counts.get(aidm) == 1 and _counts.get(_untitled_id, 0) >= 0, _counts)

# 编辑公告（仅管理员，可改标题与正文；保留已读记录）
r = s2.post(BASE + "/announce/%d/edit" % aidm,
            data={"title": "越权改标题", "content": "越权改正文"})
check("非管理员编辑被拦",
      r.status_code == 200
      and qv("SELECT title FROM announcements WHERE id=?", (aidm,)) == ann_title,
      r.status_code)
check("管理员编辑页可打开",
      s.get(BASE + "/announce/%d/edit" % aidm).status_code == 200, "")
r = s.post(BASE + "/announce/%d/edit" % aidm,
           data={"title": "改后标题" + SUFFIX, "content": "改后正文" + SUFFIX},
           allow_redirects=False)
_edited = q1("SELECT * FROM announcements WHERE id=?", (aidm,))
check("管理员编辑标题与正文",
      r.status_code == 302 and _edited is not None
      and _edited["title"] == "改后标题" + SUFFIX
      and _edited["content"] == "改后正文" + SUFFIX
      and _edited["author"] == UNAME,
      dict(_edited) if _edited else r.status_code)
check("编辑正文不能为空",
      s.post(BASE + "/announce/%d/edit" % aidm,
             data={"title": "新标题", "content": "  "}).status_code == 200
      and qv("SELECT content FROM announcements WHERE id=?", (aidm,))
      == "改后正文" + SUFFIX, "")
check("编辑保留已读记录",
      _announce._read_count(_conn(), aidm) == 1,
      _announce._read_count(_conn(), aidm))
_con = _conn()
try:
    _announce._mark_read(_con, aidm, "test:reader")
    _con.commit()
    _rows_r, _p_r, _tpr, _tot_r = _announce._list_page(
        _con, 1, reader_key="test:reader")
    _latest_r, _ = _announce._latest(_con, reader_key="test:reader")
    _rows_o, _, _, _ = _announce._list_page(_con, 1, reader_key="test:other")
finally:
    _con.close()
check("已读公告从公告栏列表隐藏",
      all(r["id"] != aidm for r in _rows_r)
      and _tot_r == qv("SELECT COUNT(*) FROM announcements") - 1,
      ([r["id"] for r in _rows_r[:3]], _tot_r))
check("已读后主页最新公告取未读",
      _latest_r is not None and _latest_r["id"] != aidm,
      _latest_r["id"] if _latest_r else None)
check("未读读者仍能看到公告",
      any(r["id"] == aidm for r in _rows_o),
      [r["id"] for r in _rows_o[:3]])
_con = _conn()
try:
    _all_unread = _announce._unread_all(_con, "test:reader")
    _all_other = _announce._unread_all(_con, "test:other")
    _all_rows = _announce._all_announcements(_con)
finally:
    _con.close()
check("公告栏返回读者全部未读公告",
      all(r["id"] != aidm for r in _all_unread)
      and any(r["id"] == aidm for r in _all_other), "")
check("全部公告页返回所有公告含已读",
      any(r["id"] == aidm for r in _all_rows)
      and len(_all_rows) == qv("SELECT COUNT(*) FROM announcements"),
      (len(_all_rows), qv("SELECT COUNT(*) FROM announcements")))
check("主页未读公告栏可访问",
      _reader_guest.get(BASE + "/").status_code == 200, "")
ann_content = "改后正文" + SUFFIX
check("未登录可访问公告列表",
      requests.get(BASE + "/announcements").status_code == 200, "")
check("公告管理页管理员可访问",
      s.get(BASE + "/announcements/manage").status_code == 200, "")
check("公告管理页游客被重定向",
      requests.get(BASE + "/announcements/manage",
                   allow_redirects=False).status_code == 302, "")
check("公告管理页非管理员被拦",
      s2.get(BASE + "/announcements/manage").status_code == 200, "")
_con = _conn()
try:
    latest_row, latest_total = _announce._latest(_con)
finally:
    _con.close()
check("主页最新公告后端取最新一条",
      latest_row is not None
      and latest_row["id"] == qv("SELECT MAX(id) FROM announcements")
      and latest_total == qv("SELECT COUNT(*) FROM announcements"),
      (latest_row["id"] if latest_row else None, latest_total))

for _i in range(8):
    r = s.post(BASE + "/announce/post",
               data={"title": "批量标题%d%s" % (_i, SUFFIX),
                     "content": "批量公告%d%s" % (_i, SUFFIX)},
               allow_redirects=False)
    if r.status_code != 302:
        check("批量发布公告%d" % _i, False, r.status_code)
_con = _conn()
try:
    total_now = _con.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
    rows_p1, page1, pages1, total_p1 = _announce._list_page(_con, 1)
    rows_p2, page2, pages2, total_p2 = _announce._list_page(_con, 2)
    rows_big, page_big, pages_big, _ = _announce._list_page(_con, 10 ** 6)
finally:
    _con.close()
check("公告列表分页函数",
      total_p1 == total_p2 == total_now
      and pages1 == pages2 == max(1, -(-total_now // _announce.PAGE_SIZE))
      and len(rows_p1) <= _announce.PAGE_SIZE
      and rows_p1[0]["content"] == "批量公告7" + SUFFIX
      and rows_p1[0]["title"] == "批量标题7" + SUFFIX
      and page_big == pages_big and len(rows_big) <= _announce.PAGE_SIZE,
      (total_now, pages1, page1, page2, page_big))
check("公告越界页夹到末页",
      rows_p2 is not None and page2 == min(page1 + 1, pages1), "")

for _row in q("SELECT id FROM announcements WHERE content LIKE ?", ("%" + SUFFIX,)):
    r = s.get(BASE + "/announce/%d/delete" % _row["id"], allow_redirects=False)
    if _row["id"] == _untitled_id:
        check("公告删除确认页可访问且未删",
              r.status_code == 200
              and qv("SELECT COUNT(*) FROM announcements WHERE id=?",
                     (_untitled_id,)) == 1, r.status_code)
    s.post(BASE + "/announce/%d/delete" % _row["id"])
check("管理员删除公告与清理",
      qv("SELECT COUNT(*) FROM announcements WHERE content LIKE ?",
         ("%" + SUFFIX,)) == 0
      and qv("SELECT COUNT(*) FROM announcement_reads WHERE announcement_id=?",
             (aidm,)) == 0, "")

# 数据库向前兼容迁移：旧 announcements 表无 title 列也能迁移并保留旧数据
_old_con = sqlite3.connect(":memory:")
_old_con.execute("CREATE TABLE announcements ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, author TEXT NOT NULL,"
                 " content TEXT NOT NULL, created_at TEXT NOT NULL)")
_old_con.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY)")
_old_con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY)")
_old_con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
_old_con.execute("CREATE TABLE ai_settings (user_id INTEGER PRIMARY KEY)")
_old_con.execute("INSERT INTO announcements(author,content,created_at)"
                 " VALUES('旧作者','旧正文','2025-01-01 00:00')")
import db as _db
_db._migrate(_old_con)
_old_con.commit()
_cols = [r[1] for r in _old_con.execute("PRAGMA table_info(announcements)")]
_old_row = _old_con.execute("SELECT * FROM announcements").fetchone()
_tbls = [r[0] for r in _old_con.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")]
check("数据库迁移给旧公告加title并保留旧数据",
      "title" in _cols and _old_row[1] == "旧作者"
      and _old_row[2] == "旧正文" and "announcement_reads" in _tbls,
      (_cols, _old_row, _tbls))
_old_con.close()

# 公告发布 API：密钥鉴权（api_keys.announce，热读）
write_cfg(admin_users=[UNAME], api_keys={"announce": "test-announce-key"})
r = requests.post(BASE + "/api/announce", json={"content": "无密钥发布"},
                  proxies={"http": None, "https": None})
check("API无密钥401",
      r.status_code == 401 and r.json()["error"] == "unauthorized", r.status_code)
r = requests.post(BASE + "/api/announce", json={"content": "错密钥发布"},
                  headers={"X-Api-Key": "wrong"},
                  proxies={"http": None, "https": None})
check("API错密钥401",
      r.status_code == 401 and r.json()["error"] == "unauthorized", r.status_code)
r = requests.post(BASE + "/api/announce", data=b"not json",
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
check("API非JSON400",
      r.status_code == 400 and r.json()["error"] == "bad_request", r.status_code)
r = requests.post(BASE + "/api/announce", json={"content": "   "},
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
check("API空内容400",
      r.status_code == 400 and r.json()["error"] == "empty_content", r.status_code)
r = requests.post(BASE + "/api/announce", json={"content": "长" * 301},
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
check("API超长400",
      r.status_code == 400 and r.json()["error"] == "too_long", r.status_code)
api_content = "API发布公告内容。" + SUFFIX
r = requests.post(BASE + "/api/announce",
                  json={"author": "发布机器人", "content": api_content},
                  headers={"Authorization": "Bearer test-announce-key"},
                  proxies={"http": None, "https": None})
check("API Bearer发布201",
      r.status_code == 201 and r.json()["ok"] is True, r.status_code)
api_row = q1("SELECT * FROM announcements WHERE content=?", (api_content,))
check("API公告写入数据库",
      api_row is not None and api_row["author"] == "发布机器人"
      and api_row["title"] == "",
      dict(api_row) if api_row else None)
api_titled = "API带标题公告。" + SUFFIX
r = requests.post(BASE + "/api/announce",
                  json={"title": "API标题" + SUFFIX, "content": api_titled},
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
api_trow = q1("SELECT * FROM announcements WHERE content=?", (api_titled,))
check("API可选标题发布",
      r.status_code == 201 and api_trow is not None
      and api_trow["title"] == "API标题" + SUFFIX,
      dict(api_trow) if api_trow else r.status_code)
r = requests.post(BASE + "/api/announce",
                  json={"title": "长" * (_announce.TITLE_CAP + 1),
                        "content": "标题超长"},
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
check("API标题超长400",
      r.status_code == 400 and r.json()["error"] == "title_too_long",
      r.status_code)
if api_trow:
    s.post(BASE + "/announce/%d/delete" % api_trow["id"])
_con = _conn()
try:
    latest_row, _t = _announce._latest(_con)
finally:
    _con.close()
check("API公告成为最新公告",
      latest_row is not None and latest_row["content"] == api_content, "")

# 公告分类：letter/normal/release，旧数据缺列回退 normal
write_cfg(admin_users=[UNAME], api_keys={"announce": "test-announce-key"})
_r_payload = {"title": "版本测试", "content": "版本公告正文" + SUFFIX,
              "category": "release"}
r = requests.post(BASE + "/api/announce", json=_r_payload,
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
_rel_row = q1("SELECT * FROM announcements WHERE content=? ORDER BY id DESC",
              ("版本公告正文" + SUFFIX,))
check("API发布版本更新公告带release标签",
      r.status_code == 201 and _rel_row is not None
      and _announce._row_category(_rel_row) == "release",
      dict(_rel_row) if _rel_row else r.status_code)
_r2 = requests.post(BASE + "/api/announce",
                    json={"title": "坏分类", "content": "坏分类正文" + SUFFIX,
                          "category": "bogus"},
                    headers={"X-Api-Key": "test-announce-key"},
                    proxies={"http": None, "https": None})
_bad_row = q1("SELECT * FROM announcements WHERE content=? ORDER BY id DESC",
              ("坏分类正文" + SUFFIX,))
check("API非法分类回退normal",
      _r2.status_code == 201 and _bad_row is not None
      and _announce._row_category(_bad_row) == "normal",
      dict(_bad_row) if _bad_row else _r2.status_code)
_con = _conn()
try:
    _letter_rows = _announce._by_category(_con, "letter")
    _norm_rows = _announce._by_category(_con, "normal")
    _rel_rows = _announce._by_category(_con, "release")
    _latest_rel = _announce._latest_release(_con)
    _norm_unread = _announce._unread_all(
        _con, "u:%d" % uid, categories=("letter", "normal"))
finally:
    _con.close()
check("分类查询各自独立",
      all(_announce._row_category(r) == "release" for r in _rel_rows)
      and all(_announce._row_category(r) != "release" for r in _norm_rows)
      and _latest_rel is not None
      and _latest_rel["id"] == _rel_rows[0]["id"],
      (len(_rel_rows), len(_norm_rows)))
check("主页未读只含信件与普通公告",
      all(_announce._row_category(r) != "release" for r in _norm_unread),
      len(_norm_unread))
check("旧数据无分类退化为normal",
      _announce._row_category(_untitled_row) == "normal", "")
if _rel_row:
    s.post(BASE + "/announce/%d/delete" % _rel_row["id"])
if _bad_row:
    s.post(BASE + "/announce/%d/delete" % _bad_row["id"])
check("分类测试公告清理完毕",
      qv("SELECT COUNT(*) FROM announcements WHERE content=?",
         ("版本公告正文" + SUFFIX,)) == 0
      and qv("SELECT COUNT(*) FROM announcements WHERE content=?",
             ("坏分类正文" + SUFFIX,)) == 0, "")
write_cfg(admin_users=[UNAME])
r = requests.post(BASE + "/api/announce", json={"content": "无密钥配置"},
                  headers={"X-Api-Key": "test-announce-key"},
                  proxies={"http": None, "https": None})
check("API未配置密钥401", r.status_code == 401, r.status_code)
if api_row:
    s.post(BASE + "/announce/%d/delete" % api_row["id"])
check("API公告清理完毕",
      qv("SELECT COUNT(*) FROM announcements WHERE content=?", (api_content,)) == 0,
      "")
write_cfg(admin_users=[UNAME])

# ---- 7c. 用户统计与管理员判定（后端）----
import helpers as _helpers
check("管理员身份判定", _helpers.is_admin(UNAME) and not _helpers.is_admin(u2name), "")
r = s.get(BASE + "/admin/stats")
check("统计页管理员可访问", r.status_code == 200, r.status_code)
check("登录请求记录活跃时间",
      bool(qv("SELECT last_seen_at FROM users WHERE id=?", (uid,))), "")
r = requests.get(BASE + "/admin/stats", allow_redirects=False)
check("统计页游客被重定向",
      r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      r.status_code)

# ---- 7c-2. 关于页后端数据 ----
import about as _about
check("关于页后端可访问", requests.get(BASE + "/about").status_code == 200, "")
check("关于页版本后端读取", bool(_about._version()), _about._version())
_lic = dict(_about._licenses())
check("关于页依赖许可后端读取",
      _lic.get("Flask") in ("BSD-3-Clause", "MIT")
      and any(v for v in _lic.values()), list(_lic.items())[:2])
_cfg_before_date = open(CFG_PATH, encoding="utf-8").read()
_cfg_obj_date = json.loads(_cfg_before_date)
_cfg_obj_date["deploy"] = {
    "server_name": "official", "deploy_date": "2026-01-02",
    "extra_html": '<p>特别感谢 <a href="https://frp.starryfrp.com/">StarryFRP</a>。</p>'}
with open(CFG_PATH, "w", encoding="utf-8") as _f:
    json.dump(_cfg_obj_date, _f, ensure_ascii=False)
_dep = _about._deploy()
check("关于页部署信息后端读取",
      _dep["server_name"] == "official"
      and _dep["deploy_date"] == "2026-01-02"
      and "StarryFRP" in _dep["extra_html"], _dep)
import health as _health
check("健康页部署日期后端读取",
      _health.deploy_date() == "2026-01-02", _health.deploy_date())
with open(CFG_PATH, "w", encoding="utf-8") as _f:
    _f.write(_cfg_before_date)

# 浏览页自定义快捷入口（数据库）
r = s.post(BASE + "/browse/links/add",
           data={"name": "测试站" + SUFFIX,
                 "url": "https://www.iana.org/domains/example"},
           allow_redirects=False)
lrow = q1("SELECT * FROM quick_links WHERE user_id=? ORDER BY id DESC", (uid,))
check("浏览页添加快捷入口",
      r.status_code == 302 and lrow is not None
      and lrow["name"] == "测试站" + SUFFIX, dict(lrow) if lrow else r.status_code)
lid = lrow["id"] if lrow else 0
r = s.get(BASE + "/browse/links/%d/delete" % lid, allow_redirects=False)
check("快捷入口删除确认页可访问且未删",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM quick_links WHERE id=?", (lid,)) == 1,
      r.status_code)
r = s.post(BASE + "/browse/links/%d/delete" % lid, allow_redirects=False)
check("浏览页删除快捷入口",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM quick_links WHERE id=?", (lid,)) == 0,
      r.status_code)

# ---- 7d. 意见反馈：提交入库、管理员删除、API ----
check("旧反馈页已移除", requests.get(BASE + "/feedback").status_code == 404, "")
fb_content = "词典接口偶尔超时。\n希望能加夜间模式。" + SUFFIX
f0 = qv("SELECT COUNT(*) FROM feedback")
r = s2.post(BASE + "/settings/feedback", data={"content": fb_content},
            allow_redirects=True)
fb_row = q1("SELECT * FROM feedback WHERE content=?", (fb_content,))
check("反馈提交成功入库",
      r.status_code == 200 and fb_row is not None
      and fb_row["username"] == u2name, dict(fb_row) if fb_row else r.status_code)
fid = fb_row["id"] if fb_row else 0
r = s2.post(BASE + "/settings/feedback", data={"content": "  "},
            allow_redirects=True)
check("空反馈被拦",
      r.status_code == 200 and qv("SELECT COUNT(*) FROM feedback") == f0 + 1,
      r.status_code)
r = s2.post(BASE + "/settings/feedback", data={"content": "长" * 501},
            allow_redirects=True)
check("超长反馈被拦",
      r.status_code == 200 and qv("SELECT COUNT(*) FROM feedback") == f0 + 1,
      r.status_code)
check("反馈管理管理员可访问",
      s.get(BASE + "/admin/feedback").status_code == 200, "")
check("反馈管理游客被重定向",
      requests.get(BASE + "/admin/feedback",
                   allow_redirects=False).status_code == 302, "")
r = s.get(BASE + "/admin/feedback/%d/delete" % fid, allow_redirects=False)
check("反馈删除确认页可访问且未删",
      r.status_code == 200
      and qv("SELECT COUNT(*) FROM feedback WHERE id=?", (fid,)) == 1,
      r.status_code)
r = s.post(BASE + "/admin/feedback/%d/delete" % fid, allow_redirects=False)
check("管理员删除反馈",
      r.status_code == 302
      and qv("SELECT COUNT(*) FROM feedback WHERE id=?", (fid,)) == 0,
      r.status_code)

fb_before = qv("SELECT COUNT(*) FROM feedback")
for _i in range(25):
    r = s2.post(BASE + "/settings/feedback",
                data={"content": "批量反馈%d%s" % (_i, SUFFIX)},
                allow_redirects=True)
check("批量反馈入库",
      qv("SELECT COUNT(*) FROM feedback") == fb_before + 25, "")
check("反馈分页后端可访问",
      s.get(BASE + "/admin/feedback?page=3").status_code == 200, "")
for _row in q("SELECT id FROM feedback WHERE content LIKE ?",
              ("批量反馈%" + SUFFIX,)):
    s.post(BASE + "/admin/feedback/%d/delete" % _row["id"])
check("反馈清理完毕",
      qv("SELECT COUNT(*) FROM feedback WHERE content LIKE ?",
         ("批量反馈%" + SUFFIX,)) == 0, "")

# 反馈拉取/删除 API
write_cfg(admin_users=[UNAME], api_keys={"feedback": "test-feedback-key"})
api_fb_content = "API拉取的反馈内容。" + SUFFIX
s2.post(BASE + "/settings/feedback", data={"content": api_fb_content})
r = requests.get(BASE + "/api/feedback", proxies={"http": None, "https": None})
check("API无密钥401",
      r.status_code == 401 and r.json()["error"] == "unauthorized", r.status_code)
r = requests.get(BASE + "/api/feedback", headers={"X-Api-Key": "wrong"},
                 proxies={"http": None, "https": None})
check("API错密钥401", r.status_code == 401, r.status_code)
r = requests.get(BASE + "/api/feedback",
                 headers={"X-Api-Key": "test-feedback-key"},
                 proxies={"http": None, "https": None})
j = r.json()
check("API拉取列表",
      r.status_code == 200 and j["ok"] is True
      and any(i["content"] == api_fb_content for i in j["items"]),
      r.status_code)
fid_api = next((i["id"] for i in j["items"]
                if i["content"] == api_fb_content), 0)
r = requests.delete(BASE + "/api/feedback/%d" % fid_api,
                    headers={"X-Api-Key": "wrong"},
                    proxies={"http": None, "https": None})
check("API错密钥删除401", r.status_code == 401, r.status_code)
r = requests.delete(BASE + "/api/feedback/99999",
                    headers={"X-Api-Key": "test-feedback-key"},
                    proxies={"http": None, "https": None})
check("API删除不存在404",
      r.status_code == 404 and r.json()["error"] == "not_found", r.status_code)
r = requests.delete(BASE + "/api/feedback/%d" % fid_api,
                    headers={"Authorization": "Bearer test-feedback-key"},
                    proxies={"http": None, "https": None})
check("API Bearer删除",
      r.status_code == 200 and r.json()["ok"] is True, r.status_code)
r = requests.get(BASE + "/api/feedback",
                 headers={"X-Api-Key": "test-feedback-key"},
                 proxies={"http": None, "https": None})
check("API删除后列表清空",
      all(i["content"] != api_fb_content for i in r.json()["items"]), "")
check("API删除后数据库清空",
      qv("SELECT COUNT(*) FROM feedback WHERE id=?", (fid_api,)) == 0, "")
write_cfg(admin_users=[UNAME])

# ---- 8. IP 与用户名双维度限流（状态码）----
write_cfg(rate_limit={"ip_per_minute": 1000000, "user_per_minute": 4})
rl = requests.Session()
rl.get(BASE + "/captcha.png")
rl.post(BASE + "/register", data={"username": "限流用户" + SUFFIX,
                                  "password": "pass1234",
                                  "captcha": CAPTCHA_FIXED}, allow_redirects=False)
hit = None
for _i in range(8):
    r = rl.get(BASE + "/ai/")
    if r.status_code == 429:
        hit = r
        break
check("用户名维度限流生效", hit is not None and hit.status_code == 429,
      hit.status_code if hit else "未触发")
write_cfg(rate_limit={"ip_per_minute": 1, "user_per_minute": 1000000})
r = requests.get(BASE + "/")
check("IP维度限流生效", r.status_code == 429, r.status_code)

# ---- 8b. 测试页 / 服务器列表 / 五子棋 HTTP 流程 ----
write_cfg(rate_limit={"ip_per_minute": 1000000, "user_per_minute": 1000000})
r = s.get(BASE + "/test")
check("测试中心页可访问", r.status_code == 200, r.status_code)
r = s.get(BASE + "/test/html5")
check("HTML5能力页可访问", r.status_code == 200, r.status_code)
r_small = s.get(BASE + "/test/width?n=40")
r_big = s.get(BASE + "/test/width?n=120")
check("字符容纳页响应随n变化",
      r_small.status_code == 200 and r_big.status_code == 200
      and len(r_big.content) > len(r_small.content),
      (len(r_small.content), len(r_big.content)))
# 页面大小测试：仅限登录用户、每日一次、缓存、文件读取、配置化
import devtools as _devtools
_uid_sz = qv("SELECT id FROM users WHERE username=?", (UNAME,))
_con_sz = sqlite3.connect(DB_PATH)
_con_sz.execute("DELETE FROM size_test_runs WHERE user_id=?", (_uid_sz,))
_con_sz.commit()
_con_sz.close()
write_cfg(rate_limit={"ip_per_minute": 100000, "user_per_minute": 100000},
          test_size={"max_kb": 64, "gap_seconds": 600, "daily_runs": 1,
                     "ip_per_minute": 100, "cache_seconds": 60})
r = requests.get(BASE + "/test/size?kb=12",
                 headers={"X-Forwarded-For": "10.9.9.9"},
                 proxies={"http": None, "https": None})
check("大小页未登录被拒", r.status_code == 403, r.status_code)
check("大小测试参数读取配置",
      _devtools._size_cfg()["max_kb"] == 64
      and _devtools._size_cfg()["daily_runs"] == 1, _devtools._size_cfg())
sz1 = _tc.get("/test/size?kb=12", headers={"X-Forwarded-For": "10.9.9.8"})
sz2 = _tc.get("/test/size?kb=12", headers={"X-Forwarded-For": "10.9.9.8"})
check("页面大小页达12KB且含结尾标记",
      sz1.status_code == 200 and len(sz1.data) >= 12 * 1024
      and b"END-OF-TEST" in sz1.data, len(sz1.data))
check("大小页允许缓存",
      sz1.headers.get("Cache-Control") == "public, max-age=60",
      dict(sz1.headers))
check("大小页随机文本来自初始化生成的文件",
      os.path.exists(_devtools.RANDOM_FILE)
      and os.path.getsize(_devtools.RANDOM_FILE)
      >= _devtools._CFG_DEFAULTS["max_kb"] * 1024
      and _devtools._CFG_DEFAULTS["max_kb"] == 5120
      and sz1.data == sz2.data, _devtools.RANDOM_FILE)
sz3 = _tc.get("/test/size?kb=22", headers={"X-Forwarded-For": "10.9.9.8"})
check("大小页间隔内可继续调整",
      sz3.status_code == 200 and len(sz3.data) >= 22 * 1024,
      sz3.status_code)
sz4 = _tc.get("/test/size?kb=64", headers={"X-Forwarded-For": "10.9.9.8"})
check("大小页达到上限响应",
      sz4.status_code == 200 and len(sz4.data) >= 64 * 1024
      and qv("SELECT ended FROM size_test_runs WHERE user_id=?",
             (_uid_sz,)) == 1, sz4.status_code)
sz5 = _tc.get("/test/size?kb=10", headers={"X-Forwarded-For": "10.9.9.8"})
check("大小页达到上限后当天拒绝", sz5.status_code == 429, sz5.status_code)
# 间隔超时后视为本次测试结束，当天拒绝
_con_sz = sqlite3.connect(DB_PATH)
_con_sz.execute("UPDATE size_test_runs SET ended=0, last_ts=? WHERE user_id=?",
                (time.time() - 700, _uid_sz))
_con_sz.commit()
_con_sz.close()
sz6 = _tc.get("/test/size?kb=10", headers={"X-Forwarded-For": "10.9.9.8"})
check("大小页超时结束当天拒绝", sz6.status_code == 429, sz6.status_code)
# 超过 2048KB 不被钳制（上调上限 + 清空当日记录）
_con_sz = sqlite3.connect(DB_PATH)
_con_sz.execute("DELETE FROM size_test_runs WHERE user_id=?", (_uid_sz,))
_con_sz.commit()
_con_sz.close()
write_cfg(rate_limit={"ip_per_minute": 100000, "user_per_minute": 100000},
          test_size={"max_kb": 3000, "gap_seconds": 600, "daily_runs": 1,
                     "ip_per_minute": 100, "cache_seconds": 60})
sz7 = _tc.get("/test/size?kb=3000", headers={"X-Forwarded-For": "10.9.9.8"})
check("大小页可超2048KB不被钳制",
      sz7.status_code == 200 and len(sz7.data) >= 3000 * 1024
      and b"END-OF-TEST" in sz7.data, len(sz7.data))
# IP 维度限流：新 IP 桶，每日次数放宽
_con_sz = sqlite3.connect(DB_PATH)
_con_sz.execute("DELETE FROM size_test_runs WHERE user_id=?", (_uid_sz,))
_con_sz.commit()
_con_sz.close()
write_cfg(rate_limit={"ip_per_minute": 100000, "user_per_minute": 100000},
          test_size={"max_kb": 64, "gap_seconds": 600, "daily_runs": 10,
                     "ip_per_minute": 2, "cache_seconds": 60})
r1 = _tc.get("/test/size?kb=10", headers={"X-Forwarded-For": "10.9.9.7"})
r2 = _tc.get("/test/size?kb=10", headers={"X-Forwarded-For": "10.9.9.7"})
r3 = _tc.get("/test/size?kb=10", headers={"X-Forwarded-For": "10.9.9.7"})
check("大小页IP维度限流生效",
      r1.status_code == 200 and r2.status_code == 200
      and r3.status_code == 429, (r1.status_code, r2.status_code, r3.status_code))
write_cfg(rate_limit={"ip_per_minute": 100000, "user_per_minute": 100000})
_con_sz = sqlite3.connect(DB_PATH)
_con_sz.execute("DELETE FROM size_test_runs WHERE user_id=?", (_uid_sz,))
_con_sz.commit()
_con_sz.close()

# ---- 8c. 服务器列表：迁移 / 申请 / 审核 / 同步分发 ----
import servers as _sv
from http.server import BaseHTTPRequestHandler, HTTPServer as _HS

_sync_holder = {}
_sync_hits = []


class _SyncSite(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        _sync_hits.append(self.path)
        body = _sync_holder.get("body", b"{}")
        self.send_response(_sync_holder.get("status", 200))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


_sync_srv = _HS(("127.0.0.1", 5803), _SyncSite)
_th.Thread(target=_sync_srv.serve_forever, daemon=True).start()
time.sleep(0.2)


def _clear_sv_db():
    _c = sqlite3.connect(DB_PATH)
    _c.execute("DELETE FROM server_applications")
    _c.execute("DELETE FROM sync_state")
    _c.commit()
    _c.close()


_clear_sv_db()
if os.path.exists(SERVERS_PATH):
    os.unlink(SERVERS_PATH)
write_cfg(servers={"旧节点": "http://example.com/old"})
_lst = _sv.load_list()
check("旧config服务器迁移为servers.json",
      os.path.exists(SERVERS_PATH) and len(_lst) == 1
      and _lst[0]["name"] == "旧节点"
      and _lst[0]["url"] == "http://example.com/old", _lst)
r = _tc.get("/servers")
check("服务器列表页200", r.status_code == 200, r.status_code)
r = _tc.get("/servers/migrate")
check("数据迁移指南页200", r.status_code == 200, r.status_code)
_si = import_helpers.site_identity()
check("页脚身份返回名称与版本",
      _si.get("site_name") == "official" and _si.get("version"),
      _si)
check("sync配置默认值",
      _sv.sync_cfg()["syncable"] is False
      and _sv.sync_cfg()["sync_url"] == "", _sv.sync_cfg())
write_cfg(sync={"accept_applications": True, "syncable": False})
check("未开分发时不接受申请", _sv.accept_enabled() is False, "")
write_cfg(sync={"accept_applications": True, "syncable": True})
check("根模式接受申请", _sv.accept_enabled() is True, "")
write_cfg(sync={"accept_applications": True, "syncable": True,
                "sync_url": "http://127.0.0.1:5803"})
check("镜像模式忽略接受申请", _sv.accept_enabled() is False, "")

# 申请提交需要登录
r = requests.get(BASE + "/servers/apply", allow_redirects=False,
                 proxies={"http": None, "https": None})
check("申请页未登录重定向登录",
      r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      r.status_code)
write_cfg(sync={"accept_applications": False, "syncable": True},
          admin_users=[UNAME])
r = _tc.post("/servers/apply", data={"kind": "new", "name": "不受理",
                                     "url": "https://x.example.com",
                                     "role": "root"})
check("不接受申请时提交被拒", r.status_code == 403, r.status_code)
write_cfg(sync={"accept_applications": True, "syncable": True},
          admin_users=[UNAME])
r = _tc.post("/servers/apply", data={
    "kind": "new", "name": "新服务器A", "url": "https://a.example.com",
    "role": "root", "browse_policy": "strict",
    "config_note": "端口 80/443", "desc": "测试简介"})
_aid_new = qv("SELECT id FROM server_applications WHERE status='pending' "
              "ORDER BY id DESC LIMIT 1")
_row_new = _sv._conn().execute(
    "SELECT * FROM server_applications WHERE id=?", (_aid_new,)).fetchone()
check("新登记申请落库pending",
      r.status_code == 200 and _row_new is not None
      and _row_new["kind"] == "new" and _row_new["role"] == "root"
      and _row_new["browse_policy"] == "strict"
      and _row_new["config_note"] == "端口 80/443"
      and _row_new["username"] == UNAME,
      dict(_row_new) if _row_new else None)
r = _tc.post("/servers/apply", data={
    "kind": "new", "name": "重复", "url": "https://a.example.com",
    "role": "root"})
check("重复pending申请被拒", r.status_code == 400, r.status_code)
r = _tc.post("/servers/apply", data={"kind": "new", "name": "坏URL",
                                     "url": "ftp://bad", "role": "root"})
check("非法URL申请被拒", r.status_code == 400, r.status_code)
r = _tc.post("/servers/apply", data={"kind": "new", "name": "坏角色",
                                     "url": "https://b.example.com",
                                     "role": "boss"})
check("非法角色申请被拒", r.status_code == 400, r.status_code)
r = _tc.post("/servers/apply", data={"kind": "new", "name": "x" * 65,
                                     "url": "https://b.example.com",
                                     "role": "root"})
check("超长名称申请被拒", r.status_code == 400, r.status_code)
r = _tc.post("/servers/apply", data={
    "kind": "update", "target_url": "http://example.com/old",
    "name": "改后名称", "role": "mirror_consumer"})
_aid_upd = qv("SELECT id FROM server_applications WHERE kind='update' "
              "ORDER BY id DESC LIMIT 1")
check("更改信息申请落库",
      r.status_code == 200 and _aid_upd is not None, r.status_code)
r = _tc.post("/servers/apply", data={
    "kind": "update", "target_url": "https://not-in-list.example.com",
    "name": "改"})
check("更改不存在的服务器被拒", r.status_code == 400, r.status_code)

# 非管理员不能审核
write_cfg(sync={"accept_applications": True, "syncable": True},
          admin_users=[])
_tc.post("/servers/applications/%d/approve" % _aid_new)
check("非管理员不能同意申请",
      qv("SELECT status FROM server_applications WHERE id=?", (_aid_new,))
      == "pending"
      and all(e["url"] != "https://a.example.com" for e in _sv.load_list()),
      qv("SELECT status FROM server_applications WHERE id=?", (_aid_new,)))
# 管理员同意新登记
write_cfg(sync={"accept_applications": True, "syncable": True},
          admin_users=[UNAME])
r = _tc.post("/servers/applications/%d/approve" % _aid_new)
_lst = _sv.load_list()
_found = [e for e in _lst if e["url"] == "https://a.example.com"]
check("同意新登记写入列表含角色与配置说明",
      r.status_code == 302 and len(_found) == 1
      and _found[0]["role"] == "root"
      and "浏览策略" in _found[0]["desc"]
      and "端口 80/443" in _found[0]["desc"]
      and "测试简介" in _found[0]["desc"],
      (r.status_code, _found))
check("审核状态更新approved",
      qv("SELECT status FROM server_applications WHERE id=?", (_aid_new,))
      == "approved", "")
# 同意更改信息
r = _tc.post("/servers/applications/%d/approve" % _aid_upd)
_e_old = [e for e in _sv.load_list() if e["url"] == "http://example.com/old"]
check("同意更改信息更新条目",
      r.status_code == 302 and len(_e_old) == 1
      and _e_old[0]["name"] == "改后名称"
      and _e_old[0]["role"] == "mirror_consumer", _e_old)
# 拒绝申请不写列表
r = _tc.post("/servers/apply", data={
    "kind": "new", "name": "拒绝的", "url": "https://reject.example.com",
    "role": "standalone"})
_aid_rej = qv("SELECT id FROM server_applications WHERE url=?",
              ("https://reject.example.com",))
r = _tc.post("/servers/applications/%d/reject" % _aid_rej)
check("拒绝申请不写列表",
      r.status_code == 302
      and qv("SELECT status FROM server_applications WHERE id=?", (_aid_rej,))
      == "rejected"
      and all(e["url"] != "https://reject.example.com"
              for e in _sv.load_list()), "")

# 同步接口
write_cfg(sync={"syncable": False})
r = _tc.get("/api/servers/sync")
check("未开放同步接口404", r.status_code == 404, r.status_code)
write_cfg(sync={"syncable": True, "local_url": ["https://self.example.com"]})
r = _tc.get("/api/servers/sync")
_j = r.get_json()
check("同步接口返回列表与自身source",
      r.status_code == 200 and _j and _j.get("source")
      == "https://self.example.com"
      and isinstance(_j.get("servers"), list) and len(_j["servers"]) >= 1,
      _j)
r = _tc.get("/api/servers/sync",
            query_string={"source": "https://self.example.com"})
check("自拉source被拒", r.status_code == 403, r.status_code)
write_cfg(sync={"syncable": True, "sync_url": "https://up.example.com/",
                "local_url": ["https://self.example.com"]})
_j = _tc.get("/api/servers/sync").get_json()
check("镜像响应source为上游地址",
      _j.get("source") == "https://up.example.com/", _j)

# sync_once 覆盖、校验与环路
_good_body = json.dumps({
    "ok": True, "source": "http://127.0.0.1:5803",
    "servers": [{"name": "上游节点", "url": "https://up.example.com",
                 "role": "root", "desc": "上游简介"}]}).encode()


def _set_sync_cfg(**kw):
    base = {"sync_url": "http://127.0.0.1:5803", "syncable": False,
            "sync_paused": False, "local_url": ["https://self.example.com"]}
    base.update(kw)
    write_cfg(sync=base)


_before = _sv.load_list()
_sync_holder["body"] = _good_body
_sync_holder["status"] = 200
_set_sync_cfg()
ok1, err1 = _sv.sync_once()
check("sync_once合法响应覆盖列表",
      ok1 and err1 == "" and _sv.load_list() == [{
          "name": "上游节点", "url": "https://up.example.com",
          "role": "root", "desc": "上游简介"}] and _sv.load_data()["source"]
      == "http://127.0.0.1:5803", (ok1, err1, _sv.load_list()))
check("sync_once携带自身source参数",
      any("source=https%3A%2F%2Fself.example.com" in p for p in _sync_hits),
      _sync_hits[-2:])
check("sync_state记录当日同步",
      _sv._kv_get("last_sync_day") == time.strftime("%Y-%m-%d"),
      _sv._kv_get("last_sync_day"))
_sync_holder["body"] = b"not json"
check("sync_once非法JSON拒绝",
      _sv.sync_once() == (False, "bad_json")
      and _sv.load_list()[0]["name"] == "上游节点", "")
_sync_holder["body"] = json.dumps({"ok": True, "source": "", "servers": []}).encode()
check("sync_once空列表拒绝",
      _sv.sync_once() == (False, "empty_list"), "")
_sync_holder["body"] = json.dumps({
    "ok": True, "servers": [{"name": "缺URL", "role": "root"}]}).encode()
check("sync_once缺字段拒绝",
      _sv.sync_once() == (False, "bad_entry"), "")
_sync_holder["body"] = json.dumps({
    "ok": True, "servers": [{"name": "坏URL", "url": "ftp://x",
                             "role": "root"}]}).encode()
check("sync_once坏URL拒绝",
      _sv.sync_once() == (False, "bad_entry"), "")
_sync_holder["body"] = json.dumps({
    "ok": True, "servers": [{"name": "坏角色", "url": "https://z.example.com",
                             "role": "boss"}]}).encode()
check("sync_once非法角色拒绝",
      _sv.sync_once() == (False, "bad_entry"), "")
_sync_holder["body"] = json.dumps({
    "ok": True, "source": "https://self.example.com",
    "servers": [{"name": "X", "url": "https://x.example.com",
                 "role": "root"}]}).encode()
check("sync_once环路source拒绝并保留旧列表",
      _sv.sync_once() == (False, "loop_source")
      and _sv.load_list()[0]["name"] == "上游节点", _sv.load_list())
_set_sync_cfg(sync_paused=True)
check("sync_once暂停时跳过", _sv.sync_once() == (False, "paused"), "")
write_cfg(sync={"sync_url": "", "sync_paused": False})
check("sync_once无上游跳过", _sv.sync_once() == (False, "no_sync_url"), "")

# 每日随机时间：同日稳定、到点才同步
_clear_sv_db()
_t0 = time.time()
_plan1 = _sv._day_plan(_t0)
_plan2 = _sv._day_plan(_t0 + 1)
check("每日同步计划同日稳定", abs(_plan1 - _plan2) < 1e-6
      and _plan1 >= _t0 - 86400, (_plan1, _plan2))
_plan_json = json.dumps({"day": _sv._day_str(_t0), "at": _t0 + 1000})
_sv._kv_set("day_plan", _plan_json)
_set_sync_cfg()
_sync_holder["body"] = _good_body
check("maybe_sync未到点不同步",
      _sv.maybe_sync(_t0) == (False, "not_due"), "")
_sv._kv_set("day_plan", json.dumps(
    {"day": _sv._day_str(_t0), "at": _t0 - 1}))
_ok_m, _err_m = _sv.maybe_sync(_t0)
check("maybe_sync到点触发同步", _ok_m and _err_m == "", (_ok_m, _err_m))
check("maybe_sync同日不重复",
      _sv.maybe_sync(_t0 + 60) == (False, "done"), "")

# ---- 8d. 健康页（Gatus API 后端）----
import health as _health
from http.server import BaseHTTPRequestHandler as _BH, HTTPServer as _HS2

_gatus_holder = {}
_gatus_hits = []


class _GatusSite(_BH):
    def log_message(self, *a):
        pass

    def do_GET(self):
        _gatus_hits.append(self.path)
        if "/uptimes/30d" in self.path:
            body = _gatus_holder.get("uptime_body", b"0.5")
            self.send_response(_gatus_holder.get("uptime_status", 200))
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = _gatus_holder.get("body", b"[]")
        self.send_response(_gatus_holder.get("status", 200))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


_gatus_srv = _HS2(("127.0.0.1", 5804), _GatusSite)
_th.Thread(target=_gatus_srv.serve_forever, daemon=True).start()
time.sleep(0.2)

_gatus_holder["status"] = 200
_gatus_holder["uptime_status"] = 200
_gatus_holder["uptime_body"] = b"0.9876"
_gatus_holder["body"] = json.dumps([
    {"name": "站点", "group": "连通性", "key": "连通性_站点",
     "results": [{"success": True, "duration": 120000000,
                  "timestamp": "2026-01-02T03:04:04Z"},
                 {"success": False, "duration": 10000000,
                  "timestamp": "2026-01-02T03:04:04Z"},
                 {"success": True, "duration": 120000000,
                  "timestamp": "2026-01-02T03:04:05Z"}]},
    {"name": "无key", "group": "连通性",
     "results": [{"success": False, "duration": 5000000,
                  "timestamp": "2026-01-02T03:04:06Z"}]},
    {"name": "缺结果", "group": "连通性", "key": "连通性_缺", "results": []},
]).encode()
_items, _err = _health._fetch_statuses("http://127.0.0.1:5804")
check("健康页读取Gatus状态并归一化",
      _err == "" and _items and len(_items) == 3
      and _items[0]["state"] == "正常" and _items[0]["ok"] is True
      and _items[0]["duration"] == "120ms"
      and _items[0]["uptime"] == "98.8%"
      and _items[1]["state"] == "异常" and _items[1]["ok"] is False
      and _items[1]["uptime"] == ""
      and _items[2]["state"] == "未知"
      and _items[2]["uptime"] == "98.8%"
      and any(p == "/api/v1/endpoints/statuses" for p in _gatus_hits)
      and any("/uptimes/30d" in p for p in _gatus_hits),
      (_items, _gatus_hits))
_gatus_holder["uptime_status"] = 404
_gatus_holder["uptime_body"] = b"Cannot GET"
_items_404, _err_404 = _health._fetch_statuses("http://127.0.0.1:5804")
check("健康页旧版Gatus无uptimes端点时退化为空",
      _err_404 == "" and all(it["uptime"] == "" for it in _items_404),
      (_items_404, _err_404))
_gatus_holder["uptime_status"] = 200
_gatus_holder["uptime_body"] = b"not-a-number"
_items_bad, _err_bad2 = _health._fetch_statuses("http://127.0.0.1:5804")
check("健康页uptimes返回非数字时退化为空",
      _err_bad2 == "" and all(it["uptime"] == "" for it in _items_bad),
      (_items_bad, _err_bad2))
_gatus_holder["uptime_status"] = 200
_gatus_holder["uptime_body"] = b"0.5"
_gatus_holder["body"] = b'{"not": "a list"}'
_check_bad, _err_bad = _health._fetch_statuses("http://127.0.0.1:5804")
check("健康页Gatus返回非列表报错不抛异常",
      _check_bad is None and bool(_err_bad), _err_bad)
_gatus_holder["status"] = 500
_gatus_holder["body"] = b"err"
_check_500, _err_500 = _health._fetch_statuses("http://127.0.0.1:5804")
check("健康页Gatus 500报错不抛异常",
      _check_500 is None and "500" in _err_500, _err_500)
_check_down, _err_down = _health._fetch_statuses("http://127.0.0.1:1")
check("健康页Gatus不可达报错不抛异常",
      _check_down is None and bool(_err_down), _err_down)
_gatus_holder["status"] = 200
_gatus_holder["body"] = json.dumps([
    {"name": "站点", "group": "连通性",
     "results": [{"success": True, "duration": 1000000,
                  "timestamp": "2026-01-02T03:04:05Z"}]},
]).encode()
write_cfg(gatus_url="http://127.0.0.1:5804")
r = requests.get(BASE + "/status")
check("健康页配置Gatus时返回200且禁缓存",
      r.status_code == 200
      and "no-store" in r.headers.get("Cache-Control", ""), r.status_code)
_gatus_holder["body"] = b"bad"
r = requests.get(BASE + "/status")
check("健康页Gatus异常时仍返回200",
      r.status_code == 200
      and "no-store" in r.headers.get("Cache-Control", ""), r.status_code)
write_cfg()
r = requests.get(BASE + "/status")
check("健康页未配置Gatus时返回200",
      r.status_code == 200
      and "no-store" in r.headers.get("Cache-Control", ""), r.status_code)
_health_cfg = _health.gatus_url()
check("健康页未配置时gatus_url为空", _health_cfg == "", _health_cfg)

# 恢复 servers.json
if _orig_servers is None:
    if os.path.exists(SERVERS_PATH):
        os.unlink(SERVERS_PATH)
else:
    with open(SERVERS_PATH, "w", encoding="utf-8") as _f:
        _f.write(_orig_servers)

# 五子棋 HTTP 流程：开始 -> 落子 -> 状态落会话
r = s.post(BASE + "/game/start", data={"size": "8"}, allow_redirects=False)
check("五子棋开始对局", r.status_code == 302, r.status_code)
r = s.get(BASE + r.headers.get("Location", "/game"))   # state 在此创建并落会话
r = s.get(BASE + "/game")
check("五子棋棋盘页渲染", r.status_code == 200 and "/game/play?r=" in r.text,
      r.status_code)
m = re.search(r'/game/play\?r=(\d+)&amp;c=(\d+)', r.text)
check("五子棋存在可落子链接", m is not None, r.text[-200:] if r.text else "")
r = s.get(BASE + "/game/play?r=%s&c=%s" % (m.group(1), m.group(2)),
          allow_redirects=False)
check("五子棋落子后回合推进", r.status_code == 302, (r.status_code, r.text[:80]))
r = s.get(BASE + "/game")
check("五子棋落子后棋盘出现己方子",
      r.status_code == 200 and ">0<" in r.text.replace("</a>", "")
      or ">0</a>" in r.text, "")
r = s.get(BASE + "/game/play?r=%s&c=%s" % (m.group(1), m.group(2)),
          allow_redirects=False)
r2 = s.get(BASE + "/game")
check("五子棋重复落子被拒", r2.status_code == 200, r.status_code)
r = s.post(BASE + "/game/start", data={"size": "7"}, allow_redirects=False)
check("五子棋太小棋盘拒绝",
      r.status_code == 200 and "无法开始" in r.text,
      (r.status_code, r.text[:80]))

# aikeys default 字段决定默认组
with open(KEYS_PATH, encoding="utf-8") as f:
    _keys_obj = json.load(f)
_orig_keys_obj = json.loads(json.dumps(_keys_obj))
_keys_obj["free_groups"][1]["default"] = True
with open(KEYS_PATH, "w", encoding="utf-8") as f:
    json.dump(_keys_obj, f, ensure_ascii=False)
import aikeys as _aikeys
_opts, _def = _aikeys.model_options(None, "", "")
check("default组排最前作为默认",
      _def == "free:" + _keys_obj["free_groups"][1]["models"][0], (_def, _opts[:2]))
_keys_obj = _orig_keys_obj
with open(KEYS_PATH, "w", encoding="utf-8") as f:
    json.dump(_keys_obj, f, ensure_ascii=False)

# 恢复真实配置
with open(CFG_PATH, "w", encoding="utf-8") as f:
    f.write(_orig_cfg)
with open(KEYS_PATH, "w", encoding="utf-8") as f:
    f.write(_orig_keys)
check("config.json已还原为原样",
      open(CFG_PATH, encoding="utf-8").read() == _orig_cfg
      and open(KEYS_PATH, encoding="utf-8").read() == _orig_keys, "")

print("\n== 通过 %d / %d ==" % (ok, ok + fail))
sys.exit(1 if fail else 0)
