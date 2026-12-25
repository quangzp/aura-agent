"""Chạy harness thật với Harbor thật, gateway giả (HTTP local) và environment giả."""
import asyncio, json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
sys.dont_write_bytecode = True
os.environ["VNPTAI_API_KEY"] = "test-key-SECRET"
os.environ["VNPTAI_MODELS"] = "t/v-swift,t/v-flash,t/v-pro"

import openai
from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext
from harness.agent import VnptAgent
import harness; assert Path(harness.__file__).parent == KIT / "harness", harness.__file__

SCRIPT, REQUESTS = [], []


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        REQUESTS.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        item = SCRIPT.pop(0) if len(SCRIPT) > 1 else SCRIPT[0]
        status, body = item
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def reply(content=None, calls=(), prompt=100):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": a}} for i, n, a in calls]
    return 200, {"id": f"resp-{len(SCRIPT)}", "object": "chat.completion", "created": 1, "model": "t/v-swift",
                 "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if calls else "stop"}],
                 "usage": {"prompt_tokens": prompt, "completion_tokens": 10, "total_tokens": prompt + 10}}


def error(status, code):
    return status, {"error": {"code": code, "message": code, "type": code}}


class Env:
    def __init__(self):
        self.commands, self.files, self.fail = [], {}, False

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.commands.append(command)
        if self.fail:
            raise TimeoutError("exec timed out")
        return ExecResult(stdout="x" * 50000 if "BIG" in command else "ok\n", stderr="", return_code=0)

    async def upload_file(self, source_path, target_path):
        self.files[target_path] = Path(source_path).read_bytes()

    async def download_file(self, source_path, target_path):
        raise NotImplementedError


async def run(script, env=None):
    SCRIPT[:] = script
    REQUESTS.clear()
    env = env or Env()
    logs = Path(tempfile.mkdtemp())
    agent = VnptAgent(logs_dir=logs, model_name="openai/t/v-swift", base_url=URL,
                      model_api_key_name="VNPTAI_API_KEY", model_api_format="openai_chat_completions")
    ctx = AgentContext()
    await agent.setup(env)
    exc = None
    try:
        await agent.run("Làm việc X", env, ctx)
    except Exception as e:
        exc = e
    path = logs / "trajectory.json"
    return env, ctx, exc, path.read_text(encoding="utf-8") if path.is_file() else ""


RESULTS = []


def check(name, ok, extra=""):
    RESULTS.append(ok)
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {extra}"))


def tool_messages(request):
    return [m for m in request["messages"] if m["role"] == "tool"]


async def main():
    many = reply(calls=[(f"t{i}", "shell", '{"command": "echo BIG"}') for i in range(9)], prompt=43000)
    import time
    from harness.tools import truncate_text, execute_tool
    from harness import loop as L

    check("truncate never exceeds limit", all(len(truncate_text("x" * n, l)) <= l for n in (1501, 1520, 50000) for l in (10, 1500, 4000)))

    class T(Env):
        async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
            self.timeout = timeout_sec
            return await super().exec(command, timeout_sec=timeout_sec)

    e = T()
    await execute_tool("shell", '{"command": "ls", "timeout_sec": 9999}', e, time.monotonic() + 1000)
    big = e.timeout
    await execute_tool("shell", '{"command": "ls"}', e, time.monotonic() + 20)
    check("shell timeout clamped", big == 180 and e.timeout <= 20, (big, e.timeout))
    e = Env()
    out, _ = await execute_tool("shell", '{"command": "ls"}', e, time.monotonic() - 1)
    check("no exec after deadline", not e.commands and out.startswith("Error"), out)

    await run([reply(calls=[("a", "shell", "{bad"), ("b", "shell", "")]), reply(calls=[("f", "finish", '{"summary": ""}')])])
    args = [c["function"]["arguments"] for m in REQUESTS[-1]["messages"] for c in m.get("tool_calls", [])]
    check("broken arguments not resent", args == ["{}", "{}"], args)

    one = reply(calls=[("z", "shell", "{\"command\": \"echo BIG\"}")])
    _, _, exc, _ = await run([many, one, one, one, error(400, "bad_request"), error(400, "bad_request"), reply(calls=[("f", "finish", "{\"summary\": \"\"}")])])
    check("second context 400 also recovers", exc is None and len(REQUESTS) == 7, (repr(exc), len(REQUESTS)))

    L.MAX_MODEL_CALLS = 6
    await run([reply("x")] and [reply(calls=[("a", "shell", '{"command": "ls"}')])])
    users = [m["content"] for m in REQUESTS[-1]["messages"] if m["role"] == "user"]
    check("step budget sends wrap-up once", sum("Sắp hết" in u for u in users) == 1, users)
    L.MAX_MODEL_CALLS = 60

    from harness import llm
    old = llm.RETRY_DELAYS, llm.MIN_CALL_SEC, L.TASK_BUDGET_SEC
    llm.RETRY_DELAYS, llm.MIN_CALL_SEC, L.TASK_BUDGET_SEC = (0.02,), 0.2, 2.0
    _, _, exc, _ = await run([reply(calls=[("a", "shell", '{"command": "ls"}')]), error(500, "internal_error")])
    llm.RETRY_DELAYS, llm.MIN_CALL_SEC, L.TASK_BUDGET_SEC = old
    check("gateway error after some work ends cleanly", exc is None, repr(exc))

    class I(Env):
        async def download_file(self, source_path, target_path):
            data = b"\x89PNG\r\n\x1a\n" + b"0" * 100 if source_path.endswith(".png") else b"hello"
            Path(target_path).write_bytes(data)

    one = lambda i, p="/tmp/a.png": reply(calls=[(f"i{i}", "view_image", json.dumps({"path": p}))])
    _, _, exc, traj = await run([*[one(n, f"/tmp/{n}.png") for n in range(1, 8)], one(8), one(9, "/a.txt"), reply(calls=[("f", "finish", '{"summary": ""}')])], I())
    tm = tool_messages(REQUESTS[-1])
    kinds = [type(m["content"]).__name__ for m in tm]
    check("image sent, at most 6 kept, non-image is error", exc is None and kinds == ["str"] * 2 + ["list"] * 6 + ["str"] and tm[2]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,") and tm[8]["content"].startswith("Error"), (repr(exc), kinds))
    check("no base64 in trajectory", "base64" not in traj and "Ảnh /tmp/a.png" in traj)
    seven = [one(n, f"/app/{n}.png") for n in range(1, 8)]
    _, _, exc, traj = await run([*seven, reply("Số phiếu 0321"), reply(calls=[("f", "finish", '{"summary": ""}')])], I())
    tm = tool_messages(REQUESTS[-1])
    check("dropped task image is replaced by its text", exc is None and tm[0]["content"].endswith("]\nSố phiếu 0321") and [type(m["content"]) for m in tm[1:]] == [list] * 6 and "sub_calls" in traj, (repr(exc), tm[0]["content"]))
    _, _, exc, _ = await run([one(1), one(2, "/2.png"), error(400, "bad_request"), reply(calls=[("f", "finish", '{"summary": ""}')])], I())
    check("context 400 with images recovers", exc is None and len(REQUESTS) == 4, (repr(exc), len(REQUESTS)))

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")


server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}/v1"
asyncio.run(main())
