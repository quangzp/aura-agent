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
    import contextlib, io, shlex, subprocess as sp
    root = Path(tempfile.mkdtemp())
    for n in ("a_scan.pdf", "b_text.pdf"):
        (root / n).write_bytes(b"%PDF")
    PAGES = {"a_scan.pdf": ["", "", ""], "b_text.pdf": ["Quy chế trang một đủ dài để tính là chữ thật"]}

    class D(Env):
        async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
            if "__DOC_EOF__" not in command:
                return await super().exec(command, timeout_sec=timeout_sec)
            self.commands.append(command)
            inner = shlex.split(command)[2]
            head, rest = inner.split("\n", 1)
            code = rest.rsplit("\n__DOC_EOF__", 1)[0].replace("/tmp/doc_text", (root / "out").as_posix()).replace("os.path.join(r, n)", "posixpath.join(r, n)")
            payload = shlex.split(head)[2]
            def fake(cmd, **kw):
                if cmd[0] == "pdfinfo":
                    return sp.CompletedProcess(cmd, 0, f"Pages: {len(PAGES[Path(cmd[1]).name])}\n", "")
                if cmd[0] == "pdftotext":
                    return sp.CompletedProcess(cmd, 0, PAGES[Path(cmd[-2]).name][int(cmd[3]) - 1], "")
                Path(cmd[-1] + ".png").write_bytes(b"\x89PNG\r\n\x1a\n")
                return sp.CompletedProcess(cmd, 0, "", "")
            real, argv, buf = sp.run, sys.argv, io.StringIO()
            sp.run, sys.argv = fake, ["-", payload]
            try:
                with contextlib.redirect_stdout(buf), contextlib.suppress(SystemExit):
                    exec(code, {"__name__": "__doc__"})
            finally:
                sp.run, sys.argv = real, argv
            return ExecResult(stdout=buf.getvalue(), stderr="", return_code=0)

        async def download_file(self, source_path, target_path):
            Path(target_path).write_bytes(Path(source_path).read_bytes())

    call = lambda i, **a: reply(calls=[(i, "read_document", json.dumps(a))])
    fin = reply(calls=[("f", "finish", '{"summary": ""}')])

    from harness import loop as L
    def cut(calls):
        st, b = reply(calls=calls); b["choices"][0]["finish_reason"] = "length"; return st, b
    f = lambda i, **a: reply(calls=[(i, "finish", json.dumps({"summary": "", **a}))])
    rows = root / "bang"; rows.mkdir()
    (root / "b_text.pdf").write_bytes(b"%PDF"); PAGES["b_text.pdf"] = ["Quy chế trang một đủ dài để tính là chữ thật"]
    H = "ma,dieu_khoan,tinh_vao,ly_do\n"
    files = {"ok": "\ufeff" + H + "P1,Điều 3,2026-09,lập sau khóa sổ\n", "blank": H + "P1,Điều 3,2026-09,x\nP2,Điều 3,,x\n", "nocol": "ma,ly_do\nP1,x\n", "empty": H}
    for k, v in files.items(): (rows / f"{k}.csv").write_text(v, encoding="utf-8")
    class G(D):
        async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
            if "EOF__" not in command or "__DOC_EOF__" in command:
                return await super().exec(command, timeout_sec=timeout_sec)
            inner = shlex.split(command)[2] if command.startswith("bash") else command
            hd, rest = inner.split("\n", 1)
            tag = rest.rstrip().rsplit("\n", 1)[1]
            p = sp.run([sys.executable, "-X", "utf8", "-", *shlex.split(hd.split("<<")[0])[2:]], input=rest.rsplit("\n" + tag, 1)[0], capture_output=True, text=True, encoding="utf-8")
            return ExecResult(stdout=p.stdout, stderr=p.stderr, return_code=p.returncode)
    doc = call("r", path=(root / "b_text.pdf").as_posix())
    P = lambda k: (rows / f"{k}.csv").as_posix()
    async def fin_with(*fins, env=None):
        _, _, exc, traj = await run([doc, *fins], env or G())
        return exc, [m["content"] for m in tool_messages(REQUESTS[-1])[1:]], len(REQUESTS), traj
    env = Env()
    _, _, e, _ = await run([cut([("c1", "write_file", '{"path": "/tmp/a.py"}'), ("c2", "shell", '{"command": "echo HI"}')]), f("1")], env)
    tm = [m["content"] for m in tool_messages(REQUESTS[-1])]
    args = [c["function"]["arguments"] for m in REQUESTS[-1]["messages"] for c in m.get("tool_calls", [])]
    check("cut: nothing executed, model told why", e is None and len(tm) == 2 and all("bị cắt" in t for t in tm) and args == ["{}", "{}"] and not any("echo HI" in c for c in env.commands), (repr(e), tm, args))
    one = lambda i: reply(calls=[(i, "write_file", '{"path": "/tmp/a.py"}')])
    _, _, e, traj = await run([one("w1"), one("w2"), one("w3"), one("w4"), f("1")])
    ms = REQUESTS[-1]["messages"]
    tm = [m for m in ms if m["role"] == "tool"]
    ids = [c["id"] for m in ms for c in m.get("tool_calls", [])]
    check("repeat: earlier copies removed, pairs intact", e is None and ids == ["w4"] and [m["tool_call_id"] for m in tm] == ids and tm[0]["content"].count("đã gặp 4 lần") == 1 and "lặp lại y hệt" not in tm[0]["content"], (repr(e), ids, tm))
    _, _, e, _ = await run([one("w1"), one("w2"), one("w3"), f("1")])
    tm = [m for m in REQUESTS[-1]["messages"] if m["role"] == "tool"]
    check("repeat: plain reminder before the same-error one", e is None and len(tm) == 1 and tm[0]["content"].count("lặp lại y hệt") == 1, (repr(e), tm))
    check("repeat: trajectory keeps every step", len(json.loads(traj)["steps"]) == 5 and "lặp lại y hệt" in traj)
    a = lambda i, c: reply(calls=[(i, "shell", json.dumps({"command": c}))])
    await run([a("x1", "ls"), a("x2", "pwd"), a("x3", "ls"), f("1")])
    check("repeat: only consecutive steps count", len(tool_messages(REQUESTS[-1])) == 3 and "lặp lại" not in json.dumps(REQUESTS[-1], ensure_ascii=False))
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")


server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}/v1"
asyncio.run(main())
