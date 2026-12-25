"""Tool schemas and container tool execution."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shlex
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from .screen import ScreenState
    from .trajectory import TrajectoryLogger

SHELL_OUTPUT_LIMIT = 8000
MAX_SHELL_TIMEOUT_SEC = 180
MKDIR_TIMEOUT_SEC = 60
MAX_IMAGE_BYTES = 4 * 1024 * 1024
NOTES_LIMIT = 6000

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "shell",
            "description": "Chạy lệnh bash trong container của task; trả về exit_code, stdout và stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Lệnh bash cần chạy."},
                    "timeout_sec": {"type": "integer", "description": "Timeout tính bằng giây (mặc định 60).", "default": 60},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Ghi tệp UTF-8 (newline '\\n') vào container, tự tạo thư mục cha.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Đường dẫn tệp trong container."},
                    "content": {"type": "string", "description": "Nội dung văn bản cần ghi."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "view_image",
            "description": "Xem tệp ảnh PNG hoặc JPEG (tối đa 4 MB) trong container.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Đường dẫn tệp ảnh trong container."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": "Đọc tệp PDF hoặc mọi PDF trong một thư mục, kể cả bản scan (tự chép chữ). Dùng thay cho pdftotext/pdftoppm/view_image khi đọc PDF.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Đường dẫn tệp PDF hoặc thư mục trong container."},
                    "pages": {"type": "string", "description": "Trang cần đọc, ví dụ \"3\" hoặc \"2-5\"; chỉ dùng với một tệp."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "note",
            "description": "Ghi vào sổ ghi chú của task. Ghi chú luôn hiển thị ở các bước sau, không bị rút gọn.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Quy định, ngoại lệ, số hoặc mã cần dùng, kèm tên tệp và trang."},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "Kết thúc sau khi đã tạo và kiểm tra toàn bộ kết quả đầu ra.",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "Tóm tắt ngắn những gì đã làm và kiểm tra."},
                },
                "required": ["summary"],
            },
        },
    },
]


def truncate_text(text: str, limit: int = SHELL_OUTPUT_LIMIT) -> str:
    """Keep head and tail so the returned string never exceeds `limit` characters."""
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    cut = len(text) - limit
    for _ in range(2):
        marker = f"\n... [đã cắt {cut} ký tự] ...\n"
        if limit <= len(marker):
            return text[:limit]
        cut = len(text) - (limit - len(marker))
    marker = f"\n... [đã cắt {cut} ký tự] ...\n"
    if limit <= len(marker):
        return text[:limit]
    keep = limit - len(marker)
    head = keep // 2
    tail = keep - head
    return f"{text[:head]}{marker}{text[-tail:] if tail else ''}"


def _exec_timeout(requested: int, deadline: float) -> int | None:
    rem = deadline - time.monotonic()
    if rem <= 0:
        return None
    return max(1, min(requested, int(rem)))


async def _run_shell(args: dict[str, Any], environment: BaseEnvironment, deadline: float) -> tuple[str, bool]:
    if extra := sorted(set(args) - {"command", "timeout_sec"}):
        return f"Error (shell): tham số không hợp lệ: {', '.join(extra)}", False
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return "Error (shell): thiếu chuỗi `command` hợp lệ.", False
    raw_timeout = 60 if args.get("timeout_sec") is None else args.get("timeout_sec")
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)) or raw_timeout <= 0:
        return "Error (shell): `timeout_sec` phải là số dương.", False
    requested = min(max(1, int(raw_timeout)), MAX_SHELL_TIMEOUT_SEC)
    if (timeout := _exec_timeout(requested, deadline)) is None:
        return "Error (shell): đã hết thời gian thực hiện.", False
    res = await environment.exec(f"bash -c {shlex.quote(command)}", timeout_sec=timeout)
    out = f"exit_code: {res.return_code}\nstdout:\n{res.stdout or ''}\nstderr:\n{res.stderr or ''}"
    return truncate_text(out, SHELL_OUTPUT_LIMIT), False


async def _write_file(args: dict[str, Any], environment: BaseEnvironment, deadline: float) -> tuple[str, bool]:
    if extra := sorted(set(args) - {"path", "content"}):
        return f"Error (write_file): tham số không hợp lệ: {', '.join(extra)}", False
    path, content = args.get("path"), args.get("content")
    if not isinstance(path, str) or not path.strip() or path.endswith("/"):
        return "Error (write_file): thiếu đường dẫn tệp `path` hợp lệ.", False
    if not isinstance(content, str):
        return "Error (write_file): thiếu chuỗi `content`.", False
    parent = PurePosixPath(path).parent.as_posix()
    if parent not in ("", ".", "/"):
        if (timeout := _exec_timeout(MKDIR_TIMEOUT_SEC, deadline)) is None:
            return "Error (write_file): đã hết thời gian thực hiện.", False
        mk = await environment.exec(f"mkdir -p {shlex.quote(parent)}", timeout_sec=timeout)
        if mk.return_code != 0:
            return f"Error (write_file): mkdir {parent} lỗi (exit {mk.return_code}): {mk.stderr or mk.stdout or ''}", False
    if time.monotonic() >= deadline:
        return "Error (write_file): đã hết thời gian thực hiện.", False
    fd, tmp_name = tempfile.mkstemp(prefix="vnpt_wf_")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        await environment.upload_file(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return f"OK: đã ghi {len(content.encode('utf-8'))} bytes vào {path}", False


async def _view_image(
    args: dict[str, Any], environment: BaseEnvironment, deadline: float
) -> tuple[str | list[dict[str, Any]], bool]:
    if extra := sorted(set(args) - {"path"}):
        return f"Error (view_image): tham số không hợp lệ: {', '.join(extra)}", False
    path = args.get("path")
    if not isinstance(path, str) or not path.strip() or path.endswith("/"):
        return "Error (view_image): thiếu đường dẫn tệp `path` hợp lệ.", False
    if (rem := deadline - time.monotonic()) <= 0:
        return "Error (view_image): đã hết thời gian thực hiện.", False
    fd, tmp_name = tempfile.mkstemp(prefix="vnpt_img_")
    tmp_path = Path(tmp_name)
    try:
        os.close(fd)
        try:
            await asyncio.wait_for(environment.download_file(path, tmp_path), timeout=rem)
        except asyncio.TimeoutError:
            return "Error (view_image): đã hết thời gian thực hiện.", False
        if (size := tmp_path.stat().st_size) > MAX_IMAGE_BYTES:
            return f"Error (view_image): tệp {path} vượt quá 4 MB ({size} bytes); hãy dùng `convert` để thu nhỏ hoặc chuyển đổi trước.", False
        data = tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    else:
        return f"Error (view_image): {path} không phải ảnh PNG hay JPEG; hãy dùng `convert` để chuyển sang PNG/JPEG hoặc thu nhỏ trước.", False
    b64 = base64.b64encode(data).decode("ascii")
    return [
        {"type": "text", "text": f"Ảnh {path}"},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ], False


def _note(args: dict[str, Any], notes: list[str]) -> tuple[str, bool]:
    if extra := sorted(set(args) - {"text"}):
        return f"Error (note): tham số không hợp lệ: {', '.join(extra)}", False
    text = args.get("text")
    if not isinstance(text, str) or not (entry := text.strip()):
        return "Error (note): thiếu chuỗi `text` hợp lệ.", False
    used = sum(len(n) for n in notes) + len(entry)
    if used > NOTES_LIMIT:
        return "Error (note): sổ đã đầy; chỉ ghi ngắn gọn điều còn thiếu.", False
    notes.append(entry)
    return f"OK: đã ghi ({used}/{NOTES_LIMIT} ký tự).", False


def _finish(args: dict[str, Any]) -> tuple[str, bool]:
    if extra := sorted(set(args) - {"summary"}):
        return f"Error (finish): tham số không hợp lệ: {', '.join(extra)}", False
    summary = args.get("summary")
    if not isinstance(summary, str):
        return "Error (finish): thiếu chuỗi `summary`.", False
    return f"Đã kết thúc: {summary}", True


async def execute_tool(
    name: str,
    raw_arguments: str | None,
    environment: BaseEnvironment,
    deadline: float,
    client: AsyncOpenAI | None = None,
    model: str = "",
    trajectory: TrajectoryLogger | None = None,
    doc_cache: dict[tuple[str, int], str] | None = None,
    doc_counts: dict[str, int] | None = None,
    notes: list[str] | None = None,
    screen_state: ScreenState | None = None,
) -> tuple[str | list[dict[str, Any]], bool]:
    """Parse and run a tool call; return `(output, finished)` without crashing on bad inputs or exec errors."""
    if name != "finish" and time.monotonic() >= deadline:
        return f"Error ({name}): đã hết thời gian thực hiện.", False
    try:
        args = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError as exc:
        return f"Error ({name}): JSON tham số không hợp lệ: {exc}", False
    if not isinstance(args, dict):
        return f"Error ({name}): tham số phải là JSON object.", False
    try:
        if name == "shell":
            return await _run_shell(args, environment, deadline)
        if name == "write_file":
            return await _write_file(args, environment, deadline)
        if name == "view_image":
            return await _view_image(args, environment, deadline)
        if name == "read_document":
            if client is None or trajectory is None:
                return "Error (read_document): thiếu client hoặc trajectory.", False
            from .documents import read_document

            return await read_document(
                args,
                environment,
                deadline,
                client=client,
                model=model,
                trajectory=trajectory,
                cache=doc_cache if doc_cache is not None else {},
                page_counts=doc_counts if doc_counts is not None else {},
            )
        if name == "note":
            return _note(args, notes if notes is not None else [])
        if name == "screen" and screen_state is not None:
            from .screen import run_screen

            return await run_screen(args, environment, deadline, screen_state)
        if name == "finish":
            return _finish(args)
        avail = "shell, write_file, view_image, read_document, note, finish" + (", screen" if screen_state is not None else "")
        return f"Error: không có tool {name!r}; chỉ dùng {avail}.", False
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return f"Error ({name}): {type(exc).__name__}: {exc}", False
