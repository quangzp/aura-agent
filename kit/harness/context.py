"""Conversation history compaction preserving message structure and tool_call_id pairing."""
from __future__ import annotations

import json
from typing import Any

from .tools import truncate_text

TOOL_PLACEHOLDER = "[kết quả tool cũ đã được rút gọn]"
DOC_PLACEHOLDER = "[kết quả read_document cũ đã rút gọn; bản chép chữ còn trong /tmp/doc_text/]"
KEEP_DOC_RESULTS = 4
IMAGE_PLACEHOLDER = "[ảnh cũ đã bỏ khỏi lịch sử]"
COMPACTED_ARGS = '{"_compacted": true}'


def _serialized_len(messages: list[dict[str, Any]]) -> int:
    return len(json.dumps(messages, ensure_ascii=False))


def _has_image(msg: dict[str, Any]) -> bool:
    content = msg.get("content")
    return isinstance(content, list) and any(
        isinstance(part, dict) and part.get("type") == "image_url" for part in content
    )


def drop_old_images(messages: list[dict[str, Any]], keep: int = 2) -> bool:
    """Drop images beyond the `keep` most recent, keeping their text followed by `IMAGE_PLACEHOLDER`."""
    image_indices = [i for i, msg in enumerate(messages) if _has_image(msg)]
    if len(image_indices) <= keep:
        return False
    cutoff = len(image_indices) - keep if keep > 0 else len(image_indices)
    for i in image_indices[:cutoff]:
        texts = [p["text"] for p in messages[i]["content"] if isinstance(p, dict) and p.get("type") == "text"]
        messages[i]["content"] = "\n".join([*texts, IMAGE_PLACEHOLDER])
    return True


def compact_history(messages: list[dict[str, Any]], keep_recent_tools: int = 6) -> bool:
    """Compact old `tool` contents and long `assistant` tool arguments older than kept tool messages."""
    tool_indices = [i for i, msg in enumerate(messages) if msg.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tools:
        return False
    cutoff = tool_indices[-keep_recent_tools] if keep_recent_tools > 0 else len(messages)
    doc_indices = [i for i in tool_indices if str(messages[i].get("content")).startswith("[read_document]")]
    kept_docs = set(doc_indices[-KEEP_DOC_RESULTS:])
    changed = False
    for i, msg in enumerate(messages[:cutoff]):
        if msg.get("role") == "tool":
            if i not in kept_docs and msg.get("content") not in (TOOL_PLACEHOLDER, DOC_PLACEHOLDER):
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
