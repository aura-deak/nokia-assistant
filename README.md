# 诺基亚助手
![吉祥物](image.png)

一个给功能机浏览器用的 Flask 网站。目标设备是诺基亚这类老手机：屏幕小、内存少，浏览器只认最基本的 HTML，页面稍大就打不开。站点因此没有 JavaScript、没有图片，也不做样式布局（唯一例外是 AI 聊天页用内联 `style` 属性给双方消息分底色），所有页面由服务端拼成纯 HTML，单页控制在 8KB 以内。

响应头统一带 `Cache-Control: no-store`——功能机浏览器和运营商网关都爱缓存页面，而 AI 回复要靠自动刷新看到，不关掉缓存就会一直显示旧内容。主导航分两行：第一行是主页、全部功能、设置，第二行是七个功能入口。

## 功能

<details>
<summary><b>网页辅助浏览</b>（<code>/browse</code>）</summary>

服务器替手机抓取网页，去掉 CSS、JavaScript、图片和注释，剩下的正文按 5000 字符左右分页，链接全部改写成站内代理链接。搜索框、下拉框、按钮这类交互元素保留，表单转成经代理的 GET 提交，输入的内容并进目标地址。需要登录。

浏览页自带搜索框（`/browse/search`），走自托管 [SearXNG](https://docs.searxng.org/) 的 JSON API（`format=json`），结果原地列出、点开后同样由代理打开；实例地址在 `config.json` 的 `searxng_url` 配置（5 秒热读，改完免重启）。原来单独的搜索页和 wiby 结果页都已去掉。

抓取用 [ssrfguard](https://pypi.org/project/ssrfguard/) 做防护：先把域名解析出来，校验每个地址，然后直连这个已验证的 IP，域名中途改指向骗不过去，重定向的每一跳同样检查；内网地址和 80/443/8080 以外的端口直接拒绝。

抓取前会读取目标站点的 `robots.txt`，被禁止的路径直接拦下（按站点缓存 1 小时，UA 为 `NokiaAssistantProxy`）；**没有 robots.txt 的站点视为不允许抓取**。页面编码自动识别并统一转 UTF-8（HTTP 头声明 → HTML meta 声明 → 字符集探测），老站的 GBK/GB2312 不会乱码。

上述所有影响「能否浏览」的判断都做成了 `config.json` 里 `browse` 节的开关（默认值即上述行为，改完免重启生效）：`respect_robots` 是否遵循 robots；`robots_missing` 无 robots.txt 时 `deny`（拒）或 `allow`（放）；`robots_ttl`/`robots_ua` robots 缓存秒数与 UA；`block_self` 是否禁止套娃浏览本站自身；`ssrf_guard` 是否拦截内网/保留地址（关掉后协议、端口、localhost 主机名校验仍保留）；`ssrf_ports` 允许端口列表；`ssrf_proxy` 是否允许走系统代理；`ssrf_fake_ip` 是否放行 Clash fake-ip 网段 `198.18.0.0/15`。

浏览页自带十个内置快捷入口（robots 已核对的国内资讯站：新华网、中新网、环球网、观察者网、人民网、网易新闻、澎湃、虎嗅、爱范儿、少数派）；登录用户也可以添加自己的快捷入口，存在数据库里跟账号走，随时可删。

</details>

<details>
<summary><b>AI 对话</b>（<code>/ai/</code>）</summary>

兼容 OpenAI 的 `/chat/completions` 接口，模型分三档：

- **免费模型**：Radeon 和 NVIDIA NIM，密钥在 `data/api_keys.json` 的 `free_groups` 里。不登录也能用，游客会话靠 Cookie 里的随机键区分，7 天不动就清掉。
- **本地聚合 magpie**（`127.0.0.1:1234`）：同一个文件的 `magpie` 段，只有 `config.json` 里 `privileged_users` 列出的账号能用。
- **个人接口**：登录用户在设置页填自己的地址、密钥和模型，存在数据库里，跟着账号走。

每条消息可以选模型，回复下方显示实际用的哪个。默认选中的是 NVIDIA 组模型（免费组在列表里排最前；配置了个人接口的用户则以个人接口优先）；每个会话记住上次所选的模型，下一轮默认选中并排在列表第一位；设置页还可以保存偏好模型，发起新会话时优先自动选中。生成由 [Pydantic AI](https://ai.pydantic.dev/) 驱动：服务端后台线程里跑 agent 工具调用循环，跑完一次性写库（等待中的消息记 pending，落库即 done，出错也落 done 并写明原因，旁边有重试按钮）。页面顶部状态栏显示「等待中 / 已完成」，带 `<meta http-equiv="refresh">` 自动刷新——功能机不用手动点。聊天页顶部有「手动刷新」链接和「跳到最新提问」锚点，长对话一键回到最后一条你发的消息。会话可以连续聊，每次带最近 12 条上下文。设置页有「测试连接」按钮，填完可以先验证密钥。

聊天页用户消息用绿底（`#99FF9E`）、AI 消息用蓝底（`#99C7FF`），这是全站唯一使用 CSS 的地方，且只以内联 `style` 属性出现。AI 回复在服务端渲染 Markdown（粗体、斜体、行内代码、代码块、标题、无序列表），HTML 先整体转义再拼标签防注入；用户消息保持纯文本并保留换行。

设置页可以设置四位数字隐私密码（测试功能）：设置后 AI 消息正文与会话标题在数据库里加密存储，密钥用隐私密码经 PBKDF2-HMAC-SHA256 包装后存在账号上；20 分钟无操作自动锁定，再次进入 AI 页只显示解锁表单。密码可修改（记录不重新加密）也可解除（记录恢复明文），忘记密码则无法恢复记录。

</details>

<details>
<summary><b>云小说</b>（<code>/novel</code>）</summary>

登录后可以传 TXT（UTF-8、GBK、Big5、UTF-16 自动识别）或者直接粘贴文本，单文件最大 15MB。上传要账号，阅读不用：别人拿到 `/n/<随机码>` 链接就能看，不需要注册。

大书可以分段传：书名填一样的，内容就追加到那本书末尾，章节重新切一遍，书架里不会多出一本。单本书累计上限 50MB。

书页和书架都有「下载快照」，把整本书转成诺基亚浏览器快照格式（头部 + HTML，内置自 [nokia_read_novel](https://github.com/aura-deak/nokia_read_novel) 的格式逆向成果），拷进手机存储卡就能离线阅读。`/novel/convert` 还支持上传 TXT 直接下载快照，不入库、不占书库容量。

书架页列出自己的书，有阅读、目录、分享链接和删除。每个账号的总容量 10MB，云小说、AI 对话、RSS 订阅三者共享（书按文件大小、对话按消息和会话标题的字节数、订阅按名称与网址的字节数计），删除即释放；`config.json` 里 `privileged_users` 的账号不限额。配置每次请求都重新读取，改完不用重启。

章节有两种识别方式：一行 `#==#标题` 作分隔符，分隔符这行本身不进正文，第一个分隔符之前的文字算作「前言」；没有分隔符时退回识别「第 X 章」这类标题。正文每页 500 字硬切。

翻页会自动记进度。登录用户的进度存数据库，游客的存在 Cookie 里，书架和书页上都有「继续阅读」，点了直接回到上次看到的位置。

</details>

<details>
<summary><b>词典与翻译</b>（<code>/dict</code>）</summary>

都走免费公开接口、不需要密钥。词典用有道 jsonapi，支持中英双向查词和翻译。网页搜索已并入辅助浏览页，见上面「网页辅助浏览」。需要登录，避免被滥用。

</details>

<details>
<summary><b>天气</b>（<code>/weather</code>）</summary>

[Open-Meteo](https://open-meteo.com/) 免费接口，无需密钥。地理编码支持中英文地名（同名地点列出候选让你挑，只有一个时直接展示），页面给出当前天气与三天预报。Open-Meteo 不可用时自动降级 [wttr.in](https://wttr.in/)（仍拿 JSON，不抓页面）。

查询结果可以存为常用地点（每账号最多 8 个，存名称和经纬度跟账号走）：之后进天气页直接显示第一个已存地点的天气，页顶「我的地点」一行可切换、可删除。需要登录。

</details>

<details>
<summary><b>RSS 阅读</b>（<code>/rss</code>）</summary>

用 [feedparser](https://github.com/kurtmckee/feedparser) 解析订阅源，服务器抓取复用网页浏览同款防护（ssrfguard 地址校验 + robots.txt 尊重），条目正文剥离全部 HTML 标签只留纯文字，按 8 条一页分页。抓取结果缓存 10 分钟，减轻对目标站的压力；每个账号最多 20 个订阅，名称留空时自动取源标题。需要登录。

</details>

<details>
<summary><b>五子棋</b>（<code>/game</code>）</summary>

与机器对弈的五子棋，机器走棋由 [pygomoku](https://pypi.org/project/pygomoku/) 的 AlphaBeta 启发式搜索驱动，先手随机。棋盘渲染为纯 HTML 表格，空格是链接（空 `-`、你 `0`、机器 `x`），点空格落子，机器自动回应。棋盘大小要你先在「测试-字符容纳」页测出浏览器一行能容纳的字符数再填入（8-25；小于 8 无法开局）。状态存在会话里，纯表单操作。

</details>

<details>
<summary><b>浏览器能力测试</b>（<code>/test</code>）</summary>

功能机浏览器能力参差，三个测试帮你在自己的设备上摸底：

- **HTML5 与 CSS3 能力**：一组标记探针（`details`、`progress`、各类 `input`、`canvas`、`svg`、圆角/半透明/阴影/渐变等内联样式），逐项肉眼确认是否正常。
- **字符容纳宽度**：一行 `x`，用 +1/+10/-1/-10 链接调整到「恰好不换行」，该数字就是一行容纳上限（五子棋棋盘大小用它）。
- **页面大小上限**：仅限登录用户，每账号每天限测一次（连续请求间隔超过 10 分钟或达到上限即视为本次测试结束）；初始化时生成一次随机文本文件，后续从文件读取，按钮为 +1000K/+100K/+10K/-10K/-100K/-1000K，默认上限 5MB，按 IP 限流，成功响应允许缓存；参数在 `config.json` 的 `test_size` 节。此页不受全站 8KB 单页限制约束。

</details>

<details>
<summary><b>服务器与节点列表</b>（<code>/servers</code>）</summary>

所有页面（含登录页）底部都有「服务器与节点列表」链接。列表唯一来源是 `data/servers.json`（每条含名称、URL、角色、简介；旧版 `config.json` 的 `servers` 节会在首次加载时自动迁移）。

页面顶部有「申请新服务器」（仅受理申请的服务器显示）与「数据迁移指南」链接。登录用户可提交新登记或申请更改已有信息（填名称、URL、角色、浏览策略、配置说明与简介），由当前服务器管理员在 `/servers/admin` 审核同意或拒绝。列表只代表各服主自行登记，审核仅核对登记信息、无法审核后端，不保证服务器安全。

</details>

## 服务器列表分发：拥护式（软中心式）架构

诺基亚助手不设强制中心：每个部署都是独立实例，数据库与用户数据互不同步，只共享「服务器与节点列表」以帮助用户发现新服务器。**所有服主拥护同一台主服务器时分发效率最高**：主服务器汇总审核通过的登记并对外提供同步接口，其他服主把 `sync_url` 指向它（或指向与它同步的其他服务器）即可自动获得列表。主服务器只是事实上的中心，任何节点都可以自行成为主服务器/只读根，或成为镜像分发节点向上游同步并继续对外分发；即使主服务器下线，已有列表与各镜像也能继续工作。

所有服务器一律视为不可信：列表与申请只保证是登记信息，无法确认服主是否善意或后端是否运行恶意程序。

配置在 `config.json` 的 `sync` 节（热读，缺省为独立实例）：

```json
"sync": {
  "sync_paused": false,
  "syncable": false,
  "sync_url": "",
  "accept_applications": false,
  "local_url": []
}
```

| 角色 | `sync_url` | `sync_paused` | `syncable` | `accept_applications` | 说明 |
|---|---|---|---|---|---|
| standalone（独立实例） | 空 | 无意义 | false | false | 不接入分发体系，不拉取、不对外、不接申请 |
| root（主服务器/独立根） | 空 | 无意义 | true | true | 自己维护列表、对外同步、受理新节点申请 |
| root_readonly（只读根） | 空 | 无意义 | true | false | 对外分发预置列表但不接受申请 |
| mirror_distributor（镜像分发节点） | 非空（上游） | false | true | false | 从上游同步并覆盖本地列表，同时允许其他节点同步自己 |
| mirror_consumer（纯消费镜像） | 非空（上游） | false | false | false | 只从上游拉列表给自己用，不对外提供同步 |
| mirror_paused（暂停同步的镜像） | 非空 | true | true/false | false | 暂停同步的状态（不是独立身份），保留上游地址与当前列表 |

说明：

- 角色只是给服主对照配置的语义，代码按同样的规则行事；`accept_applications` 只在 `sync_url` 为空且 `syncable` 为真时有效，镜像上会被忽略（否则结果会被同步覆盖）。
- 同步接口：`GET /api/servers/sync?source=<请求方基址>`（仅 `syncable` 为真时可用），返回 `{"ok": true, "source": <本机同步源地址>, "servers": [...]}`。
- 防自拉与环路：请求携带自身基址作为 `source`，接收方发现 `source` 等于本机 `local_url` 任一项即拒绝；快照响应带回本机的同步源地址，请求方发现响应 `source` 是本机地址（含上游互指）即拒绝覆盖。
- 镜像每天在随机时间拉取 `{sync_url}/api/servers/sync` 并覆盖 `data/servers.json`；覆盖前校验响应是合法 JSON、列表非空且结构合法（名称、http/https URL、合法角色、简介限长）；任一校验失败保留旧列表。
- 数据搬家：各服务器数据库不同步，换服请在旧服「设置 → 数据备份」下载 ZIP，到新服「设置 → 恢复」上传（含账号元数据与小说正文，不含明文接口密钥）；详见站内 `/servers/migrate`。

## 账号与安全

账号全站共用一次登录，签名 Cookie 有效期 30 天。注册和登录都要填图形验证码，由 easy-captcha 生成，120×40 PNG，用完即作废。全站按 IP 和用户名两个维度限流，默认每分钟 120 次和 60 次，额度写在 `config.json` 里。数据存在 SQLite（`data/nokia.db`），小说正文单独存成 UTF-8 文本文件，放在 `data/novels/`。

主页公告栏和 `/announcements` 都不分页：主页列出当前用户所有未读公告的标题（未登录也能看，只读，点击标题进入正文，已读后不再显示）；`/announcements`（全部公告页）列出全部公告的标题，无论是否已读。公告无标题时显示「无标题」。`config.json` 里 `admin_users` 列出的账号登录后可发布、编辑、删除公告（标题必填，标题 60 字、正文 300 字内，换行保留）；管理页 `/announcements/manage` 列出全部公告（含已读）及每篇已读人数。打开正文会记录当前读者已读，标题旁与正文底部显示已读人数。配置每次请求都重读，改完免重启。

另有带鉴权的公告发布 API（`POST /api/announce`，JSON：`{title?, author?, content}`，`title` 可省略以兼容旧调用）：密钥存 `config.json` 的 `api_keys.announce`，请求带 `X-Api-Key` 头（或 `Authorization: Bearer`），每次请求热读配置；配套 `.github/workflows/announce.yml` 在打 tag 时把版本日志（生成逻辑与 release 相同，标题为 `x.y.z发布`，tag 去掉前导 `v`）经该 API 发上公告栏，站点地址存 GitHub secrets 的 `ANNOUNCE_URL` 和 `ANNOUNCE_API_KEY`，仓库不落任何部署信息。

管理员另有「用户统计」页（`/admin/stats`）：登录用户每次请求都由限流中间件节流更新 `last_seen_at`（约 5 分钟落一次库，避免高频写），统计页显示总用户数、今日/近7天/近30天活跃数，以及按最近活跃排序的用户列表（注册时间与最近活跃，12 个一页）。

设置页（`/settings`）还集中了账号退出、底栏功能显隐（七个功能可隐藏，主页/全部功能/设置固定显示）、偏好 AI 模型、意见反馈、隐私密码，以及数据备份与注销。备份下载为 ZIP（小说原文 + JSON 元数据，不含明文接口密钥；设了隐私密码需先输入），上传 ZIP 会整账号覆盖恢复；注销需输入用户名确认，随后删除账号与全部数据。

登录用户可在设置页的意见反馈区把问题或建议发给管理员：纯文本、单条 500 字内、换行保留；管理员在 `/admin/feedback` 查看（12 条一页，新在前）并可逐条删除。

反馈另有带鉴权的 API：`GET /api/feedback` 拉取全部（新在前）、`DELETE /api/feedback/<id>` 删除单条，密钥存 `config.json` 的 `api_keys.feedback`（热读），配套 `.github/workflows/feedback.yml` 每周五 17:00（北京时间）跑一次，把反馈逐条转成 GitHub issue 后删除原条目、腾空反馈箱；站点地址存 GitHub secrets 的 `FEEDBACK_URL` 和 `FEEDBACK_API_KEY`。

## 运行

```sh
uv venv .venv                # 或 python3 -m venv .venv
uv pip install --python .venv/bin/python -r requirements.txt
./run.sh            # 默认 0.0.0.0:8000；没有 .venv 或依赖较新时自动同步
PORT=8080 ./run.sh  # 换端口
```

`run.sh` 用 [uv](https://docs.astral.sh/uv/) 管依赖（机器没装 uv 时退回 venv + pip），只要 `requirements.txt` 比 `.venv` 新就会重建并重装。

手机浏览器打开 `http://<电脑IP>:8000/`。

### 部署脚本

```sh
python3 deploy.py
```

脚本只用 Python 标准库，启动先选中英文或中文，主菜单有两项：

- **初始化**：检查并安装依赖（uv 优先、venv + pip 兜底）→ 交互生成 `config.json`（按 `deploy_meta.json` 逐项显示语义说明并询问是否添加该键：`deploy` 问服务器名、`rate_limit` 问限流次数、`api_keys` 问是否随机生成 `announce`/`feedback`，`browse` 分别选浏览策略（robots.txt，宽松/严格）与网络安全策略（SSRF/端口/代理，宽松/严格/最严格）预设，`sync` 按角色预设（独立实例/主服务器/只读根/镜像分发/纯消费镜像）填写，其余项确认添加即填入示例值，拒绝则省略该键走代码默认）和 `data/api_keys.json`（权限 600，可填模型密钥）→ 可选自动配置 SearXNG：询问本机是否已有 SearXNG 实例，有则询问部署端口并写入 `searxng_url`；没有则从源码克隆到 `~/searxng`（git clone + venv + pip install，清华镜像）、改写 `searx/settings.yml`（随机 `secret_key`、端口 8888、`formats` 加 `json`）、写入 `searxng.service` 用户服务并配置 `searxng_url` → 可选自动配置 Gatus（健康页 `/status` 的监控后端）：询问本机是否已有 Gatus 实例，有则询问端口并写入 `gatus_url`；没有则安装到 `~/gatus`（目录里已有可执行文件则复用，否则 `go install github.com/TwiN/gatus/v5@latest` 并放入 `~/gatus/gatus`）、生成 `~/gatus/config.yaml`（监听 `127.0.0.1:8889`、sqlite 存 `~/gatus/data.db`，默认监控本机站点与已配置的 SearXNG）、写入 `gatus.service` 用户服务并配置 `gatus_url` → 询问是否把用户名加入 `admin_users`（账号仍需在网页注册）→ 询问是否添加 systemd 用户服务。加服务时会询问 gunicorn 运行配置：监听地址、端口、worker 数（默认 1，多 worker 会提示进程内缓存/锁不一致风险）、线程数（默认 4，gthread）、超时秒数与日志文件，然后写入 `~/.config/systemd/user/nokia-assistant.service`（`ExecStart` 执行 `.venv/bin/gunicorn ... app:app`）并可选现在启用启动。
- **编辑配置文件**：交互式修改 `config.json` 和 `data/api_keys.json`，按当前值类型校验输入（布尔、整数、列表、JSON 对象），密钥字段显示掩码，每次保存原子写回。每项显示语义化的名称与说明（来自 `deploy_meta.json`，中英双语，未收录的项回退显示原始路径）。

### Docker 一键部署

不想装 systemd/依赖时可用 Docker Compose 一次启动站点 + Gatus：

```sh
docker compose up -d --build
```

- 站点：`http://<主机>:8000/`；Gatus 管理界面只绑本机 `127.0.0.1:8889`（容器内 8080），健康页 `/status` 经 `http://gatus:8080` 读取状态。
- 首次启动自动从 example 生成配置：`./config/config.json`（持久化配置，另有 `secret.key`）、`./data/api_keys.json`（权限 600）与 `./data/` 下的 SQLite/小说文件。在 `./config/config.json` 里写 `admin_users`、`api_keys` 等后重启生效（`gatus_url` 等热读项免重启）。
- Gatus 配置在 `./gatus/config.yaml`（sqlite 存 `./gatus/data.db`），默认监控 `http://nokia-assistant:8000/`；改完执行 `docker compose restart gatus`。`docker-compose.yml` 里的 `GATUS_URL` 环境变量只在容器启动时覆盖 `config.json` 的 `gatus_url`。
- 升级：`git pull && docker compose up -d --build`。
- 备份：打包 `./config`、`./data`、`./gatus` 三个目录即可（含账号、小说、密钥与监控历史）。

裸机部署（`python3 deploy.py`，含 SearXNG/Gatus systemd 用户服务）与 Docker 部署二选一即可。

## 配置

`config.json` 和 `data/api_keys.json` 都在 .gitignore 里，仓库只放了同名的 example 文件作格式参考。

`config.json`：

```json
{
  "privileged_users": ["Alice"],
  "admin_users": ["Bob"],
  "rate_limit": {"ip_per_minute": 120, "user_per_minute": 60},
  "captcha_fixed": "",
  "api_keys": {"announce": "长随机串", "feedback": "另一条长随机串"},
  "deploy": {
    "server_name": "official",
    "extra_html": "<p>感谢 <a href=\"https://example.com/\">某某</a>。</p>"
  },
  "sync": {
    "sync_paused": false,
    "syncable": false,
    "sync_url": "",
    "accept_applications": false,
    "local_url": []
  }
}
```

- `privileged_users`：特权用户名，可以用 magpie 模型，账号容量不限量。
- `admin_users`：管理员用户名，可在主页公告板发布/删除公告、访问 `/admin/stats` 用户统计页；与特权用户相互独立。
- `rate_limit`：限流额度，缺哪项就用默认值。
- `captcha_fixed`：填了就用固定验证码，只给测试用，正式部署留空。
- `api_keys`：带鉴权 API 的密钥组。`announce` 供 `POST /api/announce` 发布公告、`feedback` 供 `GET/DELETE /api/feedback` 拉取与删除反馈（GitHub Actions 用），不配即对应 API 一律 401。
- `sync`：服务器列表分发与同步配置（`sync_paused`、`syncable`、`sync_url`、`accept_applications`、`local_url`），角色对照与同步协议见上文「服务器列表分发：拥护式（软中心式）架构」；旧版 `servers` 节已废弃，首次加载会迁移到 `data/servers.json`。
- `gatus_url`：Gatus API 基址（热读，如 `http://127.0.0.1:8889`），健康页 `/status` 用它拉取各端点状态；留空则健康页只提示未配置。
- `deploy`：部署信息，显示在关于页的「部署信息」节，每次请求热读。`server_name` 为服务器名称（如 `official`）；`deploy_date` 为部署日期（如 `2026-12-27`），关于页显示「该服务器于...部署」，健康页 `/status` 显示「自...开始检测以来」，留空不显示；`extra_html` 为拓展信息，按 HTML 原样输出（配置为本地可信内容），可放致谢、部署说明等。

`data/api_keys.json` 放内置模型的地址和密钥，`api_keys.example.json` 里有完整结构：`free_groups` 是数组，每组一个 `base_url`、一个 `api_key` 和一个 `models` 列表，可加 `"default": true` 把该组排到最前并作为默认模型（组顺序与默认完全由配置决定，代码不按厂商名判断）；`magpie` 是一组同样的字段。文件权限建议 600。

`secret.key` 是会话签名密钥，首次启动自动生成 32 字节随机值，权限 600，可以用环境变量 `SECRET_KEY` 覆盖。删掉这个文件，所有登录态一起失效。

## 测试

```sh
.venv/bin/python tests/mock_openai.py &   # 模拟 OpenAI 接口，监听 5801
.venv/bin/python tests/test_flow.py       # 端到端测试
```

测试会临时改写 `config.json`（固定验证码、放开限流），跑完还原。测试只验证后端（状态码、重定向、响应头、数据库与文件副作用、后端函数与 API JSON），不写页面元素、文案、样式或页面体积等前端断言。覆盖注册登录（含验证码异常路径）、代理清洗与分页、表单代理提交、ssrfguard 拦截、浏览策略开关、AI 三层模型与异步生成、偏好模型、Markdown 渲染、隐私密码的加密/锁定/驱逐/修改/解除、ZIP 备份下载与覆盖恢复、注销删号、小说上传与章节分页、阅读进度、共享配额限制、公告与发布 API、意见反馈与 API、用户统计与管理员判定、搜索路由、天气常用地点、RSS 订阅与解析、关于页后端数据。

## 依赖许可

第三方依赖的许可证清单在根目录 `LICENSES`（包名 → 许可证一行一条），由 `tools/gen_licenses.py` 从 venv 的包元数据自动生成；依赖升级后重新跑一次并提交：

```sh
.venv/bin/python tools/gen_licenses.py
```

关于页（`/about`）会现场读取它渲染列表，同时显示版本号（`.version` 文件，部署时写入 tag 名）、GPLv3 原文链接和 `deploy` 部署信息。

## 已知限制

- 代理只把表单转成 GET，搜索这类场景够用；需要 POST 还带登录态的表单提交不了。
- 免费模型的密钥写在服务器本地文件里，所有访客共用同一个 key。
- ssrfguard 只放行 80、443、8080 端口。跑 Clash 这类 fake-ip 代理的机器额外放行了 `198.18.0.0/15`，走系统代理时解析由代理层完成，IP 固定那层保护就交出去了。

## 目录

```
app.py        入口：蓝图注册、限流中间件、错误页
auth.py       注册、登录、登出、验证码
browse.py     网页抓取、清洗、分页、站内搜索（SearXNG）
aichat.py     AI 对话（Pydantic AI）
novels.py     云小说（含快照下载与 TXT 转换）
snapshot.py   诺基亚浏览器快照格式
tools.py      词典（中英）+ 翻译（搜索已并入浏览页）
weather.py    天气（Open-Meteo，wttr.in 降级）
rss.py        RSS 阅读器（feedparser）
game.py       52 周奋斗（FightOrRest 重实现）
aikeys.py     内置模型加载与分层
ratelimit.py  IP 与用户名限流
announce.py   公告（主页摘要 + /announcements 列表 + 鉴权 API）
feedback.py   意见反馈（设置页提交、管理员查看/删除 + 鉴权 API）
features.py   全部功能页（/features）
health.py     极简健康页 /status：读取 Gatus API 展示端点状态
Dockerfile / docker-compose.yml / docker-entrypoint.sh / gatus/  Docker 一键部署（站点 + Gatus）
deploy.py     部署脚本：初始化/自动配置 SearXNG 与 Gatus/配置编辑器
settings.py   设置页：底栏显隐、偏好模型、反馈、隐私密码、备份/恢复/注销
secure.py     隐私密码加密原语（PBKDF2 + 流加密 + HMAC）
mdrender.py   服务端 Markdown 渲染（AI 回复）
db.py         SQLite
quota.py      账号容量（10MB 三功能共享）
helpers.py    登录态、提示页等公共函数
about.py      关于页（版本号 + GPLv3 链接 + LICENSES 列表）
templates/    纯 HTML 模板
tools/        gen_licenses.py 生成依赖许可证清单
```

## 许可

Copyright (C) 2026 陈子涵

本项目以 GNU General Public License v3.0 发布，全文见 LICENSE。
