"""Unit tests for the HTTP desktop screen tool, gui_bypass, and loop wiring."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import shlex
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kit"))

from harness import llm, loop, prompts, tools, trajectory
from harness.screen import SCREEN_TOOL, ScreenState, run_screen, screen_tool

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
DEADLINE = 10**12


class FakeEnv:
    def __init__(self, handler=None) -> None:
        self.commands: list[str] = []
        self.uploads: list[str] = []
        self.handler = handler

    async def exec(self, command: str, timeout_sec: int = 60):
        self.commands.append(command)
        if "__VERIFY_EOF__" in command:
            return SimpleNamespace(return_code=0, stdout='{"files": {}, "sheets": {}}', stderr="")
        if self.handler is not None:
            return self.handler(command, timeout_sec)
        if "__HEALTH__" in command:
            return SimpleNamespace(return_code=0, stdout="__HEALTH__\tOK\n", stderr="")
        return SimpleNamespace(return_code=0, stdout="", stderr="")

    async def upload_file(self, _src: Path, target_path: str) -> None:
        self.uploads.append(target_path)

    async def download_file(self, _remote: str, local_path: Path) -> None:
        Path(local_path).write_bytes(PNG_BYTES)


def _resp(calls: list[tuple[str, str, str]]):
    tcs = [SimpleNamespace(id=tid, function=SimpleNamespace(name=n, arguments=a)) for tid, n, a in calls]
    return SimpleNamespace(
        id="r1",
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="", tool_calls=tcs))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )


def test_nut_phai_khai():
    from harness.screen import _parse_batch_output

    st = ScreenState(http=True, checked=True, signature="a", marks={7: (50, 60)}, boxes={7: (30, 50, 40, 20)})
    env = FakeEnv()
    bam = {"actions": [{"type": "click", "mark": 7}]}
    script = lambda: shlex.split(env.commands[-1])[2]
    asyncio.run(run_screen(bam, env, DEADLINE, st))
    assert "chua_khai_nut 1 40x20+30+50 40x2+30+43" in script()
    act = {"type": "click", "x": 50, "y": 60}
    lines, _ = _parse_batch_output("__SCR__\t1\tERR\t1\t__NUT__\n", [act], st)
    assert "CHƯA bấm" in lines[0]
    # Đã nhắc rồi, hoặc đã khai `commit`, thì cho bấm.
    for them in ({}, {"commit": {"item": "A", "button": "Đóng", "fields": []}}):
        st.marks, st.boxes, st.signature = {7: (50, 60)}, {7: (30, 50, 40, 20)}, "a"
        if them:
            st.da_nhac_nut.clear()
        asyncio.run(run_screen({**bam, **them}, env, DEADLINE, st))
        assert "chua_khai_nut 1 " not in script()


def test_cuon_la_doc_tron():
    from harness import screen, screen_doc

    lan: list[list[int]] = []

    async def doc_gia(marks, env, deadline, state, **kw):
        lan.append(marks)
        return "Đã đọc"

    async def chay_gia(args, env, deadline, state, vision=None):
        return [{"type": "text", "text": "ok"}, {"type": "image_url", "image_url": {"url": ""}}], False

    cu = screen_doc.doc, screen._run_screen
    screen_doc.doc, screen._run_screen = doc_gia, chay_gia
    try:
        st = ScreenState(http=True, checked=True, signature="a")
        cuon = {"actions": [{"type": "scroll", "amount": 5}]}
        goi = lambda a: asyncio.run(run_screen(a, FakeEnv(), DEADLINE, st, {"client": None}))[0][0]["text"]
        assert goi(cuon).startswith("Đã đọc") and lan == [[]]
        st.signature = "b"
        assert goi(cuon).startswith("ok") and len(lan) == 1  # vẫn đang cuộn trang đó
        goi({"actions": [{"type": "click", "mark": 1}]})
        st.signature = "a"
        goi(cuon)
        assert len(lan) == 1  # quay lại đúng trang đã đọc
        goi({"actions": [{"type": "click", "mark": 1}]})
        st.signature = "c"
        goi({"actions": [{"type": "scroll", "amount": -5}]})
        assert len(lan) == 1  # cuộn lên không phải để đọc
        goi(cuon)
        assert len(lan) == 2
    finally:
        screen_doc.doc, screen._run_screen = cu


def test_json_enums():
    from harness import verify

    task = 'Ghi `/app/output/answer.json`:\n{"kh": {"KH-...": {"ket_qua": "CO" | "KHONG", "ma": null | "A" | "B", "dia_chi": "..." | null, "han": "YYYY-MM-DD" | null}}}'
    enums = verify.json_enums(task)
    assert enums == {"ket_qua": ["CO", "KHONG"], "ma": [None, "A", "B"]}, enums
    # Chạy đúng script kiểm tra trong container, chỉ thay thư mục đầu ra.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp).as_posix()
        script = verify._CONTAINER_SCRIPT.replace("/app/output", out)
        for ma, bad in (("KHONG", 1), (None, 0), ("A", 0)):
            (Path(tmp) / "answer.json").write_text(json.dumps({"kh": {"KH-1": {"ket_qua": "CO", "ma": ma, "dia_chi": "x"}}}), encoding="utf-8")
            req = {"mode": "check", "files": {}, "protected": [], "expected": [os.path.join(out, "answer.json")], "enums": enums}
            res = subprocess.run([sys.executable, "-c", script, json.dumps(req)], capture_output=True, text=True)
            assert res.returncode == 0, res.stderr
            assert len(json.loads(res.stdout)["bad_enum"]) == bad
    print("PASS: json_enums")


def test_height_and_schema() -> None:
    assert ScreenState().height == 800 and ScreenState(http=True).height == 720
    assert SCREEN_TOOL == screen_tool(False)
    schema = json.dumps(screen_tool(True), ensure_ascii=False).lower()
    assert "0..1000" in schema and "0..719" not in schema and "x11" not in schema and "xdotool" not in schema

    env = FakeEnv()
    out, done = asyncio.run(run_screen({"actions": [{"type": "click", "x": 10, "y": 1001}]}, env, DEADLINE, ScreenState(http=True)))
    assert not done and out == "Error (screen): hành động 1 (click) cần x và y là số nguyên theo thang 0..1000." and not env.commands

    x11 = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__SCR__\t1\tCHANGED\t10x10+1+721\n", stderr=""))
    out_x11, _ = asyncio.run(run_screen({"actions": [{"type": "click", "x": 10, "y": 720}]}, x11, DEADLINE, ScreenState(checked=True)))
    assert isinstance(out_x11, list) and "màn hình đổi ở vùng (0,900)" in out_x11[0]["text"]

    fb = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__MARK_FAIL__\n", stderr=""))
    out_fb, _ = asyncio.run(run_screen({"actions": []}, fb, DEADLINE, ScreenState(checked=True, http=True)))
    assert isinstance(out_fb, list) and out_fb[0]["text"] == "Ảnh chụp màn hình."
    print("PASS: height_and_schema")


def test_http_actions_json_keys_and_quoting() -> None:
    def handler(cmd: str, _t: int):
        if "__HEALTH__" in cmd:
            return SimpleNamespace(return_code=0, stdout="__HEALTH__\tOK\n", stderr="")
        if "run_actions()" not in cmd:
            return SimpleNamespace(return_code=0, stdout="__MARK__\t5 100 200 40 20\n", stderr="")
        return SimpleNamespace(return_code=0, stdout="".join(f"__SCR__\t{i}\tCHANGED\t10x50+1+701\n" for i in range(1, 9)), stderr="")

    env, state = FakeEnv(handler), ScreenState(http=True)
    asyncio.run(run_screen({"actions": []}, env, DEADLINE, state))
    assert state.marks == {5: (120, 210)}

    batch = [
        {"type": "click", "x": 10, "y": 90},
        {"type": "right_click", "x": 30, "y": 100},
        {"type": "double_click", "x": 50, "y": 60},
        {"type": "type", "mark": 5, "text": "a 'b' $c À\ndòng 2"},
        {"type": "type", "text": "thêm"},
        {"type": "key", "keys": "ctrl+plus PageDown return Escape Prior page_up Next page_down + ctrl++"},
        {"type": "scroll", "amount": -25},
        {"type": "wait", "seconds": 1},
    ]
    out, done = asyncio.run(run_screen({"actions": batch}, env, DEADLINE, state))
    assert not done and isinstance(out, list) and "(0,972)-(7,999)" in out[0]["text"]
    script = shlex.split(env.commands[-1])[2]
    assert "xdotool" not in script and "/app/.gui_token" in script and "-m 10" in script
    assert "settle_and_diff" not in script.split("post_http() {\n", 1)[1].split("\n}", 1)[0]

    lines = [ln.strip() for ln in script.split("run_actions() {\n", 1)[1].split("\n}", 1)[0].splitlines()[1:]]
    assert lines.pop(0).startswith("khong_la_nut 4 ")  # gõ theo số thì phải chắc chỗ đó không phải nút
    assert len(lines) == 8
    sent = [[json.loads(a) for a in shlex.split(ln.split("; ", 1)[1].removesuffix(" || return 1"))[2:]] for ln in lines[:7]]
    assert [ln.split(";", 1)[0] for ln in lines[:7]] == ["CUR='13 65'", "CUR='38 72'", "CUR='64 43'", "CUR='120 210'", "CUR=''", "CUR=''", "CUR='1250 360'"]
    assert sent[0] == [{"type": "click", "x": 13, "y": 65}]
    assert sent[1] == [{"type": "click", "x": 38, "y": 72, "button": "right"}]
    assert sent[2] == [{"type": "double_click", "x": 64, "y": 43}]
    assert sent[3] == [{"type": "click", "x": 120, "y": 210}, {"type": "key", "keys": ["ctrl", "a"]}, {"type": "key", "keys": ["backspace"]}, {"type": "type", "text": "a 'b' $c À\ndòng 2"}]
    assert sent[4] == [{"type": "type", "text": "thêm"}]
    assert sent[5] == [{"type": "key", "keys": k} for k in (["ctrl", "+"], ["pagedown"], ["enter"], ["esc"], ["pageup"], ["pageup"], ["pagedown"], ["pagedown"], ["+"], ["ctrl", "+"])]
    assert all(k for item in sent[5] for k in item["keys"])
    assert sent[6] == [{"type": "scroll", "x": 1250, "y": 360, "dy": -10}]
    assert lines[7] == "wait_and_diff 8 1 || return 1"
    print("PASS: http_actions_json_keys_and_quoting")


def test_http_health_and_errors() -> None:
    for stdout, rc, stderr, expected in (
        ("__HEALTH__\tTOKEN\n", 0, "", "Error (screen): không đọc được /app/.gui_token."),
        ("__HEALTH__\tDISPLAY\tcurl: (7) Failed\n", 0, "", "Error (screen): không chụp được màn hình qua gui.local (curl: (7) Failed)."),
        ("", 1, "conn refused", "Error (screen): không chụp được màn hình qua gui.local (conn refused)."),
    ):
        st, env = ScreenState(http=True), FakeEnv(lambda _c, _t, o=stdout, r=rc, e=stderr: SimpleNamespace(return_code=r, stdout=o, stderr=e))
        assert asyncio.run(run_screen({"actions": []}, env, DEADLINE, st))[0] == expected and not st.checked
        hs = shlex.split(env.commands[0])[2]
        assert "xdotool" not in hs and "Xvfb" not in hs and "-m 10" in hs

    e_err = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__SCR__\t1\tERR\t1\tunknown key Prior\n", stderr=""))
    out_err, _ = asyncio.run(run_screen({"actions": [{"type": "key", "keys": "Prior"}]}, e_err, DEADLINE, ScreenState(checked=True, http=True)))
    assert isinstance(out_err, list) and "1. key pageup: LỖI (exit 1) unknown key Prior" in out_err[0]["text"]
    typed = {"type": "type", "x": 19, "y": 742, "text": "abc"}
    for bbox, warned in (("1036x450+9+96", True), ("150x20+20+525", False)):
        e = FakeEnv(lambda _c, _t, b=bbox: SimpleNamespace(return_code=0, stdout=f"__SCR__\t1\tCHANGED\t{b}\n", stderr=""))
        out, _ = asyncio.run(run_screen({"actions": [typed]}, e, DEADLINE, ScreenState(checked=True, http=True)))
        assert ("khung của nhãn" in out[0]["text"]) == warned
    # Nhãn "Đến" (59) nằm sát ô nhập (60), rồi tới nhãn "Tiêu đề" (61) và ô của nó (62); 70 là nút đứng riêng.
    form = "".join(f"__MARK__\t{b}\n" for b in ("59 8 525 31 19", "60 40 525 183 19", "61 223 525 56 19", "62 280 525 183 19", "70 1014 525 37 19"))
    e, st = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout=form + "__SCR__\t1\tCHANGED\t9x9+9+9\n", stderr="")), ScreenState(checked=True, http=True)
    asyncio.run(run_screen({"actions": []}, e, DEADLINE, st))
    for mark, target in ((59, "131 534"), (60, "131 534"), (61, "371 534"), (70, "1032 534")):
        out, _ = asyncio.run(run_screen({"actions": [{"type": "type", "mark": mark, "text": "abc"}]}, e, DEADLINE, st))
        assert f"CUR='{target}'" in shlex.split(e.commands[-1])[2], mark
        assert ("là nhãn" in out[0]["text"]) == (mark in (59, 61))
    # Ô nhập hẹp có nhãn riêng, đứng cạnh ô rộng: gõ đúng ô được chọn.
    narrow = {1: (10, 100, 40, 20), 2: (55, 100, 60, 20), 3: (120, 100, 200, 20)}
    from harness import screen

    assert screen._input_beside(narrow, 2) is None
    # Không phải trình duyệt (LibreOffice...): mép trên và mép phải bấm bình thường.
    for flag, refused in (("1", True), ("0", False)):
        st = ScreenState(checked=True, http=True)
        e = FakeEnv(lambda _c, _t, f=flag: SimpleNamespace(return_code=0, stdout=f"__SCREEN__\t{f}\tabc123\n__SCR__\t1\tCHANGED\t9x9+9+9\n", stderr=""))
        asyncio.run(run_screen({"actions": []}, e, DEADLINE, st))
        assert st.signature == "abc123"
        for x, y in ((200, 12), (992, 300)):
            out, _ = asyncio.run(run_screen({"actions": [{"type": "click", "x": x, "y": y}]}, e, DEADLINE, st))
            assert isinstance(out, str) == refused, (flag, x, y)
    print("PASS: http_health_and_errors")


def test_missing_type_and_close_keys() -> None:
    def run(item):
        env = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__SCR__\t1\tUNCHANGED\n", stderr=""))
        out, _ = asyncio.run(run_screen({"actions": [item]}, env, DEADLINE, ScreenState(checked=True, http=True)))
        return out, env

    assert "1. key esc" in run({"keys": "esc"})[0][0]["text"]
    assert "1. type" in run({"text": "abc"})[0][0]["text"]
    assert "1. click (300,200)" in run({"x": 300, "y": 200})[0][0]["text"]
    out, env = run({"type": "click", "x": 256, "y": 20})
    assert out.startswith("Error (screen): không bấm thanh tab") and not env.commands
    out, env = run({"seconds": 1})
    assert out.startswith("Error (screen): hành động 1") and not env.commands
    for keys in ("ctrl+w", "Ctrl+F4", "alt+F4", "ctrl+1 ctrl+w"):
        out, env = run({"type": "key", "keys": keys})
        assert out.startswith("Error (screen): không đóng tab") and not env.commands, keys
    out, env = run({"type": "click", "x": 995, "y": 945})
    assert out.startswith("Error (screen): không bấm thanh cuộn") and not env.commands
    # Thang 0..1000: góc và giữa ảnh ra đúng pixel; `actions` là chuỗi hoặc thiếu khóa "y" vẫn hiểu được.
    from harness import screen

    assert [screen._to_px(v, 1280) for v in (0, 500, 1000)] == [0, 640, 1279] and screen._from_px(640, 360, 720) == "(500,500)"
    for raw in ('[{"type": "click", "x": 500, "y": 800}]', '[{"type": "click", "x": 500, 800}]'):
        env = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__SCR__\t1\tUNCHANGED\n", stderr=""))
        out, _ = asyncio.run(run_screen({"actions": raw}, env, DEADLINE, ScreenState(checked=True, http=True)))
        assert "1. click (500,800)" in out[0]["text"] and "CUR='640 576'" in shlex.split(env.commands[-1])[2]
    out, _ = asyncio.run(run_screen({"actions": "bấm nút"}, env, DEADLINE, ScreenState(checked=True, http=True)))
    assert out.startswith("Error (screen): `actions` phải là mảng")
    print("PASS: missing_type_and_close_keys")


def test_hedged_request() -> None:
    async def scenario(plan):
        sent, cancelled = [], []

        async def send():
            n = len(sent)
            sent.append(n)
            delay, result = plan[n]
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                cancelled.append(n)
                raise
            if isinstance(result, Exception):
                raise result
            return result

        try:
            return await llm._hedged(send, 0.05), len(sent), cancelled
        except ValueError as exc:
            return str(exc), len(sent), cancelled

    assert asyncio.run(scenario([(0, "a")])) == ("a", 1, [])
    assert asyncio.run(scenario([(0, ValueError("e"))])) == ("e", 1, [])
    assert asyncio.run(scenario([(30, "a"), (0, "b")])) == ("b", 2, [0])
    assert asyncio.run(scenario([(30, "a"), (30, "b"), (0, "c")])) == ("c", 3, [0, 1])
    assert asyncio.run(scenario([(0.08, "a"), (0, ValueError("e"))])) == ("a", 2, [])
    assert asyncio.run(scenario([(0.06, ValueError("e")), (0, ValueError("e"))])) == ("e", 2, [])
    print("PASS: hedged_request")


def test_gui_bypass() -> None:
    for pos in ("curl http://gui.local:8000/v1/screenshot", "http://erp.local:8080", "mail.local", "cat /app/.gui_token", "http://GUI.LOCAL:8000"):
        assert tools.gui_bypass(pos), pos
    for neg in ("ls /usr/local/bin", "cat ~/.local/share/x", "ls /root/.local", "http://localhost:8000", "foo.localhost", "python3 local.py"):
        assert not tools.gui_bypass(neg), neg

    env = FakeEnv()
    r1, _ = asyncio.run(tools.execute_tool("shell", '{"command": "curl http://gui.local:8000"}', env, DEADLINE, screen_state=ScreenState(http=True)))
    r2, _ = asyncio.run(tools.execute_tool("write_file", json.dumps({"path": "/tmp/a.py", "content": "open('/app/.gui_token')"}), env, DEADLINE, screen_state=ScreenState(http=True)))
    assert r1 == "Error (shell): bài này chỉ được làm qua màn hình. Dùng công cụ `screen` để xem và thao tác, không gọi địa chỉ .local hay token bằng lệnh."
    assert r2 == "Error (write_file): bài này chỉ được làm qua màn hình. Dùng công cụ `screen` để xem và thao tác, không gọi địa chỉ .local hay token bằng lệnh."
    assert env.commands == [] and env.uploads == []

    r3, _ = asyncio.run(tools.execute_tool("shell", '{"command": "ls /usr/local/bin ~/.local"}', env, DEADLINE, screen_state=ScreenState(http=True)))
    r4, _ = asyncio.run(tools.execute_tool("shell", '{"command": "curl http://gui.local:8000"}', env, DEADLINE, screen_state=ScreenState(http=False)))
    assert not r3.startswith("Error (shell): bài này") and not r4.startswith("Error (shell): bài này") and len(env.commands) == 2
    print("PASS: gui_bypass")


def test_loop_http() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        calls: list[tuple[str, list[dict]]] = []

        class FakeClient:
            def __init__(self, script):
                self.script, self.models = list(script), []
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            async def create(self, *, messages, tools, model, **_kw):
                self.models.append(model)
                calls.append((messages[0]["content"], tools))
                return self.script.pop(0)

        ctx = SimpleNamespace(n_input_tokens=0, n_output_tokens=0)
        for idx, instr in enumerate(("Mở http://gui.local:8000", "Token ở .gui_token", "DISPLAY=:99 và http://gui.local:8000")):
            calls.clear()
            env, tl = FakeEnv(), trajectory.TrajectoryLogger(Path(tmp) / f"h{idx}", "vnpt-agent", "0.1.0")
            c = FakeClient([_resp([("1", "shell", '{"command": "curl http://gui.local:8000"}')]), _resp([("2", "finish", '{"summary": "done"}')]), _resp([("3", "finish", '{"summary": "done"}')])])
            asyncio.run(loop.run_loop(client=c, model="m", screen_model="f", instruction=instr, environment=env, context=ctx, trajectory=tl))
            scr = [t for t in calls[0][1] if t["function"]["name"] == "screen"]
            assert set(c.models) == {"f"} and calls[0][0] == prompts.SYSTEM_PROMPT + prompts.SCREEN_HTTP_PROMPT
            assert len(scr) == 1 and "1280x720" in scr[0]["function"]["description"] and "xdotool" not in json.dumps(scr[0]).lower()
            assert tl.steps[0]["tool_results"][0]["output"].startswith("Error (shell): bài này chỉ được làm qua màn hình")
            assert tl.steps[1]["tool_results"][0]["output"].startswith(prompts.SCREEN_FINISH_CHECK)
            assert tl.steps[2]["tool_results"][0]["output"] == "Đã kết thúc: done"
            assert not any("curl http://gui.local" in cmd for cmd in env.commands)
        def shot(tid, item):
            return _resp([(tid, "screen", json.dumps({"actions": [item]}))])

        click, back = {"type": "click", "x": 100, "y": 200}, {"type": "key", "keys": "alt+left"}
        c = FakeClient([shot("1", click), shot("2", back), shot("3", click), shot("4", back), shot("5", {"type": "key", "keys": "esc"}), _resp([]), _resp([])])
        tl = trajectory.TrajectoryLogger(Path(tmp) / "ab", "vnpt-agent", "0.1.0")
        asyncio.run(loop.run_loop(client=c, model="m", screen_model="f", instruction="http://gui.local:8000", environment=FakeEnv(), context=ctx, trajectory=tl))
        assert [loop.LOOP_MSG in s["tool_results"][0]["output"] for s in tl.steps[:5]] == [False, False, False, True, False]

        # Chu kỳ ba bước cũng là lặp; cuộn nhiều lần liên tiếp thì không.
        abc = [("c", click), ("s", {"type": "scroll", "amount": 10}), ("b", back)]
        assert loop._is_cycle(abc * 2) and not loop._is_cycle(abc + abc[:2]) and not loop._is_cycle([abc[1]] * 8)
        assert loop._is_cycle([("x", 0), *abc, *abc]) and not loop._is_cycle([*abc, *abc, ("x", 0)])

        # Lật trang: lệnh lặp lại nhưng mỗi lần ra màn hình khác thì không phải là lặp.
        nxt, down = ("click", 1), ("scroll", 10)
        assert not loop._is_cycle([(nxt, "p1"), (down, "p1b"), (nxt, "p2"), (down, "p2b")])
        assert loop._is_cycle([(nxt, "p1"), (down, "p1b")] * 2)

        # Bị từ chối y hệt lần trước: nhắc và đổi model cho lượt sau; hết lặp thì về model cũ.
        bad = {"type": "click", "x": 995, "y": 945}
        c = FakeClient([shot("1", bad), shot("2", bad), shot("3", click), _resp([]), _resp([])])
        tl = trajectory.TrajectoryLogger(Path(tmp) / "stuck", "vnpt-agent", "0.1.0")
        asyncio.run(loop.run_loop(client=c, model="m", screen_model="f", instruction="http://gui.local:8000", environment=FakeEnv(), context=ctx, trajectory=tl))
        assert c.models == ["f", "f", "m", "f", "f"]
        # Quá giờ nhắc mà chưa có tệp kết quả: khóa công cụ khác tới khi tệp xuất hiện, rồi mở lại.
        seen, state = [], {"written": False}

        class ToolsClient(FakeClient):
            async def create(self, *, tools, **kw):
                seen.append({t["function"]["name"] for t in tools})
                return await super().create(tools=tools, **kw)

        def respond(cmd, _t):
            if "answer.json" in cmd and "MISSING" not in cmd:
                state["written"] = True
            out = "MISSING\t/app/output/answer.json\n" if "MISSING" in cmd and not state["written"] else ""
            return SimpleNamespace(return_code=0, stdout=out, stderr="")

        save = _resp([("2", "shell", json.dumps({"command": "echo 1 > /app/output/answer.json"}))])
        c = ToolsClient([shot("1", click), save, shot("3", click), _resp([("4", "finish", '{"summary": "x"}')])])
        tl, old = trajectory.TrajectoryLogger(Path(tmp) / "late", "vnpt-agent", "0.1.0"), loop.WRAP_UP_AT_SEC
        loop.WRAP_UP_AT_SEC = 0.0
        try:
            asyncio.run(loop.run_loop(client=c, model="m", screen_model="f", instruction="http://gui.local:8000 ghi `/app/output/answer.json`", environment=FakeEnv(respond), context=ctx, trajectory=tl))
        finally:
            loop.WRAP_UP_AT_SEC = old
        assert ["screen" in s for s in seen] == [False, False, True, True], seen
        assert "tạm khóa" in tl.steps[0]["tool_results"][0]["output"]
    print("PASS: loop_http")


if __name__ == "__main__":
    test_json_enums()
    test_height_and_schema()
    test_http_actions_json_keys_and_quoting()
    test_http_health_and_errors()
    test_missing_type_and_close_keys()
    test_hedged_request()
    test_gui_bypass()
    test_loop_http()
