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
from harness import llm, loop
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
    env, ctx, exc, traj = await run([
        reply(calls=[("a", "shell", '{"command": "echo BIG"}'), ("b", "shell", "{bad"), ("c", "nope", "{}"),
                     ("d", "shell", '{"cmd": "ls"}'),
                     ("e", "write_file", json.dumps({"path": "/app/output/a b.json", "content": "Việt\n"}))]),
        reply(calls=[("f", "finish", '{"summary": "xong"}')]),
    ])
    check("happy path without exception", exc is None, repr(exc))
    check("two model calls", len(REQUESTS) == 2, len(REQUESTS))
    r0 = REQUESTS[0]
    check("request params", r0["model"] == "t/v-swift" and r0.get("stream") is False and r0["max_tokens"] == 8192
          and r0["temperature"] == 0.0 and "reasoning_effort" not in r0 and [m["role"] for m in r0["messages"]][0] == "system", r0.keys())
    tm = tool_messages(REQUESTS[1]) if len(REQUESTS) > 1 else []
    check("one tool reply per call id", [m["tool_call_id"] for m in tm] == list("abcde"), [m["tool_call_id"] for m in tm])
    check("big output capped", bool(tm) and len(tm[0]["content"]) < 13000, tm and len(tm[0]["content"]))
    check("file uploaded as utf-8 with LF", env.files.get("/app/output/a b.json") == "Việt\n".encode(), env.files)
    check("parent dir created, quoted", any("mkdir" in c and "/app/output" in c for c in env.commands), env.commands)
    check("usage counted", ctx.n_input_tokens == 200 and ctx.n_output_tokens == 20, (ctx.n_input_tokens, ctx.n_output_tokens))
    check("trajectory has ids, no key", "resp-" in traj and "SECRET" not in traj and json.loads(traj) is not None)

    env = Env(); env.fail = True
    _, _, exc, _ = await run([reply(calls=[("a", "shell", '{"command": "sleep"}')]), reply(calls=[("f", "finish", '{"summary": ""}')])], env)
    check("exec exception goes back to model", exc is None and "timed out" in tool_messages(REQUESTS[-1])[0]["content"], repr(exc))

    _, _, exc, _ = await run([reply("chỉ nói")])
    check("two plain replies end run", exc is None and len(REQUESTS) == 2, (repr(exc), len(REQUESTS)))

    _, _, exc, _ = await run([error(429, "rate"), reply(calls=[("f", "finish", '{"summary": ""}')])])
    check("429 retried", exc is None and len(REQUESTS) == 2, (repr(exc), len(REQUESTS)))

    old = llm.RETRY_DELAYS, llm.MIN_CALL_SEC, loop.TASK_BUDGET_SEC
    llm.RETRY_DELAYS, llm.MIN_CALL_SEC, loop.TASK_BUDGET_SEC = (0.02,), 0.2, 2.0
    _, _, exc, _ = await run([error(500, "internal_error")])
    llm.RETRY_DELAYS, llm.MIN_CALL_SEC, loop.TASK_BUDGET_SEC = old
    check("persistent 500 from the first call tries every model until time runs out, then raises",
          type(exc) is openai.InternalServerError and {r["model"] for r in REQUESTS} == {"t/v-swift", "t/v-pro", "t/v-flash"} and len(REQUESTS) > 10,
          (repr(exc), len(REQUESTS)))

    _, _, exc, _ = await run([error(400, "invalid_request")])
    check("400 not retried", type(exc) is openai.BadRequestError and len(REQUESTS) == 1, (repr(exc), len(REQUESTS)))

    many = reply(calls=[(f"t{i}", "shell", '{"command": "echo BIG"}') for i in range(9)], prompt=43000)
    # Lượt vượt ngưỡng đầu tiên chỉ nhắc ghi chú, lượt sau mới rút gọn.
    _, _, exc, _ = await run([many, reply(calls=[("t9", "shell", '{"command": "echo BIG"}')], prompt=43000), reply(calls=[("f", "finish", '{"summary": ""}')])])
    before = [len(m["content"]) for m in tool_messages(REQUESTS[1])]
    lengths = [len(m["content"]) for m in tool_messages(REQUESTS[-1])]
    check("history compacted over 42k", exc is None and min(before) > 1000 and len(lengths) == 10 and max(lengths[:4]) < 900 and min(lengths[4:]) > 1000, (before, lengths))

    _, _, exc, _ = await run([many, error(400, "bad_request"), reply(calls=[("f", "finish", '{"summary": ""}')])])
    check("context-length 400 compacts and retries once", exc is None and len(REQUESTS) == 3, (repr(exc), len(REQUESTS)))

    # Trần token: chạm TOKEN_WRAP_UP thì nhắc chốt, chạm TOKEN_STOP thì thôi gọi model.
    old = loop.TOKEN_WRAP_UP, loop.TOKEN_STOP
    loop.TOKEN_WRAP_UP, loop.TOKEN_STOP = 250, 450
    step = reply(calls=[("s", "shell", '{"command": "ls"}')], prompt=140)
    _, ctx, exc, _ = await run([step, step, step, step, step, step])
    loop.TOKEN_WRAP_UP, loop.TOKEN_STOP = old
    wrap = [any("Sắp hết thời gian" in str(m.get("content")) for m in r["messages"]) for r in REQUESTS]
    check("token budget wraps up then stops", exc is None and len(REQUESTS) == 3 and wrap == [False, False, True],
          (repr(exc), len(REQUESTS), wrap))

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")


server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}/v1"
asyncio.run(main())
