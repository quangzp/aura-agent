"""Tool schemas and container tool execution."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shlex
import tempfile
import time
import unicodedata
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from .llm import ModelPool
    from .screen import ScreenState
    from .trajectory import TrajectoryLogger

SHELL_OUTPUT_LIMIT = 8000
MAX_SHELL_TIMEOUT_SEC = 180
MKDIR_TIMEOUT_SEC = 60
MAX_IMAGE_BYTES = 4 * 1024 * 1024
NOTES_LIMIT = 6000
# Mục ghi chú mở đầu bằng chữ này chỉ giữ bản mới nhất, để tiến độ cũ không làm model hiểu sai.
PROGRESS = "TIẾN ĐỘ"
# Số ảnh giữ trong hội thoại: ảnh chụp màn hình chỉ cần bản mới nhất, ảnh tài liệu thì hay phải đối chiếu nhiều tấm.
KEEP_SCREEN_IMAGES = 2
KEEP_FILE_IMAGES = 6
# Mở đầu mọi đoạn thay thế khi rút gọn hội thoại; lệnh ghi có dấu này là model chép lại đoạn thay thế, không phải nội dung thật.
RUT_GON = "[RUT_GON:"
_TEP_CHU_RE = re.compile(r"(?i)\.(json|jsonl|csv|tsv|txt|md|py|xlsx|xlsm|docx|html?|xml|ya?ml|log|eml)$")
_REREAD_RE = re.compile(r"đọc lại: ([^\]|]+)")
# Để script của model dùng được co_ban.py và openpyxl; container không cài sẵn.
_PYTHONPATH = "export PYTHONPATH=/tmp/cong_cu/thu_vien.zip:/tmp/cong_cu${PYTHONPATH:+:$PYTHONPATH}\n"
# Model hay gõ tên công cụ như một lệnh shell.
_TOOL_AS_CMD_RE = re.compile(r"(?:^|&&|\|\||[;\n])\s*(view_image|read_document|read_file|write_file|note|finish|screen)\s")
# Phần lệnh chạy trước (có thể trống) rồi tới một lời gọi đọc tệp ở cuối, ví dụ "convert a.png b.png && view_image b.png".
_READ_CMD_RE = re.compile(r"(?s)(?:(.*?)(?:&&|;|\n))?\s*(view_image|read_document|read_file)\s+([^\s;|&<>]+)\s*")
CUT_NOTE = "\n[Kết quả dài nên phần giữa đã bị cắt, bạn CHƯA thấy phần đó. Đừng đoán: lọc lại bằng grep, sed -n hoặc script rồi xem tiếp.]"
_GUI_BYPASS_RE = re.compile(r"(?i:\w\.local(?![\w-]))|\.gui_token")
_GUI_BYPASS_ERR = (
    "Error ({name}): bài này chỉ được làm qua màn hình. "
    "Dùng công cụ `screen` để xem và thao tác, không gọi địa chỉ .local hay token bằng lệnh."
)


def gui_bypass(text: str) -> bool:
    """Kiểm tra chuỗi có chạm tới tên miền .local hoặc tệp .gui_token không."""
    return bool(_GUI_BYPASS_RE.search(text))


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
    if isinstance(raw_timeout, str) and re.fullmatch(r"\s*\d+(\.\d+)?\s*", raw_timeout):
        raw_timeout = float(raw_timeout)
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)) or raw_timeout <= 0:
        return "Error (shell): `timeout_sec` phải là số dương.", False
    requested = min(max(1, int(raw_timeout)), MAX_SHELL_TIMEOUT_SEC)
    if (timeout := _exec_timeout(requested, deadline)) is None:
        return "Error (shell): đã hết thời gian thực hiện.", False
    res = await environment.exec(f"bash -c {shlex.quote(_PYTHONPATH + command)}", timeout_sec=timeout)
    full = f"exit_code: {res.return_code}\nstdout:\n{res.stdout or ''}\nstderr:\n{res.stderr or ''}"
    out = full if len(full) <= SHELL_OUTPUT_LIMIT else truncate_text(full, SHELL_OUTPUT_LIMIT - len(CUT_NOTE)) + CUT_NOTE
    # Harbor gộp stderr vào stdout nên phải tìm ở cả hai.
    if "command not found" in full and (m := _TOOL_AS_CMD_RE.search(command)):
        out += f"\n[`{m[1]}` là công cụ riêng, không phải lệnh shell: gọi thẳng công cụ đó.]"
    return out, False


def _redirect(name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Đưa lời gọi đọc tệp bị gọi sai chỗ về đúng công cụ; lời gọi khác giữ nguyên."""
    if name == "shell" and isinstance(cmd := args.get("command"), str) and (m := _READ_CMD_RE.fullmatch(cmd)) and not m[1]:
        name, args = m[2], {"path": m[3].strip("'\"")}
    if name == "read_file" and isinstance(path := args.get("path"), str) and path.strip():
        low = path.lower()
        if low.endswith(".pdf"):
            return "read_document", {"path": path}
        if low.endswith((".png", ".jpg", ".jpeg")):
            return "view_image", {"path": path}
        q = shlex.quote(path)
        return "shell", {"command": f"python3 /tmp/cong_cu/doc.py {q} 2>/dev/null || cat {q}"}
    return name, args


def _stub_error(name: str, args: dict[str, Any]) -> str | None:
    """Lỗi trả về khi model gửi lại đoạn đã rút gọn thay cho nội dung thật; None nếu không phải."""
    text = args.get({"write_file": "content", "shell": "command"}.get(name, ""))
    if not isinstance(text, str) or RUT_GON not in text:
        return None
    m = _REREAD_RE.search(text)
    hint = f"Đọc lại bản gốc ở {m[1].strip()}" if m else "Đọc lại tệp gốc trên đĩa hoặc viết lại từ đầu"
    return (
        f'Error ({name}): nội dung có dấu rút gọn "{RUT_GON}" của hệ thống nên chưa ghi hay chạy gì. '
        f"Đây không phải nội dung thật. {hint}, rồi gửi lại bản đầy đủ."
    )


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
    args: dict[str, Any], environment: BaseEnvironment, deadline: float, keep: int = KEEP_FILE_IMAGES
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
        {"type": "text", "text": f"Ảnh {path}\nHội thoại chỉ giữ {keep} ảnh gần nhất: ghi ngay bằng `note` những gì cần dùng từ ảnh này."},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ], False


def is_progress(entry: str) -> bool:
    return unicodedata.normalize("NFC", entry).lstrip("*#- ").upper().startswith(PROGRESS)


def _note(args: dict[str, Any], notes: list[str]) -> tuple[str, bool]:
    if extra := sorted(set(args) - {"text"}):
        return f"Error (note): tham số không hợp lệ: {', '.join(extra)}", False
    text = args.get("text")
    if not isinstance(text, str) or not (entry := text.strip()):
        return "Error (note): thiếu chuỗi `text` hợp lệ.", False
    kept = [n for n in notes if not is_progress(n)] if is_progress(entry) else notes
    used = sum(len(n) for n in kept) + len(entry)
    if used > NOTES_LIMIT:
        return "Error (note): sổ đã đầy; chỉ ghi ngắn gọn điều còn thiếu.", False
    replaced = ", thay mục TIẾN ĐỘ cũ" if len(kept) < len(notes) else ""
    notes[:] = [*kept, entry]
    return f"OK: đã ghi{replaced} ({used}/{NOTES_LIMIT} ký tự).", False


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
    pool: ModelPool | None = None,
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
    name, args = _redirect(name, args)
    if err := _stub_error(name, args):
        # Đưa luôn bản gốc: model gửi lại được ngay, khỏi mất một lượt đọc.
        if m := _REREAD_RE.search(str(args.get("content") or args.get("command"))):
            try:
                goc, _ = await _run_shell({"command": f"cat {shlex.quote(m[1].strip())}", "timeout_sec": 10}, environment, deadline)
                if goc.startswith("exit_code: 0"):
                    err += f"\nBản gốc đang có trên đĩa (muốn sửa vài chỗ thì dùng python hoặc sed, khỏi gửi lại cả tệp):\n{goc}"
            except Exception:
                pass
        return err, False
    try:
        if name == "shell":
            if screen_state is not None and screen_state.http and isinstance(cmd := args.get("command"), str) and gui_bypass(cmd):
                return _GUI_BYPASS_ERR.format(name=name), False
            if isinstance(cmd := args.get("command"), str) and (m := _READ_CMD_RE.fullmatch(cmd)) and m[1] and "<<" not in m[1] and m[3].strip("'\"").startswith("/"):
                # Chạy phần lệnh đứng trước; chạy được thì đọc tệp luôn trong cùng lượt.
                before, _ = await _run_shell({**args, "command": m[1]}, environment, deadline)
                if not before.startswith("exit_code: 0\n"):
                    return before, False
                return await execute_tool(
                    m[2], json.dumps({"path": m[3].strip("'\"")}), environment, deadline, client, model, trajectory,
                    doc_cache, doc_counts, notes, screen_state, pool,
                )
            return await _run_shell(args, environment, deadline)
        if name == "write_file":
            if screen_state is not None and screen_state.http and isinstance(content := args.get("content"), str) and gui_bypass(content):
                return _GUI_BYPASS_ERR.format(name=name), False
            return await _write_file(args, environment, deadline)
        if name == "view_image":
            return await _view_image(args, environment, deadline, KEEP_FILE_IMAGES if screen_state is None else KEEP_SCREEN_IMAGES)
        if name == "read_document":
            if client is None or trajectory is None:
                return "Error (read_document): thiếu client hoặc trajectory.", False
            from .documents import read_document

            path = args.get("path")
            if isinstance(path, str) and _TEP_CHU_RE.search(path):
                q = shlex.quote(path)
                return await _run_shell({"command": f"python3 /tmp/cong_cu/doc.py {q} 2>/dev/null || cat {q}"}, environment, deadline)
            return await read_document(
                args,
                environment,
                deadline,
                client=client,
                model=model,
                trajectory=trajectory,
                cache=doc_cache if doc_cache is not None else {},
                page_counts=doc_counts if doc_counts is not None else {},
                pool=pool,
            )
        if name == "note":
            return _note(args, notes if notes is not None else [])
        if name == "screen_read" and screen_state is not None and screen_state.http:
            name, args = "screen", {"actions": [], "read": args.get("marks") or []}
        if name == "screen" and screen_state is not None:
            from .screen import run_screen

            vision = {"client": client, "model": model, "pool": pool, "trajectory": trajectory} if client is not None and pool is not None else None
            return await run_screen(args, environment, deadline, screen_state, vision)
        if name == "finish":
            return _finish(args)
        avail = "shell, write_file, view_image, read_document, note, finish" + (", screen" if screen_state is not None else "")
        return f"Error: không có tool {name!r}; chỉ dùng {avail}.", False
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return f"Error ({name}): {type(exc).__name__}: {exc}", False
