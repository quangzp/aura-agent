"""Cổng kiểm tệp chưa mở của bài nhiều tệp."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "kit"))
from harness.coverage import Coverage, input_files  # noqa: E402

FILES = [f"/app/files/phieu/p_{i:02d}.pdf" for i in range(10)] + [
    "/app/files/quy_che.pdf", "/app/files/anh/a1.png", "/app/files/anh/a2.png",
    "/app/logs/x.log.gz", "/app/logs/y.log", "/app/.session", "/app/output/answer.json",
]


def test_input_files_skip_hidden_and_output():
    got = input_files(FILES)
    assert "/app/.session" not in got and "/app/output/answer.json" not in got and len(got) == 15


def test_dir_read_and_listing():
    c = Coverage(input_files(FILES))
    assert c.active
    c.record("shell", json.dumps({"command": "ls -R /app/files /app/logs"}))
    assert len(c.unseen()) == 15  # chỉ liệt kê tên thì chưa tính là đã mở
    c.record("read_document", json.dumps({"path": "/app/files/phieu"}))
    assert not any(f.startswith("/app/files/phieu/") for f in c.unseen())
    c.record("shell", json.dumps({"command": "python3 /tmp/cong_cu/doc.py /app/logs"}))
    assert "/app/logs/y.log" not in c.unseen() and "/app/logs/x.log.gz" not in c.unseen()
    # read_document trên /app/files không tính cho ảnh; ảnh phải xem theo tên
    c.record("read_document", json.dumps({"path": "/app/files"}))
    assert c.unseen() == ["/app/files/anh/a1.png", "/app/files/anh/a2.png"]
    c.record("view_image", json.dumps({"path": "/app/files/anh/a1.png"}))
    assert c.unseen() == ["/app/files/anh/a2.png"]
    msg = c.message(c.unseen())
    assert "a2.png" in msg and "view_image" in msg and "1/15" in msg


def test_dir_prefix_not_confused():
    c = Coverage(["/app/files2/a.pdf", *[f"/app/files/b{i}.pdf" for i in range(15)]])
    c.record("read_document", json.dumps({"path": "/app/files"}))
    assert c.unseen() == ["/app/files2/a.pdf"]


def test_small_task_inactive():
    assert not Coverage(FILES[:5]).active


def test_gui_strips_wrapping_quotes():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "kit", "harness", "cong_cu"))
    import gui  # noqa: E402
    co = {"--api": False}
    assert gui.doc_cap("MOI[TRA_LOI]='M-701'", co) == ("MOI[TRA_LOI]", "M-701")
    assert gui.doc_cap('A="x y"', co) == ("A", "x y")
    assert gui.doc_cap("A=it's", co) == ("A", "it's")
    assert gui.doc_cap('n:="abc"', {"--api": True}) == ("n", "abc")


def test_gateway_ruined():
    import types
    try:
        from harness import agent
    except ModuleNotFoundError:  # chạy ngoài venv không có harbor
        return
    import openai
    exc = openai.RateLimitError.__new__(openai.RateLimitError)
    t = types.SimpleNamespace(steps=[{}] * 10, gateway_log=[{"event": "429", "sec": i * 8} for i in range(70)])
    assert agent._gateway_ruined(exc, t)
    t.steps = [{}] * 40
    assert not agent._gateway_ruined(exc, t)  # đã làm nhiều: giữ kết quả
    t.steps, t.gateway_log = [{}] * 1, [{"event": "500", "sec": i * 0.05} for i in range(40)]
    assert not agent._gateway_ruined(exc, t)  # lỗi dày nhưng chỉ trong vài giây
    t.steps, t.gateway_log = [{}] * 10, [{"event": "429"}] * 5
    assert not agent._gateway_ruined(exc, t)
    assert not agent._gateway_ruined(ValueError("x"), types.SimpleNamespace(steps=[], gateway_log=[{"event": "429"}] * 99))
    t.gateway_log = [{"event": "APIConnectionError", "sec": i * 5} for i in range(40)]
    assert agent._gateway_ruined(exc, t)



def test_pace_wrap_up():
    from harness import loop
    assert loop._pace([0, 5, 10]) == 0.0  # chưa đủ lượt
    assert loop._pace([0, 5, 10, 15, 20, 25]) == 5.0
    assert loop._pace([0, 5, 10, 60, 110, 160, 210, 260]) == 50.0  # chỉ tính các lượt gần đây
    # Nhịp bình thường (~5 s) giữ mốc 480 s; nhịp 40 s chốt lúc 265 s; không chốt trước 240 s.
    wrap = lambda pace: min(loop.WRAP_UP_AT_SEC, max(loop.PACE_MIN_WRAP_SEC, loop.TASK_BUDGET_SEC - loop.PACE_WRAP_STEPS * pace))
    assert wrap(5.0) == loop.WRAP_UP_AT_SEC
    assert wrap(40.0) == 265.0
    assert wrap(90.0) == loop.PACE_MIN_WRAP_SEC


def test_gateway_reraise_off_by_default():
    from harness import agent
    if os.environ.get("HARNESS_GATEWAY_RERAISE") != "1":
        assert agent.GATEWAY_RERAISE is False


if __name__ == "__main__":
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
    print("ok")
