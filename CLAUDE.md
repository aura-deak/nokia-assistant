# 诺基亚助手（nokia_assistant）

给功能机浏览器用的 Flask 网站。目标设备屏幕小、内存少、只认基本 HTML。
仓库：`https://github.com/aura-deak/nokia-assistant.git`，默认分支 `master`。

密钥、接入信息和部署细节都写在本目录的 `other.md`（已被 git 忽略，不提交）。

## 硬约束

- 页面无 CSS（唯一例外：AI 聊天页消息底色用内联 `style` 属性）、无 JavaScript、无图片、无注释，全部服务端拼纯 HTML。
- **凡带删除、不可逆语义的功能一律二次确认**（全站无 JS，统一纯 HTML 确认页模式：GET 出确认页 + POST 执行）。公共实现：`helpers.confirm_page` + `templates/confirm.html`（确认表单 + 取消链接）。已覆盖：倒计日/天气地点/RSS 退订/快捷入口/AI 会话/公告/反馈删除、恢复备份（上传先暂存出确认页再覆盖）、注销账号（输用户名）、云小说删除；带密钥鉴权的管理 API（如 `DELETE /api/feedback/<id>`）不算 UI 功能，无需确认页。
- 单页 HTML 必须小于 8KB（测试会逐页断言）。
- 响应头统一 `Cache-Control: no-store`。
- 主导航分两行：固定入口（主页/全部功能/设置）一行，九个功能入口一行（含服务状态）。
- 运行环境拦截永久删除的 `rm`，删除一律走回收站。
- **当前服务已有实际载荷，任何变更必须向前兼容，尤其数据库**：SQLite 只允许新增表或新增带默认值的列（在 `db._migrate` 里用 `PRAGMA table_info` 检测后 `ALTER TABLE ADD COLUMN`），不得删除/重命名已有表或列、不得改变已有列的语义或约束；代码读取旧数据缺新字段时必须按空值/默认值退化展示（例如旧公告无标题显示「无标题」）。旧配置文件、旧数据库、旧 API 请求（新增字段只能可选）与旧数据都必须继续可用，迁移过程中原有数据必须完整保留。

## 目录

```
app.py        入口：蓝图注册、限流中间件、错误页
deploy.py     部署脚本：中英文可选，初始化（依赖/配置/管理员/systemd gunicorn 服务）与交互式配置编辑器
auth.py       注册、登录、登出、验证码
browse.py     网页抓取、清洗、分页、站内搜索（SearXNG）
aichat.py     AI 对话（Pydantic AI）
novels.py     云小说（含快照下载与 TXT 转换）
snapshot.py   诺基亚浏览器快照格式
tools.py      词典（中英）+ 翻译（搜索已并入浏览页）
weather.py    天气（Open-Meteo，wttr.in 降级，可存常用地名）
rss.py        RSS 阅读器（feedparser，复用浏览防护）
game.py       五子棋（pygomoku AI，棋盘渲染为表格+链接）
devtools.py   浏览器能力测试页（/test：HTML5/CSS3 探针、字符容纳、页面大小上限）
aikeys.py     内置模型加载与分层
aitools.py    AI 对话工具集（天气/词典/翻译/搜索/网页浏览/RSS/书库/常用地点）
ratelimit.py  IP 与用户名限流
announce.py   公告（主页摘要 + /announcements 列表 + 鉴权 API）
feedback.py   意见反馈（设置页提交、管理员查看/删除 + 鉴权 API）
features.py   全部功能页（/features）
health.py     极简健康页（/status，读 Gatus API，热读 config.json 的 gatus_url）
Dockerfile / docker-compose.yml / docker-entrypoint.sh / gatus/  Docker 一键部署（站点 + Gatus）
settings.py   设置页：底栏显隐、偏好模型、反馈、隐私密码、备份/恢复/注销
secure.py     隐私密码加密原语（PBKDF2 + 流加密 + HMAC）
mdrender.py   服务端 Markdown 渲染（AI 回复）
db.py         SQLite
quota.py      账号容量（10MB 三功能共享）
helpers.py    登录态、提示页等公共函数
about.py      关于页（版本号 + GPLv3 链接 + LICENSES 列表）
servers.py    服务器与节点列表（data/servers.json、申请/审核、/api/servers/sync、每日随机同步）
templates/    纯 HTML 模板
tools/        gen_licenses.py 生成依赖许可证清单
tests/        端到端测试与 mock 服务
```

app.py 里另有 `/admin/stats` 用户统计页：限流中间件对登录用户节流更新 `users.last_seen_at`（约 5 分钟一次），管理员可看总用户数、今日/近7天/近30天活跃与用户列表。

## 数据

- SQLite：`data/nokia.db`；小说正文：`data/novels/`。
- `data/` 整个目录在 `.gitignore` 里，不进仓库。
- `config.json`：`privileged_users`、`admin_users`、`rate_limit`、`captcha_fixed`（测试用）、`api_keys`（API 密钥组）、`deploy`（部署信息：`server_name`、`extra_html`，热读，关于页展示）。
- 密钥文件位置和结构见 `other.md` 和 `api_keys.example.json`。

## 重要设计决定

- 网页代理抓取前读 `robots.txt`，禁止路径直接拦；**没有 robots.txt 视为不允许**（按站点缓存 1 小时，UA `NokiaAssistantProxy`）。
- 上述 robots 行为与 ssrf 拦截、端口白名单、套娃拦截等**所有影响「能否浏览」的判断**均为 `config.json` 的 `browse` 节开关（`respect_robots`、`robots_missing`、`robots_ttl`、`robots_ua`、`block_self`、`ssrf_guard`、`ssrf_ports`、`ssrf_proxy`、`ssrf_fake_ip`），默认值与写死时代行为一致，每次请求重读（5 秒缓存），改完免重启。
- 抓取结果编码自动识别并统一转 UTF-8（HTTP 头 → HTML meta → 字符集探测）。
- 代理不留 cookie：目标站 `Set-Cookie` 全部丢弃，不退传。
- 禁止代理浏览本站自身（套娃）：目标 netloc 与当前 Host 相等，或本机地址同端口，直接拦。
- 浏览页内置搜索（`/browse/search`）走 SearXNG JSON API（`config.json` 的 `searxng_url`，5 秒热读），结果原地列在浏览页上、点开仍走代理；不再抓 wiby.me 结果页，独立的 `/search` 页面已移除。
- 浏览页内置 10 个资讯站快捷入口（写死在 `browse.py` 的 `_DEFAULT_LINKS`）；用户自定义入口存 `quick_links` 表。
- AI 生成走 Pydantic AI（`pydantic-ai-slim[openai]`）：后台线程跑 agent，结束后一次性写库；状态 `pending/done`，出错也落 done 并以「生成失败: 」开头标注（可重试），页面自动刷新。模型默认选 NVIDIA 组（免费组内排最前，个人接口优先于 NVIDIA）；会话记住上次所选模型（`conversations.last_model`），下一轮默认选中并置顶；设置页另有偏好模型（`ai_settings.pref_model`），发起新会话时优先选中。聊天页用户消息绿底 `#99FF9E`、AI 消息蓝底 `#99C7FF`，均以内联 `style` 属性实现（全站唯一 CSS 用法）；AI 回复经 `mdrender.py` 服务端渲染 Markdown（先整体 HTML 转义），用户消息保持纯文本 nl2br。
- AI 基础提示词（`aichat.BASE_INSTRUCTIONS`）要求模型不用 LaTeX、表格、图片、HTML 等页面不支持排版的格式，数学表达式用纯文本；用户自定义 system_prompt 拼在其后。
- AI 工具调用（`aitools.py`）：agent 现挂真实工具——天气（Open-Meteo，复用 `weather.py`）、词典/翻译（复用 `tools.py`）、站内搜索（SearXNG）、网页浏览（复用 `browse.py` 全套防护：ssrfguard/robots/套娃拦截）、以及登录用户的账号数据工具（我的 RSS 订阅及条目、我的书库、我的常用地点，直接 sqlite 查库不依赖请求上下文；游客只有公共工具）。工具失败统一抛 `ToolFailed`，错误信息回给模型自行调整，不炸整轮生成；网页/搜索结果限长（4000 字符）防上下文膨胀。注意：magpie 网关部分上游（如豆包）登录态过期会让个别模型间歇 401/504，属上游问题非本服务缺陷。
- 小说快照：诺基亚浏览器快照格式，内置 `nokia_read_novel` 的逆向成果。
- RSS 抓取与网页浏览共用 `_check_host`/`_http_get`/robots 防护；条目 HTML 全部剥离（实体反转义、汉字间空格合并），抓取结果缓存 10 分钟。
- 账号容量 10MB 三功能共享（书库文件 + AI 消息/会话标题 + RSS 订阅名称与网址，按 UTF-8 字节数），全部实时计算无需回填，删除即释放；特权用户不限。统一口径在 `quota.py`。
- 主页公告栏不分页，列出当前用户（含管理员与游客）全部未读公告的标题；`/announcements`（全部公告页）不分页，列出全部公告（无论是否已读）的标题。点击标题进 `/announce/<id>` 看正文；无标题公告（含旧数据与 API 省略 title）退化为「无标题」。打开正文即按读者记已读（登录用户 `u:<id>`，游客 `g:<guest_key>`，表 `announcement_reads` 主键去重），标题旁与正文底部显示已读人数。管理员为 `config.json` 的 `admin_users` 节（与 `privileged_users` 独立，每次请求重读）：`/announcements/manage` 发布管理页列出全部公告（含已读）及已读人数，经 `/announce/post`（标题必填，标题 60 字、正文 300 字内）、`/announce/<id>/edit`（可改标题正文，保留已读）与 `/announce/<id>/delete` 发布/编辑/删除，用户统计/反馈管理入口也在该页。
- 公告发布 API：`POST /api/announce`（JSON `{title?, author?, content}`，`title` 可省略以兼容旧调用，退化为无标题），密钥存 `config.json` 的 `api_keys.announce`（热读），请求带 `X-Api-Key` 或 Bearer；`.github/workflows/announce.yml` 打 tag 时经它发版本日志（生成逻辑与 release 一致，标题为 `x.y.z发布`，由 tag 去掉前导 `v` 得到），工作流地址固定为 `http://nokia.auradeak.qd.je/api/announce`，密钥在 GitHub secrets `ANNOUNCE_API_KEY`。
- 用户活跃度：登录用户每次请求经限流中间件节流更新 `users.last_seen_at`（内存记号约 5 分钟一次，避免高频写库）；`/admin/stats` 为管理员统计页（总用户数、今日/近 7/近 30 天活跃、用户列表 12 条/页）。
- 意见反馈：登录用户在设置页经 `/settings/feedback` 提交（纯文本、单条 500 字内、换行保留），管理员经 `/admin/feedback` 查看（12 条/页）与删除，表 `feedback`；旧 `/feedback` 已移除。另有鉴权 API `GET /api/feedback`、`DELETE /api/feedback/<id>`（密钥 `api_keys.feedback`），`.github/workflows/feedback.yml` 每周五 17:00（北京时间，cron UTC 09:00）拉取转 GitHub issue 后删除原条目，工作流地址固定为 `http://nokia.auradeak.qd.je/api/feedback`，密钥在 GitHub secrets `FEEDBACK_API_KEY`。
- 天气支持保存常用地名（表 `weather_places`，每账号最多 8 个，存名称+经纬度+行政区）：存过地点后进 `/weather` 直接展示第一个已存地点的天气，页顶「我的地点」可切换（`?pid=`）可删（`/weather/del/<id>`）；查询/候选页选中的地点可经 `/weather/save` 存为常用。
- API 鉴权公共函数 `api_key`/`api_authorized` 在 `helpers.py`：密钥存 `config.json` 的 `api_keys` 节（热读），请求带 `X-Api-Key` 或 Bearer，hmac.compare_digest 恒时比较；不配即 401。
- 设置页 `/settings`：账号退出、底栏功能显隐（`nav_prefs.hidden`，主页/全部功能/设置固定显示，隐藏项仍可从 `/features` 进入）、偏好模型、意见反馈、隐私密码、备份/恢复/注销；`/features` 无需登录列出全部功能及说明。
- 隐私密码（测试功能，`secure.py`）：四位数字，设置时生成随机密钥并用 PBKDF2-HMAC-SHA256（20 万轮）派生的子密钥包装后存 `users.passwd_a`（值以 `passwd_` 开头），再加密全部 AI 消息正文与会话标题；密钥缓存在内存，20 分钟无活动驱逐，锁定后 AI 页只显示解锁表单（POST `/settings/passwd` do=unlock）。支持修改（重包密钥）与解除（记录解密回明文），忘记密码无法恢复。
- 数据备份：`GET /settings/backup` 下载 ZIP（`data.json` 元数据 + `novels/<id>.txt`，不含明文接口密钥，含 `passwd_a`；设了隐私密码先验密），恢复备份两步走（`POST /settings/restore` 校验后暂存 `data/restore_staging.<uid>.zip` 出确认页，`POST /settings/restore/confirm` 确认后整账号覆盖，id 重映射；隐私密码在第一步验证），`POST /settings/delete` 输入用户名确认后注销并删除全部数据与小说文件。
- 关于页 `/about`：版本号读 `.version` 文件（部署时写 tag 名，本地无此文件显示 dev）、GPLv3 链接跳 GNU 官网原文、第三方依赖许可证从根目录 `LICENSES` 现场拼（`about.py` 每次请求重读，改文件免重启）；另有「部署信息」节显示 `config.json` 的 `deploy.server_name`、`deploy.deploy_date`（显示「该服务器于...部署」）与 `deploy.extra_html`（HTML 原样输出，热读），StarryFRP 致谢放在 `extra_html` 里；健康页 `/status` 同时用 `deploy_date` 显示「自...开始检测以来」。`LICENSES` 由 `tools/gen_licenses.py` 从 venv 包元数据生成，依赖变更后重跑并提交。
- 依赖用 uv 管理（`run.sh` 里 uv 优先、pip 兜底，`requirements.txt` 较新时自动重建 .venv）。部署脚本 `deploy.py` 仅用标准库，启动先选中文/English；初始化依次装依赖、交互生成 `config.json`（按 `deploy_meta.json` 逐项给出语义说明并询问是否添加该键，可拒绝不留键走代码默认；`deploy` 问站名、`rate_limit` 问次数、`browse` 分两次选预设：浏览策略（robots.txt，宽松/严格，`BROWSE_PRESETS`）与网络安全策略（SSRF/端口/代理，宽松/严格/最严格，`NETWORK_PRESETS`）、`sync` 选服务器角色预设（独立实例/主服务器/只读根/镜像分发/纯消费镜像，`SYNC_ROLES`，镜像问 sync_url，非独立问 local_url）、`api_keys` 问是否随机生成）和 `data/api_keys.json`（权限 600）、可选自动配置 SearXNG（问本机是否已有实例：有则问端口写 `searxng_url`；没有则克隆到 `~/searxng`、建 venv 装依赖、改 `searx/settings.yml` 的端口/随机 `secret_key`/`formats` 加 `json`、写 `searxng.service` 用户服务并写 `searxng_url`）、可选把用户名写入 `admin_users`、可选注册 systemd 用户服务（询问 gunicorn bind/端口/worker/线程/超时/日志后生成 `~/.config/systemd/user/nokia-assistant.service`，`ExecStart` 用 `.venv/bin/gunicorn ... app:app`，默认 1 worker + 4 线程 gthread）；另带 `config.json` 与 `data/api_keys.json` 的交互式编辑器，编辑器为语义化展示：每项的名称/说明来自根目录 `deploy_meta.json`（键为配置路径，`*` 通配数字段与 `api_keys.*` 前缀，未命中回退显示原路径，中英双语）；按 `a` 添加键时只列出语义表中存在而当前尚不存在的键供选择，值默认取 `config.example.json` / `api_keys.example.json` 同名路径的示例值（回车即用）。
- 折叠交互用纯 HTML `<details>/<summary>`：设置页全部区块、AI 首页历史会话列表默认收起；聊天页把最后一轮问答之前的全部历史消息收进一个「历史对话」折叠块，最后一轮保持展开。
- AI 免费组顺序与默认组完全由 `data/api_keys.json` 决定：组可标 `default: true`，排最前并作默认模型；代码不再按名字判断 NVIDIA 等厂商。
- 五子棋（`game.py`，替换原 52 周奋斗）：机器走棋用 `pygomoku`（AlphaBeta 启发式，按子模块导入绕过其 pygame 顶层依赖），棋盘不可变风格使用（每步 `dataclasses.replace` 复制）；会话只存 JSON 状态（size/moves/first/winner），每请求按落子序列重放棋盘。棋盘渲染为 HTML 表格，空格是链接（`-` 空 / `0` 用户 / `x` 机器），先手随机；棋盘大小由用户填入 `/test/width` 测出的字符容纳数（8-25，小于 8 拒绝开局）。
- 浏览器能力测试页（`devtools.py`，`/test`，进底栏导航）：HTML5/CSS3 人工对照清单、字符容纳宽度（+1/+10/-1/-10 调到恰好不换行）、页面大小上限（初始化时生成一次随机文本文件 `data/test_random.txt`（约 max_kb 大小，base64 抗压缩），后续读文件；按钮 +1000K/+100K/+10K/-10K/-100K/-1000K）。**`/test/size` 是全站 8KB 单页上限的唯一豁免**；且**仅限登录用户**、每用户每天限测 `daily_runs` 次（达到上限或相邻请求间隔超过 `gap_seconds` 视为本次测试结束）、按 IP 限流 `ip_per_minute`、成功响应允许缓存（`Cache-Control: public, max-age=cache_seconds`，不走全局 no-store）。参数全部在 `config.json` 的 `test_size` 节（热读，缺省 5120/600/1/30/86400），记录表 `size_test_runs`。
- 服务器与节点列表：列表唯一来源 `data/servers.json`（条目含 `name/url/role/desc`，`servers.py` 原子读写；旧 `config.json` `servers` 节首次加载自动迁移并废弃）。`/servers` 顶部有「申请新服务器」（仅 `accept_enabled()` 时受理，登录用户提交，支持新登记/更改已有信息，含角色/浏览策略/配置说明/简介）与「数据迁移指南」（`/servers/migrate`）；列表显示每条角色；管理员 `/servers/admin` 审核（同意写/改列表、拒绝不写）与「立即同步」。列表分发为拥护式（软中心式）架构：`config.json` 的 `sync` 节（热读，蛇形键：`sync_paused`/`syncable`/`sync_url`/`accept_applications`/`local_url`），角色表写进 README 文档供服主对照（standalone/root/root_readonly/mirror_distributor/mirror_consumer/mirror_paused），代码按语义行事；`syncable` 的服务器提供 `GET /api/servers/sync?source=`，请求带自身基址、接收方发现 source 是本机 `local_url` 拒绝，响应带本机同步源地址、请求方发现是自身拒绝（防自拉/环路）；后台 daemon 线程每天随机时间（`sync_state.day_plan` 同日复用）拉取上游并校验（合法 JSON、非空列表、条目字段/角色/URL 限长）后覆盖，失败保留旧列表；所有服务器视为不可信，页面提示审核仅核对登记信息不保证后端安全；页脚显示「服务器名称（版本号）」（`helpers.site_identity()` 上下文处理器注入 `site_name`/`version`，替掉作者名）。
- 会话加固（防功能机/网关随机掉登录）：`SESSION_REFRESH_EACH_REQUEST=True` 每次请求续期 30 天 cookie；所有响应加 `Vary: Cookie` 防网关按 URL 复用缓存页；登录落 `sessions` 表（`sid`/`user_id`/`username`）供审计。
- 健康页 `/status`（`health.py`，公开只读）：读 `config.json` 的 `gatus_url`（热读）请求 `GET {gatus_url}/api/v1/endpoints/statuses`（3 秒超时），规范化 name/group/最新 result 的 success/duration/timestamp 及按 results 历史计算的可用性百分比后每页 10 条纯 HTML 展示；未配置或 Gatus 失败仍返回 200 并提示，不抛异常。入口在底栏导航、`/features` 页与 `/servers` 页。
- Gatus 部署新方案：裸机由 `deploy.py` 自动配置到 `~/gatus/`（`gatus` 二进制、`config.yaml`、`data.db` sqlite，监听 `127.0.0.1:8889`，`gatus.service` 用户服务经 `GATUS_CONFIG_PATH` 读取），已有实例只写 `gatus_url`；Docker 方案由 `docker-compose.yml` 启动站点 + `ghcr.io/twin/gatus` 容器（宿主机仅绑 `127.0.0.1:8889`，容器内 8080）。旧布局（`~/.local/bin/gatus`、`~/.config/gatus`、`~/.local/share/gatus`）已弃用，机顶盒已迁移到 `~/gatus`。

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

**测试只测后端**：一律不准写前端相关测试（例如断言某个 HTML 元素是否存在、页面文案、链接/表单/选项/样式、CSS/JS 检查、页面体积或布局）。`tests/test_flow.py` 只验证 HTTP 状态码、重定向、响应头、Cookie、数据库与文件副作用、后端函数返回值和 API JSON。新增功能也只补后端断言。

## 已知限制

- 代理只把表单转成 GET，需要 POST 加登录态的表单提交不了。
- 免费模型密钥写在服务器本地，所有访客共用。
- ssrfguard 只放行 80/443/8080；Clash fake-ip 网段 `198.18.0.0/15` 额外放行。
