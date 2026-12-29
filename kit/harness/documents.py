"""PDF reading tool with text-layer extraction and parallel vision transcription."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import posixpath
import re
import shlex
import tempfile
import time
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any

import openai
from openai import AsyncOpenAI

from .context import expiring_images, file_image
from .llm import ModelPool, is_refused
from .tools import truncate_text
from .trajectory import TrajectoryLogger

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

DOC_OUTPUT_LIMIT = 8000
FULL_TEXT_LIMIT = 6000
CONTAINER_TIMEOUT_SEC = 180
# Chép chữ dừng trước deadline chừng này giây (trùng mốc WRAP_UP_AT của loop) để còn thời gian ghi đáp án.
TRANSCRIBE_RESERVE_SEC = 105.0
TRANSCRIBE_MAX_TOKENS = 8192
PAGES_PER_CALL = 10
# Đo trên 60 trang scan: v-flash ở 100 DPI rớt nhiều chữ ở trang dày, 150 DPI đỡ hẳn nhưng chưa hết; 200 DPI không hơn mà tốn token.
SCAN_DPI = 150
MAX_CONCURRENT_PAGES = 4
UNREAD_MARKER = "[chưa đọc được]"
IMAGE_TEXT_BUDGET_SEC = 40.0
TRANSCRIBE_PROMPT = (
    "Chép lại nguyên văn toàn bộ chữ trong ảnh, giữ dấu tiếng Việt, số và mã đúng từng ký tự. "
    "Bảng thì mỗi hàng một dòng, các ô cách nhau bằng ' | '. "
    "Chỉ ghi chú 'gạch ngang' hay đánh dấu ✓/✗ khi nhìn thấy rõ trên ảnh. Chỉ trả nội dung."
)

# Bật lúc lập bản chữ cho sub-agent: người đọc bản chữ không thấy ảnh, nên phần không phải chữ phải được tả ra.
DESCRIBE: ContextVar[bool] = ContextVar("DESCRIBE", default=False)
DESCRIBE_PROMPT = (
    " Riêng lần này, sau phần chữ của mỗi ảnh thêm một dòng '[DIỄN GIẢI]' rồi tả ngắn những gì nhìn thấy mà chữ chép không nói được: "
    "con dấu (chữ trong dấu, đóng đè lên dòng nào), chữ ký, dòng hay giá trị bị gạch, ô có dấu ✓/✗ và ô để trống, chữ viết tay thêm, chữ hoặc số nhìn không rõ. "
    "Chỉ tả điều thấy trên ảnh, không suy đoán ý nghĩa; không có gì thì ghi 'không có'."
)


class ScanText(str):
    """Chữ do model chép từ ảnh trang scan, kèm đường dẫn ảnh đó trong container."""

    img: str = ""


def _scan_text(text: str, img: str) -> ScanText:
    out = ScanText(text)
    out.img = img
    return out


_PAGES_RE = re.compile(r"^\s*(\d+)(?:\s*-\s*(\d+))?\s*$")
_MARKER_RE = re.compile(r"^[ \t]*===\s*ẢNH\s+(\d+)\s*===[ \t]*\r?$", re.M)

_CONTAINER_SCRIPT = r"""
import hashlib, json, os, posixpath, re, subprocess, sys

req = json.loads(sys.argv[1])
target, pages = req["path"], req["pages"]
cached = {k: set(v) for k, v in req["cached"].items()}
fail = lambda msg: (print(json.dumps({"error": msg}, ensure_ascii=False)), sys.exit(0))

if not os.path.exists(target):
    fail(f"không tìm thấy đường dẫn {target}.")
is_dir = os.path.isdir(target)
if is_dir:
    if pages is not None:
        fail("tham số `pages` chỉ dùng với một tệp PDF, không dùng cho thư mục.")
    pdfs = sorted(
        posixpath.normpath(os.path.join(r, n))
        for r, _, fs in os.walk(target) for n in fs
        if n.lower().endswith(".pdf") and os.path.isfile(os.path.join(r, n))
    )
    if not pdfs:
        fail(f"không tìm thấy tệp PDF nào trong {target}.")
elif not os.path.isfile(target):
    fail(f"không tìm thấy tệp {target}.")
else:
    pdfs = [target]

img_dir = "/tmp/doc_text/img"
os.makedirs(img_dir, exist_ok=True)
UNREAD = "[chưa đọc được]"

def read_existing(txt_path):
    if not os.path.isfile(txt_path):
        return False, {}
    with open(txt_path, "r", encoding="utf-8", errors="replace") as f:
        parts = re.split(r"(?m)^## Trang (\d+)\r?\n", f.read())
    return True, {
        str(parts[i]): parts[i + 1].rstrip("\r\n")
        for i in range(1, len(parts), 2)
        if parts[i + 1].strip() != UNREAD
    }

docs = []
for pdf in pdfs:
    info = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    m = re.search(r"^Pages:\s*(\d+)", info.stdout or "", re.M)
    num_pages = int(m.group(1)) if m else 0
    if info.returncode != 0 or num_pages < 1:
        err = (info.stderr or info.stdout or "").strip() or "không đọc được PDF"
        if not is_dir:
            fail(f"không đọc được tệp PDF {pdf}: {err}")
        docs.append({"path": pdf, "error": err})
        continue
    if pages is not None:
        s, e = pages
        if s > num_pages:
            fail(f"tệp {pdf} chỉ có {num_pages} trang, không có trang {f'{s}-{e}' if s != e else s}.")
        target_pages = list(range(s, min(e, num_pages) + 1))
    else:
        target_pages = list(range(1, num_pages + 1))

    has_txt, existing = read_existing(f"/tmp/doc_text/{pdf.replace('/', '_')}.txt")
    doc_cached = cached.get(pdf, set())
    text_pages, scan_images = {}, {}
    # Tên ảnh theo đường dẫn tệp để dễ nhận ra; quá dài so với giới hạn tên tệp thì dùng mã băm.
    name = pdf.replace("/", "_")
    if len(name.encode("utf-8")) > 200:
        name = hashlib.sha1(pdf.encode("utf-8")).hexdigest()[:12]

    for p in target_pages:
        if p in doc_cached:
            continue
        res = subprocess.run(["pdftotext", "-layout", "-f", str(p), "-l", str(p), pdf, "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        raw = res.stdout or ""
        if res.returncode == 0 and len("".join(raw.split())) >= 20:
            text_pages[str(p)] = raw.strip("\f").rstrip()
        else:
            prefix = f"{img_dir}/{name}_p{p}"
            subprocess.run(["pdftoppm", "-r", str(req["dpi"]), "-png", "-singlefile", "-f", str(p), "-l", str(p), pdf, prefix], capture_output=True, stdin=subprocess.DEVNULL)
            img = f"{prefix}.png"
            if os.path.isfile(img):
                scan_images[str(p)] = img

    docs.append({"path": pdf, "num_pages": num_pages, "target_pages": target_pages, "text_pages": text_pages, "scan_images": scan_images, "has_txt": has_txt, "existing_pages": existing})

print(json.dumps({"docs": docs}, ensure_ascii=False))
""".strip()


def _norm_posix(path: str) -> str:
    cleaned = posixpath.normpath(path.strip())
    return "/" + cleaned.lstrip("/") if cleaned.startswith("//") else cleaned


def _txt_path(pdf_path: str) -> str:
    return f"/tmp/doc_text/{pdf_path.replace('/', '_')}.txt"


def _parse_pages(raw: str) -> tuple[int, int] | None:
    if not (m := _PAGES_RE.fullmatch(raw)):
        return None
    start, end = int(m.group(1)), int(m.group(2) or m.group(1))
    return (start, end) if 1 <= start <= end else None


def _format_page_list(pages: list[int]) -> str:
    runs: list[str] = []
    start = prev = pages[0]
    for p in pages[1:]:
        if p == prev + 1:
            prev = p
        else:
            runs.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = p
    runs.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(runs)


async def _upload_text(sem: asyncio.Semaphore, environment: BaseEnvironment, path: str, content: str, deadline: float) -> None:
    async with sem:
        if (rem := deadline - time.monotonic()) <= 0:
            return
        fd, tmp_name = tempfile.mkstemp(prefix="vnpt_doc_txt_")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
            await asyncio.wait_for(environment.upload_file(tmp_path, path), timeout=rem)
        finally:
            tmp_path.unlink(missing_ok=True)


def _split_batch_response(content: str, n: int) -> list[str] | None:
    matches = list(_MARKER_RE.finditer(content))
    if n == 1 and not matches:
        return [content.rstrip()]
    if [int(m.group(1)) for m in matches] != list(range(1, n + 1)):
        return None
    return [
        content[m.end() : (matches[i + 1].start() if i + 1 < n else len(content))].lstrip("\r\n").rstrip()
        for i, m in enumerate(matches)
    ]


async def _call_vision(
    client: AsyncOpenAI,
    model: str,
    trajectory: TrajectoryLogger,
    deadline: float,
    b64_list: list[str],
    pool: ModelPool,
) -> tuple[str | None, str | None]:
    n = len(b64_list)
    prompt = TRANSCRIBE_PROMPT + (DESCRIBE_PROMPT if DESCRIBE.get() else "") + f" Có {n} ảnh; trước nội dung của mỗi ảnh ghi một dòng '=== ẢNH k ===' (k từ 1 đến {n})."
    content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    content_parts.extend({"type": "image_url", "image_url": {"url": f"data:image/{'jpeg' if b64.startswith('/9j/') else 'png'};base64,{b64}"}} for b64 in b64_list)
    messages = [{"role": "user", "content": content_parts}]

    attempt = 0
    while deadline - time.monotonic() > 0:
        used = pool.pick(model)
        try:
            response = await pool.send(
                client,
                used,
                deadline=deadline,
                messages=messages,
                temperature=0,
                max_tokens=TRANSCRIBE_MAX_TOKENS,
                stream=False,
            )
        except asyncio.CancelledError:
            raise
        except (openai.RateLimitError, openai.APIConnectionError) as exc:
            last_exc: Exception = exc
        except openai.APIStatusError as exc:
            if is_refused(exc):
                if pool.drop(used):
                    continue
                return None, None
            if exc.status_code in (400, 413):
                return None, "rejected"
            if exc.status_code < 500:
                return None, None
            last_exc = exc
        except Exception:
            return None, None
        else:
            pool.succeeded(used)
            trajectory.record_sub_call(model=used, response=response)
            choice = response.choices[0] if getattr(response, "choices", None) else None
            text = choice.message.content if choice is not None else None
            return (text if isinstance(text, str) else None), (getattr(choice, "finish_reason", None) if choice is not None else None)

        pool.failed(used, last_exc)
        delay = pool.delay(last_exc, attempt)
        attempt += 1
        if deadline - time.monotonic() <= delay:
            return None, None
        await asyncio.sleep(delay)
    return None, None


def _pack_pages(jobs: list[tuple[str, int, str]]) -> list[list[tuple[str, int, str]]]:
    """Gom trang scan thành từng lượt gọi, mỗi tệp nằm trọn trong một lượt; chỉ tách tệp dài hơn PAGES_PER_CALL trang."""
    by_file: dict[str, list[tuple[str, int, str]]] = {}
    for job in jobs:
        by_file.setdefault(job[0], []).append(job)
    batches: list[list[tuple[str, int, str]]] = []
    for pages in by_file.values():
        for i in range(0, len(pages), PAGES_PER_CALL):
            part = pages[i : i + PAGES_PER_CALL]
            room = next((b for b in batches if len(b) + len(part) <= PAGES_PER_CALL), None)
            if room is None:
                batches.append(part)
            else:
                room.extend(part)
    return batches


def _split_point(items: list[tuple[str, int, str]]) -> int:
    """Chỗ chia đôi khi phải hỏi lại: ranh giới giữa hai tệp gần giữa nhất, chỉ có một tệp thì chia giữa."""
    mid = len(items) // 2
    edges = [i for i in range(1, len(items)) if items[i][0] != items[i - 1][0]]
    return min(edges, key=lambda i: abs(i - mid)) if edges else mid


async def _transcribe_items(
    client: AsyncOpenAI,
    model: str,
    trajectory: TrajectoryLogger,
    deadline: float,
    items: list[tuple[str, int, str]],
    pool: ModelPool,
) -> dict[tuple[str, int], str]:
    if not items or deadline <= time.monotonic():
        return {}
    content, finish_reason = await _call_vision(client, model, trajectory, deadline, [b64 for _, _, b64 in items], pool)
    if content is None and finish_reason not in ("length", "rejected"):
        return {}
    if finish_reason != "length" and content is not None:
        if (parts := _split_batch_response(content, len(items))) is not None:
            return {(pdf, p): text for (pdf, p, _), text in zip(items, parts)}
    if len(items) == 1:
        return {}
    mid = _split_point(items)
    out = await _transcribe_items(client, model, trajectory, deadline, items[:mid], pool)
    out.update(await _transcribe_items(client, model, trajectory, deadline, items[mid:], pool))
    return out


async def _transcribe_batch(
    sem: asyncio.Semaphore,
    environment: BaseEnvironment,
    client: AsyncOpenAI,
    model: str,
    trajectory: TrajectoryLogger,
    deadline: float,
    batch: list[tuple[str, int, str]],
    pool: ModelPool,
) -> dict[tuple[str, int], str]:
    async with sem:
        if deadline <= time.monotonic():
            return {}
        loaded: list[tuple[str, int, str]] = []
        for pdf_path, p, img_path in batch:
            if (rem := deadline - time.monotonic()) <= 0:
                break
            fd, tmp_name = tempfile.mkstemp(prefix="vnpt_doc_", suffix=".png")
            tmp_path = Path(tmp_name)
            try:
                os.close(fd)
                await asyncio.wait_for(environment.download_file(img_path, tmp_path), timeout=rem)
                loaded.append((pdf_path, p, base64.b64encode(tmp_path.read_bytes()).decode("ascii")))
            except asyncio.CancelledError:
                raise
            except Exception:
                continue
            finally:
                tmp_path.unlink(missing_ok=True)
        return await _transcribe_items(client, model, trajectory, deadline, loaded, pool)


async def save_expiring_images(
    messages: list[dict[str, Any]],
    keep: int,
    saved: dict[tuple[str, str], tuple[str, str]],
    environment: BaseEnvironment,
    deadline: float,
    *,
    client: AsyncOpenAI,
    model: str,
    trajectory: TrajectoryLogger,
    pool: ModelPool,
) -> None:
    """Chép chữ các ảnh của đề sắp bị bỏ khỏi hội thoại vào `saved` và /tmp/doc_text/; lỗi thì bỏ qua, ảnh chỉ mất như trước."""
    keys = {k for m in expiring_images(messages, keep) if (k := file_image(m)) is not None and k not in saved and not k[0].startswith("/tmp/")}
    if not keys:
        return
    deadline = min(deadline, time.monotonic() + IMAGE_TEXT_BUDGET_SEC)
    todo = sorted(keys)
    try:
        done = await _transcribe_items(client, model, trajectory, deadline, [(path, i, url.split(",", 1)[1]) for i, (path, url) in enumerate(todo)], pool)
        texts = {key: done[(key[0], i)] for i, key in enumerate(todo) if done.get((key[0], i), "").strip()}
        if not texts:
            return
        saved.update({key: (text, "") for key, text in texts.items()})
        await environment.exec("mkdir -p /tmp/doc_text", timeout_sec=max(1, int(min(10, deadline - time.monotonic()))))
        sem = asyncio.Semaphore(MAX_CONCURRENT_PAGES)
        for key, text in texts.items():
            if time.monotonic() < deadline:
                await _upload_text(sem, environment, _txt_path(key[0]), text + "\n", deadline)
                saved[key] = (text, _txt_path(key[0]))
    except asyncio.CancelledError:
        raise
    except Exception:
        return


def _scan_hint(docs: list[dict[str, Any]]) -> str:
    """Chỉ chỗ lưu ảnh của các trang scan vừa trả về; rỗng nếu mọi trang đều có lớp chữ."""
    scans = [(doc["path"], p, text.img) for doc in docs if not doc.get("error") for p, text in sorted(doc["pages"].items()) if isinstance(text, ScanText)]
    if not scans:
        return ""
    others = "" if len(scans) == 1 else "; trang khác đổi số sau `_p`" if len({s[0] for s in scans}) == 1 else "; trang và tệp khác: ls /tmp/doc_text/img"
    return f"\n\n[Có trang scan do máy chép chữ, số có thể sai. Ảnh gốc để đối chiếu bằng view_image: {scans[0][2]} (trang {scans[0][1]}){others}]"


def _format_result(docs: list[dict[str, Any]], *, force_full: bool = False) -> str:
    full_sections: list[str] = []
    unread_lines: list[str] = []
    for doc in docs:
        pdf_path = doc["path"]
        if err := doc.get("error"):
            unread_lines.append(f"Chưa đọc được: {pdf_path} ({err})")
            continue
        target_pages: list[int] = doc["target_pages"]
        pages: dict[int, str] = doc["pages"]
        if unread := [p for p in target_pages if p not in pages]:
            unread_lines.append(f"Chưa đọc được: {pdf_path} trang {_format_page_list(unread)}")
        body = "\n\n".join(f"## Trang {p}\n{pages.get(p, UNREAD_MARKER)}" for p in target_pages)
        full_sections.append(f"=== {pdf_path} ===\n{body}")

    joined_full = "\n\n".join(full_sections)
    if force_full or len(joined_full) <= FULL_TEXT_LIMIT:
        body_out = joined_full
    else:
        lines: list[str] = []
        for doc in docs:
            pdf_path = doc["path"]
            if err := doc.get("error"):
                lines.append(f"{pdf_path} | lỗi | {err[:60]}")
                continue
            target_pages, pages = doc["target_pages"], doc["pages"]
            first_line = next(
                (s[:60] for p in target_pages if p in pages for line in pages[p].splitlines() if (s := line.strip())),
                UNREAD_MARKER if any(p not in pages for p in target_pages) else "",
            )
            lines.append(f"{pdf_path} | {doc['num_pages']} trang | {first_line}")
        lines.append(
            "Bản chép chữ của mỗi tệp: /tmp/doc_text/<đường dẫn tệp, thay / bằng _>.txt. "
            "Đọc tiếp bằng shell (grep, cat) trên các tệp đó, hoặc gọi read_document với một tệp và pages."
        )
        body_out = "\n".join(lines)

    out = f"[read_document]\n{body_out}" if body_out else "[read_document]"
    if unread_lines:
        out = f"{out}\n\n" + "\n".join(unread_lines)
    scan_hint = _scan_hint(docs)
    if len(out) + len(scan_hint) <= DOC_OUTPUT_LIMIT:
        return out + scan_hint
    saved = _txt_path(docs[0]["path"]) if len(docs) == 1 else "/tmp/doc_text/<đường dẫn tệp, thay / bằng _>.txt"
    hint = f"\nKết quả đã bị cắt; bản đầy đủ: {saved} (đọc bằng grep, cat).{scan_hint}"
    return truncate_text(out, DOC_OUTPUT_LIMIT - len(hint)) + hint


async def read_document(
    args: dict[str, Any],
    environment: BaseEnvironment,
    deadline: float,
    *,
    client: AsyncOpenAI,
    model: str,
    trajectory: TrajectoryLogger,
    cache: dict[tuple[str, int], str],
    page_counts: dict[str, int],
    pool: ModelPool | None = None,
) -> tuple[str, bool]:
    """Read PDF text layers and transcribe scanned pages via the vision model."""
    if extra := sorted(set(args) - {"path", "pages"}):
        return f"Error (read_document): tham số không hợp lệ: {', '.join(extra)}", False
    raw_path = args.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return "Error (read_document): thiếu đường dẫn `path` hợp lệ.", False
    norm_path = _norm_posix(raw_path)

    raw_pages = args.get("pages")
    page_range: tuple[int, int] | None = None
    if raw_pages is not None and (not isinstance(raw_pages, str) or not (page_range := _parse_pages(raw_pages))):
        return 'Error (read_document): tham số `pages` không hợp lệ (dùng dạng "3" hoặc "2-5").', False

    if norm_path in page_counts:
        num_pages = page_counts[norm_path]
        if page_range is not None:
            if page_range[0] > num_pages:
                label = f"{page_range[0]}-{page_range[1]}" if page_range[0] != page_range[1] else str(page_range[0])
                return f"Error (read_document): tệp {norm_path} chỉ có {num_pages} trang, không có trang {label}.", False
            target_pages = list(range(page_range[0], min(page_range[1], num_pages) + 1))
        else:
            target_pages = list(range(1, num_pages + 1))
        if all((norm_path, p) in cache for p in target_pages):
            return _format_result(
                [{"path": norm_path, "num_pages": num_pages, "target_pages": target_pages, "pages": {p: cache[(norm_path, p)] for p in target_pages}}],
                force_full=page_range is not None,
            ), False

    if (rem := deadline - time.monotonic()) <= 0:
        return "Error (read_document): đã hết thời gian thực hiện.", False

    cached_by_path: dict[str, list[int]] = {}
    for doc_path, p in cache:
        cached_by_path.setdefault(doc_path, []).append(p)
    payload = json.dumps({"path": norm_path, "pages": list(page_range) if page_range else None, "cached": cached_by_path, "dpi": SCAN_DPI})
    cmd = f"python3 - {shlex.quote(payload)} <<'__DOC_EOF__'\n{_CONTAINER_SCRIPT}\n__DOC_EOF__"
    res = await environment.exec(f"bash -c {shlex.quote(cmd)}", timeout_sec=max(1, min(CONTAINER_TIMEOUT_SEC, int(rem))))
    if res.return_code != 0 or not (res.stdout or "").strip():
        return f"Error (read_document): lỗi đọc PDF trong container (exit {res.return_code}): {(res.stderr or res.stdout or '').strip()}", False

    data = json.loads(res.stdout)
    if err := data.get("error"):
        return f"Error (read_document): {err}", False
    docs = data.get("docs") or []
    if not docs:
        return f"Error (read_document): không tìm thấy tệp PDF nào trong {norm_path}.", False
    if all(d.get("error") for d in docs):
        return f"Error (read_document): không đọc được tệp PDF trong {norm_path}: {docs[0]['error']}", False

    sem = asyncio.Semaphore(MAX_CONCURRENT_PAGES)
    scan_jobs: list[tuple[str, int, str]] = []
    scan_imgs: dict[tuple[str, int], str] = {}
    for doc in docs:
        if doc.get("error"):
            continue
        pdf_path = doc["path"]
        page_counts[pdf_path] = doc["num_pages"]
        for p_str, text in doc["text_pages"].items():
            cache[(pdf_path, int(p_str))] = text
        for p_str, img_path in doc["scan_images"].items():
            scan_jobs.append((pdf_path, int(p_str), img_path))
            scan_imgs[(pdf_path, int(p_str))] = img_path

    transcribed: set[str] = set()
    if scan_jobs:
        batches = _pack_pages(scan_jobs)
        batch_results = await asyncio.gather(
            *(_transcribe_batch(sem, environment, client, model, trajectory, deadline - TRANSCRIBE_RESERVE_SEC, batch, pool or ModelPool([model])) for batch in batches)
        )
        for res_map in batch_results:
            for (pdf_path, p), text in res_map.items():
                cache[(pdf_path, p)] = _scan_text(text, scan_imgs[(pdf_path, p)])
                transcribed.add(pdf_path)

    formatted_docs: list[dict[str, Any]] = []
    upload_coros = []
    for doc in docs:
        if doc.get("error"):
            formatted_docs.append(doc)
            continue
        pdf_path, num_pages, target_pages = doc["path"], doc["num_pages"], doc["target_pages"]
        existing = {int(k): v for k, v in doc["existing_pages"].items()}
        full_pages: dict[int, str] = {}
        for p in range(1, num_pages + 1):
            if (pdf_path, p) in cache:
                full_pages[p] = cache[(pdf_path, p)]
            elif p in existing:
                full_pages[p] = cache[(pdf_path, p)] = existing[p]

        formatted_docs.append({"path": pdf_path, "num_pages": num_pages, "target_pages": target_pages, "pages": {p: full_pages[p] for p in target_pages if p in full_pages}})
        if not doc["has_txt"] or doc["text_pages"] or pdf_path in transcribed:
            txt_content = "\n\n".join(f"## Trang {p}\n{full_pages.get(p, UNREAD_MARKER)}" for p in range(1, num_pages + 1)) + "\n"
            upload_coros.append(_upload_text(sem, environment, _txt_path(pdf_path), txt_content, deadline))

    if upload_coros:
        await asyncio.gather(*upload_coros)
    return _format_result(formatted_docs, force_full=page_range is not None), False
