"""Deterministic container file verification before accepting `finish`."""
from __future__ import annotations

import asyncio
import json
import posixpath
import re
import shlex
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

VERIFY_TIMEOUT_SEC = 30
_OUTPUT_PATH_RE = re.compile(
    r"(?<![\w./-])(/app/output/[\w-]+(?:\.[\w-]+)*\.[A-Za-z0-9]+)(?![/\w])"
)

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
    if os.path.isdir("/app/files"):
        for root, _, names in os.walk("/app/files"):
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

    missing = [p for p in req["expected"] if not os.path.isfile(p)]

    empty, bad_json, bad_zip, out_sheets = [], [], [], {}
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
                            json.load(f)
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

    print(json.dumps({
        "changed": changed,
        "missing": missing,
        "empty": sorted(empty),
        "bad_json": sorted(bad_json),
        "bad_zip": sorted(bad_zip),
        "out_sheets": out_sheets,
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


async def snapshot(environment: BaseEnvironment, deadline: float) -> dict[str, Any]:
    """Capture initial sha1 hashes and `.xlsx` sheet lists for `/app/files`."""
    data = await _run_script(environment, {"mode": "snapshot"}, deadline)
    if data is None:
        return {"files": {}, "sheets": {}}
    files = data.get("files")
    sheets = data.get("sheets")
    return {
        "files": files if isinstance(files, dict) else {},
        "sheets": sheets if isinstance(sheets, dict) else {},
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
                "expected": expected,
            },
            deadline,
        )
        if data is None:
            return []

        problems: list[str] = []
        for p in data.get("changed") or []:
            problems.append(f"tệp gốc {p} đã bị sửa hoặc xóa; nếu đề không yêu cầu sửa tại chỗ thì khôi phục")
        for p in data.get("missing") or []:
            problems.append(f"thiếu tệp đầu ra {p} mà đề bài nêu")
        for p in data.get("empty") or []:
            problems.append(f"tệp {p} rỗng")
        for p in data.get("bad_json") or []:
            problems.append(f"tệp {p} không phải JSON hợp lệ")
        for p in data.get("bad_zip") or []:
            problems.append(f"tệp {p} không mở được")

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
