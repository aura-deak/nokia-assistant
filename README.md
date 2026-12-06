# 诺基亚助手
![吉祥物](image.png)

一个给功能机浏览器用的 Flask 网站。目标设备是诺基亚这类老手机：屏幕小、内存少，浏览器只认最基本的 HTML，页面稍大就打不开。站点因此没有 CSS、没有 JavaScript、不做布局，所有页面由服务端拼成纯 HTML，单页控制在 8KB 以内。

响应头统一带 `Cache-Control: no-store`——功能机浏览器和运营商网关都爱缓存页面，而 AI 回复要靠自动刷新看到，不关掉缓存就会一直显示旧内容。主导航给每个入口挂了 `accesskey` 数字键，部分机型能直接按数字跳转。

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

每条消息可以选模型，回复下方显示实际用的哪个。默认选中的是 NVIDIA 组模型（免费组在列表里排最前；配置了个人接口的用户则以个人接口优先）；每个会话记住上次所选的模型，下一轮默认选中并排在列表第一位。生成由 [Pydantic AI](https://ai.pydantic.dev/) 驱动：服务端后台线程里跑 agent 工具调用循环，跑完一次性写库（等待中的消息记 pending，落库即 done，出错也落 done 并写明原因，旁边有重试按钮）。页面顶部状态栏显示「等待中 / 已完成」，带 `<meta http-equiv="refresh">` 自动刷新——功能机不用手动点。聊天页顶部有「手动刷新」链接和「跳到最新提问」锚点，长对话一键回到最后一条你发的消息。会话可以连续聊，每次带最近 12 条上下文。设置页有「测试连接」按钮，填完可以先验证密钥。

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
<summary><b>52 周奋斗</b>（<code>/game</code>）</summary>

重实现自 [FightOrRest](https://github.com/aura-deak/FightOrRest)。52 周，每周选择休息（精力 +5、灵感 +3）或奋斗（精力 -5、灵感 -3，成就 +7 加随机数，上限为当前灵感），精力或灵感归零提前结束，最后看总成就。状态存在会话里，纯表单操作。

</details>

## 账号与安全

账号全站共用一次登录，签名 Cookie 有效期 30 天。注册和登录都要填图形验证码，由 easy-captcha 生成，120×40 PNG，用完即作废。全站按 IP 和用户名两个维度限流，默认每分钟 120 次和 60 次，额度写在 `config.json` 里。数据存在 SQLite（`data/nokia.db`），小说正文单独存成 UTF-8 文本文件，放在 `data/novels/`。

主页是公告板：未登录也能看公告（只读），看完再引导登录；`config.json` 里 `admin_users` 列出的账号登录后可以发布和删除公告（纯文本，换行保留，每条 300 字内，每页 6 条自动分页），配置每次请求都重读，改完免重启。

另有带鉴权的公告发布 API（`POST /api/announce`，JSON：`{author?, content}`）：密钥存 `config.json` 的 `api_keys.announce`，请求带 `X-Api-Key` 头（或 `Authorization: Bearer`），每次请求热读配置；配套 `.github/workflows/announce.yml` 在打 tag 时把版本日志（生成逻辑与 release 相同）经该 API 发上公告栏，站点地址存 GitHub secrets 的 `ANNOUNCE_URL` 和 `ANNOUNCE_API_KEY`，仓库不落任何部署信息。

管理员另有「用户统计」页（`/admin/stats`）：登录用户每次请求都由限流中间件节流更新 `last_seen_at`（约 5 分钟落一次库，避免高频写），统计页显示总用户数、今日/近7天/近30天活跃数，以及按最近活跃排序的用户列表（注册时间与最近活跃，12 个一页）。

登录用户可通过「意见反馈」（`/feedback`）把问题或建议发给管理员：纯文本、单条 500 字内、换行保留；管理员在 `/admin/feedback` 查看（12 条一页，新在前）并可逐条删除。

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

## 配置

`config.json` 和 `data/api_keys.json` 都在 .gitignore 里，仓库只放了同名的 example 文件作格式参考。

`config.json`：

```json
{
  "privileged_users": ["Alice"],
  "admin_users": ["Bob"],
  "rate_limit": {"ip_per_minute": 120, "user_per_minute": 60},
  "captcha_fixed": "",
  "api_keys": {"announce": "长随机串", "feedback": "另一条长随机串"}
}
```

- `privileged_users`：特权用户名，可以用 magpie 模型，账号容量不限量。
- `admin_users`：管理员用户名，可在主页公告板发布/删除公告、访问 `/admin/stats` 用户统计页；与特权用户相互独立。
- `rate_limit`：限流额度，缺哪项就用默认值。
- `captcha_fixed`：填了就用固定验证码，只给测试用，正式部署留空。
- `api_keys`：带鉴权 API 的密钥组。`announce` 供 `POST /api/announce` 发布公告、`feedback` 供 `GET/DELETE /api/feedback` 拉取与删除反馈（GitHub Actions 用），不配即对应 API 一律 401。

`data/api_keys.json` 放内置模型的地址和密钥，`api_keys.example.json` 里有完整结构：`free_groups` 是数组，每组一个 `base_url`、一个 `api_key` 和一个 `models` 列表；`magpie` 是一组同样的字段。文件权限建议 600。

`secret.key` 是会话签名密钥，首次启动自动生成 32 字节随机值，权限 600，可以用环境变量 `SECRET_KEY` 覆盖。删掉这个文件，所有登录态一起失效。

## 测试

```sh
.venv/bin/python tests/mock_openai.py &   # 模拟 OpenAI 接口，监听 5801
.venv/bin/python tests/test_flow.py       # 端到端测试
```

测试会临时改写 `config.json`（固定验证码、放开限流），跑完还原。覆盖注册登录（含验证码异常路径）、代理清洗与分页、表单代理提交、ssrfguard 拦截、浏览策略开关、AI 三层模型与异步生成、小说上传与章节分页、阅读进度、共享配额限制、公告板、意见反馈、用户统计页、SearXNG 搜索、天气、RSS 订阅与分页、关于页，以及每个页面无 CSS/JS 且小于 8KB。

## 依赖许可

第三方依赖的许可证清单在根目录 `LICENSES`（包名 → 许可证一行一条），由 `tools/gen_licenses.py` 从 venv 的包元数据自动生成；依赖升级后重新跑一次并提交：

```sh
.venv/bin/python tools/gen_licenses.py
```

关于页（`/about`）会现场读取它渲染列表，同时显示版本号（`.version` 文件，部署时写入 tag 名）和 GPLv3 原文链接。

## 已知限制

- 代理只把表单转成 GET，搜索这类场景够用；需要 POST 还带登录态的表单提交不了。
- 免费模型的密钥写在服务器本地文件里，所有访客共用同一个 key。
- 经 cloudflare quick tunnel 上传几 MB 以上的文件容易 502。大书走局域网，或者用同名分段分几次传。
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
announce.py   主页公告板（管理员发布/删除 + 鉴权 API）
feedback.py   意见反馈（用户提交、管理员查看/删除 + 鉴权 API）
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
