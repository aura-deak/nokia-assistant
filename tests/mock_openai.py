"""本地模拟 OpenAI 兼容接口，用于测试 AI 对话功能。端口 5801。"""

import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            auth = self.headers.get("Authorization", "")
            if auth != "Bearer test-key-123":
                return self._send({"error": "bad key"}, 401)
            return self._send({"data": [{"id": "mock-a"}, {"id": "mock-b"}]})
        return self._send({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n))
        if not self.path.endswith("/chat/completions"):
            return self._send({"error": "not found"}, 404)
        messages = req.get("messages", [])
        tools = req.get("tools") or []
        last_user = next((m["content"] for m in reversed(messages)
                          if m["role"] == "user"), "")
        # mock-t 模型：请求带工具时先回一次 tool_calls，
        # 收到工具结果后再回普通文本（验证服务端工具循环真的在跑）。
        # 优先挑无参数工具（登录用户的账号数据工具），避免测试依赖外网。
        if req.get("model") == "mock-t" and tools and not any(
                m.get("role") == "tool" for m in messages):
            pick = tools[0]
            for t in tools:
                params = t.get("function", {}).get("parameters") or {}
                if not (params.get("required") or []):
                    pick = t
                    break
            params = pick.get("function", {}).get("parameters") or {}
            args = {k: "hello" for k in (params.get("required") or [])}
            fn = pick["function"]["name"]
            return self._send({
                "id": "chatcmpl-mock-t",
                "object": "chat.completion",
                "model": req.get("model", "?"),
                "choices": [{"index": 0, "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{"id": "call_mock_1", "type": "function",
                                   "function": {"name": fn,
                                                "arguments": json.dumps(
                                                    args,
                                                    ensure_ascii=False)}}]},
                    "finish_reason": "tool_calls"}]
            })
        # 工具结果是否真的回到了模型：把调用过的工具名与结果记进回复
        called = sorted({tc["function"]["name"] for m in messages
                         if m.get("role") == "assistant"
                         for tc in (m.get("tool_calls") or [])
                         if tc.get("function", {}).get("name")})
        tool_res = ""
        for m in messages:
            if m.get("role") == "tool":
                tool_res = str(m.get("content") or "").replace("\n", " ")[:80]
                break
        suffix = ("（调用过工具: %s）" % ",".join(called)) if called else ""
        if tool_res:
            suffix += "（工具结果: %s）" % tool_res
        reply = ("(模型=%s) 收到你的消息: 「%s」。这是一条由模拟接口返回的非流式回复，共两行。\n"
                 "第二行用于测试换行渲染。\n"
                 "**粗体**和`code`是 Markdown 测试。%s") % (
            req.get("model", "?"), last_user[:50], suffix)
        time.sleep(2)
        return self._send({
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "model": req.get("model", "?"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": reply},
                         "finish_reason": "stop"}]
        })


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 5801), H).serve_forever()
