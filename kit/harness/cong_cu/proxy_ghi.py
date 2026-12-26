"""Proxy HTTP chạy trong container của bài web: ghi log mọi thao tác ghi và chặn gửi lại y hệt.

Lệnh `shell` của harness đặt `http_proxy` trỏ vào đây. GET đi thẳng; POST/PUT/PATCH/DELETE được ghi vào
/tmp/.write_log.jsonl. Một thao tác ghi giống hệt (cùng method, URL, nội dung) một thao tác đã thành công
thì bị chặn với mã 409, trừ khi request có header `X-Gui-Lai: 1`. Chỉ dùng thư viện chuẩn.
"""
import hashlib
import http.client
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18080
LOG = sys.argv[2] if len(sys.argv) > 2 else "/tmp/.write_log.jsonl"
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade"}
# Đăng nhập hay làm mới phiên được phép gửi lại.
EXEMPT = ("login", "logout", "dang-nhap", "dang_nhap", "auth", "session", "token")
_done = {}
_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _forward(self):
        url = self.path
        parts = urlsplit(url)
        if not parts.scheme:
            host = self.headers.get("Host", "")
            parts = urlsplit(f"http://{host}{url}")
        if parts.scheme != "http" or not parts.hostname:
            self._reply(400, b"proxy_ghi: chi ho tro http://\n")
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else b""
        method = self.command
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        is_write = method in WRITE_METHODS
        key = None
        if is_write and not any(w in parts.path.lower() for w in EXEMPT):
            key = hashlib.sha1(b"\0".join([method.encode(), url.encode(), body])).hexdigest()
            with _lock:
                prev = _done.get(key)
            if prev is not None and self.headers.get("X-Gui-Lai") != "1":
                msg = (
                    f"proxy_ghi: CHAN - yeu cau {method} {url} nay giong het yeu cau da thanh cong luc {prev}. "
                    "Khong gui lai: mo trang de xem ket qua. Neu de bai that su can gui them lan nua, "
                    "them header 'X-Gui-Lai: 1'.\n"
                )
                self._log(method, url, body, 409, blocked=True)
                self._reply(409, msg.encode())
                return
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "x-gui-lai"}
        headers["Connection"] = "close"
        try:
            conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=60)
            conn.request(method, target, body=body or None, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
            out_headers = [(k, v) for k, v in resp.getheaders() if k.lower() not in HOP and k.lower() != "content-length"]
            conn.close()
        except Exception as exc:
            self._reply(502, f"proxy_ghi: khong ket noi duoc {parts.hostname}: {exc}\n".encode())
            return
        if is_write:
            self._log(method, url, body, status)
            if key is not None and status < 400:
                with _lock:
                    _done[key] = time.strftime("%H:%M:%S")
        self.send_response(status)
        for k, v in out_headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(data)
        self.close_connection = True

    def _log(self, method, url, body, status, blocked=False):
        rec = {"t": round(time.time(), 3), "method": method, "url": url, "status": status,
               "body": body[:2000].decode("utf-8", "replace")}
        if blocked:
            rec["blocked"] = True
        try:
            with _lock, open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _reply(self, status, data):
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _forward


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    with open(LOG + ".pid", "w") as f:
        f.write(str(os.getpid()))
    server.serve_forever()
