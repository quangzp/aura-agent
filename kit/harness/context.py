"""Conversation history compaction preserving message structure and tool_call_id pairing."""
from __future__ import annotations

import json
import re
from typing import Any

from .tools import RUT_GON, truncate_text

TOOL_PLACEHOLDER = "[kết quả tool cũ đã được rút gọn]"
DOC_PLACEHOLDER = "[kết quả read_document cũ đã rút gọn; bản chép chữ còn trong /tmp/doc_text/]"
KEEP_DOC_RESULTS = 4
IMAGE_PLACEHOLDER = "[ảnh cũ đã bỏ khỏi lịch sử]"
REOPENED_PLACEHOLDER = "[ảnh này được mở lại ở lượt sau]"
SAVED_IMAGE_PREFIX = "[bản chép chữ của ảnh "
SAVED_IMAGE_CHARS = 1500
# Dòng đầu của kết quả view_image; đường dẫn dùng để nhận ra ảnh khi bỏ khỏi hội thoại.
IMAGE_LABEL = "Ảnh "
SHELL_DIR = "/tmp/shell_out"
# Dòng đầu kết quả của chia_doc và giao_viec có số tệp đã đọc và chỗ lưu bảng (subagent.RESULT_MARK).
SUB_TABLE_PREFIX = ("[chia_doc]", "[giao_viec]")
# Kết quả ngắn hơn mức này để nguyên: thay bằng đoạn trích cũng không ngắn đi.
KEEP_SHELL_CHARS = 800
_LINE_CHARS = 200
_LONG_ARGS = 1000
_LONG_VALUE = 400
_SHELL_RE = re.compile(r"exit_code: (-?\d+)\nstdout:\n(.*)", re.S)
_DEF_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s+(\w+)", re.M)


def _serialized_len(messages: list[dict[str, Any]]) -> int:
    return len(json.dumps(messages, ensure_ascii=False))


def _has_image(msg: dict[str, Any]) -> bool:
    content = msg.get("content")
    return isinstance(content, list) and any(
        isinstance(part, dict) and part.get("type") == "image_url" for part in content
    )


def _texts(msg: dict[str, Any]) -> list[str]:
    return [p["text"] for p in msg["content"] if isinstance(p, dict) and p.get("type") == "text"]


def file_image(msg: dict[str, Any]) -> tuple[str, str] | None:
    """`(đường dẫn, data URL)` nếu tin nhắn là ảnh tệp do view_image trả về và còn trong hội thoại."""
    if not _has_image(msg) or not (texts := _texts(msg)) or not texts[0].startswith(IMAGE_LABEL + "/"):
        return None
    url = next(p["image_url"]["url"] for p in msg["content"] if p.get("type") == "image_url")
    return texts[0].split("\n", 1)[0][len(IMAGE_LABEL) :], url


def expiring_images(messages: list[dict[str, Any]], keep: int) -> list[dict[str, Any]]:
    """Các tin nhắn có ảnh mà `drop_old_images` sẽ bỏ ảnh."""
    found = [msg for msg in messages if _has_image(msg)]
    return found[: max(0, len(found) - keep)]


def drop_reopened_images(messages: list[dict[str, Any]]) -> bool:
    """Ảnh tệp mở lại y hệt thì chỉ giữ lần mới nhất, để không đẩy ảnh khác ra khỏi hội thoại."""
    seen: set[tuple[str, str]] = set()
    changed = False
    for msg in reversed(messages):
        if (key := file_image(msg)) is None:
            continue
        if key in seen:
            msg["content"] = f"{IMAGE_LABEL}{key[0]}\n{REOPENED_PLACEHOLDER}"
            changed = True
        seen.add(key)
    return changed


def drop_old_images(messages: list[dict[str, Any]], keep: int = 2, saved: dict[tuple[str, str], tuple[str, str]] | None = None) -> bool:
    """Drop images beyond the `keep` most recent, keeping their text followed by `IMAGE_PLACEHOLDER`.

    `saved` là bản chép chữ đã có của từng ảnh tệp: `(đường dẫn, data URL)` tới `(chữ, tệp .txt)`; ảnh có bản chép thì thay bằng chữ.
    """
    dropped = expiring_images(messages, keep)
    for msg in dropped:
        key = file_image(msg)
        if key is not None and saved and key in saved:
            text, txt_path = saved[key]
            where = f": {txt_path}" if txt_path else ""
            msg["content"] = f"{SAVED_IMAGE_PREFIX}{key[0]}{where}]\n{truncate_text(text, SAVED_IMAGE_CHARS)}"
        else:
            msg["content"] = "\n".join([*_texts(msg), IMAGE_PLACEHOLDER])
    return bool(dropped)


def _calls(messages: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """Các cặp `(lời gọi, tin nhắn kết quả)` theo thứ tự trong hội thoại."""
    found = []
    for i, msg in enumerate(messages):
        if msg.get("role") != "assistant":
            continue
        results = {}
        for reply in messages[i + 1 :]:
            if reply.get("role") != "tool":
                break
            results[reply.get("tool_call_id")] = reply
        found += [(tc, results.get(tc.get("id"))) for tc in msg.get("tool_calls") or []]
    return found


def _cutoff(messages: list[dict[str, Any]], keep_recent_tools: int) -> int:
    """Vị trí mà mọi tin nhắn đứng trước đều được rút gọn; 0 nếu chưa có gì để rút."""
    tools = [i for i, msg in enumerate(messages) if msg.get("role") == "tool"]
    if len(tools) <= keep_recent_tools:
        return 0
    return tools[-keep_recent_tools] if keep_recent_tools > 0 else len(messages)


def _cut_middle(line: str, limit: int) -> str:
    """Cắt ở giữa để còn cả đầu lẫn đuôi dòng."""
    if len(line) <= limit:
        return line
    head = (limit - 1) // 2
    return f"{line[:head]}…{line[head + 1 - limit:]}"


def _excerpt(lines: list[str]) -> str:
    """Trích không quá KEEP_SHELL_CHARS ký tự: 8 dòng cuối trước, vì lỗi và kết quả nằm ở đó, còn chỗ mới tới 2 dòng đầu."""
    each = KEEP_SHELL_CHARS // len(lines) - 3 if len(lines) <= 3 else _LINE_CHARS
    lines = [_cut_middle(line, each) for line in lines]
    n_tail = 8 if len(lines) > 10 else len(lines)
    left = KEEP_SHELL_CHARS - 2  # chừa chỗ cho dòng "…"
    tail: list[str] = []
    for line in reversed(lines[-n_tail:]):
        if len(line) + 1 > left:
            break
        tail.insert(0, line)
        left -= len(line) + 1
    head: list[str] = []
    for line in lines[: min(2, len(lines) - len(tail))]:
        if len(line) + 1 > left:
            break
        head.append(line)
        left -= len(line) + 1
    gap = ["…"] if len(head) + len(tail) < len(lines) else []
    return "\n".join([*head, *gap, *tail])


def _shell_stub(content: str, path: str | None) -> str:
    """Đoạn thay cho một kết quả shell cũ; trả lại nguyên bản nếu không ngắn hơn."""
    if len(content) <= KEEP_SHELL_CHARS or content.startswith(RUT_GON) or not (m := _SHELL_RE.match(content)):
        return content
    body = "\n".join(m[2].rsplit("\nstderr:\n", 1))
    lines = [line.rstrip() for line in body.splitlines() if line.strip()]
    where = f" | đọc lại: {path}" if path else ""
    stub = f"{RUT_GON} shell | exit={m[1]} | {len(lines)} dòng{where}]"
    if lines:
        stub += "\n" + _excerpt(lines)
    return stub if len(stub) < len(content) else content


def _text_stub(text: str, where: str = "") -> str:
    names = _DEF_RE.findall(text)
    funcs = f" | hàm: {', '.join(names[:8])}{', …' if len(names) > 8 else ''}" if names else ""
    return f"{RUT_GON} {text.count(chr(10)) + 1} dòng{funcs}{where}]"


def _shorten(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shorten(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten(v) for v in value]
    if isinstance(value, str) and len(value) > _LONG_VALUE and RUT_GON not in value:
        return _text_stub(value)
    return value


def _args_stub(name: str, raw: str, result: Any, path: str | None) -> str:
    """Tham số cũ quá dài: giữ mọi khóa và giá trị ngắn, chỉ thay phần ruột dài, để model không học theo lời gọi sai mẫu."""
    try:
        args = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(args, dict):
        return raw
    key = {"write_file": "content", "shell": "command", "note": "text"}.get(name, "")
    text = args.get(key)
    if isinstance(text, str) and len(text) > _LONG_VALUE and RUT_GON not in text:
        if name == "write_file":
            saved = isinstance(result, str) and result.startswith("OK:")
            args[key] = _text_stub(text, f" | đọc lại: {args.get('path')}" if saved else "")
        elif name == "shell":
            args[key] = f"{text[:150]} {_text_stub(text, f' | đọc lại: {path}' if path else '')}"
        else:
            args[key] = _text_stub(text, " | đã có trong sổ ghi chú")
    short = json.dumps(_shorten(args), ensure_ascii=False)
    return short if len(short) < len(raw) else raw


def shell_to_save(messages: list[dict[str, Any]], keep_recent_tools: int = 6, saved: dict[str, str] | None = None) -> dict[str, str]:
    """`tool_call_id` tới lệnh và kết quả đầy đủ của các lượt shell mà `compact_history` sắp rút gọn và chưa lưu."""
    texts = {}
    for tc, reply in _calls(messages[: _cutoff(messages, keep_recent_tools)]):
        fn = tc.get("function") or {}
        raw, content = fn.get("arguments") or "", (reply or {}).get("content")
        if fn.get("name") != "shell" or tc.get("id") in (saved or {}) or not isinstance(content, str):
            continue
        # Lệnh dài cũng phải lưu dù kết quả ngắn: script viết thẳng trong lệnh không nằm ở tệp nào khác.
        if (len(raw) > _LONG_ARGS or _shell_stub(content, None) != content) and RUT_GON not in raw and not content.startswith(RUT_GON):
            texts[tc["id"]] = f"$ {json.loads(raw).get('command', '')}\n\n{content}"
    return texts


def compact_history(
    messages: list[dict[str, Any]], keep_recent_tools: int = 6, *, keep_images: bool = False, saved: dict[str, str] | None = None
) -> bool:
    """Compact old `tool` contents and long `assistant` tool arguments older than kept tool messages.

    `keep_images` để nguyên ảnh còn trong hội thoại; số ảnh đã có `drop_old_images` giới hạn.
    `saved` là `tool_call_id` tới tệp trong container giữ bản đầy đủ của lượt shell đó.
    """
    cutoff = _cutoff(messages, keep_recent_tools)
    if not cutoff:
        return False
    saved = saved or {}
    doc_indices = [i for i, msg in enumerate(messages) if msg.get("role") == "tool" and str(msg.get("content")).startswith("[read_document]")]
    kept_docs = set(doc_indices[-KEEP_DOC_RESULTS:])
    names: dict[int, str] = {}
    changed = False
    for tc, reply in _calls(messages[:cutoff]):
        fn = tc.get("function")
        # Kết quả còn trong nhóm mới giữ lại thì lệnh cũng chưa rút: rút sớm là mất chỗ đọc lại.
        if not isinstance(fn, dict) or reply is None:
            continue
        names[id(reply)] = fn.get("name") or ""
        if len(raw := fn.get("arguments") or "") > _LONG_ARGS:
            fn["arguments"] = _args_stub(fn.get("name") or "", raw, reply.get("content"), saved.get(tc.get("id")))
            changed = changed or fn["arguments"] != raw
    for i, msg in enumerate(messages[:cutoff]):
        if msg.get("role") != "tool" or (keep_images and _has_image(msg)):
            continue
        content = msg.get("content")
        if str(content).startswith(SAVED_IMAGE_PREFIX):
            new = content.split("\n", 1)[0]
        elif i in kept_docs or content == DOC_PLACEHOLDER:
            continue
        elif i in doc_indices:
            new = DOC_PLACEHOLDER
        elif isinstance(content, str) and _SHELL_RE.match(content):
            new = _shell_stub(content, saved.get(msg.get("tool_call_id")))
        elif isinstance(content, str) and content.startswith(SUB_TABLE_PREFIX):
            new = content.split("\n\n", 1)[0]  # giữ cả danh sách tệp chưa đọc
        elif isinstance(content, str) and names.get(id(msg)) != "screen" and (len(content) <= KEEP_SHELL_CHARS or content.startswith(RUT_GON)):
            continue
        else:
            new = TOOL_PLACEHOLDER
        changed = changed or new != content
        msg["content"] = new
    return changed


def _split_turns(tail: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group messages into atomic units so assistant(tool_calls) and its tool replies stay together."""
    units: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(tail):
        msg = tail[i]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            unit = [msg]
            i += 1
            while i < len(tail) and tail[i].get("role") == "tool":
                unit.append(tail[i])
                i += 1
            units.append(unit)
        else:
            units.append([msg])
            i += 1
    return units


def compact_hard(messages: list[dict[str, Any]], *, drop_turns: bool = False) -> bool:
    """Aggressive compaction for context-length 400 errors; returns True only if serialized history got shorter."""
    before_len = _serialized_len(messages)
    compact_history(messages, keep_recent_tools=2)
    for msg in messages:
        if msg.get("role") == "tool" and isinstance(content := msg.get("content"), str) and len(content) > 1500:
            msg["content"] = truncate_text(content, 1500)
    after_len = _serialized_len(messages)
    if (drop_turns or after_len == before_len or after_len > before_len * 0.75) and len(messages) > 2:
        units = _split_turns(messages[2:])
        if len(units) > 1:
            drop = max(1, len(units) // 2)
            messages[2:] = [m for unit in units[drop:] for m in unit]
    if _serialized_len(messages) >= before_len or (drop_turns and _serialized_len(messages) > before_len * 0.75):
        drop_old_images(messages, keep=0)
    return _serialized_len(messages) < before_len
