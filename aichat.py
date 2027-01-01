"""AI 对话：走 Pydantic AI（agent + 工具调用循环），OpenAI 兼容接口。
生成在服务端后台线程进行：请求时先写一条 status='pending' 的空回复，
agent 跑完后（含异常路径）一次性把完整内容写库并置 done。
页面带 meta 自动刷新，功能机浏览器无需手动刷新即可看到结果。
- 未登录游客：使用 data/api_keys.json 里的免费模型（radeon / NIM）；
- 特权用户（config.json）：额外可用 127.0.0.1:1234 的 magpie 聚合模型；
- 登录用户：也可配置个人接口（随账号保存）。
游客会话以 Cookie 中的 guest_key 归属，7 天未活动自动清理。"""

import datetime
import os
import sqlite3
import threading
import time

import requests
from flask import (Blueprint, abort, redirect, render_template, request,
                   url_for)

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")   # 关掉启动横幅
from pydantic_ai import Agent, messages as pai_messages
from pydantic_ai.exceptions import (ModelConnectionError, ModelHTTPError,
                                    ModelInvalidResponseError)
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

import secure
from aikeys import model_display, model_options, resolve_model, valid_label
from aitools import build_tools
from db import DB_PATH, get_db
from helpers import (confirm_page, current_user, guest_key, is_privileged,
                     login_required, msg_page, now_str)
from quota import quota_view

bp = Blueprint("ai", __name__, url_prefix="/ai")

CONTEXT_MESSAGES = 12          # 每次请求携带的历史条数
GEN_TIMEOUT = 180              # 单次生成的整体超时（秒）
GEN_CONNECT_RETRIES = 1        # 连接失败时的接口层重试次数
GUEST_TTL_DAYS = 7             # 游客会话保留天数
_GEN_LOCKS = {}
_GEN_LOCKS_GUARD = threading.Lock()

# 基础提示词：回复要能在功能机的极简 Markdown 渲染器（mdrender.py）里正常显示。
BASE_INSTRUCTIONS = (
    "你运行在功能机浏览器上，页面只支持极简 Markdown"
    "（标题、无序列表、粗体、斜体、行内代码、代码块、换行）。"
    "不要使用 LaTeX / MathJax 公式（如 $...$、\\frac、\\sqrt）、表格、图片、"
    "HTML 标签或其它不支持排版的格式；数学表达式请用纯文本写"
    "（例如 a^2 + b^2 = c^2、sqrt(x)、x_1）。回答尽量简洁。"
    "你可以使用系统提供的工具（天气、词典、翻译、站内搜索、网页浏览，"
    "登录用户还有 RSS、书库、常用地点）。遇到实时信息、网页内容或用户"
    "站内数据时应先调用工具再回答，不要声称自己不能联网或没有工具。"
)


def _conv_lock(cid):
    with _GEN_LOCKS_GUARD:
        lock = _GEN_LOCKS.get(cid)
        if lock is None:
            lock = threading.Lock()
            _GEN_LOCKS[cid] = lock
        return lock


def _get_settings(db, uid):
    row = db.execute("SELECT * FROM ai_settings WHERE user_id=?", (uid,)).fetchone()
    if row is None:
        row = {"base_url": "", "api_key": "", "model": "",
               "system_prompt": "", "temperature": "0.7", "pref_model": ""}
    return row


def _pref_model(user):
    """设置页保存的偏好模型；发起新会话时优先选中。"""
    if not user:
        return ""
    row = _get_settings(get_db(), user["id"])
    try:
        return (row["pref_model"] or "").strip()
    except (KeyError, IndexError):
        return ""


def _personal_model(user):
    if not user:
        return ""
    return (_get_settings(get_db(), user["id"])["model"] or "").strip()


def _own_conv(db, cid, user):
    """会话归属校验：登录用户按 user_id，游客按 guest_key。"""
    if user:
        row = db.execute("SELECT * FROM conversations WHERE id=? AND user_id=?",
                         (cid, user["id"])).fetchone()
    else:
        row = db.execute(
            "SELECT * FROM conversations WHERE id=? AND user_id=0 AND guest_key=?",
            (cid, guest_key())).fetchone()
    if row is None:
        abort(404)
    return row


def _list_convs(db, user):
    if user:
        return db.execute(
            "SELECT * FROM conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 30",
            (user["id"],)).fetchall()
    gk = guest_key()
    cutoff = (datetime.datetime.now() -
              datetime.timedelta(days=GUEST_TTL_DAYS)).strftime("%Y-%m-%d %H:%M")
    db.execute("DELETE FROM messages WHERE conv_id IN "
               "(SELECT id FROM conversations WHERE user_id=0 AND guest_key=? AND updated_at<?)",
               (gk, cutoff))
    db.execute("DELETE FROM conversations WHERE user_id=0 AND guest_key=? AND updated_at<?",
               (gk, cutoff))
    db.commit()
    return db.execute(
        "SELECT * FROM conversations WHERE user_id=0 AND guest_key=? "
        "ORDER BY updated_at DESC LIMIT 30", (gk,)).fetchall()


def _passwd_a(user):
    """用户设置隐私密码后存的是包裹密钥（passwd_ 开头），否则空串。"""
    if not user:
        return ""
    row = get_db().execute("SELECT passwd_a FROM users WHERE id=?",
                           (user["id"],)).fetchone()
    return (row["passwd_a"] or "") if row else ""


def _locked(user):
    return bool(user) and secure.is_locked(_passwd_a(user), user["id"])


def _chat_key(user):
    """当前解锁中的加密密钥；未设隐私密码或游客返回 None（记录保持明文）。"""
    if not user:
        return None
    if not _passwd_a(user):
        return None
    return secure.cached_key(user["id"])


def _dec(key, value):
    """读路径透明解密：非密文原样返回，密钥缺失时标注不可读。"""
    if key is None or not secure.is_encrypted(value):
        return value
    out = secure.decrypt_text(key, value)
    return out if out is not None else "[无法解密]"


def _enc(key, value):
    """写路径透明加密：未设置隐私密码时保持明文。"""
    if key is None:
        return value
    return secure.encrypt_text(key, value)


def _locked_page():
    return render_template("ai/locked.html", next="/ai/")


def _start_generation(cid, key=None):
    t = threading.Thread(target=_generate, args=(cid, key), daemon=True)
    t.start()


def _api_base(base_url):
    """规整成 OpenAI SDK 要的 base_url（SDK 自己会拼 /chat/completions）。
    兼容老数据：地址直接存到 /chat/completions 为止的，去掉尾部路径。"""
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[:-len("/chat/completions")]
    return base


def _instructions(custom):
    """基础提示词 + 用户自定义提示词（可为空）。"""
    custom = (custom or "").strip()
    if custom:
        return BASE_INSTRUCTIONS + "\n\n用户自定义要求：\n" + custom
    return BASE_INSTRUCTIONS


def _build_agent(base_url, api_key, model_id, sys_prompt, user_id=0):
    """按本次调用的接口地址/密钥/模型现造一个 Pydantic AI Agent。
    模型分层（免费/特权/个人）在此汇合：resolve_model 的结果直接进参数。
    工具按用户现挂（aitools.build_tools）：游客只有公共工具，
    登录用户额外有书库/RSS/常用地点等账号数据工具。"""
    provider = OpenAIProvider(base_url=_api_base(base_url), api_key=api_key)
    model = OpenAIChatModel(model_id, provider=provider)
    return Agent(model=model, instructions=sys_prompt or None,
                 tools=build_tools(user_id))


def _generate(cid, key=None):
    """后台线程：按消息上记录的模型标签跑 agent 循环，结束后一次性写回。
    key 是发起时捕获的隐私密钥，生成期间即使缓存被驱逐也能读写记录。"""
    lock = _conv_lock(cid)
    with lock:
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        try:
            conv = con.execute("SELECT * FROM conversations WHERE id=?",
                               (cid,)).fetchone()
            pending = con.execute(
                "SELECT * FROM messages WHERE conv_id=? AND role='assistant' "
                "AND status='pending' ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
            if conv is None or pending is None:
                return

            user_obj = None
            settings_row = None
            if conv["user_id"]:
                urow = con.execute("SELECT username FROM users WHERE id=?",
                                   (conv["user_id"],)).fetchone()
                if urow:
                    user_obj = {"id": conv["user_id"], "username": urow["username"]}
                    settings_row = _get_settings(con, conv["user_id"])

            def fail(text):
                """异常路径：同样落 done（状态机 pending → done），内容写错误信息。
                消息以「生成失败: 」开头即视为失败，页面据此给出重试按钮。"""
                text = "生成失败: " + text
                con.execute("UPDATE messages SET status='done', content=? WHERE id=?",
                            (_enc(key, text[:400]), pending["id"]))
                con.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                            (now_str(), cid))
                con.commit()

            resolved = resolve_model(pending["model"], user_obj, settings_row)
            if resolved is None:
                return fail("所选模型不可用或无权限，请重新发送并选择模型。")
            base_url, api_key, model_id, temp = resolved

            rows = con.execute(
                "SELECT role, content FROM messages WHERE conv_id=? AND "
                "(role='user' OR status='done') ORDER BY id DESC LIMIT ?",
                (cid, CONTEXT_MESSAGES)).fetchall()
            history = [{"role": r["role"], "content": _dec(key, r["content"])}
                       for r in reversed(rows)]
            sys_prompt = ""
            if settings_row is not None:
                sys_prompt = (settings_row["system_prompt"] or "").strip()
            sys_prompt = _instructions(sys_prompt)
            if temp is None and settings_row is not None:
                try:
                    temp = float(settings_row["temperature"])
                except (TypeError, ValueError):
                    temp = None

            try:
                pai = pai_messages

                # 数据库行 → Pydantic AI 消息对象（纯本地构造，无 IO）
                hist = []
                for m in history:
                    if m["role"] == "user":
                        hist.append(pai.ModelRequest(parts=[pai.UserPromptPart(
                            content=m["content"])]))
                    else:
                        hist.append(pai.ModelResponse(parts=[pai.TextPart(
                            content=m["content"])]))
                # 最后一条必然是本次要答的用户消息，作为 run 入参
                prompt = ""
                if hist and isinstance(hist[-1], pai.ModelRequest):
                    prompt = hist.pop().parts[0].content
                    # 历史里可能连续出现旧的用户消息（早前的失败不进历史，
                    # 但成功回复之间可能夹着多条未答复的用户消息），去掉
                    # 紧邻的旧 user 条目，避免模型收到连续同角色消息
                    while hist and isinstance(hist[-1], pai.ModelRequest):
                        hist.pop()

                settings = ModelSettings(timeout=GEN_TIMEOUT,
                                         max_retries=GEN_CONNECT_RETRIES)
                if temp is not None:
                    settings["temperature"] = temp
                agent = _build_agent(base_url, api_key, model_id, sys_prompt,
                                     conv["user_id"] or 0)
                result = agent.run_sync(
                    prompt or "（空消息）", message_history=hist or None,
                    model_settings=settings)
                content = result.output
                if not isinstance(content, str):
                    content = str(content)
                if not content.strip():
                    return fail("接口未返回内容")
                con.execute("UPDATE messages SET status='done', content=? WHERE id=?",
                            (_enc(key, content), pending["id"]))
                con.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                            (now_str(), cid))
                con.commit()
            except ModelConnectionError:
                return fail("连接接口失败，请重试。")
            except ModelHTTPError as e:
                return fail("接口返回 HTTP %s: %s" % (
                    getattr(e, "status_code", "?"), str(e)[:200]))
            except ModelInvalidResponseError as e:
                return fail("接口响应格式异常: " + str(e)[:200])
            except Exception as e:
                return fail("生成出错: " + str(e)[:300])
        finally:
            con.close()


@bp.route("/", strict_slashes=False)
def index():
    user = current_user()
    if _locked(user):
        return _locked_page()
    db = get_db()
    key = _chat_key(user)
    convs = [dict(c) for c in _list_convs(db, user)]
    for c in convs:
        c["title"] = _dec(key, c["title"])
    opts, default_model = model_options(user, _personal_model(user),
                                        _pref_model(user))
    used_kb = quota_kb = 0
    if user:
        privileged, used, quota = quota_view(user, db)
        used_kb = used // 1024
        quota_kb = quota // 1024 if quota else 0
    return render_template("ai/index.html", convs=convs, user=user,
                           opts=opts, default_model=default_model,
                           used_kb=used_kb, quota_kb=quota_kb)


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    user = current_user()
    db = get_db()
    test_result = None
    if request.method == "POST":
        if request.form.get("do") == "test":
            base_url = (request.form.get("base_url") or "").strip().rstrip("/")
            api_key = (request.form.get("api_key") or "").strip()
            if not api_key:
                api_key = (_get_settings(db, user["id"])["api_key"] or "").strip()
            if not base_url or not api_key:
                test_result = "请先填写接口地址和密钥"
            else:
                try:
                    r = requests.get(base_url + "/models",
                                     headers={"Authorization": "Bearer " + api_key},
                                     timeout=(10, 20))
                    if r.status_code == 200:
                        try:
                            ids = [m.get("id", "") for m in r.json().get("data", [])][:8]
                            test_result = "连接成功。可用模型: " + (", ".join(ids) or "未知")
                        except Exception:
                            test_result = "连接成功，但模型列表格式异常"
                    else:
                        test_result = "HTTP %d: %s" % (r.status_code, r.text[:150])
                except Exception as e:
                    test_result = "连接失败: " + str(e)[:150]
        else:
            base_url = (request.form.get("base_url") or "").strip()
            api_key = (request.form.get("api_key") or "").strip()
            model = (request.form.get("model") or "").strip()
            sys_prompt = (request.form.get("system_prompt") or "").strip()[:500]
            temp = request.form.get("temperature") or "0.7"
            if temp not in ("0", "0.3", "0.5", "0.7", "1.0", "1.3"):
                temp = "0.7"
            db.execute(
                "INSERT INTO ai_settings(user_id,base_url,api_key,model,system_prompt,temperature) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "base_url=excluded.base_url, model=excluded.model, "
                "system_prompt=excluded.system_prompt, temperature=excluded.temperature, "
                "api_key=CASE WHEN excluded.api_key='' THEN ai_settings.api_key "
                "ELSE excluded.api_key END",
                (user["id"], base_url, api_key, model, sys_prompt, temp))
            db.commit()
            test_result = "已保存。密钥留空表示保持不变。"
    settings = _get_settings(db, user["id"])
    return render_template("ai/settings.html", s=settings,
                           test_result=test_result,
                           has_key=bool(settings["api_key"]))


def _pick_model(user, preferred=""):
    """从表单取模型标签并校验；非法则回退默认（优先上次所用模型）。"""
    opts, default = model_options(user, _personal_model(user), preferred)
    label = request.form.get("model") or ""
    if label not in dict(opts):
        label = default or ""
    return label


def _quota_block(user, extra_bytes):
    """登录用户超容量时返回提示页；游客与特权用户返回 None。"""
    if not user or is_privileged(user["username"]):
        return None
    privileged, used, quota = quota_view(user, get_db())
    if used + extra_bytes > quota:
        return msg_page("超出账号容量",
                        ["普通账号总容量为 10MB（10240KB），云小说、AI 对话、RSS 订阅共享。",
                         "当前已用 %dKB，本次发送还需 %dKB。" % (used // 1024, extra_bytes // 1024),
                         "请删除部分旧会话或小说释放空间。"],
                        back="/ai/")
    return None


@bp.route("/new", methods=["POST"])
def new_conv():
    user = current_user()
    if _locked(user):
        return redirect("/ai/")
    key = _chat_key(user)
    content = (request.form.get("content") or "").strip()
    if not content:
        return msg_page("提示", ["请先输入要发送的内容"], back="/ai/")
    if len(content) > 8000:
        content = content[:8000]
    blocked = _quota_block(user, len(content.encode("utf-8")))
    if blocked is not None:
        return blocked
    model = _pick_model(user, _pref_model(user))
    db = get_db()
    title = _enc(key, content[:20].replace("\n", " "))
    if user:
        cur = db.execute("INSERT INTO conversations(user_id,guest_key,title,last_model,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?)", (user["id"], "", title, model, now_str(), now_str()))
    else:
        cur = db.execute("INSERT INTO conversations(user_id,guest_key,title,last_model,created_at,updated_at) "
                         "VALUES(0,?,?,?,?,?)", (guest_key(), title, model, now_str(), now_str()))
    cid = cur.lastrowid
    db.execute("INSERT INTO messages(conv_id,role,content,model,status,created_at) VALUES(?,?,?,?,?,?)",
               (cid, "user", _enc(key, content), model, "", now_str()))
    db.execute("INSERT INTO messages(conv_id,role,content,model,status,created_at,started_at) "
               "VALUES(?,?,?,?,?,?,?)",
               (cid, "assistant", "", model, "pending", now_str(), time.time()))
    db.commit()
    _start_generation(cid, key)
    return redirect("/ai/c/%d" % cid)


@bp.route("/c/<int:cid>")
def chat(cid):
    user = current_user()
    if _locked(user):
        return _locked_page()
    db = get_db()
    key = _chat_key(user)
    conv = dict(_own_conv(db, cid, user))
    conv["title"] = _dec(key, conv["title"])
    rows = db.execute("SELECT * FROM messages WHERE conv_id=? ORDER BY id", (cid,)).fetchall()
    now_ts = time.time()
    msgs = []
    for row in rows:
        m = dict(row)
        m["content"] = _dec(key, m["content"])
        # 老库里的 error 行按失败内容渲染（提供重试）；streaming 已废弃，
        # 视为已完成（旧数据最坏是显示当时已收到的部分内容）
        if m["status"] == "streaming":
            m["status"] = "done"
        m["failed"] = m["status"] == "error" or (
            m["role"] == "assistant" and
            (m["content"] or "").startswith("生成失败: "))
        if m["status"] == "pending" and m.get("started_at"):
            m["elapsed"] = max(0, int(now_ts - m["started_at"]))
        else:
            m["elapsed"] = 0
        msgs.append(m)
    opts, default_model = model_options(user, _personal_model(user),
                                        conv["last_model"] or "")
    auto_refresh = any(m["status"] == "pending" for m in msgs)
    gen_state = "done"
    for m in reversed(msgs):
        if m["role"] == "assistant":
            gen_state = "error" if m["failed"] else (m["status"] or "done")
            break
    # 最后一条用户消息的位置：聊天页顶部提供锚点直达，长对话不用翻半天
    last_user_mid = 0
    for m in msgs:
        if m["role"] == "user":
            last_user_mid = m["id"]
    # 最后一轮问答（用户提问起）之前的全部消息收进「历史对话」折叠块
    recent_start = 0
    for i, m in enumerate(msgs):
        if m["role"] == "user":
            recent_start = i
    return render_template("ai/chat.html", conv=conv, msgs=msgs,
                           opts=opts, default_model=default_model,
                           auto_refresh=auto_refresh, gen_state=gen_state,
                           last_user_mid=last_user_mid,
                           recent_start=recent_start)


@bp.route("/c/<int:cid>/send", methods=["POST"])
def send(cid):
    user = current_user()
    if _locked(user):
        return redirect("/ai/")
    key = _chat_key(user)
    db = get_db()
    conv = _own_conv(db, cid, user)
    content = (request.form.get("content") or "").strip()
    if not content:
        return redirect("/ai/c/%d" % cid)
    if len(content) > 8000:
        content = content[:8000]
    blocked = _quota_block(user, len(content.encode("utf-8")))
    if blocked is not None:
        return blocked
    model = _pick_model(user, conv["last_model"] or "")
    db.execute("INSERT INTO messages(conv_id,role,content,model,status,created_at) VALUES(?,?,?,?,?,?)",
               (cid, "user", _enc(key, content), model, "", now_str()))
    db.execute("INSERT INTO messages(conv_id,role,content,model,status,created_at,started_at) "
               "VALUES(?,?,?,?,?,?,?)",
               (cid, "assistant", "", model, "pending", now_str(), time.time()))
    db.execute("UPDATE conversations SET last_model=?, updated_at=? WHERE id=?",
               (model, now_str(), cid))
    db.commit()
    _start_generation(cid, key)
    return redirect("/ai/c/%d" % cid)


@bp.route("/c/<int:cid>/retry", methods=["POST"])
def retry(cid):
    user = current_user()
    if _locked(user):
        return redirect("/ai/")
    key = _chat_key(user)
    db = get_db()
    _own_conv(db, cid, user)
    last = db.execute("SELECT * FROM messages WHERE conv_id=? ORDER BY id DESC LIMIT 1",
                      (cid,)).fetchone()
    if last and last["role"] == "assistant":
        # 只重试失败/中断的消息：error 行、以「生成失败: 」开头的 done 行，
        # 或空内容的 done 行（老库残留）。成功的回复不提供重试。
        last_content = _dec(key, last["content"] or "")
        failed = (last["status"] == "error"
                  or last_content.startswith("生成失败: ")
                  or (last["status"] == "done" and not last_content.strip()))
        if last["status"] != "pending" and failed:
            model = last["model"]
            db.execute("DELETE FROM messages WHERE id=?", (last["id"],))
            db.execute("INSERT INTO messages(conv_id,role,content,model,status,created_at,started_at) "
                       "VALUES(?,?,?,?,?,?,?)",
                       (cid, "assistant", "", model, "pending", now_str(), time.time()))
            db.commit()
            _start_generation(cid, key)
    return redirect("/ai/c/%d" % cid)


@bp.route("/c/<int:cid>/delete")
def delete_page(cid):
    """删除确认页：不可逆操作先确认再执行。游客也可用（会话按归属校验）。"""
    user = current_user()
    if _locked(user):
        return redirect("/ai/")
    db = get_db()
    key = _chat_key(user)
    conv = _own_conv(db, cid, user)
    title = _dec(key, conv["title"] or "新会话")
    return confirm_page("删除会话", "/ai/c/%d/delete" % cid, "/ai/c/%d" % cid,
                        ["确定删除「%s」吗？会话与全部消息将删除，不可恢复。"
                         % title], button="确认删除")


@bp.route("/c/<int:cid>/delete", methods=["POST"])
def delete(cid):
    user = current_user()
    if _locked(user):
        return redirect("/ai/")
    db = get_db()
    _own_conv(db, cid, user)
    db.execute("DELETE FROM messages WHERE conv_id=?", (cid,))
    db.execute("DELETE FROM conversations WHERE id=?", (cid,))
    db.commit()
    return redirect("/ai/")
