# 诺基亚助手（nokia_assistant）

给功能机浏览器用的 Flask 网站。目标设备屏幕小、内存少、只认基本 HTML。
仓库：`https://github.com/aura-deak/nokia-assistant.git`，默认分支 `master`。

密钥、接入信息和部署细节都写在本目录的 `other.md`（已被 git 忽略，不提交）。

## 硬约束

- 页面无 CSS、无 JavaScript、无图片、无注释，全部服务端拼纯 HTML。
- 单页 HTML 必须小于 8KB（测试会逐页断言）。
- 响应头统一 `Cache-Control: no-store`。
- 主导航分两行：固定入口（主页/全部功能/设置）一行，七个功能入口一行。
- 运行环境拦截永久删除的 `rm`，删除一律走回收站。

## 目录

```
app.py        入口：蓝图注册、限流中间件、错误页
auth.py       注册、登录、登出、验证码
browse.py     网页抓取、清洗、分页、站内搜索（SearXNG）
aichat.py     AI 对话（Pydantic AI）
novels.py     云小说（含快照下载与 TXT 转换）
snapshot.py   诺基亚浏览器快照格式
tools.py      词典（中英）+ 翻译（搜索已并入浏览页）
weather.py    天气（Open-Meteo，wttr.in 降级，可存常用地名）
rss.py        RSS 阅读器（feedparser，复用浏览防护）
game.py       52 周奋斗（FightOrRest 重实现）
aikeys.py     内置模型加载与分层
ratelimit.py  IP 与用户名限流
announce.py   主页公告板（管理员发布/删除 + 鉴权 API）
feedback.py   意见反馈（用户提交、管理员查看/删除 + 鉴权 API）
db.py         SQLite
quota.py      账号容量（10MB 三功能共享）
helpers.py    登录态、提示页等公共函数
about.py      关于页（版本号 + GPLv3 链接 + LICENSES 列表）
templates/    纯 HTML 模板
tools/        gen_licenses.py 生成依赖许可证清单
tests/        端到端测试与 mock 服务
```

app.py 里另有 `/admin/stats` 用户统计页：限流中间件对登录用户节流更新 `users.last_seen_at`（约 5 分钟一次），管理员可看总用户数、今日/近7天/近30天活跃与用户列表。

## 数据

- SQLite：`data/nokia.db`；小说正文：`data/novels/`。
- `data/` 整个目录在 `.gitignore` 里，不进仓库。
- `config.json`：`privileged_users`、`admin_users`、`rate_limit`、`captcha_fixed`（测试用）、`api_keys`（API 密钥组）。
- 密钥文件位置和结构见 `other.md` 和 `api_keys.example.json`。

## 重要设计决定

- 网页代理抓取前读 `robots.txt`，禁止路径直接拦；**没有 robots.txt 视为不允许**（按站点缓存 1 小时，UA `NokiaAssistantProxy`）。
- 上述 robots 行为与 ssrf 拦截、端口白名单、套娃拦截等**所有影响「能否浏览」的判断**均为 `config.json` 的 `browse` 节开关（`respect_robots`、`robots_missing`、`robots_ttl`、`robots_ua`、`block_self`、`ssrf_guard`、`ssrf_ports`、`ssrf_proxy`、`ssrf_fake_ip`），默认值与写死时代行为一致，每次请求重读（5 秒缓存），改完免重启。
- 抓取结果编码自动识别并统一转 UTF-8（HTTP 头 → HTML meta → 字符集探测）。
- 代理不留 cookie：目标站 `Set-Cookie` 全部丢弃，不退传。
- 禁止代理浏览本站自身（套娃）：目标 netloc 与当前 Host 相等，或本机地址同端口，直接拦。
- 浏览页内置搜索（`/browse/search`）走 SearXNG JSON API（`config.json` 的 `searxng_url`，5 秒热读），结果原地列在浏览页上、点开仍走代理；不再抓 wiby.me 结果页，独立的 `/search` 页面已移除。
- 浏览页内置 10 个资讯站快捷入口（写死在 `browse.py` 的 `_DEFAULT_LINKS`）；用户自定义入口存 `quick_links` 表。
- AI 生成走 Pydantic AI（`pydantic-ai-slim[openai]`）：后台线程跑 agent，结束后一次性写库；状态 `pending/done`，出错也落 done 并以「生成失败: 」开头标注（可重试），页面自动刷新。模型默认选 NVIDIA 组（免费组内排最前，个人接口优先于 NVIDIA）；会话记住上次所选模型（`conversations.last_model`），下一轮默认选中并置顶。
- 小说快照：诺基亚浏览器快照格式，内置 `nokia_read_novel` 的逆向成果。
- RSS 抓取与网页浏览共用 `_check_host`/`_http_get`/robots 防护；条目 HTML 全部剥离（实体反转义、汉字间空格合并），抓取结果缓存 10 分钟。
- 账号容量 10MB 三功能共享（书库文件 + AI 消息/会话标题 + RSS 订阅名称与网址，按 UTF-8 字节数），全部实时计算无需回填，删除即释放；特权用户不限。统一口径在 `quota.py`。
- 主页是公告板：未登录可只读看公告再引导登录；管理员为 `config.json` 的 `admin_users` 节（与 `privileged_users` 独立，每次请求重读），经 `/announce/post`、`/announce/<id>/delete` 管理，6 条/页、单条 300 字。
- 公告发布 API：`POST /api/announce`（JSON `{author?, content}`），密钥存 `config.json` 的 `api_keys.announce`（热读），请求带 `X-Api-Key` 或 Bearer；`.github/workflows/announce.yml` 打 tag 时经它发版本日志（生成逻辑与 release 一致），站点地址在 GitHub secrets `ANNOUNCE_URL`/`ANNOUNCE_API_KEY`。
- 用户活跃度：登录用户每次请求经限流中间件节流更新 `users.last_seen_at`（内存记号约 5 分钟一次，避免高频写库）；`/admin/stats` 为管理员统计页（总用户数、今日/近 7/近 30 天活跃、用户列表 12 条/页）。
- 意见反馈：登录用户经 `/feedback` 提交（纯文本、单条 500 字内、换行保留），管理员经 `/admin/feedback` 查看（12 条/页）与删除，表 `feedback`。另有鉴权 API `GET /api/feedback`、`DELETE /api/feedback/<id>`（密钥 `api_keys.feedback`），`.github/workflows/feedback.yml` 每周五 17:00（北京时间，cron UTC 09:00）拉取转 GitHub issue 后删除原条目，站点地址在 GitHub secrets `FEEDBACK_URL`/`FEEDBACK_API_KEY`。
- 天气支持保存常用地名（表 `weather_places`，每账号最多 8 个，存名称+经纬度+行政区）：存过地点后进 `/weather` 直接展示第一个已存地点的天气，页顶「我的地点」可切换（`?pid=`）可删（`/weather/del/<id>`）；查询/候选页选中的地点可经 `/weather/save` 存为常用。
- API 鉴权公共函数 `api_key`/`api_authorized` 在 `helpers.py`：密钥存 `config.json` 的 `api_keys` 节（热读），请求带 `X-Api-Key` 或 Bearer，hmac.compare_digest 恒时比较；不配即 401。
- 主页去掉功能入口节（功能都在底部导航的 accesskey 数字键里），登录用户欢迎区只留 意见反馈 与 关于 两个入口。
- 关于页 `/about`：版本号读 `.version` 文件（部署时写 tag 名，本地无此文件显示 dev）、GPLv3 链接跳 GNU 官网原文、第三方依赖许可证从根目录 `LICENSES` 现场拼（`about.py` 每次请求重读，改文件免重启）。`LICENSES` 由 `tools/gen_licenses.py` 从 venv 包元数据生成，依赖变更后重跑并提交。
- 依赖用 uv 管理（`run.sh` 里 uv 优先、pip 兜底，`requirements.txt` 较新时自动重建 .venv）。

## 介绍视频

项目介绍片在 `~/Videos/nokia-intro/`，渲染脚本 `render2.py`，成片固定输出到
`~/Videos/nokia-intro/nokia-assistant-intro-v2.mp4`。Kdenlive 制作，画布 720x1280，
旁白用 Edge TTS 的「云夏」音色，字幕从 Kdenlive 字幕轨提取。成片约 178 秒，
结构：项目简介 → 授权页（GPL v3，署名 aura-deak）→ 三块功能介绍 → 实机演示
（演示注释随字幕切换）→ 结尾页（GitHub 地址 + 「本视频使用 Kdenlive 制作」）。

改脚本后重渲染：`cd ~/Videos/nokia-intro && python3 render2.py`，跑完会更新同一个
成片文件。视频里出现的站点网址和 IP 属于部署信息，记在 `other.md`。

## 运行与测试

```sh
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt
./run.sh                     # 默认 0.0.0.0:8000，PORT 可覆盖；缺 .venv 或依赖较新时自动同步

.venv/bin/python tests/mock_openai.py &   # 模拟 OpenAI，监听 5801
.venv/bin/python tests/test_flow.py       # 端到端测试
.venv/bin/python tools/gen_licenses.py    # 依赖变更后重新生成 LICENSES
```

测试会临时改写 `config.json`，跑完还原。改动后必须跑通全部断言再提交。

## 已知限制

- 代理只把表单转成 GET，需要 POST 加登录态的表单提交不了。
- 免费模型密钥写在服务器本地，所有访客共用。
- 经 cloudflare quick tunnel 上传几 MB 以上文件容易 502。
- ssrfguard 只放行 80/443/8080；Clash fake-ip 网段 `198.18.0.0/15` 额外放行。
