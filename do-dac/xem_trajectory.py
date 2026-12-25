"""Gom các lượt chạy track2 thành một trang HTML để xem trajectory, không cần máy chủ.

Cách dùng (đứng ở gốc dự án):
    python do-dac/xem_trajectory.py kit/jobs/b0001
    python do-dac/xem_trajectory.py kit/jobs/b0001 kit/jobs/b0002 -o do-dac/xem/so_sanh.html

Mỗi đường dẫn là một thư mục job, hoặc thư mục chứa nhiều job. Trang tạo ra có dữ liệu đề thi: đừng đưa lên mạng.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
# Hệ số quy đổi token của vòng 2.
WEIGHT = {"v-flash": 1, "v-swift": 2, "v-pro": 4}
MAX_FILE = 20_000
MAX_DIFF_ROWS = 80
OUTPUT_RE = re.compile(r"/app/output/([\w-]+(?:\.[\w-]+)*\.[A-Za-z0-9]+)")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_text(path: Path, limit: int = MAX_FILE) -> str | None:
    """Nội dung tệp chữ; None nếu không phải chữ."""
    try:
        with path.open("rb") as f:
            raw = f.read(limit + 1)
    except OSError:
        return None
    if b"\0" in raw:
        return None
    text = raw[:limit].decode("utf-8", errors="replace")
    return text + (f"\n[còn nữa, tệp dài {path.stat().st_size:,} byte]" if len(raw) > limit else "")


def short(model: str | None) -> str:
    return (model or "?").rsplit("/", 1)[-1]


def is_error(result: dict[str, Any]) -> bool:
    out = result.get("output") or ""
    code = re.match(r"exit_code: (-?\d+)", out)
    return out.startswith("Error") or bool(code and code[1] != "0")


def load_trial(folder: Path) -> tuple[dict[str, Any], dict[str, Any]] | None:
    traj = read_json(folder / "agent" / "trajectory.json")
    if not isinstance(traj, dict):
        return None
    info = read_json(folder / "result.json") or {}
    task_path = (info.get("task_id") or {}).get("path")
    instruction = read_text(Path(task_path) / "instruction.md") if task_path else None

    steps, tokens, models, prev = [], Counter(), Counter(), 0.0
    for s in traj.get("steps", []):
        usage, model = s.get("usage") or {}, short(s.get("model"))
        models[model] += 1
        tokens[model] += (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
        subs = []
        for c in s.get("sub_calls") or []:
            u = c.get("usage") or {}
            tokens[short(c.get("model"))] += (u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0)
            subs.append({"model": short(c.get("model")), "in": u.get("prompt_tokens"), "text": c.get("content")})
        results = {r["tool_call_id"]: r for r in s.get("tool_results") or []}
        end = s.get("elapsed_sec") or prev
        steps.append({
            "n": s.get("step"), "model": model, "from": round(prev, 1), "to": round(end, 1),
            "in": usage.get("prompt_tokens") or 0, "out": usage.get("completion_tokens") or 0,
            "cut": s.get("finish_reason") == "length", "text": s.get("content") or "", "subs": subs,
            "calls": [
                {"name": c.get("name"), "args": c.get("arguments") or "", "result": (r := results.get(c.get("id"), {})).get("output"), "err": is_error(r)}
                for c in s.get("tool_calls") or []
            ],
        })
        prev = end

    gateway = [{**e, "model": short(e.get("model"))} for e in traj.get("gateway") or []]
    out_dir = folder / "artifacts" / "app" / "output"
    files = [
        {"name": p.relative_to(out_dir).as_posix(), "size": p.stat().st_size, "text": read_text(p)}
        for p in sorted(out_dir.rglob("*")) if p.is_file()
    ][:30] if out_dir.is_dir() else []
    diff: list[Any] = []
    for p in (folder / "artifacts").rglob("db_diff*.jsonl"):
        for line in (read_text(p, 2_000_000) or "").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("table") and row["table"] != "audit_log":
                diff.append(row)
    checks = (read_json(folder / "verifier" / "checks.json") or {}).get("checks") or []
    reward = (read_json(folder / "verifier" / "reward.json") or {}).get("reward")

    name = folder.name.rsplit("__", 1)[0]
    if isinstance(info.get("task_name"), str):
        name = info["task_name"].rsplit("/", 1)[-1]
    expected = set(OUTPUT_RE.findall(instruction or ""))
    events = Counter(e.get("event") for e in gateway)
    meta = {
        "id": f"{folder.parent.name}/{folder.name}", "job": folder.parent.name, "task": name, "group": name.split(".")[0],
        "at": info.get("started_at"), "steps": len(steps), "sec": round(prev), "models": dict(models),
        "tokens": sum(tokens.values()), "cost": sum(WEIGHT.get(m, 2) * t for m, t in tokens.items()),
        "reward": reward, "n429": events.pop("429", 0), "dup": events.pop("gửi trùng", 0), "gwErr": sum(events.values()),
        "cut": sum(s["cut"] for s in steps), "errSteps": sum(any(c["err"] for c in s["calls"]) for s in steps),
        "missing": sorted(expected - {f["name"] for f in files}), "stop": traj.get("stop_reason"),
        "crash": (info.get("exception_info") or {}).get("exception_type"),
    }
    detail = {
        "instruction": instruction, "steps": steps, "gateway": gateway, "files": files,
        "diff": diff[:MAX_DIFF_ROWS], "diffTotal": len(diff),
        "checks": [{k: c.get(k) for k in ("name", "score", "weight", "note")} for c in checks],
    }
    return meta, detail


def find_trials(paths: list[Path]) -> list[Path]:
    found: dict[Path, None] = {}
    for root in paths:
        for traj in sorted(root.rglob("agent/trajectory.json")):
            found[traj.parent.parent.resolve()] = None
    return list(found)


def team_key() -> str | None:
    """Key của đội, để che nếu nó lỡ nằm trong dữ liệu."""
    text = read_text(HERE.parent / "kit" / ".env.team") or ""
    m = re.search(r"^\s*VNPTAI_API_KEY\s*=\s*[\"']?([^\"'\s]+)", text, re.M)
    return m[1] if m else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs", nargs="+", type=Path, help="thư mục job, hoặc thư mục chứa nhiều job")
    ap.add_argument("-o", "--out", type=Path, default=HERE / "xem" / "trajectory.html")
    args = ap.parse_args()

    if bad := [str(p) for p in args.jobs if not p.is_dir()]:
        sys.exit(f"Không thấy thư mục: {', '.join(bad)}")
    key = team_key()
    metas, blobs = [], []
    for folder in find_trials(args.jobs):
        if (loaded := load_trial(folder)) is None:
            print(f"Bỏ qua {folder.name}: không đọc được trajectory.json", file=sys.stderr)
            continue
        meta, detail = loaded
        text = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
        if key and key in text:
            text = text.replace(key, "[đã che key]")
        metas.append(meta)
        blobs.append(base64.b64encode(gzip.compress(text.encode("utf-8"), 9, mtime=0)).decode())
    if not metas:
        sys.exit("Không thấy trajectory.json nào trong các thư mục trên.")

    embed = json.dumps(metas, ensure_ascii=False).replace("<", "\\u003c")
    data = f'<script type="application/json" id="runs">{embed}</script>\n' + "\n".join(
        f'<script type="text/plain" id="d{i}">{b}</script>' for i, b in enumerate(blobs)
    )
    page = (HERE / "xem_trajectory.html").read_text(encoding="utf-8").replace("<!--DATA-->", data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(".tmp")
    tmp.write_text(page, encoding="utf-8", newline="\n")
    os.replace(tmp, args.out)
    print(f"{len(metas)} lượt chạy -> {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
