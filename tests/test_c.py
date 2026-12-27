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
    env, ctx, exc, traj = await run([call("r1", path=root.as_posix()), reply("=== ẢNH 1 ===\nCHU SCAN\n=== ẢNH 2 ===\nCHU SCAN\n=== ẢNH 3 ===\nCHU SCAN"),
                                     call("r2", path=(root / "a_scan.pdf").as_posix(), pages="2"), fin], D())
    out = tool_messages(REQUESTS[-1])
    first = out[0]["content"] if out else ""
    check("read_document: scan + text returned", exc is None and first.startswith("[read_document]") and first.count("CHU SCAN") == 3 and "Quy chế trang một" in first, (repr(exc), first[:300]))
    vision = [q["model"] for q in REQUESTS if isinstance(q["messages"][-1]["content"], list) and len(q["messages"]) == 1]
    chat = {q["model"] for q in REQUESTS if len(q["messages"]) > 1}
    check("read_document: scan pages go to v-flash, the task stays on v-swift", len(vision) == 1 and vision[0].endswith("v-flash") and all(m.endswith("v-swift") for m in chat), (vision, chat))
    check("read_document: cached second read, no new vision call", len(REQUESTS) == 4 and "CHU SCAN" in out[1]["content"], (len(REQUESTS), out[-1]["content"][:200]))
    t = json.loads(traj)
    subs = t["steps"][0].get("sub_calls", [])
    check("read_document: sub calls in trajectory and token totals", len(subs) == 1 and all(s["response_id"] for s in subs) and ctx.n_input_tokens == 400 and "base64" not in traj, (len(subs), ctx.n_input_tokens))
    check("read_document: txt files with page markers", sum(k.endswith(".txt") for k in env.files) == 2 and any("## Trang 3\nCHU SCAN" in v.decode() for v in env.files.values()), list(env.files))
    PAGES["a_scan.pdf"] = [""] * 40
    env, ctx, exc, _ = await run([call("r1", path=root.as_posix()), *[reply("".join(f"=== ẢNH {k} ===\nDONG " + "x" * 300 + "\n" for k in range(1, 11)))] * 4, fin], D())
    body = tool_messages(REQUESTS[-1])[0]["content"]
    check("read_document: large folder returns inventory", exc is None and "40 trang" in body and "Đọc tiếp bằng shell" in body and len(body) <= 8000, (repr(exc), body[:200]))
    PAGES["a_scan.pdf"] = [""] * 2
    REQUESTS_before = None
    env, ctx, exc, _ = await run([call("r1", path=(root / "a_scan.pdf").as_posix()), reply("thieu dong danh dau"), reply("TRANG MOT"), reply("TRANG HAI"), fin], D())
    body = tool_messages(REQUESTS[-1])[0]["content"]
    check("read_document: bad markers split the batch", exc is None and "TRANG MOT" in body and "TRANG HAI" in body and "thieu" not in body and len(REQUESTS) == 5, (repr(exc), len(REQUESTS), body[:300]))
    PAGES["a_scan.pdf"] = [""] * 2
    env, ctx, exc, _ = await run([call("r1", path=(root / "a_scan.pdf").as_posix()), error(400, "bad_request"), reply("TRANG MOT"), reply("TRANG HAI"), fin], D())
    body = tool_messages(REQUESTS[-1])[0]["content"]
    check("read_document: rejected batch is split", exc is None and "TRANG MOT" in body and "TRANG HAI" in body, (repr(exc), body[:200]))
    from harness.context import compact_history
    msgs = [{"role": "tool", "content": f"[read_document] {i}"} for i in range(6)] + [{"role": "tool", "content": "x"} for _ in range(6)]
    compact_history(msgs); compact_history(msgs)
    check("compaction keeps 4 newest read_document", [m["content"].startswith("[read_document]") for m in msgs[:6]] == [False, False, True, True, True, True] and "/tmp/doc_text/" in msgs[0]["content"], [m["content"][:20] for m in msgs[:6]])
    from harness.documents import _format_result, _transcribe_items
    from harness.llm import ModelPool
    from harness.documents import DOC_OUTPUT_LIMIT, _scan_text

    scan = lambda n, size=1: {i: _scan_text("y" * size, f"/tmp/doc_text/img/_app_x.pdf_p{i}.png") for i in range(1, n + 1)}
    doc = lambda pages, path="/app/x.pdf": {"path": path, "num_pages": len(pages), "target_pages": sorted(pages), "pages": pages}
    one, many = _format_result([doc(scan(1))]), _format_result([doc(scan(3))])
    big = _format_result([doc(scan(3, 5000))], force_full=True)
    two = _format_result([doc(scan(1)), doc({1: "chữ"}, "/app/y.pdf"), doc(scan(1), "/app/z.pdf")])
    check("scan pages point to their images", all("view_image: /tmp/doc_text/img/_app_x.pdf_p1.png (trang 1)" in o for o in (one, many, big, two)) and "đổi số" not in one and "đổi số sau `_p`" in many and "ls /tmp/doc_text/img" in two and len(big) <= DOC_OUTPUT_LIMIT and "bản đầy đủ" in big, (len(big), one))
    check("text pages have no scan hint", "scan" not in _format_result([doc({1: "chữ"})]))
    out = _format_result([{"path": "/app/x.pdf", "num_pages": 3, "target_pages": [1, 2, 3], "pages": {i: "y" * 5000 for i in (1, 2, 3)}}], force_full=True)
    check("read_document: truncated result names the txt file", len(out) <= 8000 and "/tmp/doc_text/_app_x.pdf.txt" in out, (len(out), out[-150:]))
    import time as _t
    REQUESTS.clear()
    got = await _transcribe_items(None, "m", None, _t.monotonic() - 1, [("a", 1, "b")], ModelPool(["m"]))
    check("read_document: no vision call past its cutoff", got == {} and not REQUESTS)
    (root / "c_up.PDF").write_bytes(b"%PDF"); PAGES["c_up.PDF"] = ["Chữ hoa đuôi PDF vẫn phải được đọc đầy đủ"]; PAGES["a_scan.pdf"] = [""]
    env, ctx, exc, _ = await run([call("r1", path=root.as_posix()), reply("MOT"), fin], D())
    check("read_document: upper-case .PDF found", exc is None and "c_up.PDF" in tool_messages(REQUESTS[-1])[0]["content"], repr(exc))
    n = lambda i, t: (i, "note", json.dumps({"text": t}))
    env, ctx, exc, _ = await run([reply(calls=[n("n1", "Quy tac A (qc.pdf tr.2)")]), *[reply(calls=[(f"s{i}", "shell", json.dumps({"command": f"echo BIG {i}"}))], prompt=50000) for i in range(8)],
                                  reply(calls=[n("n2", "x" * 6000), n("n3", "")]), fin])
    last = REQUESTS[-1]
    sys_msg = last["messages"][0]["content"]
    tm = tool_messages(last)
    check("note: stays in system prompt after compaction", exc is None and "- Quy tac A (qc.pdf tr.2)" in sys_msg and "## Sổ ghi chú" in sys_msg and "Sổ ghi chú" not in REQUESTS[0]["messages"][0]["content"].split("\n10.")[0] and tm[1]["content"].startswith("[RUT_GON: shell"), (repr(exc), sys_msg[-200:], tm and tm[1]["content"][:40]))
    check("note: over-limit and empty rejected", tm[-2]["content"].startswith("Error (note)") and tm[-1]["content"].startswith("Error (note)") and "xxxx" not in sys_msg, [m["content"][:60] for m in tm[-2:]])
    class V(Env):
        async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
            if "__VERIFY_EOF__" in command:
                out = {"files": {}, "sheets": {}} if '"mode": "snapshot"' in command else {"changed": ["/app/files/a.xlsx"], "missing": [], "empty": [], "bad_json": [], "bad_zip": [], "out_sheets": {}}
                return ExecResult(stdout=json.dumps(out), stderr="", return_code=0)
            return await super().exec(command, timeout_sec=timeout_sec)
    env, ctx, exc, traj = await run([fin, fin, fin], V())
    check("verify: blocks finish twice then lets it through", exc is None and len(REQUESTS) == 3 and tool_messages(REQUESTS[1])[0]["content"].startswith("Chưa kết thúc") and "/app/files/a.xlsx" in traj, (repr(exc), len(REQUESTS)))
    _, _, exc, _ = await run([call("r1", path=(root / "no.pdf").as_posix()), call("r2", path=root.as_posix(), pages="2"), call("r3", path=root.as_posix(), pages="x"), fin], D())
    check("read_document: bad input returns errors", exc is None and all(m["content"].startswith("Error") for m in tool_messages(REQUESTS[-1])), repr(exc))

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")


server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}/v1"
asyncio.run(main())
