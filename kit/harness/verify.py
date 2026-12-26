"""Deterministic container file verification before accepting `finish`."""
from __future__ import annotations

import asyncio
import json
import posixpath
import re
import shlex
import time
from typing import TYPE_CHECKING, Any

from .output_shape import csv_problems, json_problems, templates

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

VERIFY_TIMEOUT_SEC = 30
_OUTPUT_PATH_RE = re.compile(
    r"(?<![\w./-])(/app/output/[\w-]+(?:\.[\w-]+)*\.[A-Za-z0-9]+)(?![/\w])"
)
# Câu cấm đụng tới một thư mục, ví dụ "không sửa, xóa hay thêm tệp trong `/app/logs/`".
_FORBID_RE = re.compile(r"(?i)không\W{0,4}(?:được\s+)?(?:chỉnh\s+)?(?:sửa|xóa|xoá|đổi|thay đổi|di chuyển|thêm|ghi|đụng)\b")
_APP_DIR_RE = re.compile(r"(/app/(?!output\b)[\w-]+)/?(?=[`\s),.;]|$)")
# Trường JSON mà đề liệt kê hết giá trị được phép, ví dụ "ma": null | "A" | "B".
_LITERAL = r'(?:null|true|false|"[^"\n|]*")'
_ENUM_RE = re.compile(rf'"([^"\n]+)"\s*:\s*({_LITERAL}(?:\s*\|\s*{_LITERAL})+)(?=\s*[,}}\]\n])')


def json_enums(instruction: str) -> dict[str, list[Any]]:
    """Giá trị được phép của từng trường JSON; bỏ qua danh sách còn chỗ điền như "...", "<mã>" hay "YYYY-MM-DD"."""
    enums: dict[str, list[Any]] = {}
    open_keys: set[str] = set()
    for key, alts in _ENUM_RE.findall(instruction or ""):
        values = [json.loads(v) for v in re.findall(_LITERAL, alts)]
        if any(isinstance(v, str) and (not v or re.search(r"\.\.|…|[<>]|YYYY|DD/MM", v)) for v in values):
            open_keys.add(key)
        enums.setdefault(key, []).extend(v for v in values if v not in enums.get(key, []))
    return {k: v for k, v in enums.items() if k not in open_keys}


def protected_dirs(instruction: str) -> list[str]:
    """Thư mục trong /app mà đề nói rõ là không được thay đổi."""
    dirs: list[str] = []
    for sentence in re.split(r"(?<=[.;])\s|\n", instruction or ""):
        if m := _FORBID_RE.search(sentence):
            scope = re.split(r"\b(?:nhưng|trừ|chỉ)\b", sentence[m.end() :])[0]
            dirs += _APP_DIR_RE.findall(scope)
    return list(dict.fromkeys(dirs))


_CONTAINER_SCRIPT = r"""
import hashlib, json, os, posixpath, sys, xml.etree.ElementTree as ET, zipfile

req = json.loads(sys.argv[1])

def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def read_sheets(zf):
    try:
        root = ET.fromstring(zf.read("xl/workbook.xml"))
    except Exception:
        return None
    parent = next((el for el in root.iter() if el.tag.split("}")[-1] == "sheets"), root)
    return [el.attrib["name"] for el in parent if el.tag.split("}")[-1] == "sheet" and "name" in el.attrib]

if req["mode"] == "snapshot":
    files, sheets = {}, {}
    for top in req["dirs"]:
        for root, _, names in os.walk(top):
            for name in sorted(names):
                p = posixpath.normpath(os.path.join(root, name))
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                try:
                    files[p] = file_sha1(p)
                except OSError:
                    continue
                if name.lower().endswith(".xlsx"):
                    try:
                        with zipfile.ZipFile(p, "r") as zf:
                            s = read_sheets(zf)
                        if s is not None:
                            sheets[p] = s
                    except Exception:
                        pass
    print(json.dumps({"files": files, "sheets": sheets}))
else:
    changed = []
    for p, expected_sha1 in sorted(req["files"].items()):
        if os.path.islink(p) or not os.path.isfile(p):
            changed.append(p)
            continue
        try:
            if file_sha1(p) != expected_sha1:
                changed.append(p)
        except OSError:
            changed.append(p)

    added = []
    for top in req["protected"]:
        for root, _, names in os.walk(top):
            for p in (posixpath.normpath(os.path.join(root, n)) for n in names):
                if p not in req["files"] and not os.path.islink(p):
                    added.append(p)

    missing = [p for p in req["expected"] if not os.path.isfile(p)]

    def walk(node, path, found):
        if isinstance(node, dict):
            for k, v in node.items():
                here = path + "." + k if path else k
                if k in req["enums"] and not isinstance(v, (dict, list)) and v not in req["enums"][k]:
                    found.append([here, v, req["enums"][k]])
                walk(v, here, found)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, "%s[%d]" % (path, i), found)

    empty, bad_json, bad_zip, out_sheets, bad_enum = [], [], [], {}, []
    if os.path.isdir("/app/output"):
        for root, _, names in os.walk("/app/output"):
            for name in sorted(names):
                p = posixpath.normpath(os.path.join(root, name))
                if not os.path.isfile(p):
                    continue
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if size == 0:
                    empty.append(p)
                    continue
                low = name.lower()
                if low.endswith(".json"):
                    try:
                        with open(p, "r", encoding="utf-8-sig") as f:
                            data = json.load(f)
                        found = []
                        if p in req["expected"]:
                            walk(data, "", found)
                        bad_enum += [[p] + f for f in found[:5]]
                    except Exception:
                        bad_json.append(p)
                elif low.endswith((".xlsx", ".docx")):
                    try:
                        with zipfile.ZipFile(p, "r") as zf:
                            if zf.testzip() is not None:
                                bad_zip.append(p)
                            elif low.endswith(".xlsx"):
                                s = read_sheets(zf)
                                if s is not None:
                                    out_sheets[p] = s
                    except Exception:
                        bad_zip.append(p)

    texts = {}
    for p in req["expected"]:
        if p.lower().endswith((".json", ".csv")) and os.path.isfile(p):
            try:
                if os.path.getsize(p) <= 300000:
                    with open(p, "r", encoding="utf-8-sig", errors="replace") as f:
                        texts[p] = f.read()
            except OSError:
                pass

    print(json.dumps({
        "texts": texts,
        "changed": changed,
        "added": sorted(added)[:20],
        "missing": missing,
        "empty": sorted(empty),
        "bad_json": sorted(bad_json),
        "bad_zip": sorted(bad_zip),
        "out_sheets": out_sheets,
        "bad_enum": bad_enum,
    }))
""".strip()


async def _run_script(
    environment: BaseEnvironment, payload: dict[str, Any], deadline: float
) -> dict[str, Any] | None:
    rem = deadline - time.monotonic()
    if rem <= 0:
        return None
    cmd = (
        f"python3 - {shlex.quote(json.dumps(payload))} "
        f"<<'__VERIFY_EOF__'\n{_CONTAINER_SCRIPT}\n__VERIFY_EOF__"
    )
    try:
        res = await environment.exec(
            f"bash -c {shlex.quote(cmd)}",
            timeout_sec=max(1, min(VERIFY_TIMEOUT_SEC, int(rem))),
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        return None
    if res.return_code != 0 or not (res.stdout or "").strip():
        return None
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def missing_outputs(environment: BaseEnvironment, instruction: str, deadline: float) -> list[str]:
    """Tệp đầu ra đề nêu mà chưa có hoặc còn rỗng; `[]` khi không kiểm tra được."""
    expected = list(dict.fromkeys(_OUTPUT_PATH_RE.findall(instruction or "")))
    if not expected or (rem := deadline - time.monotonic()) <= 0:
        return []
    paths = " ".join(shlex.quote(p) for p in expected)
    cmd = f'for p in {paths}; do [ -s "$p" ] || printf "MISSING\\t%s\\n" "$p"; done'
    try:
        res = await environment.exec(f"bash -c {shlex.quote(cmd)}", timeout_sec=max(1, min(10, int(rem))))
    except Exception:
        return []
    return [p for p in expected if f"MISSING\t{p}" in (res.stdout or "").splitlines()]


async def snapshot(environment: BaseEnvironment, instruction: str, deadline: float) -> dict[str, Any]:
    """Capture initial sha1 hashes and `.xlsx` sheet lists for `/app/files` and the folders the task protects."""
    protected = protected_dirs(instruction)
    payload = {"mode": "snapshot", "dirs": list(dict.fromkeys(["/app/files", *protected]))}
    data = await _run_script(environment, payload, deadline)
    if data is None:
        return {"files": {}, "sheets": {}, "protected": []}
    files = data.get("files")
    sheets = data.get("sheets")
    return {
        "files": files if isinstance(files, dict) else {},
        "sheets": sheets if isinstance(sheets, dict) else {},
        "protected": protected,
    }


def _match_input_sheets(
    out_path: str, cur_sheets: list[str], by_name: dict[str, list[tuple[str, list[str]]]]
) -> list[str] | None:
    candidates = by_name.get(posixpath.basename(out_path))
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0][1]
    rel_out = posixpath.relpath(out_path, "/app/output")
    for in_path, sheets in candidates:
        if posixpath.relpath(in_path, "/app/files") == rel_out:
            return sheets
    if any(cur_sheets == sheets for _, sheets in candidates):
        return cur_sheets
    return candidates[0][1]


def shape_problems(instruction: str, texts: dict[str, Any], bad_json: set[str]) -> list[str]:
    """Đối chiếu nội dung tệp đầu ra với mẫu trong đề (xem output_shape)."""
    try:
        tpls = templates(instruction)
    except Exception:
        tpls = {}
    problems: list[str] = []
    for p, text in sorted(texts.items()):
        if not isinstance(text, str) or p in bad_json:
            continue
        if "\ufffd" in text:
            problems.append(f"tệp {p} không phải UTF-8; ghi lại bằng encoding='utf-8'")
            continue
        kind, tpl = tpls.get(p, (None, None))
        try:
            if p.lower().endswith(".json"):
                problems += json_problems(p, json.loads(text), tpl if kind == "json" else None)
            else:
                problems += csv_problems(p, text, tpl if kind == "csv" else None)
        except Exception:
            continue
    return problems


def format_problems(problems: list[str]) -> str:
    """Format verification problems into the tool reply sent back to the model."""
    bullets = "\n".join(f"- {p}" for p in problems)
    return (
        "Chưa kết thúc: kiểm tra tự động thấy vấn đề:\n"
        f"{bullets}\n"
        "Sửa rồi gọi `finish` lại. Nếu đề bài thực sự yêu cầu như vậy thì gọi `finish` lại và giải thích trong summary."
    )


async def check(
    environment: BaseEnvironment,
    snapshot: dict[str, Any] | None,
    instruction: str,
    deadline: float,
) -> list[str]:
    """Verify container files against `snapshot` and `instruction`; return `[]` on check failure."""
    try:
        snap_files = snapshot.get("files") if isinstance(snapshot, dict) else None
        snap_sheets = snapshot.get("sheets") if isinstance(snapshot, dict) else None
        expected = list(dict.fromkeys(_OUTPUT_PATH_RE.findall(instruction or "")))
        data = await _run_script(
            environment,
            {
                "mode": "check",
                "files": snap_files if isinstance(snap_files, dict) else {},
                "protected": (snapshot.get("protected") or []) if isinstance(snapshot, dict) else [],
                "expected": expected,
                "enums": json_enums(instruction),
            },
            deadline,
        )
        if data is None:
            return []

        problems: list[str] = []
        for p in data.get("changed") or []:
            problems.append(f"tệp gốc {p} đã bị sửa hoặc xóa; nếu đề không yêu cầu sửa tại chỗ thì khôi phục")
        for p in data.get("added") or []:
            problems.append(f"tệp {p} mới xuất hiện trong thư mục mà đề cấm thay đổi; chuyển nó ra chỗ khác")
        for p in data.get("missing") or []:
            problems.append(f"thiếu tệp đầu ra {p} mà đề bài nêu")
        for p in data.get("empty") or []:
            problems.append(f"tệp {p} rỗng")
        for p in data.get("bad_json") or []:
            problems.append(f"tệp {p} không phải JSON hợp lệ")
        for p in data.get("bad_zip") or []:
            problems.append(f"tệp {p} không mở được")

        for p, where, value, allowed in data.get("bad_enum") or []:
            shown = " | ".join(json.dumps(v, ensure_ascii=False) for v in allowed)
            problems.append(
                f"tệp {p}: trường {where} đang là {json.dumps(value, ensure_ascii=False)}, đề chỉ cho phép {shown}"
            )

        problems += shape_problems(instruction, data.get("texts") or {}, set(data.get("bad_json") or []))

        by_name: dict[str, list[tuple[str, list[str]]]] = {}
        if isinstance(snap_sheets, dict):
            for in_path, sheets in sorted(snap_sheets.items()):
                if isinstance(sheets, list):
                    by_name.setdefault(posixpath.basename(in_path), []).append((in_path, sheets))
        for out_path, cur_sheets in sorted((data.get("out_sheets") or {}).items()):
            if not isinstance(cur_sheets, list):
                continue
            orig_sheets = _match_input_sheets(out_path, cur_sheets, by_name)
            if orig_sheets is not None and cur_sheets != orig_sheets:
                problems.append(
                    f"tệp {out_path} có danh sách sheet khác tệp gốc: gốc {orig_sheets}, hiện {cur_sheets}"
                )
        return problems
    except asyncio.CancelledError:
        raise
    except Exception:
        return []
