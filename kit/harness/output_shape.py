"""Kiểm tệp đầu ra theo mẫu mà đề bài ghi trong khối code: thiếu trường, sai kiểu, tiêu đề CSV, ràng buộc chéo.

Chỉ báo những lỗi chắc chắn: mẫu không đọc được thì bỏ qua, không đoán.
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

_BLOCK_RE = re.compile(r"```(\w*)\n(.*?)```", re.S)
_OUT_RE = re.compile(r"/app/output/[\w./-]+\.(?:json|csv)")
_STRING_RE = re.compile(r'"(?:[^"\\\n]|\\.)*"')
MAX_PROBLEMS = 6

# Trạng thái mà đề hay dùng: làm được thì không có mã lý do, không làm được thì phải có.
# Chỉ xét cặp status/ket_qua với reason_code; mã kiểu DUYET_DU cho mục đã duyệt là chuyện thường ở trường khác.
_OK_STATUS = {"DONE", "CHAP_NHAN", "APPROVED", "ĐÃ DUYỆT"}
_NO_STATUS = {"REFUSED", "PARTIAL", "TU_CHOI", "TỪ CHỐI", "REJECTED"}
_STATUS_KEYS = ("status", "ket_qua")
_REASON_KEYS = ("reason_code",)


def _is_placeholder_key(key: str) -> bool:
    return bool(re.search(r"\.\.|…|[<>]", key))


def _tolerant_json(text: str) -> Any:
    """Đọc mẫu JSON trong đề: `<...>` thành null, `"A" | "B"` lấy giá trị đầu, bỏ `...`.

    Chuỗi trong mẫu được giữ nguyên (khóa kiểu "YC-..." vẫn là chỗ điền), chỉ sửa phần ngoài chuỗi.
    """
    strings: list[str] = []

    def stash(m: re.Match[str]) -> str:
        strings.append(m.group(0))
        return f"\x00{len(strings) - 1}\x00"

    s = _STRING_RE.sub(stash, text)
    s = re.sub(r"<[^<>]*>", "null", s)
    lit = r"(?:null|true|false|-?\d+(?:\.\d+)?|\x00\d+\x00)"
    s = re.sub(rf"({lit})(?:\s*\|\s*{lit})+", lambda m: m.group(1), s)
    s = re.sub(r",\s*(?:\.\.\.|…)", "", s)
    s = re.sub(r"(?:\.\.\.|…)\s*,?", "", s)
    s = re.sub(r",\s*([}\]])", r"\1", s)
    s = re.sub(r"\x00(\d+)\x00", lambda m: strings[int(m.group(1))], s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return None


def templates(instruction: str) -> dict[str, tuple[str, Any]]:
    """Mẫu của từng tệp đầu ra: ("json", cây mẫu) hoặc ("csv", danh sách cột).

    Khối code thuộc về tệp đầu ra được nêu gần nhất phía trên nó; không có thì thuộc tệp đầu tiên cùng loại.
    """
    text = instruction or ""
    outs = [(m.start(), m.group(0)) for m in _OUT_RE.finditer(text)]
    found: dict[str, tuple[str, Any]] = {}
    for m in _BLOCK_RE.finditer(text):
        lang, body = m.group(1).lower(), m.group(2).strip()
        if not body:
            continue
        kind = "json" if lang == "json" or body[:1] in "{[" else "csv" if lang in ("", "csv", "text") and "," in body.splitlines()[0] else None
        if kind is None:
            continue
        before = [p for pos, p in outs if pos < m.start() and p.endswith("." + kind)]
        same = [p for _, p in outs if p.endswith("." + kind)]
        path = before[-1] if before else (same[0] if same else None)
        if path is None or path in found:
            continue
        if kind == "json":
            tree = _tolerant_json(body)
            if isinstance(tree, (dict, list)):
                found[path] = ("json", tree)
        else:
            lines = body.splitlines()
            if len(lines) == 1:
                found[path] = ("csv", next(csv.reader([lines[0]])))
    return found


def _shape(tpl: Any, val: Any, where: str, out: list[str]) -> None:
    if len(out) >= MAX_PROBLEMS:
        return
    if isinstance(tpl, dict):
        if not isinstance(val, dict):
            out.append(f"{where or 'gốc'} phải là object như mẫu trong đề, đang là {type(val).__name__}")
            return
        fixed = {k: v for k, v in tpl.items() if not _is_placeholder_key(k)}
        dynamic = [v for k, v in tpl.items() if _is_placeholder_key(k)]
        for k, sub in fixed.items():
            here = f"{where}.{k}" if where else k
            if k not in val:
                out.append(f"thiếu trường `{here}` mà mẫu trong đề có")
            else:
                _shape(sub, val[k], here, out)
        if dynamic and not fixed:
            for k, sub in val.items():
                _shape(dynamic[0], sub, f"{where}.{k}" if where else k, out)
    elif isinstance(tpl, list):
        if not isinstance(val, list):
            out.append(f"`{where or 'gốc'}` phải là danh sách như mẫu trong đề, đang là {type(val).__name__}")
            return
        if tpl:
            for i, sub in enumerate(val[:50]):
                _shape(tpl[0], sub, f"{where}[{i}]", out)


def _norm(v: Any) -> str:
    return str(v).strip().upper() if v is not None else ""


def _consistency(val: Any, where: str, out: list[str]) -> None:
    if len(out) >= MAX_PROBLEMS:
        return
    if isinstance(val, dict):
        skey = next((k for k in _STATUS_KEYS if k in val), None)
        rkey = next((k for k in _REASON_KEYS if k in val), None)
        if skey and rkey and isinstance(val[skey], str):
            st, rc = _norm(val[skey]), val[rkey]
            label = where or "gốc"
            if st in _OK_STATUS and rc not in (None, ""):
                out.append(f"`{label}`: {skey} là {val[skey]!r} nhưng {rkey} vẫn có giá trị {rc!r}; đề thường muốn null")
            elif st in _NO_STATUS and rc in (None, ""):
                out.append(f"`{label}`: {skey} là {val[skey]!r} nhưng thiếu {rkey}")
        ok_ids = {_norm(x) for k in ("da_duyet", "da_ap_dung", "hop_le", "da_doi_gia_ban") if isinstance(val.get(k), list) for x in val[k] if isinstance(x, str)}
        no = val.get("tu_choi")
        no_ids = set()
        if isinstance(no, dict):
            no_ids = {_norm(k) for k in no}
            for k, v in no.items():
                if v in (None, ""):
                    out.append(f"`tu_choi.{k}` chưa có mã lý do")
        elif isinstance(no, list):
            no_ids = {_norm(x if isinstance(x, str) else next(iter(x.values()), "") if isinstance(x, dict) and x else "") for x in no}
        if both := sorted(ok_ids & no_ids - {""}):
            out.append(f"mã {', '.join(both[:5])} vừa nằm trong danh sách làm được vừa nằm trong `tu_choi`")
        for k, sub in val.items():
            _consistency(sub, f"{where}.{k}" if where else k, out)
    elif isinstance(val, list):
        for i, sub in enumerate(val[:200]):
            _consistency(sub, f"{where}[{i}]", out)


def json_problems(path: str, data: Any, template: Any | None) -> list[str]:
    out: list[str] = []
    if template is not None:
        _shape(template, data, "", out)
    _consistency(data, "", out)
    return [f"tệp {path}: {p}" for p in out[:MAX_PROBLEMS]]


def csv_problems(path: str, text: str, header: list[str] | None) -> list[str]:
    rows = [r for r in csv.reader(io.StringIO(text.lstrip("\ufeff"))) if any(c.strip() for c in r)]
    if not rows:
        return []
    out: list[str] = []
    if header is not None:
        got = [c.strip() for c in rows[0]]
        if got != [c.strip() for c in header]:
            out.append(f"tệp {path}: dòng tiêu đề là {','.join(got)}, đề yêu cầu đúng {','.join(header)}")
        elif any(len(r) != len(header) for r in rows[1:]):
            bad = next(i for i, r in enumerate(rows[1:], 2) if len(r) != len(header))
            out.append(f"tệp {path}: dòng {bad} có số cột khác tiêu đề ({len(header)} cột)")
    seen: dict[tuple[str, ...], int] = {}
    for i, r in enumerate(rows[1:], 2):
        key = tuple(c.strip() for c in r)
        if key in seen:
            out.append(f"tệp {path}: dòng {i} trùng hệt dòng {seen[key]}")
            break
        seen[key] = i
    return out
