"""Kỹ năng theo loại bài, hook sửa lời gọi sai chỗ, thư mục bị cấm sửa, và hai script dùng chung."""
import asyncio, base64, json, os, subprocess, sys, tempfile, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
sys.dont_write_bytecode = True

from harness import loop, prompts, skills, tools, trajectory, verify

CONG_CU = KIT / "harness" / "cong_cu"
ENV = {**os.environ, "PYTHONPATH": str(CONG_CU / "thu_vien.zip"), "PYTHONUTF8": "1"}
DL = time.monotonic() + 600


class Env:
    def __init__(self, files=(), fail_upload=False, handler=None):
        self.files, self.fail_upload, self.handler = files, fail_upload, handler
        self.commands, self.uploads = [], []

    async def exec(self, command, timeout_sec=60):
        self.commands.append(command)
        if self.handler and (r := self.handler(command)):
            return r
        return SimpleNamespace(return_code=0, stdout="\n".join(self.files) if "find /app" in command else "", stderr="")

    async def upload_file(self, src, dst):
        if self.fail_upload:
            raise RuntimeError("no")
        assert Path(src).is_file()
        self.uploads.append(dst)


def test_pick():
    p = skills.pick_skills
    assert p("Tính tổng", [], screen=False) == []
    assert p("Mở http://x.local:8080/erp", ["/app/.session"], screen=False) == ["web"]
    assert p("Ghi /app/output/a.xlsx", ["/app/files/quy_che.PDF", "/app/files/a.jpg"], screen=False) == ["bang_tinh", "pdf", "anh"]
    # Bài màn hình: không nạp kỹ năng web, và tệp nhắc trong đề không nằm trong container.
    assert p("http://gui.local mở quy_che.pdf", ["/app/.gui_token"], screen=True) == []
    assert "nhieu_tep" in p("", [f"/app/x/{i}.txt" for i in range(skills.MANY_FILES)], screen=False)
    names = {f.stem for f in (KIT / "harness" / "ky_nang").glob("*.md")}
    assert names == {"web", "bang_tinh", "pdf", "anh", "nhieu_tep"}
    print("PASS: pick")


def test_prepare():
    env = Env()
    text = asyncio.run(skills.prepare(env, "Mở http://x.local", DL, screen=False))
    assert "## Phần mềm web" in text and skills._NO_TOOLS not in text
    assert env.uploads == ["/tmp/cong_cu/doc.py", "/tmp/cong_cu/thu_vien.zip", "/tmp/cong_cu/trang.py"]
    env = Env(["/app/files/a.xlsx"])
    asyncio.run(skills.prepare(env, "Sửa bảng", DL, screen=True))
    assert "/tmp/cong_cu/trang.py" not in env.uploads  # bài màn hình không có công cụ đọc web
    assert skills._NO_TOOLS in asyncio.run(skills.prepare(Env(fail_upload=True), "a.xlsx", DL, screen=False))
    env = Env()
    assert asyncio.run(skills.prepare(env, "Tính tổng", DL, screen=False)) == "" and not env.uploads
    print("PASS: prepare")


def call(env, name, args):
    return asyncio.run(tools.execute_tool(name, json.dumps(args), env, DL))[0]


def test_redirect():
    r = tools._redirect
    assert r("shell", {"command": "view_image /tmp/a.png"}) == ("view_image", {"path": "/tmp/a.png"})
    assert r("shell", {"command": "read_file '/app/a.pdf'"}) == ("read_document", {"path": "/app/a.pdf"})
    for cmd in ("ls /app", "view_image a.png; ls", "cat note.txt"):
        assert r("shell", {"command": cmd}) == ("shell", {"command": cmd})
    name, args = r("read_file", {"path": "/app/a b.csv"})
    assert name == "shell" and "doc.py '/app/a b.csv'" in args["command"]

    # Harbor gộp stderr vào stdout.
    miss = lambda c: SimpleNamespace(return_code=127, stdout="bash: view_image: command not found", stderr="")
    out = call(Env(handler=miss), "shell", {"command": "view_image a.png | head"})
    assert "`view_image` là công cụ riêng" in out

    # Lệnh rồi tới view_image: chạy lệnh, được thì xem ảnh luôn; lệnh lỗi thì trả lỗi.
    class Img(Env):
        async def download_file(self, src, dst):
            assert src == "/tmp/b.png"
            Path(dst).write_bytes(b"\x89PNG\r\n\x1a\n")

    cmd = {"command": "convert a.png -resize 200% /tmp/b.png && view_image '/tmp/b.png'"}
    env = Img()
    out = call(env, "shell", cmd)
    assert isinstance(out, list) and "/tmp/b.png" in out[0]["text"] and "note" in out[0]["text"]
    assert len(env.commands) == 1 and "view_image" not in env.commands[0]
    bad = lambda c: SimpleNamespace(return_code=1, stdout="hỏng", stderr="")
    assert "hỏng" in call(Img(handler=bad), "shell", cmd)

    long = lambda c: SimpleNamespace(return_code=0, stdout="x" * 20000, stderr="")
    out = call(Env(handler=long), "shell", {"command": "cat a"})
    assert out.endswith(tools.CUT_NOTE) and len(out) <= tools.SHELL_OUTPUT_LIMIT
    assert "công cụ riêng" not in call(Env(), "shell", {"command": "grep note x"})
    env = Env()
    call(env, "shell", {"command": "python3 a.py"})
    assert "thu_vien.zip" in env.commands[0] and "python3 a.py" in env.commands[0]
    print("PASS: redirect")


def test_protected():
    d = verify.protected_dirs
    assert d("Không sửa, xóa hay thêm tệp trong `/app/logs/` và `/app/files/`.") == ["/app/logs", "/app/files"]
    assert d("Ghi vào /app/output/a.json. Không sửa tệp gốc, chỉ ghi trong `/app/ket_qua/`.") == []
    assert d("Sửa các tệp trong /app/config.") == []
    with tempfile.TemporaryDirectory() as tmp:
        top = Path(tmp) / "logs"
        top.mkdir()
        (top / "a.log").write_text("1", encoding="utf-8")
        script = verify._CONTAINER_SCRIPT.replace("/app/output", Path(tmp).as_posix() + "/none")

        def run(req):
            res = subprocess.run([sys.executable, "-c", script, json.dumps(req)], capture_output=True, text=True)
            assert res.returncode == 0, res.stderr
            return json.loads(res.stdout)

        snap = run({"mode": "snapshot", "dirs": [str(top)]})["files"]
        req = {"mode": "check", "files": snap, "protected": [str(top)], "expected": [], "enums": {}}
        assert len(snap) == 1 and run(req)["changed"] == run(req)["added"] == []
        (top / "a.log").write_text("2", encoding="utf-8")
        (top / "b.log").write_text("x", encoding="utf-8")
        got = run(req)
        assert len(got["changed"]) == 1 and len(got["added"]) == 1 and got["added"][0].endswith("b.log")
    print("PASS: protected")


def test_note_reminder():
    """Đã đọc tài liệu mà sổ còn trống: nhắc đúng một lần, trước lần rút gọn đầu tiên."""
    seen = []

    def resp(i, name, args, tokens):
        tc = SimpleNamespace(id=str(i), function=SimpleNamespace(name=name, arguments=json.dumps(args)))
        return SimpleNamespace(id="r", choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="", tool_calls=[tc]))],
                               usage=SimpleNamespace(prompt_tokens=tokens, completion_tokens=1, total_tokens=tokens + 1))

    script = [resp(i, "shell", {"command": f"echo {i}"}, 30000) for i in range(4)] + [resp(9, "finish", {"summary": "x"}, 30000)]

    async def create(*, messages, **_kw):
        seen.append(sum(prompts.NOTE_REMINDER in str(m["content"]) for m in messages))
        return script.pop(0)

    real = loop.execute_tool

    async def fake(name, raw, env, deadline, **kw):
        kw["doc_cache"][("/app/q.pdf", 1)] = "Điều 1"
        return await real(name, raw, env, deadline, **kw)

    loop.execute_tool = fake
    try:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), model="m",
                                      instruction="Tính", environment=Env(), context=SimpleNamespace(n_input_tokens=0, n_output_tokens=0),
                                      trajectory=trajectory.TrajectoryLogger(Path(tmp), "a", "1")))
    finally:
        loop.execute_tool = real
    assert seen == [0, 1, 1, 1, 1], seen
    print("PASS: note_reminder")


def test_cut():
    """Bị cắt, dù có gọi công cụ hay chỉ viết lặp, thì lượt sau do model khác làm; đoạn viết lặp chỉ giữ phần đầu."""
    ba = ["m", "khac", "nua"]
    for cuts, text_only, models, want in (
        (0, False, ba, ["m"]),
        (1, False, ba, ["m", "khac"]),
        (2, False, ba, ["m", "khac", "nua"]),
        (1, True, ba, ["m", "khac"]),
        (2, True, ba, ["m", "khac", "nua"]),
        (3, True, [], ["m"] * 4),
    ):
        used, last = [], []

        async def create(*, model, messages, **_kw):
            used.append(model)
            last[:] = messages
            cut = len(used) <= cuts
            if cut and text_only:
                return SimpleNamespace(id="r", choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="lặp " * 6000, tool_calls=None))],
                                       usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2))
            name, args = ("write_file", '{"path": "/a') if cut else ("finish", '{"summary": "x"}')
            tc = SimpleNamespace(id=str(len(used)), function=SimpleNamespace(name=name, arguments=args))
            return SimpleNamespace(id="r", choices=[SimpleNamespace(finish_reason="length" if cut else "stop", message=SimpleNamespace(content="", tool_calls=[tc]))],
                                   usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2))

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), model="m", fallback_models=models,
                                      instruction="Tính", environment=Env(), context=SimpleNamespace(n_input_tokens=0, n_output_tokens=0),
                                      trajectory=trajectory.TrajectoryLogger(Path(tmp), "a", "1")))
        assert used == want, (cuts, text_only, used)
        dai = [len(m["content"]) for m in last if m["role"] == "assistant"]
        assert not text_only or (len(dai) == cuts and max(dai) <= 1500 and sum(m["content"] == prompts.NUDGE_CUT_TEXT for m in last) == cuts), dai
    print("PASS: cut")


def _chay(create, models, instruction="Tính", **kw):
    class E(Env):
        files = {}

        async def upload_file(self, src, dst):
            E.files[dst] = Path(src).read_text(encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        traj = trajectory.TrajectoryLogger(Path(tmp), "a", "1")
        asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), model="swift", fallback_models=models,
                                  instruction=instruction, environment=E(), context=SimpleNamespace(n_input_tokens=0, n_output_tokens=0), trajectory=traj, **kw))
    return traj, E.files


def _tra(name=None, args=None, text="", finish="stop", tokens=1):
    calls = [SimpleNamespace(id="c", function=SimpleNamespace(name=name, arguments=json.dumps(args)))] if name else None
    return SimpleNamespace(id="r", choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=text, tool_calls=calls))],
                           usage=SimpleNamespace(prompt_tokens=tokens, completion_tokens=1, total_tokens=tokens + 1))


def test_nguong_theo_model():
    """Hội thoại 30.000 token: v-swift rút gọn, v-flash giữ nguyên; quá 48.000 thì v-flash cũng rút gọn."""
    for long_models, tokens, want in ((frozenset(), 30000, True), (frozenset({"swift"}), 30000, False), (frozenset({"swift"}), 50000, True)):
        last = []
        n = [0]

        async def create(*, messages, **_kw):
            n[0] += 1
            last[:] = messages
            return _tra("shell", {"command": f"echo {n[0]} {'x' * 1200}"}, tokens=tokens) if n[0] < 12 else _tra("finish", {"summary": "x"})

        _chay(create, ["swift"], long_models=long_models)
        gon = any("_compacted" in str(m.get("tool_calls")) or "rút gọn]" in str(m["content"]) for m in last)
        assert gon == want, (long_models, tokens, gon)
    # Model chính nghỉ thì lượt sau tính theo ngưỡng của model làm thay, và ngược lại.
    for giu, want in (("flash", False), ("swift", True)):
        seen = []

        async def create(*, model, messages, **_kw):
            seen.append((model, any("rút gọn]" in str(m["content"]) for m in messages)))
            if len(seen) == 12:
                return _tra("finish", {"summary": "x"})
            return _tra("shell", {"command": f"echo {len(seen)} {'x' * 1200}"}, tokens=30000 if len(seen) == 11 else 1, finish="length" if len(seen) == 11 else "stop")

        _chay(create, ["swift", "flash"], long_models=frozenset({giu}))
        assert seen[10][0] == "swift" and seen[11] == ("flash", want), seen[10:]
    print("PASS: nguong_theo_model")


def test_doc():
    sys.path.insert(0, str(CONG_CU / "thu_vien.zip"))
    import openpyxl

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "vao"
        d.mkdir()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws["A1"], ws["B1"], ws["A2"] = "Tên", "Tiền", "Áo"
        ws["B2"] = "=1+2"
        wb.create_sheet("Ẩn").sheet_state = "hidden"
        wb.save(d / "a.xlsx")
        (d / "b.txt").write_bytes("Xin chào".encode("utf-16"))
        (d / "c.html").write_text("<style>x{}</style><p>Đoạn</p><table><tr><td>1</td><td>2</td></tr></table>", encoding="utf-8")
        (d / "d.xlsx").write_bytes(b"hong")
        (d / "e.png").write_bytes(b"x")
        src = (CONG_CU / "doc.py").read_text(encoding="utf-8").replace("/tmp/doc_chu", Path(tmp).as_posix() + "/luu")
        res = subprocess.run([sys.executable, "-c", src, str(d), str(d / "thieu")], capture_output=True, text=True, env=ENV, encoding="utf-8")
        assert res.returncode == 0, res.stderr
        for want in ("2: Áo | =1+2", "SHEET ẨN", "Xin chào", "Đoạn", "1 | 2", "[không đọc được: BadZipFile", "view_image", "không tồn tại", "[5 tệp;"):
            assert want in res.stdout, (want, res.stdout)
        assert "x{}" not in res.stdout and len(list((Path(tmp) / "luu").iterdir())) == 5
    print("PASS: doc")


class Web(BaseHTTPRequestHandler):
    log, LOOP = [], False

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.log.append((self.command, self.path))
        u = urlsplit(self.path)
        t = int(parse_qs(u.query).get("trang", ["1"])[0])
        rows = "".join(f"<tr><td><a href='/ds?id=M-{i}'>M-{i}</a></td><td>Tên {i}</td></tr>" for i in range(t * 10 - 9, t * 10 + 1)) if t <= 3 else ""
        if "dai" in u.query:
            rows += "</table><h2>KHO-A</h2><table>" + "".join(f"<tr><td>A-{i}</td><td>{i}</td></tr>" for i in range(700))
            rows += "</table><h2>KHO-B</h2><table>" + "".join(f"<tr><td>B-{i}</td><td>{i}</td></tr>" for i in range(300))
        body = (f"<title>Danh sách</title><table><tr><th>Mã</th><th>Tên</th></tr>{rows}</table>"
                "<a href='/tep/lich 1.pdf'>lich 1.pdf</a> <a href='/ds?trang=2'>2</a> <a href='/ds?trang=3'>3</a>"
                "<form method=post action='/gui'><input type=hidden name=ma value='M-1'><select name=tt><option value=A selected>Mở</option><option value=B>Đóng</option></select>"
                "<textarea name=nd></textarea><input name=moi><input type=number name=sl value=1></form>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)


def test_trang():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Web)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/ds"
    with tempfile.TemporaryDirectory() as tmp:
        src = (CONG_CU / "trang.py").read_text(encoding="utf-8").replace("/tmp/trang", Path(tmp).as_posix())
        run = lambda *a: subprocess.run([sys.executable, "-c", src, *a], capture_output=True, text=True, env=ENV, encoding="utf-8")
        one = run(url)
        assert one.returncode == 0 and "M-10 | Tên 10" in one.stdout and "thêm --het" in one.stdout, one.stdout + one.stderr
        assert "Biểu mẫu POST /gui: ma='M-1' (ẩn); tt='A' (chọn: A (Mở), B (Đóng)); nd='' (tự điền, nhiều dòng); moi='' (tự điền); sl='1' (tự điền, number)" in one.stdout, one.stdout
        assert f"tải về bằng: python3 /tmp/cong_cu/trang.py '{url[:-3]}/tep/lich 1.pdf'\n" in one.stdout, one.stdout
        full = run("--het", url)
        lines = next(Path(tmp).glob("*.tsv")).read_text(encoding="utf-8").splitlines()
        assert "đủ 3 trang, 31 hàng" in full.stdout and lines[0] == "Mã\tTên" and lines[-1] == "M-30\tTên 30" and len(set(lines)) == 31
        assert "lỗi" in run("http://127.0.0.1:1/").stdout
        # Trang dài: chỉ in phần đầu, chỉ rõ mục nào chưa in và chỗ lưu đủ chữ; biểu mẫu vẫn hiện.
        long = run(url + "?dai=1").stdout
        assert len(long) < 7500 and "CÒN" in long and "KHO-B" in long.split("Các mục chưa in")[1] and "Biểu mẫu POST /gui" in long, long[-900:]
        saved = next(Path(tmp).glob("*.txt")).read_text(encoding="utf-8").splitlines()
        n = int(long.split("Các mục chưa in: dòng ")[1].split(":")[0])
        assert saved[n - 1] == "KHO-B" and "B-299 | 299" in saved
    assert {m for m, _ in Web.log} == {"GET"}
    srv.shutdown()
    print("PASS: trang")


if __name__ == "__main__":
    for t in (test_pick, test_prepare, test_redirect, test_protected, test_note_reminder, test_cut, test_nguong_theo_model, test_doc, test_trang):
        t()
