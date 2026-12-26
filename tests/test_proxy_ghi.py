"""proxy_ghi.py: chuyển tiếp GET/POST, ghi log thao tác ghi, chặn gửi lại y hệt; tiền tố shell chỉ đặt proxy khi proxy chạy."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kit"))
from harness.tools import _PYTHONPATH  # noqa: E402

PROXY = ROOT / "kit/harness/cong_cu/proxy_ghi.py"


class Target(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _r(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        out = f"{self.command} {self.path} {self.headers.get('Cookie')} {body.decode()}".encode()
        code = 500 if b"fail" in body else 200
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = do_DELETE = _r


def call(opener, url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        r = opener.open(req, timeout=5)
        return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_proxy():
    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{target.server_port}"
    tmp = Path(tempfile.mkdtemp())
    log = tmp / "log.jsonl"
    port = 18000 + int(time.time()) % 900
    proc = subprocess.Popen([sys.executable, str(PROXY), str(port), str(log)])
    try:
        for _ in range(50):
            if Path(f"{log}.pid").exists():
                break
            time.sleep(0.05)
        time.sleep(0.2)
        op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{port}"}))
        assert call(op, base + "/a?x=1", headers={"Cookie": "session=abc"}) == (200, "GET /a?x=1 session=abc "), "GET"
        assert call(op, base + "/send", b"id=1&v=\xe1\xba\xa1") == (200, "POST /send None id=1&v=ạ")
        code, text = call(op, base + "/send", b"id=1&v=\xe1\xba\xa1")
        assert code == 409 and "CHAN" in text, (code, text)
        assert call(op, base + "/send", b"id=1&v=\xe1\xba\xa1", {"X-Gui-Lai": "1"})[0] == 200
        assert call(op, base + "/send", b"id=2")[0] == 200, "nội dung khác thì không chặn"
        assert [call(op, base + "/x", b"fail")[0] for _ in range(2)] == [500, 500], "lỗi thì được gửi lại"
        assert [call(op, base + "/login", b"u=a")[0] for _ in range(2)] == [200, 200], "đăng nhập được gửi lại"
        assert call(op, base + "/item/3", method="DELETE")[0] == 200
        recs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        assert [r["status"] for r in recs] == [200, 409, 200, 200, 500, 500, 200, 200, 200], recs
        assert recs[1].get("blocked") and recs[0]["body"] == "id=1&v=ạ", recs[:2]
        assert not any(r["method"] == "GET" for r in recs)
    finally:
        proc.kill()
        target.shutdown()
    print("PASS: proxy")


def test_shell_prefix():
    tmp = Path(tempfile.mkdtemp())
    prefix = _PYTHONPATH.replace("/tmp/.write_log.jsonl.pid", str(tmp / "p.pid"))
    run = lambda: subprocess.run(["bash", "-c", prefix + 'echo "[$http_proxy]"'], capture_output=True, text=True).stdout.strip()
    assert run() == "[]", "không có proxy thì không đặt http_proxy"
    (tmp / "p.pid").write_text("999999")
    assert run() == "[]", "proxy đã chết thì không đặt"
    sleeper = subprocess.Popen(["sleep", "5"])
    (tmp / "p.pid").write_text(str(sleeper.pid))
    try:
        assert run() == "[http://127.0.0.1:18080]", run()
    finally:
        sleeper.kill()
    print("PASS: shell_prefix")


if __name__ == "__main__":
    test_proxy()
    test_shell_prefix()
