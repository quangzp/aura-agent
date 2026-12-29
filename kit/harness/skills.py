"""Chuẩn bị theo loại bài: đưa script dùng chung vào container và chọn kỹ năng nạp vào lời nhắc."""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import giao_viec, khao_sat, muc_luc, subagent

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

_HERE = Path(__file__).resolve().parent
SKILL_DIR = _HERE / "ky_nang"
TOOLS_DIR = "/tmp/cong_cu"
# Từ chừng này tệp trở lên thì đọc từng tệp là quá tốn lượt.
MANY_FILES = 8
_SETUP_TIMEOUT_SEC = 30
_NO_TOOLS = "\n(Không nạp được /tmp/cong_cu ở bài này: dùng `curl`, `unzip`, `pdftotext` và Python thuần thay thế.)"
_IMAGE = {"png", "jpg", "jpeg"}
_TEXT_DATA = {"log", "gz", "conf", "ini", "yaml", "yml", "env", "cfg", "json", "txt"}
# Hướng làm theo đặc điểm của bài (không theo câu chữ nghiệp vụ). Tắt hết bằng HARNESS_PLAYBOOKS=0, hoặc chỉ bật vài cái: "web_policy,gui".
PLAYBOOKS = ("web_policy", "doi_chieu", "gui", "tep")
_PB_ENV = os.environ.get("HARNESS_PLAYBOOKS")
ENABLED_PLAYBOOKS = set(PLAYBOOKS) if _PB_ENV is None else {x.strip() for x in _PB_ENV.split(",") if x.strip()} & set(PLAYBOOKS)
_OUT_RE = re.compile(r"/app/output/[\w./-]*")
# Proxy ghi log thao tác ghi và chặn gửi lại y hệt ở bài web. Tắt mặc định cho tới khi đo xong trên bộ nhỏ.
WRITE_PROXY = os.environ.get("HARNESS_WRITE_PROXY") == "1"
PROXY_PORT = 18080
WRITE_LOG = "/tmp/.write_log.jsonl"
_START_PROXY = (
    f"(setsid nohup python3 {TOOLS_DIR}/proxy_ghi.py {PROXY_PORT} {WRITE_LOG} >/dev/null 2>&1 &);"
    f" for i in 1 2 3 4 5 6 7 8 9 10; do [ -f {WRITE_LOG}.pid ] && break; sleep 0.2; done; cat {WRITE_LOG}.pid"
)


def strip_block(text: str, tag: str) -> str:
    """Gỡ các khối <!-- tag --> ... <!-- /tag --> khỏi lời nhắc."""
    return re.sub(rf"\n?<!-- {tag} -->.*?<!-- /{tag} -->\n?", "\n", text, flags=re.S)


def features(instruction: str, files: list[str], *, screen: bool) -> dict:
    """Đặc điểm hạ tầng của bài: có màn hình, có web, loại tệp vào, loại đầu ra. Không dựa vào từ nghiệp vụ."""
    ext = {f.rsplit(".", 1)[-1].lower() for f in files if "." in f.rsplit("/", 1)[-1]}
    if not screen:
        ext |= {e.lower() for e in re.findall(r"\.(xlsx|pdf|png|jpe?g|docx|csv)\b", instruction, re.I)}
    outs = {o.rstrip(".,;:") for o in _OUT_RE.findall(instruction or "")}
    out_dir = any(o.endswith("/") or "." not in o.rsplit("/", 1)[-1] for o in outs if o.rstrip("/") != "/app/output")
    dirs: dict[str, int] = {}
    for f in files:
        if f.rsplit(".", 1)[-1].lower() in (_IMAGE | {"pdf", "csv"}):
            d = f.rsplit("/", 1)[0]
            dirs[d] = dirs.get(d, 0) + 1
    return {
        "screen": screen,
        "web": bool(not screen and re.search(r"https?://", instruction or "")),
        "ext": ext,
        "out_json": any(o.endswith(".json") for o in outs),
        "out_dir": out_dir,
        "doc_set": any(n >= 2 for n in dirs.values()) or bool(ext & _IMAGE),
    }


def pick_playbooks(feat: dict) -> list[str]:
    """Các hướng làm ghép được; bài lai nạp nhiều cái, không khớp cái nào thì chỉ có nguyên tắc chung."""
    names = []
    if feat["web"] and feat["out_json"] and feat["ext"] & {"pdf", "docx", "xlsx", "csv"}:
        names.append("web_policy")
    if feat["web"] and feat["doc_set"]:
        names.append("doi_chieu")
    if feat["screen"] and feat["out_json"]:
        names.append("gui")
    if not feat["web"] and not feat["screen"] and (feat["out_dir"] or feat["ext"] & _TEXT_DATA):
        names.append("tep")
    return [n for n in names if n in ENABLED_PLAYBOOKS]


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
    split = giao_viec.applies(screen) and len(files) >= giao_viec.MIN_FILES
    if len(files) >= MANY_FILES and not split:
        names.append("nhieu_tep")
    if subagent.ENABLED and not split and not screen and len(files) >= subagent.MIN_FILES:
        names.append("chia_doc")
    # Tắt được bằng HARNESS_QUY_CHE=0 để so A/B trên bộ nhỏ.
    if os.environ.get("HARNESS_QUY_CHE") != "0" and re.search(r"quy (chế|định)|chính sách", instruction, re.I) and re.search(r"duyệt|từ chối|hoàn tiền|hạn mức|mã lý do", instruction, re.I):
        names.append("quy_che")
    pbs = pick_playbooks(features(instruction, files, screen=screen))
    # Hướng làm có ra quyết định từng mục thì dùng chung bước lập kế hoạch và người duyệt của quy_che.
    if pbs and set(pbs) & {"web_policy", "doi_chieu", "gui"} and "quy_che" not in names and os.environ.get("HARNESS_QUY_CHE") != "0":
        names.append("quy_che")
    return names + [f"pb_{n}" for n in pbs]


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
    split = giao_viec.applies(screen) and len(files) >= giao_viec.MIN_FILES
    if not names and not split and not (muc_luc.ENABLED and not screen and len(files) >= (khao_sat.MIN_FILES if khao_sat.ENABLED else muc_luc.MIN_FILES)):
        return ""
    text = "\n\n" + "\n".join((SKILL_DIR / f"{n}.md").read_text(encoding="utf-8") for n in names).rstrip()
    try:
        for tool in ["doc.py", "thu_vien.zip", *(["trang.py", "gui.py"] if "web" in names else []), *(["tinh.py"] if split else [])]:
            await asyncio.wait_for(environment.upload_file(_HERE / "cong_cu" / tool, f"{TOOLS_DIR}/{tool}"), timeout)
        if split:  # tinh.py dùng chung bộ soi dạng số với harness
            await asyncio.wait_for(environment.upload_file(_HERE / "so_vn.py", f"{TOOLS_DIR}/so_vn.py"), timeout)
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
