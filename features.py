"""全部功能页：底栏七个功能一页总览。"""

from flask import Blueprint, render_template

from helpers import NAV_FUNCS

bp = Blueprint("features", __name__)

_DESCS = {
    "browse": "服务器代抓网页，去脚本图片，分页阅读，自带搜索与快捷入口。",
    "ai": "多模型对话，后台生成自动刷新，回复按 Markdown 排版。",
    "novel": "上传 TXT 或粘贴文本，在线分章阅读，可导出诺基亚快照。",
    "dict": "中英双向词典与翻译，走免费公开接口。",
    "weather": "当前天气与三天预报，可存常用地点，失败自动降级。",
    "rss": "订阅 RSS/Atom 源，纯文本阅读，服务器缓存十分钟。",
    "game": "五子棋对弈：棋盘大小按浏览器字符容纳上限填入，先手随机。",
    "test": "浏览器能力测试：HTML5/CSS3 探针、字符容纳宽度、页面大小上限。",
    "status": "各服务健康状态（Gatus 监控）。",
    "countdown": "倒计日：重要日期倒数，支持每天/每周/每月/每年（公历与农历）重复，可加法定节假日特殊项；名称可用隐私密码加密。",
}


@bp.route("/features")
def features():
    items = [(slug, name, href, _DESCS.get(slug, ""))
             for slug, name, href in NAV_FUNCS]
    return render_template("features.html", items=items)
