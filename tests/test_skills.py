"""Kỹ năng theo loại bài, hook sửa lời gọi sai chỗ, thư mục bị cấm sửa, và hai script dùng chung."""
import asyncio, base64, itertools, json, os, re, subprocess, sys, tempfile, threading, time, unicodedata, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
sys.dont_write_bytecode = True

from harness import context, loop, prompts, skills, tools, trajectory, verify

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
    assert names == {"web", "bang_tinh", "pdf", "anh", "nhieu_tep", "chia_doc", "giao_viec", "quy_che", "pb_web_policy", "pb_doi_chieu", "pb_gui", "pb_tep"}
    # Xét duyệt theo quy chế: thêm kỹ năng tính bằng script, cả bài màn hình; tắt được bằng HARNESS_QUY_CHE=0.
    de = "Duyệt hoặc từ chối các đề nghị theo quy chế công tác phí"
    assert p(de, [], screen=True) == ["quy_che"] and p("Đọc quy chế rồi tóm tắt", [], screen=False) == []
    os.environ["HARNESS_QUY_CHE"] = "0"
    try:
        assert p(de, [], screen=True) == []
    finally:
        del os.environ["HARNESS_QUY_CHE"]
    # Hướng làm theo đặc điểm hạ tầng: web + quy định + JSON; thêm chứng từ thì ghép đối chiếu; màn hình + JSON; tệp/thư mục.
    web = "Xử lý trên http://shop.local:8080/erp rồi ghi /app/output/answer.json"
    assert p(web, ["/app/files/nq.pdf"], screen=False) == ["web", "pdf", "quy_che", "pb_web_policy"]
    lai = p(web, ["/app/files/nq.pdf", "/app/files/ct/1.png", "/app/files/ct/2.png"], screen=False)
    assert lai[-2:] == ["pb_web_policy", "pb_doi_chieu"] and "quy_che" in lai
    assert p("Ghi /app/output/answer.json", [], screen=True) == ["quy_che", "pb_gui"]
    assert p("Xem màn hình rồi trả lời", [], screen=True) == []
    assert p("Sắp xếp vào /app/output/da_xep/", ["/app/files/a.txt"], screen=False)[-1] == "pb_tep"
    assert "pb_tep" not in p("Ghi /app/output/data.xlsx", ["/app/files/data.xlsx"], screen=False)
    old = skills.ENABLED_PLAYBOOKS
    skills.ENABLED_PLAYBOOKS = set()
    try:
        assert p(web, ["/app/files/nq.pdf"], screen=False) == ["web", "pdf"]
    finally:
        skills.ENABLED_PLAYBOOKS = old
    txt = "a\n<!-- playbook -->\nX\n<!-- vi_du -->\nV\n<!-- /vi_du -->\n<!-- /playbook -->\nb"
    assert "V" not in skills.strip_block(txt, "vi_du") and "X" in skills.strip_block(txt, "vi_du")
    assert "X" not in skills.strip_block(txt, "playbook") and skills.strip_block(txt, "playbook").split() == ["a", "b"]
    for n in skills.PLAYBOOKS:
        t = (KIT / "harness" / "ky_nang" / f"pb_{n}.md").read_text(encoding="utf-8")
        assert t.startswith("<!-- playbook -->") and t.rstrip().endswith("<!-- /playbook -->") and "FALLBACK:" in t
    print("PASS: pick")


def test_prepare():
    env = Env()
    text = asyncio.run(skills.prepare(env, "Mở http://x.local", DL, screen=False))
    assert "## Phần mềm web" in text and skills._NO_TOOLS not in text
    assert env.uploads == ["/tmp/cong_cu/doc.py", "/tmp/cong_cu/thu_vien.zip", "/tmp/cong_cu/trang.py", "/tmp/cong_cu/gui.py"]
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
    """Nhắc đúng một lần trước lần rút gọn đầu tiên, kể cả bài không có tài liệu; sổ đã có tiến độ thì thôi."""

    def resp(i, name, args, tokens):
        tc = SimpleNamespace(id=str(i), function=SimpleNamespace(name=name, arguments=json.dumps(args)))
        return SimpleNamespace(id="r", choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="", tool_calls=[tc]))],
                               usage=SimpleNamespace(prompt_tokens=tokens, completion_tokens=1, total_tokens=tokens + 1))

    def chay(first, tokens=30000):
        seen, system = [], []
        script = [first, *(resp(i, "shell", {"command": f"echo {i}"}, tokens) for i in range(3)), resp(8, "note", {"text": "TIẾN ĐỘ: xong B"}, tokens), resp(9, "finish", {"summary": "x"}, tokens)]

        async def create(*, messages, **_kw):
            seen.append(sum(prompts.NOTE_REMINDER in str(m["content"]) for m in messages))
            system.append(messages[0]["content"])
            return script.pop(0)

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), model="m",
                                      instruction="Tính", environment=Env(), context=SimpleNamespace(n_input_tokens=0, n_output_tokens=0),
                                      trajectory=trajectory.TrajectoryLogger(Path(tmp), "a", "1")))
        return seen, system

    assert chay(resp(7, "shell", {"command": "ls"}, 30000))[0] == [0, 1, 1, 1, 1, 1]
    assert chay(resp(7, "note", {"text": "Điều 1: trên 5 triệu phải duyệt"}, 30000))[0] == [0, 1, 1, 1, 1, 1]
    assert chay(resp(7, "shell", {"command": "ls"}, 9000), 9000)[0] == [0] * 6
    seen, system = chay(resp(7, "note", {"text": "TIẾN ĐỘ: xong A, còn B"}, 30000))
    assert seen == [0] * 6, seen
    assert "xong A, còn B" in system[1] and "xong A, còn B" not in system[-1] and "- TIẾN ĐỘ: xong B" in system[-1], system[-1][-200:]
    print("PASS: note_reminder")


def test_tien_do():
    """Mục TIẾN ĐỘ mới thay mục cũ và trả lại chỗ trong sổ; quy định đã ghi giữ nguyên."""
    notes = ["Điều 1"]
    for text in ("TIẾN ĐỘ: " + "a" * 4000, "**Tiến độ**: " + "b" * 4000, unicodedata.normalize("NFD", "TIẾN ĐỘ: xong")):
        out = tools._note({"text": text}, notes)[0]
        assert out.startswith("OK") and notes == ["Điều 1", text], out
    assert "thay mục TIẾN ĐỘ cũ" in out
    assert tools._note({"text": "TIẾN ĐỘ: " + "c" * 6000}, notes)[0].startswith("Error") and len(notes) == 2 and notes[1] == text
    print("PASS: tien_do")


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


def _chay(create, models, instruction="Tính", upload_dir=None, handler=None, **kw):
    class E(Env):
        files = {}

        async def upload_file(self, src, dst):
            E.files[dst] = Path(src).read_text(encoding="utf-8")

    if upload_dir:
        E.upload_dir = staticmethod(upload_dir)
    with tempfile.TemporaryDirectory() as tmp:
        traj = trajectory.TrajectoryLogger(Path(tmp), "a", "1")
        asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), model="swift", fallback_models=models,
                                  instruction=instruction, environment=E(handler=handler), context=SimpleNamespace(n_input_tokens=0, n_output_tokens=0), trajectory=traj, **kw))
    return traj, E.files


_SO = itertools.count()


def _tra(name=None, args=None, text="", finish="stop", tokens=1):
    calls = [SimpleNamespace(id=f"c{next(_SO)}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))] if name else None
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
        gon = any("[RUT_GON:" in str(m.get("tool_calls")) for m in last)
        assert gon == want, (long_models, tokens, gon)
    # Model chính nghỉ thì lượt sau tính theo ngưỡng của model làm thay, và ngược lại.
    for giu, want in (("flash", False), ("swift", True)):
        seen = []

        async def create(*, model, messages, **_kw):
            seen.append((model, any("[RUT_GON:" in str(m.get("tool_calls")) for m in messages)))
            if len(seen) == 12:
                return _tra("finish", {"summary": "x"})
            if len(seen) == 1:  # sổ đã có tiến độ nên không hoãn rút gọn
                return _tra("note", {"text": "TIẾN ĐỘ: xong A"})
            return _tra("shell", {"command": f"echo {len(seen)} {'x' * 1200}"}, tokens=30000 if len(seen) == 11 else 1, finish="length" if len(seen) == 11 else "stop")

        _chay(create, ["swift", "flash"], long_models=frozenset({giu}))
        assert seen[10][0] == "swift" and seen[11] == ("flash", want), seen[10:]
    print("PASS: nguong_theo_model")


def _luot(i, name, args, result):
    return [{"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]},
            {"role": "tool", "tool_call_id": f"c{i}", "content": result}]


def _rut(name, args, result, saved=None):
    """Rút gọn một lượt cũ, đứng trước 6 lượt mới; trả về `(tham số, kết quả)` sau khi rút."""
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}, *_luot(0, name, args, result)]
    for i in range(1, 7):
        msgs += _luot(i, "shell", {"command": "true"}, "exit_code: 0\nstdout:\n\nstderr:\n")
    need = context.shell_to_save(msgs)
    context.compact_history(msgs, keep_images=True, saved=saved)
    assert not context.compact_history(msgs, keep_images=True, saved=saved), "rút lần hai phải không đổi gì"
    assert not context.shell_to_save(msgs), "đã rút thì không lưu lại"
    return json.loads(msgs[2]["tool_calls"][0]["function"]["arguments"]), msgs[3]["content"], need


def _kq(body, ma=0):
    return f"exit_code: {ma}\nstdout:\n{body}\nstderr:\n"


def test_rut_ket_qua():
    luu = {"c0": "/tmp/shell_out/1.txt"}
    dong = [f"dòng {i} " + "x" * 20 for i in range(100)]
    args, out, need = _rut("shell", {"command": "ls"}, _kq("\n".join(dong)), luu)
    head, *rest = out.split("\n")
    assert head == "[RUT_GON: shell | exit=0 | 100 dòng | đọc lại: /tmp/shell_out/1.txt]", head
    assert rest == [*dong[:2], "…", *dong[-8:]] and args == {"command": "ls"}, rest
    assert need["c0"].startswith("$ ls\n\nexit_code: 0") and dong[50] in need["c0"]
    # Lệnh lỗi: còn dòng lỗi cuối, kể cả khi các dòng rất dài và hết chỗ cho phần đầu.
    _, out, _ = _rut("shell", {"command": "x"}, _kq("\n".join(["y" * 300] * 30 + ["ValueError: sai cột"]), 1))
    assert "exit=1 | 31 dòng]" in out and out.endswith("ValueError: sai cột") and len(out) < 900 and "đọc lại" not in out, out
    # Một dòng rất dài: còn cả đầu lẫn đuôi. Vài dòng dài: không lặp dòng nào.
    _, out, _ = _rut("shell", {"command": "x"}, _kq("DAU" + "z" * 5000 + "CUOI"))
    assert out.count("\n") == 1 and "\nDAU" in out and out.endswith("CUOI") and 700 < len(out) < 900, out
    _, out, _ = _rut("shell", {"command": "x"}, _kq("\n".join(f"{i}:" + "z" * 400 for i in range(5))))
    assert [out.count(f"\n{i}:") for i in range(5)][-3:] == [1, 1, 1] and max(out.count(f"\n{i}:") for i in range(5)) == 1 and len(out) < 900, out
    # Kết quả ngắn, kết quả công cụ khác để nguyên; kết quả `screen` như cũ.
    ngan = _kq("a" * 700)
    assert _rut("shell", {"command": "x"}, ngan)[1:] == (ngan, {})
    assert _rut("write_file", {"path": "/tmp/a", "content": "b"}, "OK: đã ghi 1 bytes vào /tmp/a")[1].startswith("OK: đã ghi")
    assert _rut("screen", {"actions": []}, "màn hình không đổi")[1] == context.TOOL_PLACEHOLDER
    print("PASS: rut_ket_qua")


def test_rut_tham_so():
    ma = "import json\n" + "\n".join(f"def ham_{i}(x):\n    return x + {i}" for i in range(40))
    args, _, need = _rut("write_file", {"path": "/tmp/x.py", "content": ma}, "OK: đã ghi 9 bytes vào /tmp/x.py")
    assert args["path"] == "/tmp/x.py" and args["content"].startswith("[RUT_GON: 81 dòng | hàm: ham_0, ham_1, ") and args["content"].endswith("ham_7, … | đọc lại: /tmp/x.py]") and not need, args
    assert "đọc lại" not in _rut("write_file", {"path": "/tmp/x.py", "content": ma}, "Error (write_file): hỏng")[0]["content"]
    # Script dài viết thẳng trong lệnh mà in ra rất ít: vẫn phải lưu, vì không còn ở đâu khác.
    lenh = f"python3 - <<'EOF'\n{ma}\nEOF"
    args, out, need = _rut("shell", {"command": lenh, "timeout_sec": 9}, _kq("xong"), {"c0": "/tmp/shell_out/1.txt"})
    assert lenh in need["c0"] and out == _kq("xong") and args["timeout_sec"] == 9, need
    assert args["command"].startswith(lenh[:150] + " [RUT_GON: ") and args["command"].endswith("| đọc lại: /tmp/shell_out/1.txt]"), args
    assert _rut("note", {"text": "g" * 1500}, "OK")[0]["text"] == "[RUT_GON: 1 dòng | đã có trong sổ ghi chú]"
    print("PASS: rut_tham_so")


def test_chan_doan_rut_gon():
    """Model gửi lại đoạn đã rút gọn thì không chạy gì, và được chỉ chỗ đọc lại."""
    env = Env()
    run = lambda name, args: asyncio.run(tools.execute_tool(name, json.dumps(args), env, time.monotonic() + 60))[0]
    truoc = len(env.commands)
    out = run("write_file", {"path": "/tmp/x.py", "content": "[RUT_GON: 81 dòng | hàm: a | đọc lại: /tmp/x.py]"})
    assert out.startswith("Error (write_file)") and "bản gốc ở /tmp/x.py," in out, out
    out = run("shell", {"command": "cat > /tmp/x.py <<'E'\n[RUT_GON: 81 dòng]\nE"})
    assert out.startswith("Error (shell)") and "tệp gốc trên đĩa" in out and len(env.commands) == truoc, out
    print("PASS: chan_doan_rut_gon")


def test_luu_truoc_khi_rut():
    """Bản đầy đủ được lưu trước khi rút; lưu hỏng thì bài vẫn chạy, chỉ không có đường dẫn."""
    for hong in (False, True):
        tep, last, n = {}, [], [0]

        async def create(*, messages, **_kw):
            n[0] += 1
            last[:] = messages
            return _tra("shell", {"command": f"echo {n[0]} {'x' * 1200}"}, tokens=30000) if n[0] < 12 else _tra("finish", {"summary": "x"})

        async def upload_dir(src, dst):
            if hong:
                raise RuntimeError("hỏng")
            tep.update({f"{dst}/{p.name}": p.read_text(encoding="utf-8") for p in Path(src).iterdir()})

        _chay(create, ["swift"], upload_dir=upload_dir)
        gon = [m["tool_calls"][0]["function"]["arguments"] for m in last if "[RUT_GON:" in str(m.get("tool_calls"))]
        assert len(gon) == 5, len(gon)
        for i, a in enumerate(gon, 1):
            assert ("đọc lại" not in a) if hong else (f"đọc lại: /tmp/shell_out/{i}.txt" in a and tep[f"/tmp/shell_out/{i}.txt"].startswith(f"$ echo {i} ")), a
    print("PASS: luu_truoc_khi_rut")


def test_nhan_loi():
    from harness.errors import find_error, signature

    trang = "<!doctype html><html><head><title>x</title><style>" + "a{b:c}" * 900 + "</style><script>" + "if(a<b){}" * 300 + "</script></head><body><h1>Chưa đăng nhập</h1><p>Phiên đăng nhập không hợp lệ.</p></body></html>"
    assert find_error(_kq(trang)) == "Phiên đăng nhập không hợp lệ."
    assert find_error(_kq(trang[:2000])) is None  # bị cắt giữa khối CSS: không lấy nhầm mã làm lỗi
    for out, ma, err, lenh, mong in (
        ('{"error": "Không có thao tác này."}', 0, "", "curl x", "Không có thao tác này."),
        ('Traceback (most recent call last):\n  File "a.py", line 3\nKeyError: \'ma\'', 0, "", "python3 a.py 2>&1", "KeyError: 'ma'"),
        ("", 1, "CHƯA GỬI: biểu mẫu không có ô x. Các ô có: y\nCác biểu mẫu trên trang:\n--form 'a'", "gui.py", "biểu mẫu không có ô x. Các ô có: y"),
        ("=== Máy chủ trả về HTTP 400\n# Lỗi\nSố tiền phải là số nguyên.", 1, "", "gui.py", "HTTP 400 # Lỗi"),
        ("bash: abc: command not found", 127, "", "abc", "bash: abc: command not found"),
        # Kết quả bình thường: bảng trống, xử lý hàng loạt thành công, dữ liệu có từ "lỗi".
        ("# Khuyến mãi\nMã | Tên\n" + "x | y\n" * 80 + "Không có dòng nào.", 0, "", "trang.py", None),
        ('{"ok": true, "message": "Đã lưu"}', 0, "", "curl x", None),
        ("Đã lưu thành công", 0, "", "gui.py", None),
        ("12 lỗi đăng nhập", 0, "", "grep -c lỗi a.log", None),
        # grep, diff: mã 1 là không khớp hoặc có khác biệt; mã 2 hay có thông báo lỗi thì vẫn là lỗi.
        ("", 1, "", "grep x a.txt", None),
        ("< a\n> b", 1, "", "diff a b", None),
        ("", 1, "  % Total    % Received\n100  12  100", "curl x | grep y", None),
        ("", 2, "grep: a.txt: No such file or directory", "grep x a.txt", "grep: a.txt: No such file or directory"),
        ("", 2, "", "grep -Z9 x 2>/dev/null", "mã thoát 2"),
        ("", 1, "python3: can't open file 'a.py'", "python3 a.py | grep x", "python3: can't open file 'a.py'"),
    ):
        assert find_error(f"exit_code: {ma}\nstdout:\n{out}\nstderr:\n{err}", lenh) == mong, (out, find_error(f"exit_code: {ma}\nstdout:\n{out}\nstderr:\n{err}", lenh))
    assert find_error("Error (screen): sai số.\nxem lại") == "Error (screen): sai số." and find_error([{"type": "text", "text": "lỗi"}]) is None
    assert signature("Dòng 12: số tiền 10.5 không hợp lệ") == signature("Dòng 3: số tiền 7 không hợp lệ")
    assert signature("HTTP 404 x") != signature("HTTP 400 x")
    print("PASS: nhan_loi")


def test_cung_loi():
    """Cùng một lỗi 4 trong 6 bước: nhắc theo ba mức, đổi sang v-pro 3 lượt; bài đang trôi chảy thì không đụng tới."""
    def chay(ket_qua, so_luot, compact=False):
        goi, dem = [], itertools.count()

        async def create(**kw):
            i = next(dem)
            goi.append((kw["model"], [m for m in kw["messages"] if m["role"] == "tool"][-1]["content"] if i else ""))
            if i == so_luot:
                return _tra("finish", {"summary": "x"})
            return _tra("shell", {"command": f"goi {i}"}, tokens=30000 if compact else 1)

        def handler(command):
            if m := re.search(r"goi (\d+)", command):
                return SimpleNamespace(return_code=0, stdout=ket_qua(int(m[1])), stderr="")

        _chay(create, ["swift", "flash", "pro"], strong_model="pro", handler=handler)
        return goi

    loi = lambda i: '{"error": "Dòng %d: không có thao tác này."}' % i
    for compact in (False, True):  # rút gọn hội thoại không làm sai số đếm
        goi = chay(loi, 32, compact)
        nhac = {i: c for i, (_, c) in enumerate(goi) if "cùng" in c.lower() and "lỗi" in c and "lần: «" in c}
        assert list(nhac) == [4, 11, 18], list(nhac)  # đúng ba lần rồi thôi
        assert "đã gặp 4 lần" in nhac[4] and "Ngừng sửa" in nhac[4] and "chỉ để tránh lỗi" in nhac[4]
        assert "11 lần" in nhac[11] and "BẮT BUỘC" in nhac[11] and "chỉ để tránh lỗi" in nhac[11]
        assert "18 lần" in nhac[18] and "để nguyên trạng thái" in nhac[18]
        assert [i for i, (m, _) in enumerate(goi) if m == "pro"] == [4, 5, 6, 11, 12, 13, 18, 19, 20], [m for m, _ in goi]
    for kq in (lambda i: '{"ok": true}', lambda i: "Đã lưu thành công", lambda i: loi(i) if i % 2 else "xong"):
        goi = chay(kq, 14)
        assert {m for m, _ in goi} == {"swift"} and not any("lần: «" in c for _, c in goi), goi
    print("PASS: cung_loi")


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


# Ba kiểu gọi API thường gặp: hàm bọc có hộp thoại, fetch viết thẳng, và thư viện kiểu axios đã nén.
WEB_JS = {
    "/app": "<title>Kho</title><div id=app>Đang tải…</div><script src='/a/chinh.js' type=module></script><script>fetch('/kho/toi')</script>",
    "/trong": "<title>Trống</title><div>Đang tải…</div><script>var a = 1 / 2;</script>",
    "/kv": "<title>Kho</title><div>Đang tải…</div><script>$.post('/kho/kv/luu', { ma: m, ghi: g })</script>",
    "/thuong": "<title>Thường</title><p>Có bảng</p><table><tr><td>1</td></tr></table><script src='/a/chinh.js'></script>",
    "/kho/toi": '{"ten": "Lan"}',
    "/a/chinh.js": """// gọi /kho/... và "/kho/chu-thich
import { x } from "./phu.js";
const GOC = "/kho/v2";
async function goi(path, body) { const o = {}; if (body) { o.method = "POST"; o.body = JSON.stringify(body); } return (await fetch(path, o)).json(); }
function ds(path, cot, o) { const p = new URLSearchParams(); p.set("offset", 0); return goi(`${path}?${p}`); }
const xem = (id) => ds("/kho/phieu", [["Số (phiếu", "id"]], {});
const mo = (p) => { const enc = encodeURIComponent(p.id);
  return [hop("Duyệt", [{ name: "soTien", label: "Số tiền", hint: "Đồng, số nguyên" }], "OK", (v) => goi(`/kho/phieu/${enc}/duyet`, v)),
    hop("Từ chối", [{ name: "maLyDo", label: "Mã lý do" }, { name: "ghiChu" }], "OK", async (v) => { await goi(`/kho/phieu/${enc}/tu-choi`, v); }),
    nut(() => goi(`/kho/phieu/${encodeURIComponent(p.id)}/huy`, {})), goi(`/kho/phieu/${p.id}`), goi("/kho/nhap", { khoId: p.kho, dong: p.dong.map((d) => ({ ma: d.ma })) }), goi("/kho/la", v)]; };
fetch(`${GOC}/thu`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tieuDe: 1, noiDung }) });
el.innerHTML = `<img src="/a/anh.png"><a href="#/phieu">x</a>`;""",
    "/a/phu.js": 'const t=r=>n.get("/kho/ton?kho="+r),u=(r,e)=>n.post(`/kho/ton/${r}/sua`,{soLuong:e,lyDo:"x"}),d=r=>n.delete(`/kho/ton/${r}`);export{t as x}',
}


class Web(BaseHTTPRequestHandler):
    log, LOOP = [], False

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.log.append((self.command, self.path))
        u = urlsplit(self.path)
        if u.path in WEB_JS:
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if u.path.startswith("/kho/") else "text/javascript" if u.path.endswith("js") else "text/html; charset=utf-8")
            self.end_headers()
            return self.wfile.write(WEB_JS[u.path].encode())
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


class WebGui(BaseHTTPRequestHandler):
    nhan = []
    TRANG = """<title>Đề nghị</title><p>Trạng thái: %s</p>
<form method=post action='/dn/duyet'><input type=hidden name=ma value='DN-1'><input type=hidden name=csrf value='%d'><input name=tien><textarea name=ghi_chu>
cũ
hai</textarea>
<select name=kho><option value=A>Kho A<option value=B selected>Kho B</select><input type=checkbox name=in value=1 checked><input type=checkbox name=thu value=1><input name=khoa value=x disabled></form>
<form method=post action='/dn/huy'><input type=hidden name=ma value='DN-1'></form>
<table><tr><td><form method=post action='/dn/dong'><input type=hidden name=dong value=1><input name=sl value=5></form></td></tr>
<tr><td><form method=post action='/dn/dong'><input type=hidden name=dong value=2><input name=sl value=7></form></td></tr></table>
<form method=post action='/dn/dong-yc'><button>Đóng
 yêu cầu</button></form><button>Nút ngoài</button><form action='/tim'><button>Tìm</button></form>
<form method=post action='/dn/7/xoa'><input type=submit value=Xóa></form><form method=post action='/dn/8/xoa'><input type=submit value=Xóa></form>
<form method=post action='/dn/nut'><button name=viec value=duyet>Duyệt</button><button name=viec value=bo>Bỏ</button></form>"""

    def log_message(self, *a):
        pass

    def tra(self, ma, kieu, chu, **dau):
        self.send_response(ma)
        self.send_header("Content-Type", kieu)
        for k, v in dau.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(chu.encode())

    def do_GET(self):
        if self.headers.get("Cookie") != "session=abc":
            return self.tra(401, "text/html; charset=utf-8", "Chưa đăng nhập")
        self.tra(200, "text/html; charset=utf-8", self.TRANG % ("Đã duyệt" if any(p == "/dn/duyet" for p, *_ in self.nhan) else "Chờ duyệt", time.monotonic_ns()))

    def do_POST(self):
        than = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.nhan.append((self.path, self.headers["Cookie"], self.headers["Content-Type"], than))
        if self.path == "/dn/huy" and "xac_nhan" not in than:
            self.tra(200, "text/html; charset=utf-8", "<h1>Xác nhận thao tác</h1><form method=post action='/dn/huy'><input type=hidden name=ma value='DN-1'><input type=hidden name=xac_nhan value=1><button>Xác nhận</button></form>")
        elif self.path == "/dn/dong":  # trả thẳng trang danh sách, không phải bước xác nhận
            self.tra(200, "text/html; charset=utf-8", self.TRANG % ("Đã lưu", 1))
        elif self.path == "/api/loi":
            self.tra(400, "application/json", '{"error": "Số tiền phải là số nguyên"}')
        elif self.path.startswith("/api"):
            self.tra(200, "application/json", '{"id": "PN-1"}')
        else:
            self.tra(303, "text/html", "", Location="/dn/DN-1")


def test_gui():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), WebGui)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    goc = f"http://127.0.0.1:{srv.server_port}"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "phien").write_text("session=abc\n", encoding="utf-8")
        (tmp / "nd.txt").write_text("Dòng một\nDòng hai\n", encoding="utf-8")
        for ten in ("trang.py", "gui.py"):
            chu = (CONG_CU / ten).read_text(encoding="utf-8").replace("/tmp/trang", (tmp / "luu").as_posix()).replace('"/app/.session"', repr((tmp / "phien").as_posix()))
            # Ổ đĩa Windows có dạng C:/..., còn trong container đường dẫn luôn bắt đầu bằng "/".
            (tmp / ten).write_text(chu.replace('gt.startswith("@/")', 'gt.startswith("@")'), encoding="utf-8")

        def run(ten, *a):
            r = subprocess.run([sys.executable, str(tmp / ten), *a], capture_output=True, text=True, env=ENV, encoding="utf-8")
            return r.returncode, r.stdout + r.stderr

        trang = goc + "/dn/DN-1"
        assert f"gui.py '{trang}' --form '/dn/duyet'" in run("trang.py", trang)[1]
        xem = run("trang.py", trang)[1]
        assert f"Nút 'Đóng yêu cầu' (không có ô để điền; chỉ bấm khi đề yêu cầu): python3 /tmp/cong_cu/gui.py '{trang}' --form '/dn/dong-yc'\n" in xem, xem
        assert f"--form '/dn/7/xoa' ... còn 1 nút cùng dạng" in xem and "'/dn/8/xoa'" not in xem, xem
        assert "Nút 'Nút ngoài'" not in xem and "Nút 'Tìm'" not in xem and "Biểu mẫu POST /dn/nut [nút: Duyệt / Bỏ]: " in xem, xem
        # Chưa đủ rõ hoặc sai thì không gửi gì lên máy chủ.
        for tham_so, ly_do in (
            ([trang, "tien=5"], "nhiều biểu mẫu, thêm --form"),
            ([trang, "--form", "/dn/xoa"], "không có biểu mẫu nào gửi tới"),
            ([trang, "--form", "/dn/duyet", "so_tien=5"], "không có ô so_tien"),
            ([trang, "--form", "/dn/duyet", "ma=DN-2"], "nhầm trang"),
            ([trang, "--form", "/dn/duyet", "kho=C"], "Các lựa chọn: A, B"),
            ([trang, "--form", "/dn/duyet", "ghi_chu=a\\nb"], "sẽ không xuống dòng"),
            ([trang, "--form", "/dn/dong", "sl=9"], "nêu thêm ô ẩn"),
            ([trang, "--form", "/dn/dong-yc", "action=close"], "không có ô nào, chỉ cần bấm"),
            ([trang, "--form", "/dn/nut"], "'viec=duyet'; 'viec=bo'"),
            ([goc + "/dn/DN-1", "tien"], "không hiểu tham số"),
            (["--api", goc + "/api/x", "ds:=[1"], "không phải JSON"),
            (["--api", "--urlencoded", goc + "/api/x", "ds:=[1]"], "chỉ gửi được chữ"),
            ([trang, "--urlencoded", "--form", "/dn/duyet"], "chỉ đi cùng --api"),
            (["--api", goc + "/api/tickets"], "muốn ĐỌC địa chỉ API thì dùng"),
        ):
            ma, ra = run("gui.py", *tham_so)
            assert ma == 1 and ra.startswith("CHƯA GỬI") and ly_do in ra, (tham_so, ra)
        assert WebGui.nhan == []
        # Ô không nêu giữ giá trị trên trang; ô bị khóa và ô chưa tích thì trình duyệt không gửi.
        lenh = ["gui.py", trang, "--form", "/dn/duyet", "tien=1500000", f"ghi_chu=@{(tmp / 'nd.txt').as_posix()}"]
        ma, ra = run(*lenh)
        path, cookie, kieu, than = WebGui.nhan.pop()
        o = parse_qs(than, keep_blank_values=True)
        assert ma == 0 and (path, cookie) == ("/dn/duyet", "session=abc") and "urlencoded" in kieu and o.pop("csrf"), ra
        assert o == {"ma": ["DN-1"], "tien": ["1500000"], "ghi_chu": ["Dòng một\r\nDòng hai"], "kho": ["B"], "in": ["1"]}, o
        WebGui.nhan.append(("/dn/duyet",))
        assert run(*lenh)[1].startswith("CHƯA GỬI: đã gửi y hệt") and len(WebGui.nhan) == 1
        ma, ra = run(*lenh, "--ep")
        assert ma == 0 and "Trạng thái: Đã duyệt" not in ra.split("trước khi gửi")[0] and len(WebGui.nhan) == 2, ra
        assert run("gui.py", trang, "--form", "/dn/dong", "dong=2", "sl=9")[0] == 0 and WebGui.nhan[-1][3] == "dong=2&sl=9"
        assert run("gui.py", trang, "--form", "/dn/nut", "viec=bo")[0] == 0 and WebGui.nhan[-1][3] == "viec=bo"
        # Trang hỏi xác nhận: nói rõ là chưa xong, chỉ gửi bước hai khi được gọi, và không dùng lại trang cũ.
        huy = ["gui.py", trang, "--form", "/dn/huy"]
        for _ in range(2):  # chưa xác nhận thì làm lại bước một không bị coi là gửi trùng
            ma, ra = run(*huy)
            assert ma == 0 and "CHƯA XONG" in ra and "Mở lại trang" not in ra and WebGui.nhan[-1][3] == "ma=DN-1", ra
        n = len(WebGui.nhan)
        ma, ra = run("gui.py", "--tiep")
        assert ma == 0 and "CHƯA XONG" not in ra and WebGui.nhan[-1][3] == "ma=DN-1&xac_nhan=1" and len(WebGui.nhan) == n + 1, ra
        assert "không có trang nào đang chờ" in run("gui.py", "--tiep")[1]
        run(*huy)
        ma, ra = run("gui.py", trang, "--form", "/dn/dong", "dong=1", "sl=8")
        assert ma == 0 and "CHƯA XONG" not in ra and "còn biểu mẫu" in ra, ra
        assert "nhiều biểu mẫu" in run("gui.py", "--tiep", "sl=http://x")[1]  # trang chờ là trang mới nhận, không phải bước hủy cũ
        assert run("gui.py", trang, "--form", "/dn/dong-yc")[0] == 0 and WebGui.nhan[-1][::3] == ("/dn/dong-yc", "")
        # Giữ nguyên nội dung đang có của ô nhiều dòng khi không nêu.
        assert run("gui.py", trang, "--form", "/dn/duyet", "tien=2")[0] == 0 and parse_qs(WebGui.nhan[-1][3])["ghi_chu"] == ["cũ\r\nhai"]
        ma, ra = run("gui.py", "--api", goc + "/api/nhap", "note=Đủ http://x/y", 'lines:=[{"sku": "A", "quantity": "3"}]')
        assert ma == 0 and "PN-1" in ra and WebGui.nhan[-1][1:3] == ("session=abc", "application/json"), ra
        assert json.loads(WebGui.nhan[-1][3]) == {"note": "Đủ http://x/y", "lines": [{"sku": "A", "quantity": "3"}]}
        # API nhận kiểu biểu mẫu: vẫn có cookie và vẫn chặn gửi trùng.
        kv = ["gui.py", "--api", "--urlencoded", goc + "/api/kv", "ghi=Đủ & đúng", "ma=A", "ma=B"]
        ma, ra = run(*kv)
        assert ma == 0 and "PN-1" in ra and WebGui.nhan[-1][1:3] == ("session=abc", "application/x-www-form-urlencoded"), ra
        assert parse_qs(WebGui.nhan[-1][3]) == {"ghi": ["Đủ & đúng"], "ma": ["A", "B"]}
        n = len(WebGui.nhan)
        assert run(*kv)[1].startswith("CHƯA GỬI: đã gửi y hệt") and len(WebGui.nhan) == n
        for _ in range(2):  # máy chủ từ chối thì được sửa rồi gửi lại, không bị coi là gửi trùng
            ma, ra = run("gui.py", "--api", goc + "/api/loi", "tien=1.5")
            assert ma == 1 and "HTTP 400" in ra and "Số tiền phải là số nguyên" in ra, ra
        srv.shutdown()
        srv.server_close()
        ma, ra = run("gui.py", "--api", goc + "/api/nhap", "note=khác")
        assert ma == 1 and "KHÔNG RÕ" in ra, ra
    print("PASS: gui")


def test_so_anh():
    from harness.tools import KEEP_FILE_IMAGES
    chu = (CONG_CU.parent / "ky_nang" / "anh.md").read_text(encoding="utf-8")
    assert f"chỉ giữ {KEEP_FILE_IMAGES} ảnh gần nhất" in chu
    print("PASS: so_anh")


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
        # Trang dựng bằng JavaScript: chỉ ra địa chỉ API và các trường; trang thường thì không in thêm gì.
        goc = url[:-3]
        app = run(goc + "/app").stdout
        doc = next(d for d in app.splitlines() if d.startswith("Đọc (GET): "))[11:].split("  ")
        assert sorted(doc) == ["/kho/phieu", "/kho/phieu/{id}", "/kho/toi", "/kho/ton?kho="], app
        for dong in ("POST /kho/phieu/{id}/duyet: soTien (Số tiền; Đồng, số nguyên)", "POST /kho/phieu/{id}/tu-choi: maLyDo (Mã lý do), ghiChu", "POST /kho/phieu/{id}/huy",
                     "POST /kho/nhap: khoId, dong", "POST /kho/la: chưa rõ trường", "PUT /kho/v2/thu: tieuDe, noiDung", "POST /kho/ton/{r}/sua: soLuong, lyDo", "DELETE /kho/ton/{r}"):
            assert dong in app.splitlines(), (dong, app)
        assert "chu-thich" not in app and "anh.png" not in app and "offset" in app and "gui.py --api '" in app and "curl" not in app, app
        kv = run(goc + "/kv").stdout
        assert f"gui.py --api --urlencoded '{goc}/...'" in kv and "curl" not in kv, kv
        assert '{"ten": "Lan"}' in run(goc + "/kho/toi").stdout
        assert "không tìm thấy địa chỉ API" in run(goc + "/trong").stdout and "JavaScript" not in run(goc + "/thuong").stdout + one.stdout
    assert {m for m, _ in Web.log} == {"GET"}
    srv.shutdown()
    print("PASS: trang")


if __name__ == "__main__":
    for t in (test_pick, test_prepare, test_redirect, test_protected, test_note_reminder, test_tien_do, test_cut, test_nguong_theo_model, test_rut_ket_qua, test_rut_tham_so, test_chan_doan_rut_gon, test_luu_truoc_khi_rut, test_nhan_loi, test_cung_loi, test_doc, test_so_anh, test_trang, test_gui):
        t()
