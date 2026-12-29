"""Bước duyệt kế hoạch: chặn lần ghi đầu khi chưa có /tmp/plan.json, duyệt một lần bằng v-pro, công tắc HARNESS_REVIEW."""
import asyncio, json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
sys.dont_write_bytecode = True
os.environ["VNPTAI_API_KEY"] = "test-key-SECRET"
os.environ["VNPTAI_MODELS"] = "t/v-swift,t/v-flash,t/v-pro"

from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext
from harness import review
from harness.agent import VnptAgent
from harness.llm import thinking_args

SCRIPT, REQUESTS = [], []
DE = "Duyệt hoặc từ chối các đề nghị đang chờ của Phòng Kế toán theo quy chế trong /app/files/quy_che.pdf. Ghi /app/output/answer.json."
PLAN = '{"cach_hieu_de": {"pham_vi": "Phòng Kế toán, Chờ duyệt"}, "muc": [{"ma": "DN-1", "quyet_dinh": "duyet"}]}'


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        REQUESTS.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        status, body = SCRIPT.pop(0) if len(SCRIPT) > 1 else SCRIPT[0]
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def reply(content=None, calls=()):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": a}} for i, n, a in calls]
    return 200, {"id": f"resp-{len(REQUESTS)}", "object": "chat.completion", "created": 1, "model": "t/v-swift",
                 "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if calls else "stop"}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}


sh = lambda i, c: reply(calls=[(i, "shell", json.dumps({"command": c}))])
fin = reply(calls=[("f", "finish", '{"summary": "xong"}')])


class Env:
    def __init__(self, plan=PLAN):
        self.commands, self.plan = [], plan

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.commands.append(command)
        if "head -c" in command and review.PLAN_PATH in command:
            return ExecResult(stdout=self.plan, stderr="", return_code=0)
        if review.DOC_DIR in command and "=====TEP" in command:
            return ExecResult(stdout=f"\n=====TEP {review.DOC_DIR}/app_files_quy_che.pdf.txt\nĐiều 2. Chỉ dùng chuỗi mới nhất.\n", stderr="", return_code=0)
        if "find /app" in command:
            return ExecResult(stdout="/app/files/quy_che.pdf\n", stderr="", return_code=0)
        return ExecResult(stdout="ok\n", stderr="", return_code=0)

    async def upload_file(self, source_path, target_path):
        pass

    async def download_file(self, source_path, target_path):
        raise NotImplementedError


async def run(script, env, de=DE):
    SCRIPT[:] = script
    REQUESTS.clear()
    logs = Path(tempfile.mkdtemp())
    agent = VnptAgent(logs_dir=logs, model_name="openai/t/v-swift", base_url=URL,
                      model_api_key_name="VNPTAI_API_KEY", model_api_format="openai_chat_completions")
    await agent.run(de, env, AgentContext())
    return json.loads((logs / "trajectory.json").read_text(encoding="utf-8"))


def outputs(traj):
    return [r["output"] for s in traj["steps"] for r in s.get("tool_results") or []]


def test_helpers():
    assert review.is_first_write("shell", json.dumps({"command": "python3 /tmp/cong_cu/gui.py 'http://x' --form /a 'x=1'"}))
    assert not review.is_first_write("shell", json.dumps({"command": "python3 /tmp/cong_cu/gui.py --tiep"}))
    assert review.is_first_write("screen", json.dumps({"commit": {"button": "Duyệt", "fields": []}, "actions": []}))
    assert not review.is_first_write("screen", json.dumps({"commit": None, "actions": []}))
    assert not review.is_first_write("screen", json.dumps({"commit": {"button": "", "fields": []}, "actions": []}))
    assert review.touches_plan("shell", '{"command": "python3 t.py > /tmp/plan.json"}') and not review.touches_plan("note", "/tmp/plan.json")
    assert review.too_late(361, True) and not review.too_late(361, False) and review.too_late(421, False)
    print("PASS: helpers")


async def test_flow():
    # Ghi trước khi có kế hoạch: bị chặn một lần, lệnh không chạy. Ghi kế hoạch: v-pro duyệt, ý kiến nối vào kết quả.
    env = Env()
    traj = await run([sh("1", "python3 /tmp/cong_cu/gui.py 'http://erp.local/a' --form /duyet 'ma=DN-1'"),
                      sh("2", "python3 /tmp/tinh.py > /tmp/plan.json"),
                      reply("SAI DN-1: không thuộc Phòng Kế toán"),
                      sh("3", "python3 /tmp/cong_cu/gui.py 'http://erp.local/a' --form /duyet 'ma=DN-2'"),
                      fin, fin, fin], env)
    outs = outputs(traj)
    assert outs[0] == review.GATE_MSG, outs[0]
    assert not any("ma=DN-1" in c for c in env.commands), "lệnh ghi bị chặn không được chạy"
    assert "Người duyệt kế hoạch" in outs[1] and "SAI DN-1" in outs[1], outs[1]
    assert REQUESTS[2]["model"] == "t/v-pro" and "Sổ ghi chú" in REQUESTS[2]["messages"][0]["content"]
    assert any("ma=DN-2" in c for c in env.commands), "sau khi duyệt thì không chặn nữa"
    subs = [c for s in traj["steps"] for c in s.get("sub_calls") or []]
    assert len(subs) == 1 and subs[0]["model"] == "t/v-pro" and subs[0]["response_id"]
    assert sum("Người duyệt kế hoạch" in o for o in outs) == 1, "chỉ duyệt một lần"

    # Kế hoạch đúng: chỉ một dòng OK ngắn.
    traj = await run([sh("1", "python3 /tmp/tinh.py > /tmp/plan.json"), reply("OK"), fin, fin, fin], Env())
    assert "Người duyệt kế hoạch: OK" in outputs(traj)[0]

    # Công tắc tắt: không chặn, không gọi v-pro.
    review.ENABLED = False
    try:
        env = Env()
        traj = await run([sh("1", "python3 /tmp/cong_cu/gui.py 'http://erp.local/a' --form /duyet 'ma=DN-1'"), fin, fin, fin], env)
        assert outputs(traj)[0] != review.GATE_MSG and all(r["model"] != "t/v-pro" for r in REQUESTS)
    finally:
        review.ENABLED = True
    print("PASS: flow")


async def test_thinking():
    # Tham số bật suy luận khác nhau theo model.
    assert thinking_args("t/v-pro", "low") == {"reasoning_effort": "low"}
    assert thinking_args("t/v-flash") == thinking_args("t/v-swift") == {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}
    # Bài chỉ ghi tệp, không có kỹ năng xét duyệt.
    de = "Rà soát tệp theo quy định trong /app/files/quy_che.pdf. Ghi /app/output/answer.json."
    # Tắt: kết thúc ngay, không gọi v-pro.
    traj = await run([fin], Env(), de)
    assert len(REQUESTS) == 1 and review.FINISH_GATE_MSG not in outputs(traj)
    review.THINKING = "medium"
    try:
        traj = await run([fin, sh("1", "python3 /tmp/ke.py > /tmp/plan.json"), reply("SAI CHUNG: Điều 2"), sh("2", "python3 /tmp/sua.py"), fin], Env(), de)
        outs = outputs(traj)
        assert outs[0] == review.FINISH_GATE_MSG and "SAI CHUNG" in outs[1], outs
        r = REQUESTS[2]
        assert r["model"] == "t/v-pro" and r["reasoning_effort"] == "medium" and r["max_tokens"] == review.THINKING_MAX_TOKENS
        assert "Chỉ dùng chuỗi mới nhất" in r["messages"][0]["content"], "quy chế đọc bằng doc.py phải tới tay người duyệt"
        assert all("reasoning_effort" not in q and "chat_template_kwargs" not in q for i, q in enumerate(REQUESTS) if i != 2)
        assert len(REQUESTS) == 5 and sum(o == review.FINISH_GATE_MSG for o in outs) == 1
        # Không chịu viết kế hoạch thì chỉ nhắc một lần rồi cho kết thúc.
        await run([fin, fin], Env(plan=""), de)
        assert len(REQUESTS) == 2
        # Đề không nhắc quy định: không chặn.
        await run([fin], Env(), "Chép /app/files/a.txt sang /app/output/a.txt.")
        assert len(REQUESTS) == 1
    finally:
        review.THINKING = ""
    print("PASS: thinking")


async def test_playbook_strip_and_fallback():
    # Bài web + quy định + JSON: nạp hướng làm kèm ví dụ; ví dụ bị gỡ sau khi kế hoạch được duyệt.
    de = "Xử lý các đề nghị trên http://erp.local/a theo /app/files/quy_che.pdf. Ghi /app/output/answer.json."
    await run([sh("1", "python3 /tmp/tinh.py > /tmp/plan.json"), reply("OK"), sh("2", "ls"), fin, fin, fin], Env(), de)
    sys0 = lambda i: REQUESTS[i]["messages"][0]["content"]
    assert "Hướng làm: xét nhiều mục" in sys0(0) and "Ví dụ cách làm" in sys0(0), sys0(0)[-1500:]
    later = [r["messages"][0]["content"] for r in REQUESTS[2:] if r["model"] != "t/v-pro"]
    assert later and all("Ví dụ cách làm" not in t and "Hướng làm: xét nhiều mục" in t for t in later)
    # Ghi chú FALLBACK: gỡ hết hướng làm, báo quay về nguyên tắc chung.
    note = reply(calls=[("n", "note", json.dumps({"text": "FALLBACK: không có danh sách mục"}))])
    await run([note, sh("2", "ls"), fin, fin, fin], Env(), de)
    after = REQUESTS[1]["messages"][0]["content"]
    assert "Hướng làm: xét nhiều mục" not in after and "Hướng làm theo loại bài đã gỡ" in after and "FALLBACK" in after
    print("PASS: playbook_strip_and_fallback")


server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}/v1"

if __name__ == "__main__":
    test_helpers()
    asyncio.run(test_flow())
    asyncio.run(test_thinking())
    asyncio.run(test_playbook_strip_and_fallback())
