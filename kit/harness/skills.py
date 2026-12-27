"""Chuẩn bị theo loại bài: đưa script dùng chung vào container và chọn kỹ năng nạp vào lời nhắc."""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

_HERE = Path(__file__).resolve().parent
TOOLS_DIR = "/tmp/cong_cu"
# Từ chừng này tệp trở lên thì đọc từng tệp là quá tốn lượt.
MANY_FILES = 8
_SETUP_TIMEOUT_SEC = 30
_NO_TOOLS = "\n(Không nạp được /tmp/cong_cu ở bài này: dùng `curl`, `unzip`, `pdftotext` và Python thuần thay thế.)"
_IMAGE = {"png", "jpg", "jpeg"}
# Proxy ghi log thao tác ghi và chặn gửi lại y hệt ở bài web. Tắt mặc định cho tới khi đo xong trên bộ nhỏ.
WRITE_PROXY = os.environ.get("HARNESS_WRITE_PROXY") == "1"
PROXY_PORT = 18080
WRITE_LOG = "/tmp/.write_log.jsonl"
_START_PROXY = (
    f"(setsid nohup python3 {TOOLS_DIR}/proxy_ghi.py {PROXY_PORT} {WRITE_LOG} >/dev/null 2>&1 &);"
    f" for i in 1 2 3 4 5 6 7 8 9 10; do [ -f {WRITE_LOG}.pid ] && break; sleep 0.2; done; cat {WRITE_LOG}.pid"
)


def pick_skills(instruction: str, files: list[str], *, screen: bool) -> list[str]:
    """Tên các kỹ năng hợp với đề và các tệp có trong container."""
    ext = {f.rsplit(".", 1)[-1].lower() for f in files if "." in f.rsplit("/", 1)[-1]}
    if not screen:  # bài màn hình: tệp nhắc trong đề nằm trên phần mềm, không có trong container
        ext |= {e.lower() for e in re.findall(r"\.(xlsx|pdf|png|jpe?g)\b", instruction, re.I)}
    names = []
    if not screen and re.search(r"https?://", instruction):
        names.append("web")
    if "xlsx" in ext:
        names.append("bang_tinh")
    if "pdf" in ext:
        names.append("pdf")
    if not screen and ext & _IMAGE:
        names.append("anh")
    if len(files) >= MANY_FILES:
        names.append("nhieu_tep")
    # Tắt được bằng HARNESS_QUY_CHE=0 để so A/B trên bộ nhỏ.
    if os.environ.get("HARNESS_QUY_CHE") != "0" and re.search(r"quy (chế|định)|chính sách", instruction, re.I) and re.search(r"duyệt|từ chối|hoàn tiền|hạn mức|mã lý do", instruction, re.I):
        names.append("quy_che")
    return names


async def prepare(environment: BaseEnvironment, instruction: str, deadline: float, *, screen: bool) -> str:
    """Trả về phần kỹ năng nối vào lời nhắc hệ thống; lỗi ở bước chuẩn bị không làm hỏng bài."""
    timeout = max(1, min(_SETUP_TIMEOUT_SEC, int(deadline - time.monotonic())))
    files: list[str] = []
    try:
        res = await environment.exec(
            f"bash -c {shlex.quote(f'mkdir -p {TOOLS_DIR}; find /app -type f -not -path /app/output/\\* 2>/dev/null | head -2000')}", timeout_sec=timeout
        )
        files = [line for line in (res.stdout or "").splitlines() if line.startswith("/app/")]
    except Exception:
        pass  # không liệt kê được thì vẫn chọn kỹ năng theo lời đề
    names = pick_skills(instruction, files, screen=screen)
    if not names:
        return ""
    text = "\n\n" + "\n".join((_HERE / "ky_nang" / f"{n}.md").read_text(encoding="utf-8") for n in names).rstrip()
    try:
        for tool in ["doc.py", "thu_vien.zip", *(["trang.py", "gui.py"] if "web" in names else [])]:
            await asyncio.wait_for(environment.upload_file(_HERE / "cong_cu" / tool, f"{TOOLS_DIR}/{tool}"), timeout)
    except Exception:
        text += _NO_TOOLS
    if WRITE_PROXY and "web" in names:
        await start_write_proxy(environment, timeout)
    return text


async def start_write_proxy(environment: BaseEnvironment, timeout: int) -> bool:
    """Chạy proxy_ghi.py nền trong container; lỗi thì bỏ qua (lệnh shell chỉ dùng proxy khi nó đang chạy)."""
    try:
        await asyncio.wait_for(environment.upload_file(_HERE / "cong_cu" / "proxy_ghi.py", f"{TOOLS_DIR}/proxy_ghi.py"), timeout)
        res = await environment.exec(f"bash -c {shlex.quote(_START_PROXY)}", timeout_sec=min(timeout, 10))
        return (res.stdout or "").strip().isdigit()
    except Exception:
        return False
