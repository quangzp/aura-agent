"""Chuẩn bị theo loại bài: đưa script dùng chung vào container và chọn kỹ năng nạp vào lời nhắc."""
from __future__ import annotations

import asyncio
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
    return text
