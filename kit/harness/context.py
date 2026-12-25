"""Conversation history compaction preserving message structure and tool_call_id pairing."""
from __future__ import annotations

import json
from typing import Any

from .tools import truncate_text

TOOL_PLACEHOLDER = "[kết quả tool cũ đã được rút gọn]"
DOC_PLACEHOLDER = "[kết quả read_document cũ đã rút gọn; bản chép chữ còn trong /tmp/doc_text/]"
KEEP_DOC_RESULTS = 4
IMAGE_PLACEHOLDER = "[ảnh cũ đã bỏ khỏi lịch sử]"
REOPENED_PLACEHOLDER = "[ảnh này được mở lại ở lượt sau]"
SAVED_IMAGE_PREFIX = "[bản chép chữ của ảnh "
SAVED_IMAGE_CHARS = 1500
# Dòng đầu của kết quả view_image; đường dẫn dùng để nhận ra ảnh khi bỏ khỏi hội thoại.
IMAGE_LABEL = "Ảnh "
COMPACTED_ARGS = '{"_compacted": true}'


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


def compact_history(messages: list[dict[str, Any]], keep_recent_tools: int = 6, *, keep_images: bool = False) -> bool:
    """Compact old `tool` contents and long `assistant` tool arguments older than kept tool messages.

    `keep_images` để nguyên ảnh còn trong hội thoại; số ảnh đã có `drop_old_images` giới hạn.
    """
    tool_indices = [i for i, msg in enumerate(messages) if msg.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tools:
        return False
    cutoff = tool_indices[-keep_recent_tools] if keep_recent_tools > 0 else len(messages)
    doc_indices = [i for i in tool_indices if str(messages[i].get("content")).startswith("[read_document]")]
    kept_docs = set(doc_indices[-KEEP_DOC_RESULTS:])
    changed = False
    for i, msg in enumerate(messages[:cutoff]):
        if msg.get("role") == "tool":
            if keep_images and _has_image(msg):
                continue
            if str(msg.get("content")).startswith(SAVED_IMAGE_PREFIX):
                head = msg["content"].split("\n", 1)[0]
                changed = changed or head != msg["content"]
                msg["content"] = head
            elif i not in kept_docs and msg.get("content") not in (TOOL_PLACEHOLDER, DOC_PLACEHOLDER):
                msg["content"] = DOC_PLACEHOLDER if i in doc_indices else TOOL_PLACEHOLDER
                changed = True
        elif msg.get("role") == "assistant":
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function")
                if isinstance(fn, dict) and len(fn.get("arguments") or "") > 1000:
                    fn["arguments"] = COMPACTED_ARGS
                    changed = True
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
