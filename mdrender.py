"""极简 Markdown → HTML（零依赖），供 AI 回复在服务端渲染。
先整体 HTML 转义，再处理代码块、标题、无序列表、粗体、斜体、
行内代码与换行，输出可直接放进页面的片段。"""

import html
import re

from markupsafe import Markup

_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_HEAD = re.compile(r"^(#{1,6})\s+(.*)$")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+?)\*(?!\*)")


def _inline(s):
    """行内语法。先把代码段换成占位符，避免其中的星号被误处理。"""
    codes = []

    def stash(m):
        codes.append(m.group(1))
        return "\x00%d\x00" % (len(codes) - 1)

    s = _INLINE_CODE.sub(stash, s)
    s = _BOLD.sub(r"<b>\1</b>", s)
    s = _ITALIC.sub(r"<i>\1</i>", s)
    for i, c in enumerate(codes):
        s = s.replace("\x00%d\x00" % i, "<code>%s</code>" % c)
    return s


def render(text):
    s = html.escape(str(text or ""), quote=False)
    blocks = []

    def stash(m):
        blocks.append(m.group(1).rstrip("\n"))
        return "\x01%d\x01" % (len(blocks) - 1)

    s = _FENCE.sub(stash, s)
    lines = s.split("\n")
    parts = []
    i = 0
    while i < len(lines):
        st = lines[i].strip()
        m = re.match(r"^\x01(\d+)\x01$", st)
        if m:
            parts.append("<pre><code>%s</code></pre>" % blocks[int(m.group(1))])
            i += 1
            continue
        m = _HEAD.match(st)
        if m:
            lvl = min(len(m.group(1)) + 1, 6)      # 页面已有 h1/h2，正文从 h2 起
            parts.append("<h%d>%s</h%d>" % (lvl, _inline(m.group(2)), lvl))
            i += 1
            continue
        if st.startswith("- "):
            items = []
            while i < len(lines) and lines[i].strip().startswith("- "):
                items.append("<li>%s</li>" % _inline(lines[i].strip()[2:]))
                i += 1
            parts.append("<ul>%s</ul>" % "".join(items))
            continue
        if not st:
            i += 1
            continue
        buf = []
        while i < len(lines) and lines[i].strip():
            nxt = lines[i].strip()
            if _HEAD.match(nxt) or nxt.startswith("- ") or re.match(r"^\x01\d+\x01$", nxt):
                break
            buf.append(_inline(nxt))
            i += 1
        parts.append("<br>".join(buf))
    return Markup("\n".join(parts))
