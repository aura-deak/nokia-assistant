"""关于页：版本号、GPLv3 原文链接、部署信息、第三方依赖许可证清单。

- 版本号：运行时读仓库里 git describe 的落盘文件 .version（工作流打 tag 时
  无 git 环境，所以由 release.yml 写入 tag 名）；读不到显示 dev。
- GPLv3：链到 GNU 官网原文。
- 部署信息：读 config.json 的 deploy 节（server_name、extra_html），
  其中 extra_html 按 HTML 原样输出（配置为本地可信内容）；每次请求重读。
- LICENSES：由 tools/gen_licenses.py 从 venv 包元数据生成的本地文件
  （名字: 许可证 一行一条），页面现场拼，无需重启。"""

import json
import os

from flask import Blueprint, render_template

bp = Blueprint("about", __name__)

_BASE = os.path.dirname(os.path.abspath(__file__))
_VERSION_FILE = os.path.join(_BASE, ".version")
_LICENSES_FILE = os.path.join(_BASE, "LICENSES")
_CONFIG_FILE = os.path.join(_BASE, "config.json")

GPLV3_URL = "https://www.gnu.org/licenses/gpl-3.0.html"


def _version():
    """读 .version（release 工作流随 tag 写入）；没有则 dev。"""
    try:
        with open(_VERSION_FILE, encoding="utf-8") as f:
            v = f.read().strip()
        if v:
            return v
    except OSError:
        pass
    return "dev"


def _licenses():
    """读 LICENSES 文件 → [(名称, 许可证)]，忽略注释与空行。"""
    try:
        with open(_LICENSES_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        name, lic = line.split(":", 1)
        out.append((name.strip(), lic.strip()))
    return out


def _deploy():
    """读 config.json 的 deploy 节（每次请求重读，改完免重启）。"""
    try:
        with open(_CONFIG_FILE, "rb") as f:
            cfg = json.loads(f.read().decode("utf-8"))
        d = cfg.get("deploy") if isinstance(cfg, dict) else None
    except (OSError, ValueError):
        d = None
    if not isinstance(d, dict):
        return {"server_name": "", "extra_html": ""}
    name = d.get("server_name")
    extra = d.get("extra_html")
    return {
        "server_name": name.strip() if isinstance(name, str) else "",
        "extra_html": extra.strip() if isinstance(extra, str) else "",
    }


@bp.route("/about")
def page():
    return render_template("about.html", version=_version(),
                           gplv3_url=GPLV3_URL, licenses=_licenses(),
                           deploy=_deploy())


@bp.route("/servers")
def servers():
    """服务器与节点列表：config.json 的 servers 节（名称→URL，热读）。"""
    from helpers import load_servers
    return render_template("servers.html", servers=load_servers())
