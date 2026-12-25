"""Chạy thử harness ngay trong image với giới hạn của vòng 2: cổng model giả, môi trường task giả, không cần mạng ngoài."""
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ["VNPTAI_API_KEY"] = "test-key"
# Đúng thứ tự BTC dùng ở vòng 2.
os.environ["VNPTAI_MODELS"] = "vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro"
sys.path.insert(0, os.getcwd())

from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext

module, cls = os.environ["AGENT_IMPORT_PATH"].split(":")
Agent = getattr(__import__(module, fromlist=[cls]), cls)

SCRIPT, REQUESTS = [], []


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path.endswith("/v1/chat/completions"), self.path
        REQUESTS.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        text, calls = SCRIPT.pop(0)
        message = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = [
                {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                for i, (name, args) in enumerate(calls)
            ]
        body = json.dumps({
            "id": "r", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Env:
    def __init__(self):
        self.files = {}

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        return ExecResult(stdout="", stderr="", return_code=0)

    async def upload_file(self, source_path, target_path):
        self.files[target_path] = Path(source_path).read_bytes()


def run(name, instruction, script):
    SCRIPT[:], REQUESTS[:] = script, []
    logs, env = Path("/work/logs") / name, Env()
    logs.mkdir(parents=True)
    agent = Agent(
        logs_dir=logs, model_name="openai/vnptai-hackathon-2026/v-flash", base_url=f"http://127.0.0.1:{PORT}/v1",
        model_api_key_name="VNPTAI_API_KEY", model_api_format="openai_chat_completions",
    )

    async def go():
        await agent.setup(env)
        await agent.run(instruction, env, AgentContext())

    asyncio.run(go())
    steps = json.loads((logs / "trajectory.json").read_text(encoding="utf-8"))["steps"]
    assert steps, "trajectory.json không có bước nào"
    return env, {r["model"].rsplit("/", 1)[-1] for r in REQUESTS}


server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()

env, models = run("tep", "Tính tổng trong /app/files/a.xlsx và http://shop.local:8080 rồi ghi kết quả.", [
    (None, [("write_file", {"path": "/app/output/answer.json", "content": "{}\n"})]),
    (None, [("finish", {"summary": "xong"})]),
])
assert env.files["/app/output/answer.json"] == b"{}\n" and models == {"v-swift"}, (list(env.files), models)
# Kỹ năng và script dùng chung phải có trong image và được đưa vào môi trường task.
assert {f"/tmp/cong_cu/{n}" for n in ("doc.py", "trang.py", "thu_vien.zip")} <= set(env.files), list(env.files)
assert "## Bảng tính" in REQUESTS[0]["messages"][0]["content"]
print("OK chạy thử bài tệp")

_, models = run("man-hinh", "Phần mềm mở ở http://gui.local:8000.", [("một", []), ("hai", [])])
assert models == {"v-flash"} and "screen" in {t["function"]["name"] for t in REQUESTS[0]["tools"]}, models
print("OK chạy thử bài màn hình")
