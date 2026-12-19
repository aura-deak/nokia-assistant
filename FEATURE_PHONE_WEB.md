# 功能机网页开发范式

本项目的所有页面面向诺基亚等早期功能机浏览器：屏幕小、内存少、只认基本 HTML。
新页面、新功能一律按本文写；与 `CLAUDE.md` 冲突时以 `CLAUDE.md` 为准。

## 硬约束

1. **纯静态 HTML**：无 CSS、无 JavaScript、无注释。唯一例外是聊天页消息底色用的
   内联 `style` 属性（`#99FF9E` / `#99C7FF`），不要新增其他样式。
2. **不加图片**：唯一例外是登录/注册页的验证码 `<img src="/captcha.png">`。
3. **单页 < 8KB**：测试逐页断言。内容多就服务端分页/截断，不要整页铺。
4. **所有页面响应头 `Cache-Control: no-store`**：已在 `app.py` 的 `after_request`
   统一加，新蓝图不用管，但也别自己覆盖。
5. 不加 HTML 注释（`<!-- -->`），页面注释没有任何用处还占体积。

## 可用的 HTML 元素

`p` `br` `hr` `h2` `b` `i` `small` `code` `a` `form` `input` `select`/`option`
`textarea` `label` `details`/`summary`。

- 排版基本靠 `<p>` + `<br>` + `<hr>`，不要用 `div` 布局、`table` 布局、`span` 样式。
- 按钮一律 `<input type="submit" value="保存">`，不用 `<button>`。
- 折叠交互只用纯 HTML 的 `<details>/<summary>`（不需要 JS/CSS）：
  - **`<summary>` 必须是 `<details>` 的第一个子元素**，放在其后会把收起状态弄坏；
  - 收起时除 summary 外的内容全部隐藏，所以关键信息（标题、状态、重试入口）
    要么放 summary 里，要么留在折叠块外面；
  - 默认收起（不写 `open`），低频区块才值得折叠。

## 服务端渲染约定

- Jinja 模板 + `base.html`（导航、页脚已内置），页面只写 `{% block body %}`。
  导航是两行：固定入口（主页/全部功能/设置）+ 七个功能入口，由 `base.html` 生成。
- 用户输入一律经 Jinja 自动转义；需要保留换行的文本用 `helpers.nl2br`
  （先转义再把 `\n` 换 `<br>`），AI 的 Markdown 用 `mdrender` 的 `md` 过滤器
  （内部先整体转义再渲染）。
- 操作结果的反馈页统一走 `helpers.msg_page(title, lines, back=...)`，
  不要自己拼跳转页。
- 列表分页在服务端切：参考 `browse.py` 的 `PAGE_BUDGET`（约 5000 字符/页）
  与 RSS/公告的固定条数分页（6/12 条/页），页尾给「上一页/下一页」。
- 抓取或生成长文本时先截断再入页，保证加上页头和导航后仍 < 8KB。

## 表单与导航

- 站内表单一律 `method="post"`；链接筛选条件用 GET 查询参数（`?pid=`、`?page=`）。
- 表单控件记得 `name`，并用 `size=`/`maxlength=` 控制功能机上的输入宽度。
- 代理浏览只把目标表单转成 GET，站外需要 POST 的表单提交不了，这是已知限制。
- 所有页面都能从主导航或对应列表页一键到达，不要做只能手工输 URL 的入口。

## 测试要求

测试只测后端，一律不准写前端相关测试（例如断言某个元素是否存在、页面文案、
链接/表单/选项、样式、CSS/JS 检查、页面体积或布局）。改动后必须跑通全部断言
（`tests/test_flow.py`），只验证 HTTP 状态码、重定向、响应头、Cookie、数据库与
文件副作用、后端函数返回值与 API JSON。新增功能只补后端断言。
