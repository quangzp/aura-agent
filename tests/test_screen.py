"""Unit tests for the X11 screen tool, loop wiring, and trajectory Windows retries."""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kit"))

from harness import loop, prompts, tools, trajectory
from harness.screen import SCREEN_TOOL, ScreenState, run_screen

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
DEADLINE = 10**12


class FakeEnv:
    def __init__(self, handler=None, files: dict[str, bytes | None] | None = None) -> None:
        self.commands: list[str] = []
        self.downloads: list[str] = []
        self.handler = handler
        self.files = files or {}

    async def exec(self, command: str, timeout_sec: int = 60):
        self.commands.append(command)
        if "__VERIFY_EOF__" in command:
            return SimpleNamespace(return_code=0, stdout='{"files": {}, "sheets": {}}', stderr="")
        if self.handler is not None:
            return self.handler(command, timeout_sec)
        if "xdotool getmouselocation" in command:
            return SimpleNamespace(return_code=0, stdout="__HEALTH__\tOK\n", stderr="")
        return SimpleNamespace(return_code=0, stdout="", stderr="")

    async def download_file(self, remote_path: str, local_path: Path) -> None:
        assert remote_path in ("/tmp/.screen/marked.png", "/tmp/.screen/latest.png")
        self.downloads.append(remote_path)
        if remote_path in self.files:
            data = self.files[remote_path]
            if data is None:
                raise FileNotFoundError(remote_path)
            Path(local_path).write_bytes(data)
            return
        Path(local_path).write_bytes(PNG_BYTES)


def _resp(content: str, calls: list[tuple[str, str, str]]):
    tcs = [SimpleNamespace(id=tid, function=SimpleNamespace(name=n, arguments=a)) for tid, n, a in calls]
    return SimpleNamespace(
        id="r1",
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content, tool_calls=tcs))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )


def test_validation_runs_nothing() -> None:
    env, state = FakeEnv(), ScreenState()
    bad = [
        {"extra": 1, "actions": []}, {}, {"actions": [{"type": "wait", "seconds": 1}] * 9},
        {"actions": [{"type": "drag", "x": 10, "y": 10}]}, {"actions": [{"type": "click", "x": 1280, "y": 0}]},
        {"actions": [{"type": "click", "x": 0, "y": -1}]}, {"actions": [{"type": "click", "x": True, "y": 10}]},
        {"actions": [{"type": "click", "x": 10}]}, {"actions": [{"type": "scroll", "amount": 2, "x": 10}]},
        {"actions": [{"type": "scroll", "amount": 0}]}, {"actions": [{"type": "wait", "seconds": 6}]},
        {"actions": [{"type": "wait", "seconds": 0}]}, {"actions": [{"type": "type", "text": ""}]},
        {"actions": [{"type": "key", "keys": "  "}]}, {"actions": [{"type": "click", "x": 10, "y": 20}, {"type": "click", "x": 9999, "y": 0}]},
    ]
    for p in bad:
        out, done = asyncio.run(run_screen(p, env, DEADLINE, state))
        assert done is False and isinstance(out, str) and out.startswith("Error (screen):"), p
    assert env.commands == [] and state.checked is False
    print("PASS: validation_runs_nothing")


def test_batch_and_parsing() -> None:
    def handler(cmd: str, _t: int):
        if "xdotool getmouselocation" in cmd:
            return SimpleNamespace(return_code=0, stdout="__HEALTH__\tOK\n", stderr="")
        if "run_actions()" in cmd:
            return SimpleNamespace(
                return_code=0,
                stdout="__SCR__\t1\tCHANGED\t100x50+21+31\n__SCR__\t2\tUNCHANGED\n__SCR__\t3\tCHANGED\t10x10+1+1\n__SCR__\t4\tERR\t2\tbad key\n",
                stderr="",
            )
        return SimpleNamespace(return_code=0, stdout="", stderr="")

    env, state = FakeEnv(handler), ScreenState()
    out0, done0 = asyncio.run(run_screen({"actions": []}, env, DEADLINE, state))
    assert done0 is False and state.checked is True and len(env.commands) == 2
    assert isinstance(out0, list) and out0[0]["text"] == "Ảnh chụp màn hình, phóng to 2 lần, có đánh số từng ô."
    assert out0[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert env.downloads == ["/tmp/.screen/marked.png"]

    batch = [
        {"type": "click", "x": 10, "y": 20}, {"type": "type", "text": "a 'b' $c"},
        {"type": "scroll", "amount": 25}, {"type": "key", "keys": "ctrl+a"}, {"type": "wait", "seconds": 1},
    ]
    out1, done1 = asyncio.run(run_screen({"actions": batch}, env, DEADLINE, state))
    assert done1 is False and len(env.commands) == 3
    script = shlex.split(env.commands[2])[2]
    assert "xdotool type --clearmodifiers --delay 20 -- 'a '\"'\"'b'\"'\"' $c'" in script
    assert "--repeat 10 5" in script and "wait_and_diff 5 1" in script and isinstance(out1, list)
    assert out1[0]["text"].splitlines() == [
        "1. click (10,20): màn hình đổi ở vùng (20,30)-(119,79)",
        "2. type \"a 'b' $c\": màn hình KHÔNG đổi",
        "3. scroll +10: màn hình đổi ở vùng (0,0)-(9,9)",
        "4. key ctrl+a: LỖI (exit 2) bad key",
    ]
    print("PASS: batch_and_parsing")


def test_dead_clicks() -> None:
    env = FakeEnv(lambda c, _t: SimpleNamespace(
        return_code=0,
        stdout="__SCR__\t1\tCHANGED\t20x20+491+491\n" if "mousemove 500 500" in c else ("__MARK__\t7 10 20 10 10\n" if "run_actions()" not in c else "__SCR__\t1\tUNCHANGED\n"),
        stderr="",
    ))
    state = ScreenState(checked=True)
    asyncio.run(run_screen({"actions": [{"type": "click", "x": 100, "y": 200}]}, env, DEADLINE, state))
    asyncio.run(run_screen({"actions": [{"type": "click", "x": 108, "y": 205}]}, env, DEADLINE, state))
    refused, _ = asyncio.run(run_screen({"actions": [{"type": "click", "x": 110, "y": 204}]}, env, DEADLINE, state))
    assert len(env.commands) == 3 and "xdotool" not in shlex.split(env.commands[2])[2]
    assert isinstance(refused, list) and refused[0]["text"] == "Error (screen): đã bấm quanh (110,204) 2 lần mà màn hình không đổi. Chọn vị trí khác hẳn hoặc dùng bàn phím."
    assert refused[1]["image_url"]["url"].startswith("data:image/png;base64,") and state.marks == {7: (15, 25)}
    hinted, _ = asyncio.run(run_screen({"actions": [{"type": "click", "x": 300, "y": 400}]}, env, DEADLINE, state))
    assert len(state.dead_clicks) == 3 and isinstance(hinted, list) and "Đã 3 lần bấm không có tác dụng." in hinted[0]["text"]
    asyncio.run(run_screen({"actions": [{"type": "click", "x": 500, "y": 500}]}, env, DEADLINE, state))
    assert state.dead_clicks == []
    after_clear, _ = asyncio.run(run_screen({"actions": [{"type": "click", "x": 110, "y": 204}]}, env, DEADLINE, state))
    assert isinstance(after_clear, list) and len(env.commands) == 6
    print("PASS: dead_clicks")


def test_broken_health_and_tool_dispatch() -> None:
    em = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__HEALTH__\tMOUSE\t0-byte file\n", stderr=""))
    ed = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__HEALTH__\tDISPLAY\txvfb failed\n", stderr=""))
    s1, s2 = ScreenState(), ScreenState()
    assert asyncio.run(run_screen({"actions": []}, em, DEADLINE, s1))[0] == "Error (screen): công cụ chuột xdotool không hoạt động trong container (0-byte file)." and not s1.checked
    assert asyncio.run(run_screen({"actions": []}, ed, DEADLINE, s2))[0] == "Error (screen): màn hình :99 không phản hồi (xvfb failed)." and not s2.checked
    u1, _ = asyncio.run(tools.execute_tool("bogus", "{}", em, DEADLINE))
    u2, _ = asyncio.run(tools.execute_tool("screen", '{"actions": []}', em, DEADLINE))
    u3, _ = asyncio.run(tools.execute_tool("bogus", "{}", em, DEADLINE, screen_state=s1))
    listed = [u.split("chỉ dùng", 1)[1] for u in (u1, u2, u3)]
    assert "screen" not in listed[0] and "screen" not in listed[1] and "screen" in listed[2]
    print("PASS: broken_health_and_tool_dispatch")


def test_loop_prompt_and_notes() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        calls: list[tuple[str, list[str]]] = []

        class FakeClient:
            def __init__(self, script):
                self.script, self.models = list(script), []
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            async def create(self, *, messages, tools, model, **_kw):
                self.models.append(model)
                calls.append((messages[0]["content"], [t["function"]["name"] for t in tools]))
                return self.script.pop(0)

        ctx = SimpleNamespace(n_input_tokens=0, n_output_tokens=0)
        tl1 = trajectory.TrajectoryLogger(Path(tmp) / "a", "vnpt-agent", "0.1.0")
        asyncio.run(loop.run_loop(client=FakeClient([_resp("", [("1", "finish", '{"summary": "done"}')])]), model="m", instruction="Xử lý /app/files/a.xlsx", environment=FakeEnv(), context=ctx, trajectory=tl1))
        assert calls[0][0] == prompts.SYSTEM_PROMPT and calls[0][1] == [t["function"]["name"] for t in tools.TOOLS]

        for text, want in (("Mở DISPLAY=:99", "f"), ("Xử lý /app/files/a.xlsx", "m")):
            tl = trajectory.TrajectoryLogger(Path(tmp) / f"model-{want}", "vnpt-agent", "0.1.0")
            c = FakeClient([_resp("", [(str(i), "finish", '{"summary": "done"}')]) for i in (1, 2)])
            asyncio.run(loop.run_loop(client=c, model="m", screen_model="f", instruction=text, environment=FakeEnv(), context=ctx, trajectory=tl))
            assert set(c.models) == {want} and {st["model"] for st in tl.steps} == {want}

        calls.clear()
        tl2 = trajectory.TrajectoryLogger(Path(tmp) / "b", "vnpt-agent", "0.1.0")
        c2 = FakeClient([
            _resp("", [("1", "note", '{"text": "Quy định A"}')]),
            _resp("", [("2", "finish", '{"summary": "done"}')]),
            _resp("", [("3", "finish", '{"summary": "done"}')]),
        ])
        asyncio.run(loop.run_loop(client=c2, model="m", instruction="Mở app trên DISPLAY=:99", environment=FakeEnv(), context=ctx, trajectory=tl2))
        assert calls[0][0] == prompts.SYSTEM_PROMPT + prompts.SCREEN_PROMPT and SCREEN_TOOL["function"]["name"] in calls[0][1]
        assert prompts.SCREEN_PROMPT.strip() in calls[1][0] and "Quy định A" in calls[1][0]
        assert tl2.steps[1]["tool_results"][0]["output"] == prompts.SCREEN_FINISH_CHECK
        assert tl2.steps[2]["tool_results"][0]["output"] == "Đã kết thúc: done"

        calls.clear()
        tl3 = trajectory.TrajectoryLogger(Path(tmp) / "c", "vnpt-agent", "0.1.0")
        c3 = FakeClient([_resp("", [("1", "finish", '{"summary": "done"}')]), _resp("", [("2", "finish", '{"summary": "done"}')])])
        asyncio.run(loop.run_loop(client=c3, model="m", instruction="Dùng xdotool bấm nút", environment=FakeEnv(), context=ctx, trajectory=tl3))
        assert "screen" in calls[0][1] and len(tl3.steps) == 2

        real_check = loop.check
        check_calls = [0]

        async def fake_check(*_a, **_kw):
            check_calls[0] += 1
            return ["thiếu tệp"] if check_calls[0] <= 2 else []

        loop.check = fake_check
        try:
            tl4 = trajectory.TrajectoryLogger(Path(tmp) / "d", "vnpt-agent", "0.1.0")
            c4 = FakeClient([_resp("", [(str(i), "finish", '{"summary": "done"}')]) for i in range(1, 5)])
            asyncio.run(loop.run_loop(client=c4, model="m", instruction="Mở DISPLAY=:99", environment=FakeEnv(), context=ctx, trajectory=tl4))
            assert len(tl4.steps) == 4
            assert tl4.steps[0]["tool_results"][0]["output"].startswith("Chưa kết thúc: kiểm tra tự động")
            assert tl4.steps[1]["tool_results"][0]["output"].startswith("Chưa kết thúc: kiểm tra tự động")
            assert tl4.steps[2]["tool_results"][0]["output"] == prompts.SCREEN_FINISH_CHECK
            assert tl4.steps[3]["tool_results"][0]["output"] == "Đã kết thúc: done"

            real_max = loop.MAX_MODEL_CALLS
            loop.MAX_MODEL_CALLS = 5
            try:
                tl5 = trajectory.TrajectoryLogger(Path(tmp) / "e", "vnpt-agent", "0.1.0")
                asyncio.run(loop.run_loop(client=FakeClient([_resp("", [("1", "finish", '{"summary": "done"}')])]), model="m", instruction="Mở DISPLAY=:99", environment=FakeEnv(), context=ctx, trajectory=tl5))
                assert len(tl5.steps) == 1 and tl5.steps[0]["tool_results"][0]["output"] == "Đã kết thúc: done"
            finally:
                loop.MAX_MODEL_CALLS = real_max
        finally:
            loop.check = real_check
    print("PASS: loop_prompt_and_notes")


def test_marks_fallback_and_keys() -> None:
    def handler(cmd: str, _t: int):
        if "run_actions()" not in cmd:
            return SimpleNamespace(return_code=0, stdout="__MARK__\t12 800 520 85 25\n__MARK__\t2 10 20 10 10\n", stderr="")
        return SimpleNamespace(return_code=0, stdout="__SCR__\t1\tCHANGED\t10x10+801+521\n__SCR__\t2\tCHANGED\t10x10+801+521\n__SCR__\t3\tUNCHANGED\n__MARK__\t1 100 100 20 20\n", stderr="")

    env, state = FakeEnv(handler), ScreenState(checked=True)
    asyncio.run(run_screen({"actions": []}, env, DEADLINE, state))
    assert state.marks == {12: (842, 532), 2: (15, 25)}

    bad_cases = [
        ({"actions": [{"type": "click", "mark": 99}]}, "Error (screen): không có ô số 99 trên ảnh mới nhất. Nhìn lại ảnh rồi chọn số khác."),
        ({"actions": [{"type": "click", "mark": 12, "x": 10, "y": 20}]}, "Error (screen): hành động 1 (click) cần `mark` hoặc cặp x, y (chỉ một trong hai)."),
        ({"actions": [{"type": "click", "mark": 12, "x": 10}]}, "Error (screen): hành động 1 (click) cần `mark` hoặc cặp x, y (chỉ một trong hai)."),
        ({"actions": [{"type": "click"}]}, "Error (screen): hành động 1 (click) cần `mark` hoặc cặp x, y (chỉ một trong hai)."),
        ({"actions": [{"type": "scroll", "amount": 2, "mark": 12, "x": 10, "y": 20}]}, "Error (screen): hành động 1 (scroll) cần `mark` hoặc cặp x, y (chỉ một trong hai)."),
    ]
    for payload, expected_err in bad_cases:
        n_before = len(env.commands)
        out, _ = asyncio.run(run_screen(payload, env, DEADLINE, state))
        assert out == expected_err and len(env.commands) == n_before

    out, _ = asyncio.run(run_screen({
        "actions": [
            {"type": "click", "mark": 12},
            {"type": "scroll", "amount": 2, "mark": 12},
            {"type": "key", "keys": "up+DOWN+left+right+tab ctrl+enter+RETURN alt+Esc+escape Space+BACKSPACE delete+home+END pageup+PAGEDOWN+F5"},
        ]
    }, env, DEADLINE, state))
    script = shlex.split(env.commands[-1])[2]
    assert "mousemove 842 532 click --clearmodifiers 1" in script
    assert "mousemove 842 532 click --clearmodifiers --repeat 2 5" in script
    assert "Up+Down+Left+Right+Tab ctrl+Return+Return alt+Escape+Escape space+BackSpace Delete+Home+End Prior+Next+F5" in script
    assert out[0]["text"].splitlines() == [
        "1. click #12 (842,532): màn hình đổi ở vùng (800,520)-(809,529)",
        "2. scroll +2 #12 (842,532): màn hình đổi ở vùng (800,520)-(809,529)",
        "3. key Up+Down+Left+Right+Tab ctrl+Return+Return alt+Escape+Escape space+BackSpace Delete+Home+End Prior+Next+F5: màn hình KHÔNG đổi",
    ]
    assert state.marks == {1: (110, 110)}

    oversized = FakeEnv(handler, files={"/tmp/.screen/marked.png": PNG_BYTES + b"x" * (4 * 1024 * 1024)})
    out_fb, _ = asyncio.run(run_screen({"actions": []}, oversized, DEADLINE, state))
    assert state.marks == {} and oversized.downloads == ["/tmp/.screen/marked.png", "/tmp/.screen/latest.png"]
    assert out_fb[0]["text"] == "Ảnh chụp màn hình 1280x800."

    failed_mark = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__MARK__\t1 0 0 10 10\n__MARK_FAIL__\n", stderr=""))
    state.marks = {1: (5, 5)}
    asyncio.run(run_screen({"actions": []}, failed_mark, DEADLINE, state))
    assert state.marks == {} and failed_mark.downloads == ["/tmp/.screen/latest.png"]
    print("PASS: marks_fallback_and_keys")


def test_trajectory_retry_giveup_and_close() -> None:
    real_replace, real_sleep = os.replace, trajectory.time.sleep
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        trajectory.time.sleep = lambda _s: None
        try:
            attempts = [0]

            def flaky(src, dst):
                attempts[0] += 1
                if attempts[0] <= 2:
                    raise PermissionError("locked")
                return real_replace(src, dst)

            trajectory.os.replace = flaky
            tl = trajectory.TrajectoryLogger(d, "vnpt-agent", "0.1.0")
            tl.record_response(step=1, model="m", response=_resp("hi", []), tool_calls=[], elapsed_sec=0.1)
            assert attempts[0] == 3 and tl.path.exists() and not list(d.glob(".traj_*.tmp"))
            assert json.loads(tl.path.read_text("utf-8"))["steps"][0]["step"] == 1

            trajectory.os.replace = lambda _s, _d: (_ for _ in ()).throw(PermissionError("busy"))
            tl2 = trajectory.TrajectoryLogger(d / "sub", "vnpt-agent", "0.1.0")
            tl2.record_response(step=1, model="m", response=_resp("hi", []), tool_calls=[], elapsed_sec=0.1)
            assert not list((d / "sub").glob(".traj_*.tmp"))
            try:
                tl2.close()
                raise AssertionError("close should raise PermissionError")
            except PermissionError:
                assert not list((d / "sub").glob(".traj_*.tmp"))

            trajectory.os.replace = lambda _s, _d: (_ for _ in ()).throw(OSError("disk full"))
            try:
                tl2.record_response(step=2, model="m", response=_resp("hi", []), tool_calls=[], elapsed_sec=0.2)
                raise AssertionError("OSError should propagate")
            except OSError:
                pass

            trajectory.os.replace = lambda _s, _d: (_ for _ in ()).throw(PermissionError("busy"))
            ctx = SimpleNamespace(n_input_tokens=0, n_output_tokens=0)

            async def boom(**_kw):
                raise RuntimeError("api boom")

            async def ok_c(**_kw):
                return _resp("", [("1", "finish", '{"summary": "ok"}')])

            try:
                asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom))), model="m", instruction="t", environment=FakeEnv(), context=ctx, trajectory=trajectory.TrajectoryLogger(d / "b", "vnpt-agent", "0.1.0")))
                raise AssertionError("RuntimeError should propagate")
            except RuntimeError as exc:
                assert str(exc) == "api boom"
            try:
                asyncio.run(loop.run_loop(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=ok_c))), model="m", instruction="t", environment=FakeEnv(), context=ctx, trajectory=trajectory.TrajectoryLogger(d / "c", "vnpt-agent", "0.1.0")))
                raise AssertionError("close PermissionError should propagate")
            except PermissionError:
                pass
        finally:
            trajectory.os.replace, trajectory.time.sleep = real_replace, real_sleep
    print("PASS: trajectory_retry_giveup_and_close")


def test_type_clear() -> None:
    env = FakeEnv(lambda _c, _t: SimpleNamespace(return_code=0, stdout="__SCR__\t1\tCHANGED\t10x10+1+1\n", stderr=""))
    out, _ = asyncio.run(run_screen({"actions": [{"type": "type", "text": "mới", "clear": True}]}, env, DEADLINE, ScreenState(checked=True)))
    script = shlex.split(env.commands[-1])[2]
    assert "xdotool key --clearmodifiers End shift+Home BackSpace type --clearmodifiers --delay 20 -- mới" in script or "BackSpace type --clearmodifiers --delay 20 -- 'mới'" in script
    assert "(xóa chữ cũ) 'mới'" in out[0]["text"]
    asyncio.run(run_screen({"actions": [{"type": "type", "text": "NHÀ Ế"}]}, env, DEADLINE, ScreenState(checked=True)))
    script = shlex.split(env.commands[-1])[2]
    assert "xdotool type --args 1 --clearmodifiers --delay 20 -- NH key --clearmodifiers shift+U00C0 type --args 1 --clearmodifiers --delay 20 -- ' Ế' ||" in script
    st = ScreenState(checked=True, marks={5: (100, 200)})
    out, _ = asyncio.run(run_screen({"actions": [{"type": "type", "mark": 5, "text": "4"}]}, env, DEADLINE, st))
    script = shlex.split(env.commands[-1])[2]
    assert "xdotool mousemove 100 200 click --clearmodifiers 1 sleep 0.2 key --clearmodifiers End shift+Home BackSpace type --clearmodifiers --delay 20 -- 4 ||" in script
    assert "type #5 (100,200) (xóa chữ cũ) '4'" in out[0]["text"]
    st = ScreenState(checked=True, marks={5: (100, 200)})
    asyncio.run(run_screen({"actions": [{"type": "type", "mark": 5, "text": "4", "clear": False}]}, env, DEADLINE, st))
    assert "BackSpace" not in shlex.split(env.commands[-1])[2]
    n = len(env.commands)
    bad, _ = asyncio.run(run_screen({"actions": [{"type": "Đường", "mark": 5}]}, env, DEADLINE, ScreenState(checked=True)))
    assert '{"type": "type", "mark": 5, "text": "chữ cần gõ"}' in bad
    bad, _ = asyncio.run(run_screen({"actions": [{"type": "type", "mark": 9, "text": "a"}]}, env, DEADLINE, ScreenState(checked=True)))
    assert "không có ô số 9" in bad and len(env.commands) == n
    bad, _ = asyncio.run(run_screen({"actions": [{"type": "type", "text": "a", "clear": "x"}]}, env, DEADLINE, ScreenState(checked=True)))
    assert bad == "Error (screen): hành động 1 (type) cần `clear` là true hoặc false."
    print("PASS: type_clear")


def test_old_images_keep_text() -> None:
    from harness.context import IMAGE_PLACEHOLDER, drop_old_images

    def msg(text: str) -> dict:
        return {"role": "tool", "tool_call_id": text, "content": [
            {"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}

    msgs = [msg("1. click #22 (1075,84): màn hình đổi"), msg("b"), msg("c")]
    assert drop_old_images(msgs, keep=2) is True
    assert msgs[0]["content"] == f"1. click #22 (1075,84): màn hình đổi\n{IMAGE_PLACEHOLDER}"
    assert isinstance(msgs[1]["content"], list) and isinstance(msgs[2]["content"], list)
    assert drop_old_images(msgs, keep=2) is False
    print("PASS: old_images_keep_text")


if __name__ == "__main__":
    test_old_images_keep_text()
    test_type_clear()
    test_validation_runs_nothing()
    test_batch_and_parsing()
    test_dead_clicks()
    test_broken_health_and_tool_dispatch()
    test_loop_prompt_and_notes()
    test_marks_fallback_and_keys()
    test_trajectory_retry_giveup_and_close()
