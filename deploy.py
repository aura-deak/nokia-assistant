#!/usr/bin/env python3
"""诺基亚助手部署脚本：仅用 Python 标准库，可直接用系统 python3 运行。

功能：
- 启动先选择中文 / English；
- 初始化：安装依赖、交互式生成 config.json 与 data/api_keys.json、
  可选把用户名加入 admin_users、可选注册 systemd 用户服务（gunicorn）；
- 交互式编辑 config.json 与 data/api_keys.json。
"""

import json
import datetime
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
KEYS_PATH = os.path.join(BASE_DIR, "data", "api_keys.json")
CONFIG_EXAMPLE = os.path.join(BASE_DIR, "config.example.json")
KEYS_EXAMPLE = os.path.join(BASE_DIR, "api_keys.example.json")
SERVICE_NAME = "nokia-assistant.service"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{2,16}$")

META_PATH = os.path.join(BASE_DIR, "deploy_meta.json")

# 配置项语义描述（deploy_meta.json），延迟加载并缓存
_META_CACHE = None


def load_meta():
    global _META_CACHE
    if _META_CACHE is None:
        try:
            with open(META_PATH, "r", encoding="utf-8") as f:
                _META_CACHE = json.load(f)
        except (OSError, ValueError):
            _META_CACHE = {}
    return _META_CACHE


def meta_for(file_key, path, index=None):
    """返回 (label, desc)；未命中语义表时回退为原始路径。"""
    meta = load_meta().get(file_key, {})
    cands = [path]
    parts = path.split(".")
    wildcard = ".".join("*" if p.isdigit() else p for p in parts)
    cands.append(wildcard)
    if "." in path:
        # 前缀通配：api_keys.announce -> api_keys.*
        cands.append(wildcard.rsplit(".", 1)[0] + ".*")
    entry = None
    for cand in cands:
        if cand in meta:
            entry = meta[cand]
            break
    if entry is None:
        return path, ""
    label = entry.get("label")
    if isinstance(label, dict):
        label = label.get(LANG) or label.get("zh") or path
    label = (label or path).format(i=(index + 1) if index is not None else 0,
                                   k=path.split(".")[-1])
    desc = entry.get("desc")
    if isinstance(desc, dict):
        desc = desc.get(LANG) or desc.get("zh") or ""
    return label, desc or ""


def _example_value(save_path, path):
    """从 example 文件取同名路径的默认值；取不到返回 None。"""
    ex = (CONFIG_EXAMPLE if os.path.basename(save_path) == "config.json"
          else KEYS_EXAMPLE)
    data = load_json(ex, default=None)
    if data is None:
        return None
    try:
        return get_path(data, path)
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _addable_keys(file_key, path, node):
    """语义表中当前节点下可添加（尚不存在）的子键 [(key, label, desc)]。"""
    meta = load_meta().get(file_key, {})
    prefix = path + "." if path else ""
    out = []
    seen = set()
    for mp, entry in meta.items():
        if mp == "_comment" or mp == path or not mp.startswith(prefix):
            continue
        rest = mp[len(prefix):]
        if "*" in rest or "." in rest:
            continue
        if rest in node or rest in seen:
            continue
        seen.add(rest)
        label = entry.get("label")
        if isinstance(label, dict):
            label = label.get(LANG) or label.get("zh") or mp
        desc = entry.get("desc")
        if isinstance(desc, dict):
            desc = desc.get(LANG) or desc.get("zh") or ""
        out.append((rest, label or mp, desc or ""))
    return sorted(out)


def _prompt_add_value(save_path, child_path, input_fn):
    """添加新键时询问值：优先用 example 文件同名路径作默认。"""
    example = _example_value(save_path, child_path)
    if example is not None:
        shown = format_for_display(example, child_path)
        hint = ("%s（回车用示例值 %s）" % (t("add_value"), shown)
                if LANG == "zh" else
                "%s (Enter for example %s)" % (t("add_value"), shown))
    else:
        hint = t("add_value")
    raw = ask(hint, "", input_fn=input_fn)
    if raw == "" and example is not None:
        return example
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return raw

LANG = "zh"

TEXT = {
    "zh": {
        "lang_title": "请选择语言 / Select language:",
        "lang_zh": "1) 中文",
        "lang_en": "2) English",
        "lang_choice": "> ",
        "menu_title": "\n=== 诺基亚助手部署脚本 ===",
        "menu_init": "1) 初始化",
        "menu_edit": "2) 编辑配置文件",
        "menu_exit": "0) 退出",
        "choice": "请选择: ",
        "bye": "已退出。",
        "init_title": "\n--- 初始化 ---",
        "mkdirs": "创建数据目录: {path}",
        "deps_check": "检查依赖 .venv ...",
        "deps_ok": "依赖已是最新，跳过安装。",
        "deps_run": "安装依赖（可能需要一点时间）...",
        "deps_fail": "依赖安装失败，请检查网络或手动安装。",
        "config_exists": "config.json 已存在，保留现有配置（可用编辑器修改）。",
        "config_created": "已生成 config.json: {path}",
        "ask_add_config_key": "是否添加配置项「{label}」？",
        "ask_browse_preset": "选择浏览策略预设（robots.txt）",
        "browse_preset_loose": "宽松（不遵守 robots.txt，没有 robots.txt 视为允许）",
        "browse_preset_strict": "严格（默认：遵守 robots.txt，没有 robots.txt 视为不允许）",
        "ask_network_preset": "选择网络安全策略预设（SSRF/端口/代理）",
        "network_preset_loose": "宽松（关闭 SSRF 防护，端口 80/443/8080，允许代理与 fake-ip）",
        "network_preset_strict": "严格（默认：开启 SSRF 防护，端口 80/443/8080，允许代理与 fake-ip）",
        "network_preset_strictest": "最严格（开启 SSRF 防护，仅允许 443，不走代理与 fake-ip）",
        "ask_sync_role": "选择服务器角色",
        "sync_role_standalone": "独立实例 standalone（不接入分发）",
        "sync_role_root": "主服务器 root（维护列表、对外同步、受理申请）",
        "sync_role_root_readonly": "只读根 root_readonly（对外同步、不受理申请）",
        "sync_role_mirror_distributor": "镜像分发节点 mirror_distributor（上游同步并对外分发）",
        "sync_role_mirror_consumer": "纯消费镜像 mirror_consumer（只从上游拉取）",
        "ask_sync_url": "上游同步地址 sync_url",
        "ask_local_urls": "本机公网地址列表 local_url（多个用逗号分隔，可留空）",
        "invalid_choice": "无效选择，请重新输入。",
        "ask_server_name": "服务器名称 deploy.server_name",
        "ask_deploy_date": "部署日期 deploy.deploy_date（如 2026-12-27，留空不显示）",
        "ask_rate_ip": "每分钟 IP 限流次数",
        "ask_rate_user": "每分钟用户名限流次数",
        "ask_gen_announce": "是否随机生成公告 API 密钥 (api_keys.announce)？",
        "ask_gen_feedback": "是否随机生成反馈 API 密钥 (api_keys.feedback)？",
        "keys_exists": "data/api_keys.json 已存在，保留现有配置（可用编辑器修改）。",
        "keys_created": "已生成 data/api_keys.json: {path}",
        "ask_fill_keys": "是否现在填写模型 API 密钥？（之后也可在编辑器中修改）",
        "ask_api_key": "{name} 的 api_key（留空保留占位符）",
        "ask_searxng_config": "是否自动配置 SearXNG（站内搜索依赖）？",
        "ask_searxng_exists": "本机是否已有 SearXNG 实例？",
        "ask_searxng_port": "SearXNG 部署端口",
        "searxng_configured": "已设置 searxng_url = {url}",
        "searxng_installing": "本机没有 SearXNG，开始安装（git clone + venv + pip install）...",
        "searxng_installed": "SearXNG 已安装并配置，searxng_url = {url}",
        "searxng_install_failed": "SearXNG 安装失败，请手动安装后在 config.json 设置 searxng_url。",
        "searxng_dir_busy": "目录已存在且非空（不是 SearXNG 仓库）: {path}",
        "searxng_unit_written": "已写入 SearXNG 服务文件: {path}",
        "ask_gatus_config": "是否自动配置 Gatus（健康页监控依赖）？",
        "ask_gatus_exists": "本机是否已有 Gatus 实例？",
        "ask_gatus_port": "Gatus 监听端口",
        "ask_gatus_site_url": "被监控的本机站点地址",
        "gatus_configured": "已设置 gatus_url = {url}",
        "gatus_installing": "本机没有 Gatus，开始安装（go install 到 ~/gatus）...",
        "gatus_installed": "Gatus 已安装并配置，gatus_url = {url}",
        "gatus_install_failed": "Gatus 安装失败（需要 Go，或手动把二进制放到 ~/gatus/gatus），请在 config.json 设置 gatus_url。",
        "gatus_unit_written": "已写入 Gatus 服务文件: {path}",
        "ask_add_admin": "是否添加管理员用户（写入 config.json 的 admin_users）？",
        "ask_admin_names": "管理员用户名（多个用逗号分隔）",
        "admin_invalid": "忽略无效用户名（须为 2-16 位字母/数字/下划线/中文）: {names}",
        "admin_added": "已写入 admin_users: {names}（请让对方在网页注册同名账号）",
        "admin_none": "未添加管理员用户。",
        "ask_add_service": "是否添加 systemd 用户服务（gunicorn）？",
        "ask_overwrite_unit": "服务文件已存在，是否覆盖？",
        "unit_exists_keep": "保留现有服务文件。",
        "unit_written": "已写入服务文件: {path}",
        "ask_enable_now": "是否现在启用并启动服务？",
        "service_enabled": "已启用并启动 {name}。",
        "service_enable_failed": "systemctl 操作失败，请手动启用服务。",
        "no_systemctl": "未找到 systemctl，服务文件已生成但未启用。",
        "ask_bind": "gunicorn 监听地址 bind",
        "ask_port": "gunicorn 端口",
        "ask_workers": "gunicorn worker 数",
        "warn_workers": "提醒：大于 1 个 worker 时，浏览分页缓存、生成锁、限流等进程内状态可能不一致，建议保持 1。",
        "ask_threads": "gunicorn 线程数（gthread）",
        "ask_timeout": "gunicorn 请求超时秒数",
        "ask_logfile": "gunicorn 日志文件路径（输入 - 使用 journald）",
        "summary_title": "\n--- 完成 ---",
        "next_hint": "下一步：运行 ./run.sh 或启动 systemd 服务，然后访问 http://<主机>:<端口>/",
        "edit_title": "\n--- 编辑配置文件 ---",
        "edit_choose_file": "选择要编辑的文件",
        "edit_config": "1) config.json",
        "edit_keys": "2) data/api_keys.json",
        "edit_back": "0) 返回主菜单",
        "file_missing": "文件不存在: {path}",
        "ask_create_default": "是否创建默认配置？",
        "file_created": "已创建: {path}",
        "saved": "已保存: {path}",
        "editor_hint": "输入项目编号进行编辑；a 添加；d 删除；0 返回。",
        "no_addable_keys": "当前节点没有可添加的键。",
        "add_key_name": " new 键名",
        "add_value": "新值（JSON 或普通文本）",
        "add_item_value": "新条目（JSON 对象）",
        "delete_key": "要删除的键名/序号",
        "delete_confirm": "确认删除？",
        "edit_new_value": "新值（回车保持不变）",
        "invalid_value": "输入无效: {err}",
        "back": "0) 返回",
        "yes": "y",
        "no": "n",
        "cancelled": "已取消。",
    },
    "en": {
        "lang_title": "Please select language / 请选择语言:",
        "lang_zh": "1) 中文",
        "lang_en": "2) English",
        "lang_choice": "> ",
        "menu_title": "\n=== Nokia Assistant Deploy Script ===",
        "menu_init": "1) Initialize",
        "menu_edit": "2) Edit configuration",
        "menu_exit": "0) Exit",
        "choice": "Choose: ",
        "bye": "Bye.",
        "init_title": "\n--- Initialize ---",
        "mkdirs": "Creating data directory: {path}",
        "deps_check": "Checking dependencies in .venv ...",
        "deps_ok": "Dependencies are up to date, skipping install.",
        "deps_run": "Installing dependencies (this may take a while)...",
        "deps_fail": "Dependency installation failed. Check network or install manually.",
        "config_exists": "config.json exists; keeping current config (edit it later with the editor).",
        "config_created": "Created config.json: {path}",
        "ask_add_config_key": "Add config item \"{label}\"?",
        "ask_browse_preset": "Choose browse policy preset (robots.txt)",
        "browse_preset_loose": "Loose (ignore robots.txt; missing robots.txt allowed)",
        "browse_preset_strict": "Strict (default: respect robots.txt; missing robots.txt denied)",
        "ask_network_preset": "Choose network security preset (SSRF/ports/proxy)",
        "network_preset_loose": "Loose (SSRF guard off, ports 80/443/8080, proxy and fake-ip allowed)",
        "network_preset_strict": "Strict (default: SSRF guard on, ports 80/443/8080, proxy and fake-ip allowed)",
        "network_preset_strictest": "Strictest (SSRF guard on, port 443 only, no proxy/fake-ip)",
        "ask_sync_role": "Choose server role",
        "sync_role_standalone": "Standalone (not in distribution)",
        "sync_role_root": "Root / main server (maintain list, distribute, accept applications)",
        "sync_role_root_readonly": "Read-only root (distribute, no applications)",
        "sync_role_mirror_distributor": "Mirror distributor (sync upstream, re-distribute)",
        "sync_role_mirror_consumer": "Mirror consumer (pull upstream only)",
        "ask_sync_url": "Upstream sync URL sync_url",
        "ask_local_urls": "Public local URLs local_url (comma separated, can be empty)",
        "invalid_choice": "Invalid choice, try again.",
        "ask_server_name": "Server name deploy.server_name",
        "ask_deploy_date": "Deploy date deploy.deploy_date (e.g. 2026-12-27, empty hides it)",
        "ask_rate_ip": "Rate limit per IP per minute",
        "ask_rate_user": "Rate limit per username per minute",
        "ask_gen_announce": "Generate a random announce API key (api_keys.announce)?",
        "ask_gen_feedback": "Generate a random feedback API key (api_keys.feedback)?",
        "keys_exists": "data/api_keys.json exists; keeping current config (edit it later with the editor).",
        "keys_created": "Created data/api_keys.json: {path}",
        "ask_fill_keys": "Fill model API keys now? (You can edit them later too)",
        "ask_api_key": "api_key for {name} (blank keeps placeholder)",
        "ask_searxng_config": "Configure SearXNG automatically (needed for site search)?",
        "ask_searxng_exists": "Does this machine already have a SearXNG instance?",
        "ask_searxng_port": "SearXNG port",
        "searxng_configured": "searxng_url set to {url}",
        "searxng_installing": "No SearXNG found; installing (git clone + venv + pip install)...",
        "searxng_installed": "SearXNG installed and configured, searxng_url = {url}",
        "searxng_install_failed": "SearXNG install failed; install manually and set searxng_url in config.json.",
        "searxng_dir_busy": "Directory exists and is not empty (not a SearXNG repo): {path}",
        "searxng_unit_written": "Wrote SearXNG service file: {path}",
        "ask_gatus_config": "Configure Gatus automatically (needed by the health page)?",
        "ask_gatus_exists": "Does this machine already have a Gatus instance?",
        "ask_gatus_port": "Gatus port",
        "ask_gatus_site_url": "Local site URL to monitor",
        "gatus_configured": "gatus_url set to {url}",
        "gatus_installing": "No Gatus found; installing (go install into ~/gatus)...",
        "gatus_installed": "Gatus installed and configured, gatus_url = {url}",
        "gatus_install_failed": "Gatus install failed (Go required, or place the binary at ~/gatus/gatus); set gatus_url in config.json manually.",
        "gatus_unit_written": "Wrote Gatus service file: {path}",
        "ask_add_admin": "Add admin user(s) to config.json admin_users?",
        "ask_admin_names": "Admin usernames (comma separated)",
        "admin_invalid": "Ignoring invalid username(s) (2-16 letters/digits/_/Chinese): {names}",
        "admin_added": "Added to admin_users: {names} (ask them to register the same username on the site)",
        "admin_none": "No admin user added.",
        "ask_add_service": "Add systemd user service (gunicorn)?",
        "ask_overwrite_unit": "Service file already exists; overwrite?",
        "unit_exists_keep": "Keeping existing service file.",
        "unit_written": "Wrote service file: {path}",
        "ask_enable_now": "Enable and start the service now?",
        "service_enabled": "Enabled and started {name}.",
        "service_enable_failed": "systemctl failed; enable the service manually.",
        "no_systemctl": "systemctl not found; service file written but not enabled.",
        "ask_bind": "gunicorn bind address",
        "ask_port": "gunicorn port",
        "ask_workers": "gunicorn workers",
        "warn_workers": "Note: with more than 1 worker, in-process state (browse page cache, generation locks, rate limiting) may be inconsistent; keeping 1 is recommended.",
        "ask_threads": "gunicorn threads (gthread)",
        "ask_timeout": "gunicorn request timeout (seconds)",
        "ask_logfile": "gunicorn log file path (enter - for journald)",
        "summary_title": "\n--- Done ---",
        "next_hint": "Next: run ./run.sh or start the systemd service, then open http://<host>:<port>/",
        "edit_title": "\n--- Edit configuration ---",
        "edit_choose_file": "Choose a file to edit",
        "edit_config": "1) config.json",
        "edit_keys": "2) data/api_keys.json",
        "edit_back": "0) Back to main menu",
        "file_missing": "File not found: {path}",
        "ask_create_default": "Create default config?",
        "file_created": "Created: {path}",
        "saved": "Saved: {path}",
        "editor_hint": "Enter item number to edit; a to add; d to delete; 0 to go back.",
        "no_addable_keys": "No addable keys at this node.",
        "add_key_name": " new key name",
        "add_value": "New value (JSON or plain text)",
        "add_item_value": "New item (JSON object)",
        "delete_key": "Key name/index to delete",
        "delete_confirm": "Confirm delete?",
        "edit_new_value": "New value (Enter keeps current)",
        "invalid_value": "Invalid input: {err}",
        "back": "0) Back",
        "yes": "y",
        "no": "n",
        "cancelled": "Cancelled.",
    },
}


def t(key, **kwargs):
    text = TEXT.get(LANG, TEXT["zh"]).get(key, key)
    return text.format(**kwargs) if kwargs else text


# ---- 通用 JSON / 文件工具 ----

def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json_atomic(path, data, mode=0o644):
    """原子写入 JSON：先写同目录临时文件，再 os.replace 覆盖。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def default_config():
    """以 config.example.json 为骨架，补齐必需字段。"""
    cfg = load_json(CONFIG_EXAMPLE, default=None)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("privileged_users", [])
    cfg.setdefault("admin_users", [])
    cfg.setdefault("rate_limit", {"ip_per_minute": 120, "user_per_minute": 60})
    cfg.setdefault("captcha_fixed", "")
    cfg.setdefault("api_keys", {})
    cfg.setdefault("searxng_url", "http://127.0.0.1:8888")
    cfg.setdefault("gatus_url", "")
    deploy_cfg = cfg.get("deploy")
    if not isinstance(deploy_cfg, dict):
        deploy_cfg = {"server_name": "official", "extra_html": ""}
    deploy_cfg.setdefault("deploy_date", "")
    cfg["deploy"] = deploy_cfg
    return cfg


def default_api_keys():
    data = load_json(KEYS_EXAMPLE, default=None)
    if not isinstance(data, dict):
        data = {"free_groups": [], "magpie": {
            "name": "Magpie", "base_url": "http://127.0.0.1:1234/v1",
            "api_key": "", "models": []}}
    data.setdefault("free_groups", [])
    data.setdefault("magpie", {})
    return data


def create_config(path, data=None):
    data = data if data is not None else default_config()
    return save_json_atomic(path, data)


def create_api_keys(path, data=None):
    data = data if data is not None else default_api_keys()
    return save_json_atomic(path, data, mode=0o600)


def parse_usernames(raw):
    names = [x.strip() for x in re.split(r"[,，\s]+", raw or "") if x.strip()]
    valid, invalid = [], []
    for name in names:
        if USERNAME_RE.match(name):
            if name not in valid:
                valid.append(name)
        else:
            invalid.append(name)
    return valid, invalid


def add_admin_users(path, names):
    cfg = load_json(path, default=None)
    if not isinstance(cfg, dict):
        cfg = default_config()
    admins = cfg.get("admin_users")
    if not isinstance(admins, list):
        admins = []
    for name in names:
        name = (name or "").strip()
        if name and USERNAME_RE.match(name) and name not in admins:
            admins.append(name)
    cfg["admin_users"] = admins
    save_json_atomic(path, cfg)
    return admins


# ---- 依赖安装 ----

def _run_cmd(cmd, cwd=None):
    print("  $ " + " ".join(shlex.quote(str(c)) for c in cmd))
    try:
        return subprocess.run(cmd, cwd=cwd).returncode == 0
    except FileNotFoundError:
        return False


def dependencies_need_install(repo_dir):
    python_exe = os.path.join(repo_dir, ".venv", "bin", "python")
    req = os.path.join(repo_dir, "requirements.txt")
    cfg = os.path.join(repo_dir, ".venv", "pyvenv.cfg")
    if not os.path.isfile(python_exe):
        return True
    if not os.path.isfile(req):
        return False
    if not os.path.isfile(cfg):
        return True
    return os.path.getmtime(req) > os.path.getmtime(cfg)


def install_dependencies(repo_dir=BASE_DIR, runner=None):
    """按 run.sh 的策略安装依赖：uv 优先，失败回退 venv + pip。"""
    run = runner or _run_cmd
    if not dependencies_need_install(repo_dir):
        print(t("deps_ok"))
        return True
    print(t("deps_run"))
    py = os.path.join(repo_dir, ".venv", "bin", "python")
    req = "requirements.txt"
    ok = False
    if shutil.which("uv"):
        if run(["uv", "venv", ".venv"], cwd=repo_dir):
            ok = run(["uv", "pip", "install", "--python", py, "-r", req],
                     cwd=repo_dir)
    if not ok:
        if not os.path.isfile(py):
            if not run([sys.executable or "python3", "-m", "venv", ".venv"],
                       cwd=repo_dir):
                return False
        pip = os.path.join(repo_dir, ".venv", "bin", "pip")
        ok = run([pip, "install", "-r", req], cwd=repo_dir)
    return ok


# ---- systemd 用户服务（gunicorn）----

def default_gunicorn(repo_dir=BASE_DIR):
    return {
        "bind": "0.0.0.0",
        "port": 8000,
        "workers": 1,
        "threads": 4,
        "timeout": 120,
        "logfile": os.path.join(repo_dir, "app.log"),
    }


def render_service_unit(repo_dir, python_exe, guni):
    """按 gunicorn 配置渲染 systemd 用户单元文件内容。"""
    repo_dir = os.path.abspath(repo_dir)
    if python_exe:
        gunicorn_exe = os.path.join(os.path.dirname(python_exe), "gunicorn")
    else:
        gunicorn_exe = os.path.join(repo_dir, ".venv", "bin", "gunicorn")
    guni = guni or {}
    bind = guni.get("bind") or "0.0.0.0"
    port = guni.get("port", 8000)
    workers = guni.get("workers", 1)
    threads = guni.get("threads", 4)
    timeout = guni.get("timeout", 120)
    logfile = (guni.get("logfile") or "").strip()
    args = [
        gunicorn_exe,
        "--workers", str(workers),
        "--worker-class", "gthread",
        "--threads", str(threads),
        "--bind", "%s:%s" % (bind, port),
        "--timeout", str(timeout),
    ]
    if logfile:
        args += ["--access-logfile", logfile,
                 "--error-logfile", logfile]
    args.append("app:app")
    exec_start = " ".join(shlex.quote(a) for a in args)
    return (
        "[Unit]\n"
        "Description=Nokia Assistant (gunicorn)\n"
        "After=network.target\n\n"
        "[Service]\n"
        "WorkingDirectory=%s\n"
        "ExecStart=%s\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    ) % (repo_dir, exec_start)


def systemd_user_dir(home=None):
    base = home or os.environ.get("HOME") or os.path.expanduser("~")
    return os.path.join(base, ".config", "systemd", "user")


def _run_systemctl(args):
    try:
        r = subprocess.run(["systemctl", "--user"] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True)
    except FileNotFoundError:
        print(t("no_systemctl"))
        return False
    if r.returncode != 0:
        print(t("service_enable_failed"))
        err = (r.stderr or "").strip()
        if err:
            print("  " + err[:200])
        return False
    return True


def install_systemd_unit(repo_dir, python_exe, guni, unit_dir=None,
                         service_name=SERVICE_NAME, enable=True,
                         run_systemctl=True):
    unit_dir = unit_dir or systemd_user_dir()
    os.makedirs(unit_dir, exist_ok=True)
    path = os.path.join(unit_dir, service_name)
    content = render_service_unit(repo_dir, python_exe, guni)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    try:
        os.chmod(path, 0o644)
    except OSError:
        pass
    if run_systemctl:
        ok = _run_systemctl(["daemon-reload"])
        if enable:
            ok = _run_systemctl(["enable", "--now", service_name]) and ok
        if ok and enable:
            print(t("service_enabled", name=service_name))
    return path


# ---- SearXNG 自动配置（可选的站内搜索后端）----

SEARXNG_REPO = "https://github.com/searxng/searxng.git"
SEARXNG_PORT = 8888


def set_searxng_url(config_path, port):
    cfg = load_json(config_path, default=None)
    if not isinstance(cfg, dict):
        cfg = default_config()
    url = "http://127.0.0.1:%d" % int(port)
    cfg["searxng_url"] = url
    save_json_atomic(config_path, cfg)
    return url


def _yaml_section(lines, name):
    """找顶层 section（如 server:/search:）的起止行号 [start, end)。"""
    start = None
    for i, line in enumerate(lines):
        raw = line.rstrip("\n")
        if start is None:
            if raw == name + ":":
                start = i
        elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*:", raw):
            return start, i
    if start is not None:
        return start, len(lines)
    return None, None


def update_searxng_settings(path, port=None, secret=None, enable_json=True):
    """改写 SearXNG 的 settings.yml：server.port / secret_key，确保 formats 含 json。"""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines(keepends=True)
    changed = False
    if port is not None or secret is not None:
        s, e = _yaml_section(lines, "server")
        if s is not None:
            for i in range(s + 1, e):
                line = lines[i]
                if port is not None and re.match(r"^  port:\s*\d+", line):
                    lines[i] = "  port: %d\n" % int(port)
                    changed = True
                elif secret is not None and re.match(r"^  secret_key:", line):
                    lines[i] = '  secret_key: "%s"\n' % secret
                    changed = True
    if enable_json:
        s, e = _yaml_section(lines, "search")
        if s is not None:
            idx = None
            for i in range(s + 1, e):
                if re.match(r"^  formats:\s*", lines[i]):
                    idx = i
                    break
            if idx is not None:
                line = lines[idx]
                if "[" in line and "]" in line:
                    if "json" not in line:
                        lines[idx] = re.sub(r"\]", ", json]", line, count=1)
                        changed = True
                else:
                    j = idx + 1
                    last = idx
                    done = False
                    while j < e and re.match(r"^\s+-\s*", lines[j]):
                        if lines[j].strip().lstrip("- ").strip() == "json":
                            done = True
                            break
                        last = j
                        j += 1
                    if not done:
                        lines.insert(last + 1, "    - json\n")
                        changed = True
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return changed


def render_searxng_unit(searxng_dir, python_exe=None):
    searxng_dir = os.path.abspath(searxng_dir)
    python_exe = python_exe or os.path.join(
        searxng_dir, "venv", "bin", "python")
    settings = os.path.join(searxng_dir, "searx", "settings.yml")
    return (
        "[Unit]\n"
        "Description=SearXNG (meta search)\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "WorkingDirectory=%s\n"
        "Environment=SEARXNG_SETTINGS_PATH=%s\n"
        "ExecStart=%s -m searx.webapp\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    ) % (searxng_dir, settings, shlex.quote(python_exe))


def install_searxng(searxng_dir=None, port=SEARXNG_PORT, runner=None,
                    run_systemctl=True, enable=True):
    """从源码安装 SearXNG：clone、venv、pip install、settings、systemd 用户服务。"""
    run = runner or _run_cmd
    if not searxng_dir:
        searxng_dir = os.path.join(os.path.expanduser("~"), "searxng")
    searxng_dir = os.path.abspath(os.path.expanduser(searxng_dir))
    if not os.path.isdir(os.path.join(searxng_dir, ".git")):
        if os.path.isdir(searxng_dir) and os.listdir(searxng_dir):
            print(t("searxng_dir_busy", path=searxng_dir))
            return False
        if not run(["git", "clone", SEARXNG_REPO, searxng_dir]):
            return False
    else:
        run(["git", "-C", searxng_dir, "pull", "--ff-only"])
    venv_dir = os.path.join(searxng_dir, "venv")
    python_exe = os.path.join(venv_dir, "bin", "python")
    if not os.path.isfile(python_exe):
        if not run([sys.executable or "python3", "-m", "venv", venv_dir]):
            return False
    pip = os.path.join(venv_dir, "bin", "pip")
    req = os.path.join(searxng_dir, "requirements.txt")
    if not run([pip, "install", "-i",
                "https://pypi.tuna.tsinghua.edu.cn/simple", "-r", req]):
        if not run([pip, "install", "-r", req]):
            return False
    settings = os.path.join(searxng_dir, "searx", "settings.yml")
    if not os.path.isfile(settings):
        return False
    update_searxng_settings(settings, port=port, secret=secrets.token_hex(32))
    unit_dir = systemd_user_dir()
    os.makedirs(unit_dir, exist_ok=True)
    unit_path = os.path.join(unit_dir, "searxng.service")
    with open(unit_path, "w", encoding="utf-8") as f:
        f.write(render_searxng_unit(searxng_dir, python_exe))
    try:
        os.chmod(unit_path, 0o644)
    except OSError:
        pass
    print(t("searxng_unit_written", path=unit_path))
    if run_systemctl:
        _run_systemctl(["daemon-reload"])
        if enable:
            _run_systemctl(["enable", "--now", "searxng.service"])
    return True


def configure_searxng_flow(config_path, input_fn=input, run_systemctl=True,
                           runner=None):
    if not ask_yes_no(t("ask_searxng_config"), False, input_fn=input_fn):
        return False
    if ask_yes_no(t("ask_searxng_exists"), True, input_fn=input_fn):
        port = ask_int(t("ask_searxng_port"), SEARXNG_PORT,
                       input_fn=input_fn)
        url = set_searxng_url(config_path, port)
        print(t("searxng_configured", url=url))
        return True
    print(t("searxng_installing"))
    if install_searxng(None, SEARXNG_PORT, runner=runner,
                       run_systemctl=run_systemctl):
        url = set_searxng_url(config_path, SEARXNG_PORT)
        print(t("searxng_installed", url=url))
        return True
    print(t("searxng_install_failed"))
    return False


# ---- Gatus 自动配置（健康页监控后端）----

GATUS_PORT = 8889
GATUS_GO_PKG = "github.com/TwiN/gatus/v5@latest"


def set_gatus_url(config_path, port):
    cfg = load_json(config_path, default=None)
    if not isinstance(cfg, dict):
        cfg = default_config()
    url = "http://127.0.0.1:%d" % int(port)
    cfg["gatus_url"] = url
    save_json_atomic(config_path, cfg)
    return url


def _yaml_str(value):
    """把字符串渲染为合法的 YAML 双引号标量（JSON 字符串兼容 YAML）。"""
    return json.dumps(str(value), ensure_ascii=False)


def default_gatus_endpoints(site_url="http://127.0.0.1:8000/",
                            extra_urls=None):
    eps = [{
        "name": "诺基亚助手",
        "group": "站点",
        "url": site_url,
        "interval": "1m",
        "conditions": ["[STATUS] == 200"],
    }]
    for name, url in (extra_urls or []):
        if not url:
            continue
        eps.append({
            "name": name,
            "group": "本机服务",
            "url": url,
            "interval": "1m",
            "conditions": ["[STATUS] == 200"],
        })
    return eps


def render_gatus_config(gatus_dir, port=GATUS_PORT, endpoints=None,
                        title="诺基亚助手状态", header="服务状态"):
    """渲染 Gatus 的 config.yaml：本机监听、sqlite 存储与端点列表。"""
    gatus_dir = os.path.abspath(os.path.expanduser(gatus_dir))
    if endpoints is None:
        endpoints = default_gatus_endpoints()
    db_path = os.path.join(gatus_dir, "data.db")
    lines = [
        "web:",
        "  address: 127.0.0.1",
        "  port: %d" % int(port),
        "ui:",
        "  title: %s" % _yaml_str(title),
        "  header: %s" % _yaml_str(header),
        "storage:",
        "  type: sqlite",
        "  path: %s" % _yaml_str(db_path),
        "endpoints:",
    ]
    for ep in endpoints:
        lines.append("  - name: %s" % _yaml_str(ep.get("name", "")))
        lines.append("    group: %s" % _yaml_str(ep.get("group", "")))
        lines.append("    url: %s" % _yaml_str(ep.get("url", "")))
        lines.append("    interval: %s" % _yaml_str(ep.get("interval", "1m")))
        lines.append("    conditions:")
        for cond in ep.get("conditions") or ["[STATUS] == 200"]:
            lines.append("      - %s" % _yaml_str(cond))
    return "\n".join(lines) + "\n"


def render_gatus_unit(gatus_dir):
    gatus_dir = os.path.abspath(os.path.expanduser(gatus_dir))
    binary = os.path.join(gatus_dir, "gatus")
    config_path = os.path.join(gatus_dir, "config.yaml")
    return (
        "[Unit]\n"
        "Description=Gatus status dashboard\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "WorkingDirectory=%s\n"
        "Environment=GATUS_CONFIG_PATH=%s\n"
        "ExecStart=%s\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    ) % (gatus_dir, config_path, shlex.quote(binary))


def install_gatus(gatus_dir=None, port=GATUS_PORT,
                  site_url="http://127.0.0.1:8000/", extra_urls=None,
                  endpoints=None, title="诺基亚助手状态", header="服务状态",
                  runner=None, run_systemctl=True, enable=True,
                  unit_dir=None):
    """把 Gatus 装到 ~/gatus：二进制、config.yaml 与 systemd 用户服务。"""
    run = runner or _run_cmd
    if not gatus_dir:
        gatus_dir = os.path.join(os.path.expanduser("~"), "gatus")
    gatus_dir = os.path.abspath(os.path.expanduser(gatus_dir))
    try:
        os.makedirs(gatus_dir, exist_ok=True)
    except OSError:
        return False
    binary = os.path.join(gatus_dir, "gatus")
    if not os.path.isfile(binary):
        found = shutil.which("gatus")
        if found:
            try:
                shutil.copy2(found, binary)
            except OSError:
                return False
        else:
            if not run(["env", "GOBIN=" + gatus_dir, "go", "install",
                        GATUS_GO_PKG]):
                return False
        if not os.path.isfile(binary):
            return False
    try:
        os.chmod(binary, 0o755)
    except OSError:
        pass
    if endpoints is None:
        endpoints = default_gatus_endpoints(site_url, extra_urls)
    config_text = render_gatus_config(gatus_dir, port, endpoints,
                                      title=title, header=header)
    try:
        with open(os.path.join(gatus_dir, "config.yaml"), "w",
                  encoding="utf-8") as f:
            f.write(config_text)
    except OSError:
        return False
    unit_dir = unit_dir or systemd_user_dir()
    os.makedirs(unit_dir, exist_ok=True)
    unit_path = os.path.join(unit_dir, "gatus.service")
    with open(unit_path, "w", encoding="utf-8") as f:
        f.write(render_gatus_unit(gatus_dir))
    try:
        os.chmod(unit_path, 0o644)
    except OSError:
        pass
    print(t("gatus_unit_written", path=unit_path))
    if run_systemctl:
        _run_systemctl(["daemon-reload"])
        if enable:
            _run_systemctl(["enable", "--now", "gatus.service"])
    return True


def configure_gatus_flow(config_path, input_fn=input, run_systemctl=True,
                         runner=None, site_url="http://127.0.0.1:8000/",
                         gatus_dir=None, unit_dir=None):
    if not ask_yes_no(t("ask_gatus_config"), False, input_fn=input_fn):
        return False
    if ask_yes_no(t("ask_gatus_exists"), True, input_fn=input_fn):
        port = ask_int(t("ask_gatus_port"), GATUS_PORT, input_fn=input_fn)
        url = set_gatus_url(config_path, port)
        print(t("gatus_configured", url=url))
        return True
    port = ask_int(t("ask_gatus_port"), GATUS_PORT, input_fn=input_fn)
    site_url = ask(t("ask_gatus_site_url"), site_url,
                   input_fn=input_fn).strip() or site_url
    cfg = load_json(config_path, default=None) or {}
    searxng = cfg.get("searxng_url") if isinstance(cfg, dict) else ""
    extra = [("SearXNG", searxng)] if searxng else []
    print(t("gatus_installing"))
    if install_gatus(gatus_dir, port, site_url=site_url, extra_urls=extra,
                     runner=runner, run_systemctl=run_systemctl,
                     unit_dir=unit_dir):
        url = set_gatus_url(config_path, port)
        print(t("gatus_installed", url=url))
        return True
    print(t("gatus_install_failed"))
    return False


# ---- JSON 路径与类型转换（编辑器后端）----

def _split_path(path):
    if isinstance(path, (list, tuple)):
        parts = list(path)
    else:
        parts = [p for p in str(path).split(".") if p != ""]
    out = []
    for p in parts:
        if isinstance(p, int):
            out.append(p)
        elif str(p).lstrip("-").isdigit():
            out.append(int(p))
        else:
            out.append(p)
    return out


def get_path(data, path):
    cur = data
    for key in _split_path(path):
        cur = cur[key]
    return cur


def set_path(data, path, value):
    parts = _split_path(path)
    if not parts:
        raise ValueError("empty path")
    cur = data
    for key in parts[:-1]:
        cur = cur[key]
    cur[parts[-1]] = value
    return data


def coerce_value(raw, current):
    """按当前值的类型把用户输入转成对应的 Python 值，不合法抛 ValueError。"""
    text = (raw or "").strip()
    if isinstance(current, bool):
        low = text.lower()
        if low in ("y", "yes", "true", "1", "on"):
            return True
        if low in ("n", "no", "false", "0", "off"):
            return False
        raise ValueError("expected boolean (y/n)")
    if isinstance(current, int):
        try:
            return int(text)
        except ValueError:
            raise ValueError("expected integer")
    if isinstance(current, float):
        try:
            return float(text)
        except ValueError:
            raise ValueError("expected number")
    if isinstance(current, list):
        if text.startswith("["):
            try:
                val = json.loads(text)
            except json.JSONDecodeError as e:
                raise ValueError(str(e))
            if not isinstance(val, list):
                raise ValueError("expected list")
            return val
        parts = [p.strip() for p in re.split(r"[,，]", text) if p.strip()]
        if current and all(isinstance(x, int) and not isinstance(x, bool)
                           for x in current):
            try:
                return [int(p) for p in parts]
            except ValueError:
                raise ValueError("expected comma separated integers")
        if current and all(isinstance(x, bool) for x in current):
            return [coerce_value(p, True) for p in parts]
        return parts
    if isinstance(current, dict):
        try:
            val = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(str(e))
        if not isinstance(val, dict):
            raise ValueError("expected JSON object")
        return val
    if current is None:
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


def is_secret_path(path):
    low = str(path).lower()
    return ("api_key" in low or "secret" in low
            or low.startswith("api_keys.") or low == "api_keys")


def format_for_display(value, path=""):
    if is_secret_path(path) and isinstance(value, str) and value:
        return value[:3] + "..." + value[-3:] if len(value) > 8 else "***"
    if isinstance(value, dict):
        return "{...} (%d keys)" % len(value)
    if isinstance(value, list):
        if value and all(isinstance(x, dict) for x in value):
            return "[%d items]" % len(value)
        s = json.dumps(value, ensure_ascii=False)
        return s if len(s) <= 60 else s[:57] + "..."
    if isinstance(value, str):
        return value if len(value) <= 60 else value[:57] + "..."
    return str(value)


# ---- 交互辅助 ----

def ask(prompt, default="", input_fn=input):
    suffix = " [%s]" % default if default not in ("", None) else ""
    try:
        raw = input_fn("%s%s: " % (prompt, suffix))
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    raw = (raw or "").strip()
    return raw if raw != "" else default


def ask_yes_no(prompt, default=True, input_fn=input):
    default_text = "Y/n" if default else "y/N"
    try:
        raw = input_fn("%s [%s]: " % (prompt, default_text)).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    if not raw:
        return default
    return raw in ("y", "yes", "1", "true")


def ask_int(prompt, default, input_fn=input, minimum=1):
    while True:
        raw = ask(prompt, default, input_fn=input_fn)
        try:
            val = int(raw)
            if val < minimum:
                raise ValueError
            return val
        except (TypeError, ValueError):
            print(t("invalid_value", err="integer >= %d" % minimum))


# ---- 初始化流程 ----

def prompt_gunicorn_config(repo_dir=BASE_DIR, input_fn=input):
    guni = default_gunicorn(repo_dir)
    guni["bind"] = ask(t("ask_bind"), guni["bind"], input_fn=input_fn)
    guni["port"] = ask_int(t("ask_port"), guni["port"], input_fn=input_fn)
    guni["workers"] = ask_int(t("ask_workers"), guni["workers"], input_fn=input_fn)
    if guni["workers"] > 1:
        print(t("warn_workers"))
    guni["threads"] = ask_int(t("ask_threads"), guni["threads"], input_fn=input_fn)
    guni["timeout"] = ask_int(t("ask_timeout"), guni["timeout"], input_fn=input_fn)
    logfile = ask(t("ask_logfile"), guni["logfile"], input_fn=input_fn)
    guni["logfile"] = "" if str(logfile).strip().lower() in (
        "-", "none", "journald") else logfile
    return guni


BROWSE_PRESETS = {
    "loose": {
        "respect_robots": False,
        "robots_missing": "allow",
    },
    "strict": {
        "respect_robots": True,
        "robots_missing": "deny",
    },
}

NETWORK_PRESETS = {
    "loose": {
        "ssrf_guard": False,
        "ssrf_ports": [80, 443, 8080],
        "ssrf_proxy": True,
        "ssrf_fake_ip": True,
        "block_self": True,
    },
    "strict": {
        "ssrf_guard": True,
        "ssrf_ports": [80, 443, 8080],
        "ssrf_proxy": True,
        "ssrf_fake_ip": True,
        "block_self": True,
    },
    "strictest": {
        "ssrf_guard": True,
        "ssrf_ports": [443],
        "ssrf_proxy": False,
        "ssrf_fake_ip": False,
        "block_self": True,
    },
}

SYNC_ROLES = {
    "standalone": {"sync_paused": False, "syncable": False, "sync_url": "",
                   "accept_applications": False},
    "root": {"sync_paused": False, "syncable": True, "sync_url": "",
             "accept_applications": True},
    "root_readonly": {"sync_paused": False, "syncable": True, "sync_url": "",
                      "accept_applications": False},
    "mirror_distributor": {"sync_paused": False, "syncable": True,
                           "sync_url": "", "accept_applications": False},
    "mirror_consumer": {"sync_paused": False, "syncable": False,
                        "sync_url": "", "accept_applications": False},
}


def _choose_option(prompt, options, default_key, input_fn):
    """编号/键名选择器：options = [(key, label)]，空输入取默认项。"""
    print(prompt)
    for i, (key, label) in enumerate(options, 1):
        print("  %d) %s" % (i, label))
    keys = [k for k, _ in options]
    while True:
        raw = ask(t("choice"), "", input_fn=input_fn).strip()
        if not raw:
            return default_key if default_key in keys else keys[0]
        if raw in keys:
            return raw
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(keys):
                return keys[idx]
        except ValueError:
            pass
        print(t("invalid_choice"))


def browse_preset(name, example=None):
    base = json.loads(json.dumps(example or default_config().get("browse") or {}))
    base.update(BROWSE_PRESETS[name])
    return base


def network_preset(name, base=None):
    out = json.loads(json.dumps(base or default_config().get("browse") or {}))
    out.update(NETWORK_PRESETS[name])
    return out


def sync_preset(role, sync_url="", local_url=None):
    val = dict(SYNC_ROLES[role])
    val["sync_url"] = sync_url.strip() if sync_url else ""
    val["local_url"] = list(local_url or [])
    return val


def _init_config_data(input_fn=input):
    """按语义表逐项询问是否添加配置项，返回用户选择的配置 dict。"""
    example = default_config()
    cfg = {}
    meta = load_meta().get("config.json", {})
    meta_keys = [k for k, v in meta.items()
                 if isinstance(v, dict) and k != "_comment" and "." not in k]
    for key in meta_keys:
        label, desc = meta_for("config.json", key)
        print("  %s" % label)
        if desc:
            print("     %s" % desc)
        if not ask_yes_no(t("ask_add_config_key", label=label), True,
                          input_fn=input_fn):
            continue
        if key == "deploy":
            base = example.get("deploy") or {}
            val = dict(base)
            val["server_name"] = ask(
                t("ask_server_name"), val.get("server_name", "official"),
                input_fn=input_fn)
            val["deploy_date"] = ask(
                t("ask_deploy_date"),
                val.get("deploy_date") or datetime.date.today().isoformat(),
                input_fn=input_fn).strip()
        elif key == "rate_limit":
            base = example.get("rate_limit") or {}
            val = {
                "ip_per_minute": ask_int(
                    t("ask_rate_ip"), base.get("ip_per_minute", 120),
                    input_fn=input_fn),
                "user_per_minute": ask_int(
                    t("ask_rate_user"), base.get("user_per_minute", 60),
                    input_fn=input_fn),
            }
        elif key == "api_keys":
            val = {}
            if ask_yes_no(t("ask_gen_announce"), True, input_fn=input_fn):
                val["announce"] = secrets.token_hex(24)
            if ask_yes_no(t("ask_gen_feedback"), True, input_fn=input_fn):
                val["feedback"] = secrets.token_hex(24)
        elif key == "browse":
            bopts = [(k, t("browse_preset_" + k))
                     for k in ("loose", "strict")]
            bpreset = _choose_option(t("ask_browse_preset"), bopts, "strict",
                                     input_fn)
            nopts = [(k, t("network_preset_" + k))
                     for k in ("loose", "strict", "strictest")]
            npreset = _choose_option(t("ask_network_preset"), nopts, "strict",
                                     input_fn)
            val = network_preset(npreset, browse_preset(
                bpreset, example.get("browse")))
        elif key == "sync":
            roles = ("standalone", "root", "root_readonly",
                     "mirror_distributor", "mirror_consumer")
            opts = [(r, t("sync_role_" + r)) for r in roles]
            role = _choose_option(t("ask_sync_role"), opts, "standalone",
                                  input_fn)
            sync_url = ""
            if role in ("mirror_distributor", "mirror_consumer"):
                sync_url = ask(t("ask_sync_url"), "", input_fn=input_fn).strip()
            local_urls = []
            if role != "standalone":
                raw_urls = ask(t("ask_local_urls"), "", input_fn=input_fn)
                local_urls = [x.strip() for x in
                              re.split(r"[,，\s]+", raw_urls or "")
                              if x.strip()]
            val = sync_preset(role, sync_url, local_urls)
        else:
            val = json.loads(json.dumps(example.get(key)))
        cfg[key] = val
    return cfg


def init_flow(base_dir=BASE_DIR, input_fn=input, run_systemctl=True):
    print(t("init_title"))
    data_dir = os.path.join(base_dir, "data")
    print(t("mkdirs", path=data_dir))
    os.makedirs(os.path.join(data_dir, "novels"), exist_ok=True)

    print(t("deps_check"))
    if not install_dependencies(base_dir):
        print(t("deps_fail"))

    config_path = os.path.join(base_dir, "config.json")
    if os.path.exists(config_path):
        print(t("config_exists"))
    else:
        cfg = _init_config_data(input_fn=input_fn)
        create_config(config_path, cfg)
        print(t("config_created", path=config_path))

    keys_path = os.path.join(data_dir, "api_keys.json")
    if os.path.exists(keys_path):
        print(t("keys_exists"))
    else:
        keys = default_api_keys()
        if ask_yes_no(t("ask_fill_keys"), False, input_fn=input_fn):
            for group in keys.get("free_groups", []):
                val = ask(t("ask_api_key", name=group.get("name", "?")),
                          "", input_fn=input_fn)
                if val:
                    group["api_key"] = val
            mag = keys.get("magpie")
            if isinstance(mag, dict):
                val = ask(t("ask_api_key", name=mag.get("name", "Magpie")),
                          "", input_fn=input_fn)
                if val:
                    mag["api_key"] = val
        create_api_keys(keys_path, keys)
        print(t("keys_created", path=keys_path))

    configure_searxng_flow(config_path, input_fn=input_fn,
                           run_systemctl=run_systemctl)
    configure_gatus_flow(config_path, input_fn=input_fn,
                         run_systemctl=run_systemctl)

    if ask_yes_no(t("ask_add_admin"), True, input_fn=input_fn):
        raw = ask(t("ask_admin_names"), "", input_fn=input_fn)
        valid, invalid = parse_usernames(raw)
        if invalid:
            print(t("admin_invalid", names=", ".join(invalid)))
        if valid:
            add_admin_users(config_path, valid)
            print(t("admin_added", names=", ".join(valid)))
        else:
            print(t("admin_none"))
    else:
        print(t("admin_none"))

    if ask_yes_no(t("ask_add_service"), True, input_fn=input_fn):
        guni = prompt_gunicorn_config(base_dir, input_fn=input_fn)
        unit_dir = systemd_user_dir()
        unit_path = os.path.join(unit_dir, SERVICE_NAME)
        do_install = True
        if os.path.exists(unit_path):
            if not ask_yes_no(t("ask_overwrite_unit"), False, input_fn=input_fn):
                print(t("unit_exists_keep"))
                do_install = False
        if do_install:
            enable = ask_yes_no(t("ask_enable_now"), True, input_fn=input_fn)
            python_exe = os.path.join(base_dir, ".venv", "bin", "python")
            path = install_systemd_unit(
                base_dir, python_exe, guni, unit_dir=unit_dir,
                enable=enable, run_systemctl=run_systemctl)
            print(t("unit_written", path=path))

    print(t("summary_title"))
    print(t("next_hint"))


# ---- 交互式配置编辑器 ----

def _file_key(save_path):
    name = os.path.basename(save_path)
    return name if name == "config.json" else "data/" + name


def _show_children(node, path, save_path):
    file_key = _file_key(save_path)
    items = []
    if isinstance(node, dict):
        items = list(node.items())
    else:
        items = list(enumerate(node))
    for i, (key, val) in enumerate(items, 1):
        p = "%s.%s" % (path, key) if path else str(key)
        label, desc = meta_for(file_key, p)
        name = label if label != p else str(key)
        print("  %d) %s = %s" % (i, name, format_for_display(val, p)))
        if desc:
            print("     %s" % desc)
    return items


def edit_node(root, save_path, node, path, input_fn=input):
    """递归编辑一个 dict / list-of-dicts 节点，改动即时原子保存。"""
    if isinstance(node, dict):
        while True:
            items = _show_children(node, path, save_path)
            print(t("editor_hint"))
            print("  0) " + t("back").split(") ", 1)[-1])
            try:
                choice = input_fn(t("choice")).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if choice == "0":
                return
            if choice.lower() == "a":
                cands = _addable_keys(_file_key(save_path), path, node)
                if not cands:
                    print(t("no_addable_keys"))
                    continue
                for i, (ck, label, cdesc) in enumerate(cands, 1):
                    print("  %d) %s" % (i, label))
                    if cdesc:
                        print("     %s" % cdesc)
                try:
                    ci = int(input_fn(t("choice")).strip()) - 1
                    if ci < 0 or ci >= len(cands):
                        continue
                except (ValueError, EOFError, KeyboardInterrupt):
                    print()
                    continue
                key, _, _ = cands[ci]
                node[key] = _prompt_add_value(save_path,
                                              "%s.%s" % (path, key) if path
                                              else key, input_fn)
                save_json_atomic(save_path, root)
                print(t("saved", path=save_path))
                continue
            if choice.lower() == "d":
                raw = ask(t("delete_key"), "", input_fn=input_fn)
                key = raw if raw in node else None
                if key is None:
                    try:
                        di = int(raw) - 1
                        if 0 <= di < len(items):
                            key = items[di][0]
                    except ValueError:
                        pass
                if key is not None and ask_yes_no(
                        t("delete_confirm"), False, input_fn=input_fn):
                    del node[key]
                    save_json_atomic(save_path, root)
                    print(t("saved", path=save_path))
                continue
            try:
                idx = int(choice) - 1
                if idx < 0 or idx >= len(items):
                    raise ValueError
                key, val = items[idx]
            except (ValueError, IndexError):
                continue
            child_path = "%s.%s" % (path, key) if path else str(key)
            if isinstance(val, dict) or (
                    isinstance(val, list) and val
                    and all(isinstance(x, dict) for x in val)):
                if isinstance(val, list):
                    edit_list(root, save_path, node, key, child_path,
                              input_fn=input_fn)
                else:
                    edit_node(root, save_path, val, child_path, input_fn=input_fn)
                continue
            _edit_value(root, save_path, node, key, child_path, val,
                        input_fn=input_fn)
    else:
        # dict 才是顶层可编辑节点；列表入口由 edit_list 处理
        return


def _edit_value(root, save_path, parent, key, path, current, input_fn=input):
    shown = format_for_display(current, path)
    label, desc = meta_for(_file_key(save_path), path)
    head = t("edit_new_value")
    if label != path:
        head = "%s [%s]" % (head, label)
    if desc:
        head = "%s\n     %s" % (head, desc)
    raw = ask("%s（当前: %s）" % (head, shown)
              if LANG == "zh" else
              "%s (current: %s)" % (head, shown),
              "", input_fn=input_fn)
    if raw == "":
        return
    try:
        val = coerce_value(raw, current)
    except ValueError as e:
        print(t("invalid_value", err=str(e)))
        return
    parent[key] = val
    save_json_atomic(save_path, root)
    print(t("saved", path=save_path))


def edit_list(root, save_path, parent, key, path, input_fn=input):
    """编辑 dict 列表（如 free_groups）：进入条目、追加或删除条目。"""
    items = parent[key]
    file_key = _file_key(save_path)
    while True:
        for i, val in enumerate(items, 1):
            p = "%s.%d" % (path, i - 1)
            label, desc = meta_for(file_key, p)
            print("  %d) [%d] %s = %s" % (i, i - 1, label,
                                         format_for_display(val, p)))
            if desc:
                print("     %s" % desc)
        print(t("editor_hint"))
        print("  0) " + t("back").split(") ", 1)[-1])
        try:
            choice = input_fn(t("choice")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if choice == "0":
            return
        if choice.lower() == "a":
            raw = ask(t("add_item_value"), "", input_fn=input_fn)
            try:
                val = json.loads(raw)
                if not isinstance(val, dict):
                    raise ValueError("expected JSON object")
            except (ValueError, TypeError) as e:
                print(t("invalid_value", err=str(e)))
                continue
            items.append(val)
            save_json_atomic(save_path, root)
            print(t("saved", path=save_path))
            continue
        if choice.lower() == "d":
            idx_raw = ask(t("delete_key"), "", input_fn=input_fn)
            try:
                idx = int(idx_raw)
                if idx < 0 or idx >= len(items):
                    raise ValueError
            except ValueError:
                continue
            if ask_yes_no(t("delete_confirm"), False, input_fn=input_fn):
                del items[idx]
                save_json_atomic(save_path, root)
                print(t("saved", path=save_path))
            continue
        try:
            idx = int(choice) - 1
            if idx < 0 or idx >= len(items):
                raise ValueError
        except ValueError:
            continue
        edit_node(root, save_path, items[idx], "%s.%d" % (path, idx),
                  input_fn=input_fn)


def edit_flow(base_dir=BASE_DIR, input_fn=input):
    print(t("edit_title"))
    config_path = os.path.join(base_dir, "config.json")
    keys_path = os.path.join(base_dir, "data", "api_keys.json")
    while True:
        print(t("edit_choose_file"))
        print("  " + t("edit_config"))
        print("  " + t("edit_keys"))
        print("  " + t("edit_back"))
        try:
            choice = input_fn(t("choice")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if choice == "0":
            return
        if choice == "1":
            path, default_fn = config_path, default_config
        elif choice == "2":
            path, default_fn = keys_path, default_api_keys
        else:
            continue
        if not os.path.exists(path):
            print(t("file_missing", path=path))
            if ask_yes_no(t("ask_create_default"), False, input_fn=input_fn):
                if path == keys_path:
                    create_api_keys(path, default_fn())
                else:
                    create_config(path, default_fn())
                print(t("file_created", path=path))
            else:
                continue
        data = load_json(path, default=None)
        if data is None:
            print(t("invalid_value", err="not valid JSON"))
            continue
        if isinstance(data, dict):
            edit_node(data, path, data, "", input_fn=input_fn)
        else:
            print(t("invalid_value", err="root is not object"))


# ---- 入口 ----

def choose_language(input_fn=input):
    global LANG
    print("请选择语言 / Select language:")
    print("  1) 中文")
    print("  2) English")
    try:
        choice = input_fn("> ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        choice = "1"
    LANG = "en" if choice in ("2", "en", "english") else "zh"


def main(input_fn=input):
    choose_language(input_fn=input_fn)
    while True:
        print(t("menu_title"))
        print("  " + t("menu_init"))
        print("  " + t("menu_edit"))
        print("  " + t("menu_exit"))
        try:
            choice = input_fn(t("choice")).strip()
        except (EOFError, KeyboardInterrupt):
            print("\n" + t("bye"))
            return 0
        if choice == "0":
            print(t("bye"))
            return 0
        if choice == "1":
            init_flow(BASE_DIR, input_fn=input_fn)
        elif choice == "2":
            edit_flow(BASE_DIR, input_fn=input_fn)


if __name__ == "__main__":
    sys.exit(main())
