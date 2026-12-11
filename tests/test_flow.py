"""端到端测试：注册/登录、网页代理、AI 对话、云小说。"""

import re
import sys
import time
import random
import json
import os

import requests

BASE = "http://127.0.0.1:8000"
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, extra[:300])


def size_kb(text):
    return round(len(text.encode("utf-8")) / 1024, 1)


SUFFIX = str(random.randint(1000, 9999))
s = requests.Session()

# 测试配置：固定验证码、放宽限流（避免测试流量触发），特权名单空
CFG_PATH = os.path.join(BASE_DIR, "config.json")
_orig_cfg = open(CFG_PATH, encoding="utf-8").read() if os.path.exists(CFG_PATH) else ""
CAPTCHA_FIXED = "1234"

def write_cfg(**kw):
    cfg = {"privileged_users": [], "captcha_fixed": CAPTCHA_FIXED,
           "rate_limit": {"ip_per_minute": 5000, "user_per_minute": 5000}}
    cfg.update(kw)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)

write_cfg()

# 小说上传测试的 fixture（曾依赖历史运行残留的 /tmp 文件，现改为自生成）
_ch = lambda n, t: "第%s章 %s\n%s\n" % (n, t, "正文内容。" * 60)
with open("/tmp/test_novel_utf8.txt", "w", encoding="utf-8") as f:
    f.write("测试小说开场白。\n" + _ch(1, "开端") + _ch(2, "发展") + _ch(3, "结局"))
with open("/tmp/test_novel_gbk.txt", "w", encoding="gbk") as f:
    f.write(_ch(1, "测试章节标题") + _ch(2, "第二章内容"))

# ---- 1. 注册与登录 ----
s.get(BASE + "/captcha.png")
r = s.post(BASE + "/register", data={"username": "测试用户" + SUFFIX, "password": "pass1234",
                                     "captcha": CAPTCHA_FIXED},
           allow_redirects=False)
check("注册重定向", r.status_code == 302, r.text)
r = s.get(BASE + "/")
check("主页无顶栏与欢迎区", "用户:" not in r.text and "欢迎回来" not in r.text, r.text[:300])
check("底栏两行导航",
      ('[<a href="/">主页</a>] [<a href="/features">全部功能</a>] '
       '[<a href="/settings">设置</a>]<br>') in r.text
      and '[<a href="/ai/">AI</a>]' in r.text, r.text[-600:])
r = s.get(BASE + "/settings")
check("设置页显示账号与退出", "测试用户" + SUFFIX in r.text and 'href="/logout"' in r.text,
      r.text[:300])
r = requests.get(BASE + "/settings", allow_redirects=False)
check("设置页游客被重定向", r.status_code == 302 and "/login" in r.headers.get("Location", ""), "")

r2 = requests.get(BASE + "/logout", cookies=dict(s.cookies), allow_redirects=False)
r3 = requests.get(BASE + "/")
check("登出后未登录", "测试用户" not in r3.text)
check("未登录可看主页公告板", "公告板" in r3.text and "登录" in r3.text, r3.text[:300])
UNAME = "测试用户" + SUFFIX
lt = requests.Session()
lt.get(BASE + "/captcha.png")
r = lt.post(BASE + "/login",
            data={"username": UNAME, "password": "pass1234", "next": "/",
                  "captcha": CAPTCHA_FIXED},
            allow_redirects=False)
check("登录重定向", r.status_code == 302)

# 错误密码
lt.get(BASE + "/captcha.png")
rbad = lt.post(BASE + "/login", data={"username": UNAME, "password": "wrong",
                                      "captcha": CAPTCHA_FIXED})
check("错误密码被拒绝", "用户名或密码错误" in rbad.text)

# ---- 1b. 验证码 / 安全配置 ----
r = requests.get(BASE + "/captcha.png")
check("验证码为PNG图片", r.status_code == 200
      and r.headers.get("Content-Type") == "image/png"
      and r.content[:8] == b"\x89PNG\r\n\x1a\n", r.headers.get("Content-Type"))
r = requests.post(BASE + "/register", data={"username": "nocap" + SUFFIX, "password": "pass1234"},
                  allow_redirects=False)
check("注册缺验证码被拒绝", r.status_code == 200 and "验证码" in r.text, r.text[:200])
r = requests.post(BASE + "/login", data={"username": UNAME, "password": "pass1234",
                                         "captcha": "zzzz"})
check("错误验证码被拒绝", "验证码" in r.text, r.text[:200])
ck = requests.Session()
ck.get(BASE + "/captcha.png")
r = ck.post(BASE + "/register", data={"username": "capuser" + SUFFIX, "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED}, allow_redirects=False)
check("正确验证码注册成功", r.status_code == 302, r.text[:200])
r = ck.post(BASE + "/register", data={"username": "capuser2" + SUFFIX, "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED}, allow_redirects=False)
check("验证码一次性", r.status_code == 200 and "验证码" in r.text, r.text[:200])
lk = requests.Session()
lk.get(BASE + "/captcha.png")
r = lk.post(BASE + "/login", data={"username": UNAME, "password": "pass1234",
                                   "captcha": CAPTCHA_FIXED}, allow_redirects=False)
check("正确验证码登录成功", r.status_code == 302, str(r.status_code))
sc = r.headers.get("Set-Cookie", "")
check("会话Cookie有效期30天", "Expires=" in sc, sc[:120])
keyfile = os.path.join(BASE_DIR, "secret.key")
kval = open(keyfile, encoding="utf-8").read().strip()
check("SECRET_KEY为32字节随机(64位hex)", bool(re.fullmatch(r"[0-9a-f]{64}", kval)),
      kval[:8] + "...")
check("secret.key权限600", (os.stat(keyfile).st_mode & 0o777) == 0o600,
      oct(os.stat(keyfile).st_mode & 0o777))

# ---- 2. 网页代理（线性化单元测试） ----
sys.path.insert(0, BASE_DIR)
from bs4 import BeautifulSoup
from browse import _clean_and_linearize, _normalize_url, _check_host

r = requests.get(BASE + "/browse?url=https://example.com", allow_redirects=False)
check("未登录浏览跳转登录", r.status_code == 302 and "/login" in r.headers.get("Location", ""),
      str(r.status_code))

html_doc = """<!DOCTYPE html><html><head><title>测试页</title>
<link rel="stylesheet" href="x.css"><style>body{color:red}</style></head>
<body><!-- 这是一个注释 -->
<script>alert(1)</script><nav><a href="/top">导航项</a></nav>
<p>第一段 <a href="sub/page.html">相对链接</a> 与 <a href="javascript:x()">坏链接</a></p>
<img src="big.jpg"><h2>小标题</h2><ul><li>条目一</li><li>条目二</li></ul>
<form action="/search"><input type="hidden" name="hl" value="zh">
<input type="text" name="q"><select name="ct"><option value="1">网页</option></select>
<button>搜索一下</button></form>
<button onclick="x()">独立按钮</button>
<table><tr><td>甲</td><td>乙</td></tr></table>
</body></html>"""
title, segs = _clean_and_linearize(BeautifulSoup(html_doc, "html.parser"),
                                   "http://example.com/dir/")
flat = repr(segs)
check("标题提取", title == "测试页", title)
check("注释已去除", "这是一个注释" not in flat, flat)
check("脚本已去除", "alert" not in flat, flat)
check("样式已去除", "color:red" not in flat, flat)
check("图片已去除", "big.jpg" not in flat, flat)
check("表单保留并走代理", 'action="/browse"' in flat and 'name="q"' in flat, flat)
check("表单hidden并入目标URL", "hl=zh" in flat, flat)
check("下拉框保留", "<select" in flat and "网页" in flat, flat)
check("提交按钮保留", 'type="submit"' in flat and "搜索一下" in flat, flat)
check("孤立按钮文字保留", "[独立按钮]" in flat, flat)
check("表单控件不重复渲染", flat.count('name="q"') == 1, flat)
check("导航已去除", "导航项" not in flat, flat)
check("相对链接转绝对", ("l", "http://example.com/dir/sub/page.html", "相对链接") in segs, flat)
check("javascript链接被丢弃", "javascript:x()" not in flat, flat)
check("列表保留", "条目一" in flat and "条目二" in flat, flat)
check("表格文字保留", "甲" in flat and "乙" in flat, flat)
check("URL补全协议", _normalize_url("example.com") == "http://example.com")
check("SSRF拦截本机", not _check_host("http://127.0.0.1:8080/admin")
      and not _check_host("http://192.168.1.1/")
      and not _check_host("http://localhost/")
      and not _check_host("ftp://example.com"))

# 代理分页单元测试
from browse import _store_cache, _CACHE, _page_of, _segments_to_html
paras = ["段落%03d " % i + "内容文字" * 40 for i in range(60)]
segs = []
for p in paras:
    segs.append(("t", p))
    segs.append(("n",))
token = _store_cache("http://x.example/", "分页测试", segs)
entry = _CACHE[token]
check("代理分页多于1页", entry["total_pages"] > 1, str(entry["total_pages"]))
joined = ""
seen_pages = []
for pg in range(1, entry["total_pages"] + 1):
    page_html = _segments_to_html(_page_of(entry, pg), entry, pg)
    seen_pages.append(page_html)
    joined += page_html
check("分页拼接覆盖全部段落", all(p in joined for p in paras), "")
first = re.search(r"段落(\d+)", seen_pages[0]).group(1)
check("分页顺序正确(首页段000,末页含段059)",
      first == "000" and "段落059" in seen_pages[-1], "first=" + first)

# 小说分页单元测试
from novels import _split_pages, PAGE_CHARS
ntext = "\n".join("第%03d段 " % i + "正文文字" * 40 for i in range(100))
npages = _split_pages(ntext)
check("小说分页多于1页", len(npages) > 1, str(len(npages)))
check("小说每页不超500字", all(len(p) <= PAGE_CHARS for p in npages),
      max(len(p) for p in npages))
check("小说分页拼接还原原文", "".join(npages) == ntext, "")

# 章节分隔符 #==#title 单元测试
from novels import _detect_chapters, _chapter_slice
sep_text = ("前言内容两行\n#==#第一章 开端\n" + "甲" * 300
            + "\n#==#第二章 发展\n" + "乙" * 600 + "\n")
schs = _detect_chapters(sep_text)
check("分隔符章节数(前言+2章)", len(schs) == 3, str([c["t"] for c in schs]))
check("分隔符标题解析", [c["t"] for c in schs] == ["前言", "第一章 开端", "第二章 发展"],
      str(schs))
c1 = _chapter_slice(sep_text, schs, 1).strip()
c2 = _chapter_slice(sep_text, schs, 2).strip()
check("章节内容不含分隔符", "#==#" not in c1 and "#==#" not in c2, c1[:40])
check("第一章300字一页", len(c1) == 300 and len(_split_pages(c1)) == 1, str(len(c1)))
check("第二章600字分2页", len(c2) == 600
      and [len(p) for p in _split_pages(c2)] == [500, 100],
      str([len(p) for p in _split_pages(c2)]))

# ---- 3. 网页代理（在线） ----
# example.com 没有 robots.txt，按新规则会被拒；改用 iana.org（有 robots 且全允许）
r = s.get(BASE + "/browse", params={"url": "https://www.iana.org/domains/example"})
check("代理iana.org成功", "Example" in r.text, r.text[:300])
check("代理页面无脚本残留", "<script" not in r.text, r.text[:2000])
check("代理页面无样式残留", "style=" not in r.text and "<style" not in r.text, r.text)
check("代理页面无img", "<img" not in r.text, r.text)
check("代理页面小(%sKB)" % size_kb(r.text), size_kb(r.text) < 10, "")
check("响应禁缓存", r.headers.get("Cache-Control") == "no-store, max-age=0",
      str(r.headers.get("Cache-Control")))
links = re.findall(r'href="(/browse\?url=[^"]+)"', r.text)
check("包含原文链接或代理链接", len(links) >= 1 or "原文" in r.text, r.text[:300])

# 有外链的页面（iana.org 底部有大量外链）
if "iana.org" in r.text:
    links = re.findall(r'href="(/browse\?url=[^"]+)"', r.text)
    check("外链已重写为代理链接", any("iana.org" in u for u in links), r.text)
    check("链接文字保留", ("Domains" in r.text or "Protocols" in r.text), r.text[:300])
else:
    print("SKIP iana.org 外链测试（网络不可达或页面变更），已由单元测试覆盖")

# 无效地址
r = s.get(BASE + "/browse", params={"url": "http://127.0.0.1:1/x"})
check("内网地址被拦截", "不可访问" in r.text, r.text)
r = s.get(BASE + "/browse", params={"url": "http://no-such-host.invalid/x"})
check("不存在域名报错", ("抓取失败" in r.text or "不可访问" in r.text
                        or "返回错误" in r.text or "robots.txt" in r.text), r.text)

# 套娃自检：不能通过代理浏览本站自身
r = s.get(BASE + "/browse", params={"url": BASE + "/"})
check("禁止代理浏览本站", "不能通过代理浏览本站自身" in r.text, r.text[:200])
r = s.get(BASE + "/browse", params={"url": "http://localhost:8000/"})
check("禁止代理浏览本站(localhost)", "不能通过代理浏览本站自身" in r.text, r.text[:200])
r = s.get(BASE + "/browse", params={"url": "http://127.0.0.1:8000/"})
check("禁止代理浏览本站(127.0.0.1)", "不能通过代理浏览本站自身" in r.text, r.text[:200])

# 表单代理集成测试：起一个带表单的本地站点，经 /browse 提交并看到结果
import threading as _th
from http.server import BaseHTTPRequestHandler, HTTPServer

class _Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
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
time.sleep(0.4)
r = s.get(BASE + "/browse", params={"url": "http://127.0.0.1:5802/"})
check("本地站点被SSRF拦截", "不可访问" in r.text, r.text[:200])
import browse as _browse
from urllib.parse import quote as _uq
import app as _appmod
_tc = _appmod.app.test_client()
_orig_check = _browse._check_host
_orig_get = _browse._http_get
_browse._check_host = lambda u: True    # 进程内放行 5802（dev 服务进程不受影响）
_browse._http_get = requests.get        # 绕过 ssrfguard 直连本地 mock
try:
    _tc.get("/captcha.png")
    _tc.post("/login", data={"username": UNAME, "password": "pass1234",
                             "captcha": CAPTCHA_FIXED})
    # 表单首页：搜索框、按钮保留
    r2 = _tc.get("/browse?url=" + _uq("http://127.0.0.1:5802/", safe=""))
    check("代理页保留搜索框", 'name="q"' in r2.text, r2.text[:400])
    check("代理页保留提交按钮", 'type="submit"' in r2.text and "搜" in r2.text, r2.text[:400])
    check("代理表单action走代理", 'action="/browse"' in r2.text, r2.text[:400])
    check("hidden已并入代理目标", "hl%3Dzh" in r2.text or "hl=zh" in r2.text, r2.text[:400])
    # 表单提交：字段并入目标 URL，代理抓到结果页
    r2 = _tc.get("/browse?url=" + _uq("http://127.0.0.1:5802/search?q=功能机", safe=""))
    check("表单参数并入目标URL完成代理", "你的查询是：功能机" in r2.text, r2.text[:400])
finally:
    _browse._check_host = _orig_check
    _browse._http_get = _orig_get
    # mock 站留到 3b 之后再关：下面 ssrf_guard=False 用例要经它验证真的放行

# ---- 3b. 浏览策略开关（config.json browse 节） ----
# 进程内 test_client + 本地 mock 站，不依赖外网；write_cfg 会覆盖整个文件
def _reset_browse():
    _browse._CFG_CACHE["ts"] = 0
    _browse._ROBOTS_CACHE.clear()

_tc2 = _appmod.app.test_client()
_tc2.get("/captcha.png")
_tc2.post("/login", data={"username": UNAME, "password": "pass1234",
                          "captcha": CAPTCHA_FIXED})

# 基线：默认配置下本地 127.0.0.1:5802 会被 ssrfguard 拦
write_cfg()
_reset_browse()
r = _tc2.get("/browse?url=" + _uq("http://127.0.0.1:5802/", safe=""))
check("开关默认:本机地址被拦", "不可访问" in r.text, r.text[:200])

# ssrf_guard=False：127.0.0.1 放行（配合 _http_get mock 直连）
_orig_get2 = _browse._http_get
_browse._http_get = requests.get
try:
    # 关掉地址黑名单，但协议/端口/主机名校验仍保留（见 _check_host 文档），
    # 所以 mock 站的 5802 端口要显式加进 ssrf_ports
    write_cfg(browse={"ssrf_guard": False, "ssrf_ports": [80, 443, 8080, 5802]})
    _reset_browse()
    r = _tc2.get("/browse?url=" + _uq("http://127.0.0.1:5802/", safe=""))
    check("开关ssrf_guard=False放行本机", "主页" in r.text and "搜" in r.text, r.text[:300])

    # ssrf_ports 收窄为 80/443：8080 端口被拦
    write_cfg(browse={"ssrf_guard": False, "ssrf_ports": [80, 443]})
    _reset_browse()
    ok8080 = _browse._check_host("http://127.0.0.1:8080/")
    check("开关ssrf_ports收窄后8080被拦", not ok8080, str(ok8080))

    # respect_robots=False + robots_missing=allow：无 robots 的站点直接放
    write_cfg(browse={"ssrf_guard": False, "respect_robots": False})
    _reset_browse()
    allowed, why = _browse._allowed_by_robots("http://127.0.0.1:5802/")
    check("开关respect_robots=False跳过检查", allowed and why is None, str((allowed, why)))

    # robots_missing=allow：拉不到 robots 视为允许
    write_cfg(browse={"ssrf_guard": False, "robots_missing": "allow"})
    _reset_browse()
    allowed, why = _browse._allowed_by_robots("http://127.0.0.1:5802/")
    check("开关robots_missing=allow放行", allowed, str((allowed, why))[:200])

    # block_self=False：浏览本站自身不再被拦（mock 直连即可看到登录页内容）
    write_cfg(browse={"ssrf_guard": False, "respect_robots": False, "block_self": False})
    _reset_browse()
    r = _tc2.get("/browse?url=" + _uq(BASE + "/", safe=""))
    check("开关block_self=False允许套娃", "不能通过代理浏览本站自身" not in r.text,
          r.text[:200])

    # ssrf_fake_ip=False：198.18.0.0/15 回到默认拒绝
    write_cfg(browse={"ssrf_fake_ip": False})
    _reset_browse()
    okf = _browse._check_host("http://198.18.5.5/")
    check("开关ssrf_fake_ip=False拒绝fake-ip", not okf, str(okf))

    # 坏配置回退默认：类型错/值非法
    write_cfg(browse={"respect_robots": "yes", "robots_missing": "maybe",
                      "ssrf_ports": [0], "robots_ttl": -1, "block_self": 1,
                      "ssrf_guard": None, "robots_ua": ""})
    _reset_browse()
    cfgv = _browse._browse_cfg()
    check("开关坏配置回退默认", cfgv["respect_robots"] is True
          and cfgv["robots_missing"] == "deny" and cfgv["ssrf_ports"] == [80, 443, 8080]
          and cfgv["robots_ttl"] == 3600 and cfgv["block_self"] is True
          and cfgv["ssrf_guard"] is True and cfgv["robots_ua"] == "NokiaAssistantProxy",
          str(cfgv))
finally:
    _browse._http_get = _orig_get2
    write_cfg()
    _reset_browse()
_site_srv.shutdown()
_site_srv.server_close()

# ---- 4. AI 对话 ----
KEYS_PATH = os.path.join(BASE_DIR, "data", "api_keys.json")
CFG_PATH = os.path.join(BASE_DIR, "config.json")
orig_keys = open(KEYS_PATH, encoding="utf-8").read()
orig_cfg = open(CFG_PATH, encoding="utf-8").read()
try:
    # 临时换用测试密钥文件（免费组与 magpie 都指向本地 mock；
    # NVIDIA 组排第二，验证它会被排到列表最前并成为默认）
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump({
            "free_groups": [
                {"name": "MockFree", "base_url": "http://127.0.0.1:5801/v1",
                 "api_key": "test-key-123", "models": ["mock-a", "mock-b"]},
                {"name": "NVIDIA NIM", "base_url": "http://127.0.0.1:5801/v1",
                 "api_key": "test-key-123", "models": ["nv-h"]}],
            "magpie": {"name": "MockLocal", "base_url": "http://127.0.0.1:5801/v1",
                       "api_key": "test-key-123", "models": ["mock-b", "mag-x"]}
        }, f)

    r = requests.get(BASE + "/ai/")
    check("游客可进入AI页", "游客模式" in r.text and "免费·mock-a" in r.text, r.text)
    # NVIDIA 组排最前并默认选中
    opts_html = re.findall(r'<option value="([^"]+)"', r.text)
    check("NVIDIA模型排列表首位", opts_html and opts_html[0] == "free:nv-h", str(opts_html))
    check("NVIDIA模型默认选中", 'value="free:nv-h" selected' in r.text, r.text[:300])
    check("未登录进不了设置页",
          requests.get(BASE + "/ai/settings", allow_redirects=False).status_code == 302)

    # 个人接口（存于数据库）
    r = s.post(BASE + "/ai/settings", data={
        "base_url": "http://127.0.0.1:5801/v1", "api_key": "test-key-123",
        "model": "mock-a", "system_prompt": "你是一个助手", "temperature": "0.7"})
    check("保存AI设置", "已保存" in r.text, r.text)
    r = s.post(BASE + "/ai/settings", data={"do": "test", "base_url": "http://127.0.0.1:5801/v1",
                                            "api_key": "test-key-123"})
    check("测试连接成功", "连接成功" in r.text and "mock-a" in r.text, r.text)
    r = s.post(BASE + "/ai/settings", data={"do": "test", "base_url": "http://127.0.0.1:5801/v1",
                                            "api_key": "wrong"})
    check("错误密钥测试失败", "HTTP 401" in r.text, r.text)
    check("登录用户默认选中个人接口", "我的接口·mock-a" in s.get(BASE + "/ai/").text, "")

    # 偏好模型：保存后排在新会话列表首位并默认选中，发起新会话自动使用
    r = s.post(BASE + "/settings/pref_model", data={"model": "free:mock-b"})
    check("偏好模型保存成功", "偏好模型已保存" in r.text, r.text[:300])
    r = s.get(BASE + "/ai/")
    op = re.findall(r'<option value="([^"]+)"', r.text)
    check("偏好模型排列表首位", op and op[0] == "free:mock-b", str(op))
    check("偏好模型默认选中", 'value="free:mock-b" selected' in r.text, r.text[:300])
    r = s.post(BASE + "/ai/new", data={"content": "偏好模型会话"}, allow_redirects=False)
    purl = BASE + r.headers["Location"]
    time.sleep(3)
    r = s.get(purl)
    check("新会话自动用偏好模型", "模型=mock-b" in r.text, r.text[:400])
    s.post(BASE + "/settings/pref_model", data={"model": ""})
    r = s.get(BASE + "/ai/")
    check("清除偏好模型回落个人接口", 'value="personal" selected' in r.text, r.text[:300])

    r = s.post(BASE + "/ai/new", data={"content": "你好，第一条消息"}, allow_redirects=False)
    check("新会话创建", r.status_code == 302 and "/ai/c/" in r.headers.get("Location", ""))
    chat_url = BASE + r.headers["Location"]
    time.sleep(0.3)
    r0 = s.get(chat_url)
    pending = ("AI 正在生成" in r0.text) or ("正在输出" in r0.text)
    time.sleep(3)
    r = s.get(chat_url)
    check("后台生成完成可刷新查看", "收到你的消息" in r.text and "第二行用于测试换行渲染" in r.text, r.text)
    check("生成是异步的(先pending后完成)", pending, r0.text)
    check("多行转<br>", "第二行用于测试换行渲染。" in r.text and "<br>" in r.text, r.text)
    check("新会话默认用个人接口模型", "模型=mock-a" in r.text, r.text)
    check("显示所用模型标签", "模型: 我的接口" in r.text, r.text)
    check("AI回复渲染Markdown粗体", "<b>粗体</b>" in r.text, r.text[:600])
    check("AI回复渲染Markdown代码", "<code>code</code>" in r.text, r.text[:600])
    check("AI回复不显示原始Markdown符号",
          "**粗体**" not in r.text and "`code`" not in r.text, r.text[:600])
    check("用户消息绿底", 'style="background-color:#99FF9E"' in r.text, r.text[:400])
    check("AI消息蓝底", 'style="background-color:#99C7FF"' in r.text, r.text[:400])
    check("对话页面小(%sKB)" % size_kb(r.text), size_kb(r.text) < 10, "")

    # 上一轮指定的模型成为下一轮默认并置顶
    r = s.post(chat_url + "/send", data={"content": "第二条", "model": "free:mock-b"},
               allow_redirects=False)
    time.sleep(3)
    r = s.get(chat_url)
    check("续聊成功", "「第二条」" in r.text, r.text)
    check("续聊用所选模型", "模型: 免费·mock-b" in r.text, r.text[:400])
    opts_html = re.findall(r'<option value="([^"]+)"', r.text)
    check("上次所选模型排列表首位", opts_html and opts_html[0] == "free:mock-b", str(opts_html))
    check("上次所选模型默认选中", 'value="free:mock-b" selected' in r.text, r.text[:300])
    # 不带模型再发一条：沿用会话上次的模型（mock-b）
    r = s.post(chat_url + "/send", data={"content": "第三条不带模型"})
    time.sleep(3)
    r = s.get(chat_url)
    check("不带模型沿用上次选择", "模型: 免费·mock-b" in r.text, r.text[:400])
    check("聊天页有跳转锚点", 'href="#m' in r.text and 'id="m' in r.text, r.text[:300])
    m_last = re.search(r'href="#m(\d+)"', r.text)
    m_anchor = re.search(r'id="m(\d+)"', r.text)
    check("锚点指向最后一条用户消息", m_last and m_anchor and m_last.group(1) == m_anchor.group(1),
          r.text[:300])
    check("聊天页手动刷新文案", "手动刷新" in r.text and "刷新本页" not in r.text, r.text[:300])
    # 用户消息不按 Markdown 渲染（保持原文）
    s.post(chat_url + "/send", data={"content": "**用户粗体**", "model": "free:mock-a"})
    time.sleep(3)
    r = s.get(chat_url)
    check("用户消息不转Markdown", "<b>你:</b> **用户粗体**" in r.text, r.text[:800])

    # 游客：免登录使用免费模型
    g = requests.Session()
    r = g.post(BASE + "/ai/new", data={"content": "游客提问", "model": "free:mock-a"},
               allow_redirects=False)
    check("游客发起新会话", r.status_code == 302 and "/ai/c/" in r.headers.get("Location", ""),
          r.text[:200])
    gchat = BASE + r.headers["Location"]
    time.sleep(3)
    r = g.get(gchat)
    check("游客免登录使用免费模型", "模型=mock-a" in r.text and "收到你的消息" in r.text, r.text[:400])
    check("游客页显示免费模型标签", "模型: 免费·mock-a" in r.text, r.text[:400])
    check("游客历史会话可见", "游客提问" in g.get(BASE + "/ai/").text, "")
    r = g.post(gchat + "/send", data={"content": "游客第二条", "model": "free:mock-b"},
               allow_redirects=False)
    time.sleep(3)
    r = g.get(gchat)
    check("游客切换免费模型", "模型=mock-b" in r.text, r.text[:400])

    # 会话隔离：登录用户与游客互不可见
    gid = int(gchat.rstrip("/").split("/")[-1])
    check("登录用户看不到游客会话", s.get(BASE + "/ai/c/%d" % gid).status_code == 404)
    check("游客看不到登录用户会话", g.get(chat_url).status_code == 404)

    # 非特权用户请求 magpie 模型 → 静默回退免费模型
    s2 = requests.Session()
    s2.get(BASE + "/captcha.png")
    s2.post(BASE + "/register", data={"username": "用户二" + SUFFIX, "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED})
    r = s2.post(BASE + "/ai/new", data={"content": "普通用户消息", "model": "magpie:mock-b"},
                allow_redirects=False)
    time.sleep(3)
    r = s2.get(BASE + r.headers["Location"])
    check("非特权用户magpie回退免费模型", "模型=nv-h" in r.text and "模型=mock-b" not in r.text,
          r.text[:400])

    # 特权用户（config.json）可用 magpie
    write_cfg(privileged_users=["用户二" + SUFFIX])
    check("特权用户页可见本地模型", "本地·mag-x" in s2.get(BASE + "/ai/").text, "")
    r = s2.post(BASE + "/ai/new", data={"content": "特权消息", "model": "magpie:mock-b"},
                allow_redirects=False)
    time.sleep(3)
    r = s2.get(BASE + r.headers["Location"])
    check("特权用户magpie生成成功", "模型=mock-b" in r.text, r.text[:400])
    write_cfg()
    check("取消特权后看不到本地模型", "本地·" not in s2.get(BASE + "/ai/").text, "")

    # 内置模型密钥全部失效时给出明确错误
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump({}, f)
    r = s2.post(BASE + "/ai/new", data={"content": "错误测试", "model": "free:mock-a"},
                allow_redirects=False)
    err_url = BASE + r.headers["Location"]
    time.sleep(1.5)
    r = s2.get(err_url)
    check("模型不可用给明确错误", "不可用或无权限" in r.text, r.text[:400])
    check("失败可重试按钮存在", "重试" in r.text, r.text[:400])

    # ---- 4b. 隐私密码（测试功能，进程内 test_client）----
    import sqlite3 as _sql
    import secure as _secure
    _tcp = _appmod.app.test_client()
    _tcp.get("/captcha.png")
    _tcp.post("/login", data={"username": UNAME, "password": "pass1234",
                              "captcha": CAPTCHA_FIXED})

    def _q(sql, args=()):
        con = _sql.connect(os.path.join(BASE_DIR, "data", "nokia.db"))
        try:
            return con.execute(sql, args).fetchone()
        finally:
            con.close()

    uid = _q("SELECT id FROM users WHERE username=?", (UNAME,))[0]
    _q_msg = ("SELECT content FROM messages WHERE conv_id IN "
              "(SELECT id FROM conversations WHERE user_id=?) "
              "AND role='user' ORDER BY id LIMIT 1")
    plain0 = _q(_q_msg, (uid,))[0]
    plain_title = _q("SELECT title FROM conversations WHERE user_id=? "
                     "ORDER BY id LIMIT 1", (uid,))[0]
    r = _tcp.post("/settings/passwd",
                  data={"do": "set", "passwd": "1234", "passwd2": "1234"},
                  follow_redirects=True)
    check("设置隐私密码", "隐私密码已设置" in r.text, r.text[:300])
    enc_msg = _q(_q_msg, (uid,))[0]
    check("AI消息加密存储",
          enc_msg.startswith("passwd_") and plain0 not in enc_msg, enc_msg[:60])
    enc_title = _q("SELECT title FROM conversations WHERE user_id=? "
                   "ORDER BY id LIMIT 1", (uid,))[0]
    check("会话标题加密存储", enc_title.startswith("passwd_"), enc_title[:60])

    # 驱逐解锁密钥 → AI 页只剩解锁表单
    _secure.forget_key(uid)
    r = _tcp.get("/ai/")
    check("锁定后AI页只显示解锁表单",
          "隐私密码" in r.text and 'name="passwd"' in r.text, r.text[:400])
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "0000", "next": "/ai/"},
                  follow_redirects=True)
    check("错误隐私密码被拒", "密码错误" in r.text, r.text[:300])
    _tcp.post("/settings/passwd",
              data={"do": "unlock", "passwd": "1234", "next": "/ai/"},
              follow_redirects=True)
    r = _tcp.get("/ai/")
    check("正确密码解锁后可进AI页",
          "AI 对话" in r.text and "隐私密码" not in r.text, r.text[:400])
    check("解锁后标题解密可见", plain_title in r.text, r.text[:500])
    conv_id = _q("SELECT id FROM conversations WHERE user_id=? "
                 "ORDER BY id DESC LIMIT 1", (uid,))[0]
    r = _tcp.get("/ai/c/%d" % conv_id)
    check("解锁后消息解密可读", "收到你的消息" in r.text, r.text[:500])

    # 20 分钟无活动 → 密钥过期
    key, _ts = _secure._KEYS[uid]
    _secure._KEYS[uid] = (key, time.time() - _secure.EVICTION - 1)
    r = _tcp.get("/ai/")
    check("20分钟无活动自动锁定",
          "隐私密码" in r.text and 'name="passwd"' in r.text, r.text[:400])

    # 修改密码：旧密码重包密钥，记录不重新加密
    _tcp.post("/settings/passwd",
              data={"do": "unlock", "passwd": "1234", "next": "/settings"},
              follow_redirects=True)
    r = _tcp.post("/settings/passwd",
                  data={"do": "change", "old": "1234", "passwd": "5678"},
                  follow_redirects=True)
    check("修改隐私密码", "隐私密码已修改" in r.text, r.text[:300])
    _secure.forget_key(uid)
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "1234", "next": "/ai/"},
                  follow_redirects=True)
    check("修改后旧密码失效", "密码错误" in r.text, r.text[:300])
    r = _tcp.post("/settings/passwd",
                  data={"do": "unlock", "passwd": "5678", "next": "/ai/"},
                  follow_redirects=True)
    r = _tcp.get("/ai/")
    check("修改后新密码可解锁", "AI 对话" in r.text, r.text[:300])

    # 解除：记录解密回明文，密钥字段清空
    r = _tcp.post("/settings/passwd",
                  data={"do": "clear", "passwd": "5678"},
                  follow_redirects=True)
    check("解除隐私密码", "隐私密码已解除" in r.text, r.text[:300])
    after_msg = _q(_q_msg, (uid,))[0]
    check("解除后消息恢复明文", after_msg == plain0, after_msg[:80])
    after_title = _q("SELECT title FROM conversations WHERE user_id=? "
                     "ORDER BY id LIMIT 1", (uid,))[0]
    check("解除后标题恢复明文", after_title == plain_title, after_title[:80])
    pa = _q("SELECT passwd_a FROM users WHERE id=?", (uid,))[0]
    check("解除后密钥字段清空", pa == "", pa[:40])
finally:
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        f.write(orig_keys)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        f.write(orig_cfg)
check("AI密钥与配置已还原", open(KEYS_PATH, encoding="utf-8").read() == orig_keys
      and open(CFG_PATH, encoding="utf-8").read() == orig_cfg, "")

# ---- 4c. 数据备份 / 恢复 / 注销 ----
import io as _io
import sqlite3 as _sql2
import zipfile as _zip

BUSER = "备份用户" + SUFFIX
bu = requests.Session()
bu.get(BASE + "/captcha.png")
bu.post(BASE + "/register", data={"username": BUSER, "password": "pass1234",
                                  "captcha": CAPTCHA_FIXED}, allow_redirects=False)
bu.post(BASE + "/novel/upload",
        files={"novel_file": ("b.txt", "第1章 开端\n备份正文。\n".encode("utf-8"),
                              "text/plain")},
        data={"title": "备份小说"})
bu.post(BASE + "/ai/settings",
        data={"base_url": "http://127.0.0.1:5801/v1", "api_key": "secret-key",
              "model": "mock-a", "system_prompt": "", "temperature": "0.7"})
bu.post(BASE + "/ai/new", data={"content": "备份会话"}, allow_redirects=False)
time.sleep(0.5)
r = bu.get(BASE + "/settings")
check("设置页有备份与注销区",
      "数据备份" in r.text and "下载备份" in r.text and "注销账号" in r.text, r.text[:500])

# 未设隐私密码：直接下载
r = bu.get(BASE + "/settings/backup")
check("无密码可直接下载备份",
      r.status_code == 200 and r.content[:2] == b"PK"
      and "attachment" in r.headers.get("Content-Disposition", ""),
      r.headers.get("Content-Type"))
backup_zip = r.content
_z = _zip.ZipFile(_io.BytesIO(backup_zip))
_names = _z.namelist()
_dj = json.loads(_z.read("data.json").decode("utf-8"))
check("备份含data.json与小说文件",
      "data.json" in _names and any(n.startswith("novels/") for n in _names), str(_names))
check("备份元数据完整",
      len(_dj.get("novels") or []) == 1 and len(_dj.get("conversations") or []) == 1
      and len(_dj.get("messages") or []) >= 2,
      str({k: len(v) if isinstance(v, list) else v for k, v in _dj.items()})[:300])
check("备份不含明文接口密钥",
      "secret-key" not in _z.read("data.json").decode("utf-8")
      and all("api_key" not in a for a in (_dj.get("ai_settings") or [])), "")

# 改动数据后再恢复，验证整账号覆盖
bu.post(BASE + "/novel/upload",
        data={"title": "多余小说", "content": "第1章 多余\n内容。"})
bu.post(BASE + "/ai/new", data={"content": "多余会话"}, allow_redirects=False)
time.sleep(0.5)
r = bu.post(BASE + "/settings/restore",
            files={"file": ("backup.zip", backup_zip, "application/zip")},
            allow_redirects=True)
check("上传恢复成功", "数据已恢复" in r.text, r.text[:300])
r = bu.get(BASE + "/novel")
check("恢复后小说数量还原", "备份小说" in r.text and "多余小说" not in r.text, r.text[:400])
r = bu.get(BASE + "/ai/")
check("恢复后会话数量还原", "备份会话" in r.text and "多余会话" not in r.text, r.text[:400])

# 设隐私密码：下载与恢复都要先验密
bu.post(BASE + "/settings/passwd",
        data={"do": "set", "passwd": "2468", "passwd2": "2468"}, allow_redirects=True)
r = bu.get(BASE + "/settings/backup")
check("设密后下载需密码", "下载失败" in r.text, r.text[:200])
r = bu.get(BASE + "/settings/backup", params={"passwd": "0000"})
check("错误隐私密码不能下载", "下载失败" in r.text, r.text[:200])
r = bu.get(BASE + "/settings/backup", params={"passwd": "2468"})
check("正确隐私密码可下载", r.status_code == 200 and r.content[:2] == b"PK", r.status_code)
r = bu.post(BASE + "/settings/restore",
            files={"file": ("backup.zip", backup_zip, "application/zip")},
            data={"passwd": "0000"}, allow_redirects=True)
check("错误隐私密码不能恢复", "恢复失败" in r.text, r.text[:200])

# 注销：需用户名确认，删除后账号与数据全部消失
_con = _sql2.connect(os.path.join(BASE_DIR, "data", "nokia.db"))
uid_b = _con.execute("SELECT id FROM users WHERE username=?", (BUSER,)).fetchone()[0]
conv_ids = [x[0] for x in _con.execute(
    "SELECT id FROM conversations WHERE user_id=?", (uid_b,))]
nov_ids = [x[0] for x in _con.execute(
    "SELECT id FROM novels WHERE owner_id=?", (uid_b,))]
_con.close()
r = bu.post(BASE + "/settings/delete", data={"confirm": "错误的用户名"},
            allow_redirects=True)
check("注销需用户名确认", "注销失败" in r.text, r.text[:200])
r = bu.post(BASE + "/settings/delete", data={"confirm": BUSER},
            allow_redirects=True)
check("注销成功", "账号已注销" in r.text, r.text[:300])
_con = _sql2.connect(os.path.join(BASE_DIR, "data", "nokia.db"))
try:
    left = {
        "users": _con.execute("SELECT COUNT(*) FROM users WHERE id=?",
                              (uid_b,)).fetchone()[0],
        "conversations": _con.execute("SELECT COUNT(*) FROM conversations WHERE user_id=?",
                                      (uid_b,)).fetchone()[0],
        "novels": _con.execute("SELECT COUNT(*) FROM novels WHERE owner_id=?",
                               (uid_b,)).fetchone()[0],
        "rss": _con.execute("SELECT COUNT(*) FROM rss_feeds WHERE user_id=?",
                            (uid_b,)).fetchone()[0],
    }
    if conv_ids:
        marks = ",".join(["?"] * len(conv_ids))
        left["messages"] = _con.execute(
            "SELECT COUNT(*) FROM messages WHERE conv_id IN (%s)" % marks,
            conv_ids).fetchone()[0]
    else:
        left["messages"] = 0
finally:
    _con.close()
check("注销后数据全部删除", all(v == 0 for v in left.values()), str(left))
check("注销后小说文件删除",
      not nov_ids or not os.path.exists(
          os.path.join(BASE_DIR, "data", "novels", "%d.txt" % nov_ids[0])), "")
bu.get(BASE + "/captcha.png")
r = bu.post(BASE + "/login", data={"username": BUSER, "password": "pass1234",
                                   "captcha": CAPTCHA_FIXED})
check("注销后无法登录", "用户名或密码错误" in r.text, r.text[:200])

# ---- 5. 云小说 ----
# 未登录上传被拒
r = requests.get(BASE + "/novel/upload", allow_redirects=False)
check("未登录上传跳转登录", r.status_code == 302 and "/login" in r.headers.get("Location", ""))
# 未登录书架提示
r = requests.get(BASE + "/novel")
check("未登录书架提示登录", "无需登录" in r.text or "登录" in r.text, r.text)

BOOK_TITLE = "我的测试小说" + SUFFIX
with open("/tmp/test_novel_utf8.txt", "rb") as f:
    r = s.post(BASE + "/novel/upload",
               files={"novel_file": ("测试小说.txt", f, "text/plain")},
               data={"title": BOOK_TITLE}, allow_redirects=False)
check("上传UTF-8小说", r.status_code == 302 and "/n/" in r.headers.get("Location", ""),
      str(r.status_code))
view_url = BASE + r.headers["Location"]
code = r.headers["Location"].split("/n/")[1]
r = s.get(view_url)
check("书名正确", BOOK_TITLE in r.text, r.text)
check("识别出3章", "共3章" in r.text, r.text)
check("显示分享链接", "/n/" + code in r.text, r.text)

# 未登录凭链接阅读
anon = requests.Session()
r = anon.get(BASE + "/n/" + code)
check("免登录打开分享链接", BOOK_TITLE in r.text and "开始阅读" in r.text, r.text)
check("免登录页面不显示删除", "删除此书" not in r.text, r.text)
r = anon.get(BASE + "/n/" + code + "/chapters")
check("目录3章", r.text.count("read?c=") == 3, r.text)
for c, p in [(0, 1), (1, 1), (2, 2)]:
    r = anon.get(BASE + "/n/%s/read?c=%d&p=%d" % (code, c, p))
    check("读第%d章第%d页" % (c + 1, p), r.status_code == 200 and "第%d章" % (c + 1) in r.text, r.text[:500])
check("阅读页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))

# GBK 编码
GBK_TITLE = "GBK小说" + SUFFIX
with open("/tmp/test_novel_gbk.txt", "rb") as f:
    r = s.post(BASE + "/novel/upload",
               files={"novel_file": ("GBK小说.txt", f, "text/plain")},
               data={"title": GBK_TITLE}, allow_redirects=False)
gcode = r.headers["Location"].split("/n/")[1]
r = anon.get(BASE + "/n/%s/read?c=0&p=1" % gcode)
check("GBK小说正确解码", "测试章节标题" in r.text, r.text[:500])

# 删除 GBK 小说（从书架解析其编号）
r = s.get(BASE + "/novel")
m = re.search(r'href="/n/%s".*?href="/novel/(\d+)/delete"' % gcode, r.text, re.S)
check("书架列出GBK小说", m is not None, r.text)
nid = m.group(1) if m else "0"
r = s.get(BASE + "/novel/%s/delete" % nid)
check("删除确认页", "删除确认" in r.text, r.text)
r = s.post(BASE + "/novel/%s/delete" % nid)
check("删除后链接失效", requests.get(BASE + "/n/" + gcode).status_code == 404)
r = s.get(BASE + "/novel")
check("书架不再显示已删小说", GBK_TITLE not in r.text, r.text)

# ---- 5c. 章节分隔符 #==#title 与阅读进度 ----
sep_novel = ("序言文字\n#==#第一章 开端\n" + "甲" * 300
             + "\n#==#第二章 发展\n" + "乙" * 600)
r = s.post(BASE + "/novel/upload", data={"title": "分隔符小说", "content": sep_novel},
           allow_redirects=False)
scode = r.headers["Location"].split("/n/")[1]
r = s.get(BASE + "/n/%s/chapters" % scode)
check("目录显示分隔符章节", "前言" in r.text and "第一章 开端" in r.text
      and "第二章 发展" in r.text, r.text)
r = s.get(BASE + "/n/%s/read?c=2&p=2" % scode)
check("600字章节第2页存在", "第2/2页" in r.text, r.text[:300])
# 登录用户进度入库
r = s.get(BASE + "/n/%s" % scode)
check("书页显示继续阅读", "继续阅读" in r.text and "c=2&p=2" in r.text, r.text)
check("进度标签含章节与页码", "第二章 发展 第2页" in r.text, r.text)
r = s.get(BASE + "/novel")
check("书架显示继续阅读", "继续阅读" in r.text, r.text)
# 游客进度存会话
g2 = requests.Session()
g2.get(BASE + "/n/%s/read?c=1&p=1" % scode)
r = g2.get(BASE + "/n/%s" % scode)
check("游客进度保存在会话", "继续阅读" in r.text and "c=1&p=1" in r.text, r.text)
# 清理
mid = re.search(r"/novel/(\d+)/delete", s.get(BASE + "/n/%s" % scode).text).group(1)
s.post(BASE + "/novel/%s/delete" % mid)

# ---- 5d. 同名书分段追加 ----
seg1 = "#==#第一章 A\n" + "一" * 500 + "\n#==#第二章 B\n" + "二" * 500
r = s.post(BASE + "/novel/upload", data={"title": "分段书", "content": seg1},
           allow_redirects=False)
code_a = r.headers["Location"].split("/n/")[1]
seg2 = "#==#第三章 C\n" + "三" * 500
r = s.post(BASE + "/novel/upload", data={"title": "分段书", "content": seg2},
           allow_redirects=False)
check("同名上传跳同一本书", r.headers["Location"].split("/n/")[1] == code_a,
      r.headers.get("Location", ""))
r = s.get(BASE + "/n/%s/chapters" % code_a)
check("分段后章节合并", "第一章 A" in r.text and "第二章 B" in r.text
      and "第三章 C" in r.text, r.text)
check("书架只显示一本分段书", s.get(BASE + "/novel").text.count("分段书") == 1, "")
r = s.get(BASE + "/n/%s/read?c=2&p=1" % code_a)
check("追加的章节可阅读", "三" in r.text, r.text[:200])
r = s.post(BASE + "/novel/upload", data={"title": "分段书二", "content": "另一本"},
           allow_redirects=False)
check("不同名新建一本", r.headers["Location"].split("/n/")[1] != code_a, "")
# 清理
for c2 in (code_a, r.headers["Location"].split("/n/")[1]):
    m2 = re.search(r"/novel/(\d+)/delete", s.get(BASE + "/n/%s" % c2).text)
    if m2:
        s.post(BASE + "/novel/%s/delete" % m2.group(1))

# ---- 5b. 账号容量：三功能共享 10MB，特权用户无上限 ----
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
orig_cfg = open(CONFIG_PATH, encoding="utf-8").read()
orig_keys5 = open(KEYS_PATH, encoding="utf-8").read()
try:
    qname = "配额用户" + SUFFIX
    sq = requests.Session()
    sq.get(BASE + "/captcha.png")
    sq.post(BASE + "/register", data={"username": qname, "password": "pass1234",
                                      "captcha": CAPTCHA_FIXED})
    r = sq.get(BASE + "/novel/upload")
    check("上传页显示配额", "已用 0KB / 10240KB" in r.text, r.text)

    # AI 消息也占容量：先发一条较长的消息（约 2KB 字节）
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump({
            "free_groups": [{"name": "MockFree", "base_url": "http://127.0.0.1:5801/v1",
                             "api_key": "test-key-123", "models": ["mock-a", "mock-b"]}],
            "magpie": {"name": "MockLocal", "base_url": "http://127.0.0.1:5801/v1",
                       "api_key": "test-key-123", "models": ["mock-b", "mag-x"]}
        }, f)
    r = sq.post(BASE + "/ai/new", data={"content": "容" * 700}, allow_redirects=False)
    ai_url = BASE + r.headers["Location"]
    time.sleep(3)
    r = sq.get(ai_url)
    check("AI消息计入前可生成", "收到你的消息" in r.text, r.text[:300])
    r = sq.get(BASE + "/novel/upload")
    used_kb2 = int(re.search(r"已用 (\d+)KB", r.text).group(1))
    check("AI对话计入共享容量", used_kb2 >= 2, r.text)

    # RSS 订阅计入共享容量（直接单元验证 quota.used_bytes 的 SQL 口径）
    import sqlite3 as _sq3
    import quota as _qmod
    from db import DB_PATH as _DBP
    _con = _sq3.connect(_DBP)
    _con.row_factory = _sq3.Row
    _uid = _con.execute("SELECT id FROM users WHERE username=?", (qname,)).fetchone()["id"]
    _before = _qmod.used_bytes(_con, _uid)
    _con.execute("INSERT INTO rss_feeds(user_id,title,url,created_at) "
                 "VALUES(?,?,?,?)", (_uid, "测试源", "http://example.com/feed",
                                    "2026-01-01 00:00"))
    _con.commit()
    _after = _qmod.used_bytes(_con, _uid)
    _con.execute("DELETE FROM rss_feeds WHERE user_id=?", (_uid,))
    _con.commit()
    _con.close()
    _rss_bytes = len("测试源".encode("utf-8")) + len("http://example.com/feed".encode("utf-8"))
    check("RSS订阅计入共享容量", _after - _before == _rss_bytes,
          str(_after - _before))

    big1 = b"a" * (10230 * 1024)   # 约 10MB 减 10KB；AI 消息约 2KB，余量不足一条上限消息
    r = sq.post(BASE + "/novel/upload",
                files={"novel_file": ("big1.txt", big1, "text/plain")},
                data={"title": "大书一"}, allow_redirects=False)
    check("普通用户上传近10MB成功", r.status_code == 302, str(r.status_code))

    big2 = b"b" * (1024 * 1024)   # 1MB，累计将超 10MB
    r = sq.post(BASE + "/novel/upload",
                files={"novel_file": ("big2.txt", big2, "text/plain")},
                data={"title": "大书二"}, allow_redirects=False)
    check("超10MB被拒绝", r.status_code == 200 and "超出账号容量" in r.text, r.text)
    check("拒绝页显示总额", "10MB（10240KB）" in r.text, r.text)

    # AI 发送同样受共享容量限制：余量不足 16KB（消息上限 8000 字符），即被拦
    r = sq.post(ai_url + "/send", data={"content": "再" * 8000},
                allow_redirects=False)
    check("超限后AI发送被拦", "超出账号容量" in r.text, r.text[:300])

    r = sq.get(BASE + "/novel")
    used_kb3 = int(re.search(r"已用 (\d+)KB / 10240KB", r.text).group(1))
    check("书架显示已用容量", 10230 <= used_kb3 <= 10235, r.text)

    # 写入 config.json 成为特权用户（不重启服务，应即时生效）
    write_cfg(privileged_users=[qname])
    r = sq.post(BASE + "/novel/upload",
                files={"novel_file": ("big2.txt", big2, "text/plain")},
                data={"title": "大书二"}, allow_redirects=False)
    check("特权用户不受限制(免重启生效)", r.status_code == 302, r.text[:300])
    r = sq.get(BASE + "/novel/upload")
    check("特权用户上传页显示无限制", "容量无限制" in r.text, r.text)
    r = sq.get(BASE + "/novel")
    check("特权用户书架显示无限制", "容量无限制" in r.text, r.text)
    r = sq.get(BASE + "/rss")
    check("特权用户RSS页显示无限制", "容量无限制" in r.text, r.text[:300])
    r = sq.post(ai_url + "/send", data={"content": "特权再发"}, allow_redirects=False)
    time.sleep(3)
    check("特权用户AI发送不受限", sq.get(ai_url).status_code == 200, "")

    # 清理大书，保持测试数据体积可控
    r = sq.get(BASE + "/novel")
    for nid2 in set(re.findall(r'href="/novel/(\d+)/delete"', r.text)):
        sq.post(BASE + "/novel/%s/delete" % nid2)
    check("清理配额测试大书", "大书一" not in sq.get(BASE + "/novel").text, "")
finally:
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        f.write(orig_keys5)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        f.write(orig_cfg)
check("config.json已还原", json.loads(open(CONFIG_PATH, encoding="utf-8").read())
      == json.loads(orig_cfg), "")

# ---- 6. 网页搜索（并入浏览页，SearXNG API，本地 docker 实例 127.0.0.1:8888）----
r = s.get(BASE + "/browse")
check("浏览页有搜索框", 'action="/browse/search"' in r.text
      and "wiby" not in r.text, r.text[:300])
r = s.get(BASE + "/browse/search", params={"q": "诺基亚"})
check("浏览页搜索原地返回结果", "搜索结果" in r.text and "/browse?url=" in r.text,
      r.text[:300])
check("搜索结果页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
r = s.get(BASE + "/browse/search")
check("空关键词回浏览页", "快捷入口" in r.text and "搜索结果" not in r.text,
      r.text[:300])
r = s.get(BASE + "/search")
check("独立搜索页已移除", r.status_code == 404, str(r.status_code))
check("导航无搜索入口", 'href="/search"' not in s.get(BASE + "/").text, "")

# ---- 6b. 天气（Open-Meteo，外部免费接口）----
r = s.get(BASE + "/weather")
check("天气页可访问", ("Open-Meteo" in r.text and "地名:" in r.text)
      or "我的地点" in r.text, r.text[:300])
r = s.get(BASE + "/weather", params={"q": "北京"})
check("天气地名搜索有结果", ("候选" in r.text and "href=\"/weather?p=" in r.text)
      or "现在:" in r.text, r.text[:300])
r = s.get(BASE + "/weather", params={"p": "北京|39.9075|116.39723"})
check("天气展示当前天气", "现在:" in r.text and "°C" in r.text, r.text[:300])
check("天气展示三天预报", "2026-" in r.text and " ~ " in r.text, r.text[:300])
check("天气页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
check("天气页无CSS/JS", "<script" not in r.text and "<style" not in r.text, "")
r = requests.get(BASE + "/weather", allow_redirects=False)
check("未登录进不了天气页", r.status_code in (302, 308), str(r.status_code))

# ---- 6b-2. 天气：保存地点，进界面直接看 ----
r = s.post(BASE + "/weather/save",
           data={"p": "北京|39.9075|116.39723|北京|中国"},
           allow_redirects=True)
check("保存地点成功", "我的地点" in r.text and "北京" in r.text, r.text[:300])
r = s.get(BASE + "/weather")
check("进界面直接看已存天气", "现在:" in r.text and "°C" in r.text, r.text[:300])
check("已存地点展示带删除", "删除此地点" in r.text, r.text[:400])
check("已存地点页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
# 重复保存被拦
r = s.post(BASE + "/weather/save",
           data={"p": "北京|39.9075|116.39723|北京|中国"},
           allow_redirects=True)
check("重复保存被拦", "已经保存" in r.text, r.text[:300])
# 坏参数被拦
r = s.post(BASE + "/weather/save", data={"p": "坏参数"}, allow_redirects=True)
check("保存坏参数被拦", "地点参数无效" in r.text, r.text[:300])
# 无效地点编号
r = s.get(BASE + "/weather", params={"pid": "99999"})
check("无效地点编号被拦", "没有这个已存地点" in r.text, r.text[:300])
# 删除后回到查询页
pid = re.search(r'/weather/del/(\d+)', s.get(BASE + "/weather").text)
if pid:
    r = s.get(BASE + "/weather/del/" + pid.group(1), allow_redirects=True)
    check("删除地点成功", "我的地点" not in r.text and "现在:" not in r.text,
          r.text[:300])
else:
    check("找到已存地点的删除链接", False, "未找到 /weather/del/ 链接")

# ---- 6c. RSS 阅读器（本地 mock 源 + 进程内 test_client）----
import threading as _th2
from http.server import BaseHTTPRequestHandler, HTTPServer

_RSS_ITEMS = "".join(
    "<item><title>第%d条<b>加粗</b>新闻</title><link>http://example.com/n%d</link>"
    "<description><![CDATA[<p>第%d条<i>内容</i>，含HTML标签。</p>]]></description>"
    "<pubDate>%s</pubDate></item>"
    % (i, i, i, "Fri, 05 Dec 2026 10:%02d:00 +0800" % (i % 60))
    for i in range(1, 21))  # 20 条 → 8/页 → 3 页
_RSS_BODY = ('<?xml version="1.0" encoding="utf-8"?>'
             '<rss version="2.0"><channel><title>Mock资讯</title></channel>'
             + _RSS_ITEMS + "</rss>").encode()

class _Feed(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.path == "/robots.txt":  # 全允许，通过 robots 检查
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
_th2.Thread(target=_feed_srv.serve_forever, daemon=True).start()
time.sleep(0.3)

import rss as _rssmod
_rss0 = dict(_rssmod._CACHE)
try:
    _rssmod._CACHE.clear()
    # 未登录被拦
    r = requests.get(BASE + "/rss", allow_redirects=False)
    check("未登录进不了RSS页", r.status_code in (302, 308), str(r.status_code))
    # 列表页可访问
    r = s.get(BASE + "/rss")
    check("RSS列表页可访问", "RSS阅读" in r.text and "添加订阅" in r.text, r.text[:300])
    # 单元：HTML 剥离（标签去掉、实体反转义、空白压缩、汉字间空格合并）
    _st = _rssmod._strip_html("<p>你好<b>世界</b>&amp;&nbsp;朋友</p>")
    check("RSS单元:剥离HTML标签", _st == "你好世界 & 朋友", _st)
    # 进程内 test_client + 放行本地 mock 源
    _tc3 = _appmod.app.test_client()
    _tc3.get("/captcha.png")
    _tc3.post("/login", data={"username": UNAME, "password": "pass1234",
                              "captcha": CAPTCHA_FIXED})
    _oc3 = _browse._check_host
    _og3 = _browse._http_get
    _rssmod._check_host = lambda u: True
    _rssmod._http_get = requests.get
    _browse._check_host = lambda u: True   # robots 拉取也走 _http_get
    _browse._http_get = requests.get
    _browse._ROBOTS_CACHE.clear()
    try:
        # 添加订阅（名称留空 → 自动取源标题）
        r = _tc3.post("/rss/add", data={"url": "http://127.0.0.1:5803/"},
                      follow_redirects=True)
        check("RSS添加订阅成功", "Mock资讯" in r.text and "退订" in r.text, r.text[:300])
        fidm = re.search(r"/rss/feed/(\d+)", r.text).group(1)
        # 条目页：标题、剥离后的正文、分页
        r = _tc3.get("/rss/feed/" + fidm)
        check("RSS条目页显示标题", "第1条加粗新闻" in r.text, r.text[:300])
        check("RSS正文剥离HTML", "<i>内容</i>" not in r.text and "含HTML标签" in r.text,
              r.text[:300])
        check("RSS分页共3页", "第1/3页" in r.text and "下一页" in r.text, r.text[:300])
        r = _tc3.get("/rss/feed/%s?page=3" % fidm)
        check("RSS末页无下一页", "第3/3页" in r.text and "下一页" not in r.text, r.text[:300])
        r = _tc3.get("/rss/feed/%s?page=99" % fidm)
        check("RSS越界页回末页", "第3/3页" in r.text, r.text[:200])
        check("RSS条目页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
        check("RSS条目页无CSS/JS", "<script" not in r.text and "<style" not in r.text, "")
        # 抓取失败路径：端口不通
        r = _tc3.post("/rss/add", data={"url": "http://127.0.0.1:59999/"},
                      follow_redirects=True)
        check("RSS添加死源有提示", "添加失败" in r.text, r.text[:200])
        # 删除订阅
        r = _tc3.post("/rss/feed/%s/delete" % fidm, follow_redirects=True)
        check("RSS退订成功", "退订" not in r.text or "Mock资讯" not in r.text, r.text[:200])
        # dev 服务进程上的列表页也不报错
        check("RSS列表页小(<8KB)", size_kb(s.get(BASE + "/rss").text) < 8, "")
    finally:
        _rssmod._check_host = _oc3
        _rssmod._http_get = _og3
        _browse._check_host = _oc3
        _browse._http_get = _og3
        _browse._ROBOTS_CACHE.clear()
        _feed_srv.shutdown()
finally:
    _rssmod._CACHE.clear()
    _rssmod._CACHE.update(_rss0)

# ---- 7. 页面全局检查 ----
for path in ["/", "/browse", "/ai/", "/ai/settings", "/novel", "/rss", "/features",
             "/settings", "/announcements"]:
    r = s.get(BASE + path)
    check("页面 %s 无CSS/JS" % path,
          "<script" not in r.text and "<style" not in r.text and "style=" not in r.text, path)
    check("页面 %s 无accesskey" % path, "accesskey" not in r.text, path)
    check("页面 %s 体积<%sKB" % (path, 8), size_kb(r.text) < 8, size_kb(r.text))

# 全部功能页列出七个功能
r = requests.get(BASE + "/features")
check("全部功能页列七个功能",
      all(k in r.text for k in ["浏览", "AI", "小说", "词典", "天气", "RSS", "游戏"]),
      r.text[:400])

# ---- 7a. 设置页：底栏功能显隐 ----
r = s.post(BASE + "/settings/nav",
           data={"show": ["browse", "ai", "novel"]}, allow_redirects=True)
check("底栏显隐保存成功", "设置已保存" in r.text, r.text[:300])
r = s.get(BASE + "/")
check("隐藏功能不在底栏", 'href="/weather"' not in r.text and 'href="/rss"' not in r.text
      and 'href="/game"' not in r.text, r.text[-500:])
check("保留功能仍在底栏", 'href="/browse"' in r.text and 'href="/ai/"' in r.text
      and 'href="/novel"' in r.text, r.text[-500:])
r = s.get(BASE + "/features")
check("全部功能页不受显隐影响",
      'href="/weather"' in r.text and 'href="/game"' in r.text, r.text[:400])
s.post(BASE + "/settings/nav",
       data={"show": ["browse", "ai", "novel", "dict", "weather", "rss", "game"]})
r = s.get(BASE + "/")
check("底栏功能已恢复", all(h in r.text for h in
      ['href="/browse"', 'href="/ai/"', 'href="/novel"', 'href="/dict"',
       'href="/weather"', 'href="/rss"', 'href="/game"']), r.text[-600:])

# ---- 7b. 公告板：主页只留最近一条，完整列表在 /announcements ----
write_cfg(admin_users=[UNAME])
try:
    # 普通登录用户看不到发布表单
    r = s2.get(BASE + "/announcements")
    check("非管理员看不到发布表单", "发布公告" not in r.text, r.text[:300])
    # 管理员发布（含换行，验证 nl2br 渲染）；发布后回公告列表页
    r = s.post(BASE + "/announce/post", data={"content": "欢迎使用诺基亚助手！\n第一条公告。"},
               allow_redirects=True)
    check("管理员发布成功", "欢迎使用诺基亚助手" in r.text, r.text[:300])
    check("公告换行渲染", "！<br>第一条公告。" in r.text, r.text[:300])
    aidm = re.search(r"/announce/(\d+)/delete", r.text).group(1)
    # 未登录也能看到公告（只读）
    r = requests.get(BASE + "/announcements")
    check("未登录可读公告", "欢迎使用诺基亚助手" in r.text, r.text[:300])
    check("未登录无删除按钮", "/announce/%s/delete" % aidm not in r.text, r.text[:300])
    # 主页只显示最近一条摘要
    r = requests.get(BASE + "/")
    check("主页显示最近一条公告",
          "欢迎使用诺基亚助手" in r.text and "查看全部公告" in r.text, r.text[:300])
    check("主页无删除按钮", "/announce/%s/delete" % aidm not in r.text, r.text[:300])
    # 非管理员不能发也不能删
    r = s2.post(BASE + "/announce/post", data={"content": "越权发布"},
                allow_redirects=True)
    check("非管理员发布被拦", "越权发布" not in s2.get(BASE + "/announcements").text
          and "无权限" in r.text, r.text[:300])
    # 空内容与超长内容被拦
    r = s.post(BASE + "/announce/post", data={"content": "  "})
    check("空公告被拦", "不能为空" in r.text, r.text[:200])
    r = s.post(BASE + "/announce/post", data={"content": "长" * 301})
    check("超长公告被拦", "不能超过" in r.text, r.text[:200])
    # 分页：发 8 条 → 9 条总量 → 6/页 → 2 页
    for _i in range(8):
        s.post(BASE + "/announce/post", data={"content": "批量公告%d" % _i})
    r = s.get(BASE + "/announcements?page=2")
    check("公告分页第2页", "第2/2页" in r.text, r.text[:300])
    check("公告列表页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
    r = s.get(BASE + "/announcements?page=3")
    check("公告越界页回末页", "第2/2页" in r.text, r.text[:300])
    # 主页摘要：最新一条 + 总条数，旧公告不出现
    r = s.get(BASE + "/")
    check("主页公告显示总条数", "共 9 条" in r.text, r.text[:300])
    check("主页只显示最新一条", "批量公告7" in r.text and "批量公告0" not in r.text
          and "欢迎使用诺基亚助手" not in r.text, r.text[:300])
    # 删除
    r = s.post(BASE + "/announce/%s/delete" % aidm, allow_redirects=True)
    check("管理员删除公告", "/announce/%s/delete" % aidm not in r.text, r.text[:300])
    # 清理批量公告
    while True:
        r = s.get(BASE + "/announcements")
        m3 = re.search(r"/announce/(\d+)/delete", r.text)
        if not m3:
            break
        s.post(BASE + "/announce/%s/delete" % m3.group(1))
    check("公告清理完毕", "批量公告" not in s.get(BASE + "/announcements").text, "")
    # 7b-2. 公告发布 API：密钥鉴权（api_keys.announce，热读）
    write_cfg(admin_users=[UNAME], api_keys={"announce": "test-announce-key"})
    r = requests.post(BASE + "/api/announce", json={"content": "无密钥发布"},
                      proxies={"http": None, "https": None})
    check("API无密钥401", r.status_code == 401 and r.json()["error"] == "unauthorized", r.text[:200])
    r = requests.post(BASE + "/api/announce", json={"content": "错密钥发布"},
                      headers={"X-Api-Key": "wrong"}, proxies={"http": None, "https": None})
    check("API错密钥401", r.status_code == 401 and r.json()["error"] == "unauthorized", r.text[:200])
    r = requests.post(BASE + "/api/announce", data=b"not json",
                      headers={"X-Api-Key": "test-announce-key"}, proxies={"http": None, "https": None})
    check("API非JSON400", r.status_code == 400 and r.json()["error"] == "bad_request", r.text[:200])
    r = requests.post(BASE + "/api/announce", json={"content": "   "},
                      headers={"X-Api-Key": "test-announce-key"}, proxies={"http": None, "https": None})
    check("API空内容400", r.status_code == 400 and r.json()["error"] == "empty_content", r.text[:200])
    r = requests.post(BASE + "/api/announce", json={"content": "长" * 301},
                      headers={"X-Api-Key": "test-announce-key"}, proxies={"http": None, "https": None})
    check("API超长400", r.status_code == 400 and r.json()["error"] == "too_long", r.text[:200])
    r = requests.post(BASE + "/api/announce",
                      json={"author": "发布机器人", "content": "API发布公告内容。"},
                      headers={"Authorization": "Bearer test-announce-key"},
                      proxies={"http": None, "https": None})
    check("API Bearer发布201", r.status_code == 201 and r.json()["ok"] is True, r.text[:200])
    r = requests.get(BASE + "/announcements")
    check("API公告上公告页", "API发布公告内容" in r.text and "发布机器人" in r.text,
          r.text[:300])
    r = requests.get(BASE + "/")
    check("主页更新为最新公告", "API发布公告内容" in r.text, r.text[:300])
    # 未配置密钥时一律 401（热读生效）
    write_cfg(admin_users=[UNAME])
    r = requests.post(BASE + "/api/announce", json={"content": "无密钥配置"},
                      headers={"X-Api-Key": "test-announce-key"}, proxies={"http": None, "https": None})
    check("API未配置密钥401", r.status_code == 401, r.text[:200])
    # 清理 API 公告
    while True:
        r = s.get(BASE + "/announcements")
        m3 = re.search(r"/announce/(\d+)/delete", r.text)
        if not m3:
            break
        s.post(BASE + "/announce/%s/delete" % m3.group(1))
    check("API公告清理完毕", "API发布公告内容" not in s.get(BASE + "/").text, "")
    write_cfg(admin_users=[UNAME])
    # 7c. 用户统计页（仅管理员可见，活跃度已由中间件记录）
    r = s.get(BASE + "/admin/stats")
    check("统计页管理员可访问", "用户统计" in r.text and "总用户数" in r.text, r.text[:300])
    check("统计页显示用户名", UNAME in r.text, r.text[:300])
    check("统计页有活跃度", "今日活跃" in r.text and UNAME in r.text, r.text[:300])
    check("统计页无CSS/JS", "<script" not in r.text and "<style" not in r.text, "")
    check("统计页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
    r = s2.get(BASE + "/admin/stats")
    check("统计页非管理员被拦", "无权限" in r.text, r.text[:300])
    r = requests.get(BASE + "/admin/stats", allow_redirects=False)
    check("统计页游客被重定向", r.status_code == 302 and "/login" in r.headers.get("Location", ""), "")

    # 7c-2. 主页去掉功能入口节与欢迎区；关于页
    r = s.get(BASE + "/")
    check("主页无功能入口节", "功能入口" not in r.text and "accesskey" not in r.text, r.text[:300])
    check("主页无欢迎区", "欢迎回来" not in r.text and 'href="/feedback"' not in r.text
          and 'href="/about"' not in r.text, r.text[:300])
    r = requests.get(BASE + "/about")
    check("关于页可访问", "关于" in r.text and "GPLv3" in r.text, r.text[:300])
    check("关于页GPLv3链GNU", "https://www.gnu.org/licenses/gpl-3.0.html" in r.text, r.text[:300])
    check("关于页显示版本", "版本" in r.text, r.text[:300])
    check("关于页感谢StarryFRP",
          'href="https://frp.starryfrp.com/"' in r.text, r.text[:300])
    check("关于页列依赖许可", "Flask" in r.text and ("MIT" in r.text or "BSD" in r.text), r.text[:300])
    check("关于页无CSS/JS", "<script" not in r.text and "<style" not in r.text, "")
    check("关于页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
    r = s.get(BASE + "/browse")
    check("浏览页有添加入口", "添加快捷入口" in r.text, r.text[:200])
    # 自定义入口与内置入口之间有 <br> 分隔（先加一个自定义入口再验证）
    s.post(BASE + "/browse/links/add", data={"name": "测试站", "url": "https://www.iana.org/domains/example"})
    r = s.get(BASE + "/browse")
    check("浏览页快捷入口分组断行", "</a>]\n\n[<a href=\"/browse?url=https%3A//www.iana.org" in r.text,
          r.text[:600])
    # 删掉刚加的自定义入口，恢复现场
    m4 = re.search(r'/browse/links/(\d+)/delete', r.text)
    if m4:
        s.post(BASE + "/browse/links/%s/delete" % m4.group(1))
    r = s.get(BASE + "/browse")
    check("浏览页自定义入口已删", "测试站" not in r.text, r.text[:400])

    # 7d. 意见反馈：设置页提交、管理员收
    r = s2.get(BASE + "/settings")
    check("设置页有反馈表单", "意见反馈" in r.text and "提交反馈" in r.text, r.text[:400])
    r = requests.get(BASE + "/feedback")
    check("旧反馈页已移除", r.status_code == 404, r.status_code)
    # 提交（含换行）+ 空内容 + 超长
    r = s2.post(BASE + "/settings/feedback", data={"content": "词典接口偶尔超时。\n希望能加夜间模式。"},
                allow_redirects=True)
    check("反馈提交成功", "反馈已提交" in r.text, r.text[:300])
    r = s2.post(BASE + "/settings/feedback", data={"content": "  "}, allow_redirects=True)
    check("空反馈被拦", "不能为空" in r.text, r.text[:200])
    r = s2.post(BASE + "/settings/feedback", data={"content": "长" * 501}, allow_redirects=True)
    check("超长反馈被拦", "不能超过" in r.text, r.text[:200])
    # 管理员查看：能看到内容和提交者
    r = s.get(BASE + "/admin/feedback")
    check("反馈管理管理员可见", "词典接口偶尔超时" in r.text and ("用户二" + SUFFIX) in r.text, r.text[:300])
    check("反馈换行渲染", "超时。<br>希望" in r.text, r.text[:300])
    check("反馈管理页无CSS/JS", "<script" not in r.text and "<style" not in r.text, "")
    check("反馈管理页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
    # 非管理员与游客被拦
    r = s2.get(BASE + "/admin/feedback")
    check("反馈管理非管理员被拦", "无权限" in r.text, r.text[:300])
    r = requests.get(BASE + "/admin/feedback", allow_redirects=False)
    check("反馈管理游客被重定向", r.status_code == 302 and "/login" in r.headers.get("Location", ""), "")
    # 管理员删除
    fidm = re.search(r"/admin/feedback/(\d+)/delete", s.get(BASE + "/admin/feedback").text).group(1)
    r = s.post(BASE + "/admin/feedback/%s/delete" % fidm, allow_redirects=True)
    check("管理员删除反馈", "词典接口偶尔超时" not in r.text, r.text[:300])
    # 分页：批量提交 25 条 → 26 条 → 12/页 → 3 页
    for _i in range(25):
        s2.post(BASE + "/settings/feedback", data={"content": "批量反馈%d" % _i})
    r = s.get(BASE + "/admin/feedback?page=3")
    check("反馈分页第3页", "第3/3页" in r.text, r.text[:300])
    check("反馈分页页小(<8KB)", size_kb(r.text) < 8, size_kb(r.text))
    # 清理
    while True:
        m4 = re.search(r"/admin/feedback/(\d+)/delete", s.get(BASE + "/admin/feedback").text)
        if not m4:
            break
        s.post(BASE + "/admin/feedback/%s/delete" % m4.group(1))
    check("反馈清理完毕", "批量反馈" not in s.get(BASE + "/admin/feedback").text, "")
    # 7d-2. 反馈拉取/删除 API：密钥鉴权（api_keys.feedback，热读）
    write_cfg(admin_users=[UNAME], api_keys={"feedback": "test-feedback-key"})
    s2.post(BASE + "/settings/feedback", data={"content": "API拉取的反馈内容。"})
    r = requests.get(BASE + "/api/feedback", proxies={"http": None, "https": None})
    check("API无密钥401", r.status_code == 401 and r.json()["error"] == "unauthorized", r.text[:200])
    r = requests.get(BASE + "/api/feedback", headers={"X-Api-Key": "wrong"},
                     proxies={"http": None, "https": None})
    check("API错密钥401", r.status_code == 401, r.text[:200])
    r = requests.get(BASE + "/api/feedback", headers={"X-Api-Key": "test-feedback-key"},
                     proxies={"http": None, "https": None})
    j = r.json()
    check("API拉取列表", r.status_code == 200 and j["ok"] is True
          and any("API拉取的反馈内容" in i["content"] for i in j["items"]), r.text[:300])
    fid = next(i["id"] for i in j["items"] if "API拉取的反馈内容" in i["content"])
    r = requests.delete(BASE + "/api/feedback/%d" % fid, headers={"X-Api-Key": "wrong"},
                        proxies={"http": None, "https": None})
    check("API错密钥删除401", r.status_code == 401, r.text[:200])
    r = requests.delete(BASE + "/api/feedback/99999", headers={"X-Api-Key": "test-feedback-key"},
                        proxies={"http": None, "https": None})
    check("API删除不存在404", r.status_code == 404 and r.json()["error"] == "not_found", r.text[:200])
    r = requests.delete(BASE + "/api/feedback/%d" % fid,
                        headers={"Authorization": "Bearer test-feedback-key"},
                        proxies={"http": None, "https": None})
    check("API Bearer删除", r.status_code == 200 and r.json()["ok"] is True, r.text[:200])
    r = requests.get(BASE + "/api/feedback", headers={"X-Api-Key": "test-feedback-key"},
                     proxies={"http": None, "https": None})
    check("API删除后列表清空", all("API拉取的反馈内容" not in i["content"] for i in r.json()["items"]),
          r.text[:300])
finally:
    write_cfg()
check("管理员配置已还原", "admin_users" not in open(CFG_PATH, encoding="utf-8").read(), "")

# ---- 8. IP 与用户名双维度限流（最后执行，避免影响其它测试）----
write_cfg(rate_limit={"ip_per_minute": 1000000, "user_per_minute": 4})
rl = requests.Session()
rl.get(BASE + "/captcha.png")
rl.post(BASE + "/register", data={"username": "限流用户" + SUFFIX, "password": "pass1234",
                                  "captcha": CAPTCHA_FIXED}, allow_redirects=False)
hit = None
for _i in range(8):
    r = rl.get(BASE + "/ai/")
    if r.status_code == 429:
        hit = r
        break
check("用户名维度限流生效", hit is not None and "账号限流" in hit.text,
      hit.text[:200] if hit else "未触发")
write_cfg(rate_limit={"ip_per_minute": 1, "user_per_minute": 1000000})
r = requests.get(BASE + "/")
check("IP维度限流生效", r.status_code == 429 and "IP限流" in r.text, r.text[:200])

# 恢复真实配置
with open(CFG_PATH, "w", encoding="utf-8") as f:
    f.write(_orig_cfg)
check("config.json已还原为原样", open(CFG_PATH, encoding="utf-8").read() == _orig_cfg, "")

print("\n== 通过 %d / %d ==" % (ok, ok + fail))
sys.exit(1 if fail else 0)
