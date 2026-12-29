"""Duyệt kế hoạch một lần trước khi ghi: người làm viết /tmp/plan.json, model mạnh đọc rồi trả lời ngắn từng mục.

Người duyệt không chạy code, nên chỉ được bắt lỗi cách hiểu đề, phạm vi, điều kiện loại trừ, mã lý do;
số ngày và số tiền thì chỉ được yêu cầu người làm chạy lại script, không tự đưa số mới.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import time
from typing import TYPE_CHECKING, Any

import openai

from .llm import thinking_args

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from .llm import ModelPool
    from .trajectory import TrajectoryLogger

ENABLED = os.environ.get("HARNESS_REVIEW") != "0"
PLAN_PATH = "/tmp/plan.json"
SKILL_MARK = "## Xét duyệt theo quy chế"
REVIEW_TIMEOUT_SEC = 40.0
# Quá các mốc này thì không duyệt và không chặn nữa: bài màn hình chậm hơn nên dừng sớm hơn.
LAST_SCREEN_SEC = 360.0
LAST_TEXT_SEC = 420.0
MAX_PLAN_CHARS = 12000
MAX_INSTRUCTION_CHARS = 6000
MAX_DOC_CHARS = 9000
REVIEW_MAX_TOKENS = 700
# HARNESS_REVIEW_THINKING=low|medium|xhigh: người duyệt suy luận trước khi trả lời, và bài chỉ ghi tệp cũng phải qua duyệt trước khi kết thúc.
# Mặc định tắt cho tới khi đo xong trên bộ nhỏ.
_EFFORT = os.environ.get("HARNESS_REVIEW_THINKING", "").strip()
THINKING = _EFFORT if _EFFORT in ("low", "medium", "xhigh") else ""
THINKING_TIMEOUT_SEC = 90.0
THINKING_MAX_TOKENS = 8192  # phần suy luận tính chung vào giới hạn này
DOC_DIR = "/tmp/doc_chu"  # nơi doc.py lưu chữ đã đọc
_POLICY_NAMES = ("quy_che", "quy_dinh", "quy_tac", "chinh_sach", "policy")
_POLICY_RE = re.compile(r"quy (chế|định|tắc)|chính sách", re.I)

GATE_MSG = (
    "Error: chưa ghi nhận gì. Bài xét duyệt theo quy chế phải có kế hoạch trước lần ghi đầu tiên: "
    f"viết script tính ra `{PLAN_PATH}` theo kỹ năng 'Xét duyệt theo quy chế' (gồm `cach_hieu_de` và từng mục), "
    "kế hoạch sẽ được duyệt một lần, rồi mới thao tác. Chỉ nhắc một lần."
)

FINISH_GATE_MSG = (
    "Error: chưa kết thúc. Bài làm theo quy định nên kết quả phải được duyệt một lần trước khi kết thúc: "
    f"ghi `{PLAN_PATH}` bằng một lệnh shell, gồm "
    '{"dieu_khoan": [{"trich": "<nguyên văn điều khoản về chọn, loại trừ, ưu tiên, phạm vi>", '
    '"co_trong_du_lieu": ["<mọi phương án, đối tượng mà điều khoản này xét tới>"], "da_dung": ["..."], "da_loai": {"<phương án>": "<vì sao>"}}], '
    '"ket_qua": "<tóm tắt đã ghi gì>"}. Lấy từ dữ liệu và việc đã làm thật, chỗ nào thấy làm chưa đúng điều khoản thì sửa kết quả trước. Chỉ nhắc một lần.'
)

REVIEW_PROMPT = """Bạn là người duyệt kế hoạch. Người làm đã đọc đề, quy chế và dữ liệu, rồi tính bằng script ra kế hoạch dưới đây. Bạn KHÔNG chạy được code và KHÔNG thấy phần mềm.

Chỉ kiểm bốn việc, chỉ dựa vào câu chữ của đề, quy chế và sổ ghi chú dưới đây:
1. Cách hiểu đề: phạm vi (đối tượng, phòng ban, trạng thái, khoảng thời gian) và cách hiểu đã chọn cho chỗ mơ hồ có trái câu chữ của đề hoặc quy chế không.
2. Có sót hay thừa mục nào so với phạm vi đó không.
3. Mã lý do có đúng tên trong quy chế hoặc đề, và đúng thứ tự ưu tiên không.
4. Quyết định từng mục có trái một điều khoản cụ thể không. Mục còn để ngỏ (chưa quyết) thì nêu điều khoản giúp quyết.

Chỉ ghi SAI khi chỉ ra được câu chữ cụ thể bị trái. KHÔNG dùng hiểu biết bên ngoài (địa lý, giá thị trường, tên thật…): dữ liệu trên phần mềm là đúng.
KHÔNG tự tính lại ngày hay tiền; nghi số sai thì ghi KIỂM LẠI kèm điều khoản. Không nhận xét về sổ ghi chú hay cách trình bày.
Trả lời bằng tiếng Việt, tối đa 8 dòng:
- Không có lỗi chắc chắn: đúng một dòng `OK`.
- Có lỗi: mỗi dòng `SAI <mã mục hoặc CHUNG>: <trích điều khoản> -> <vì sao trái>` hoặc `KIỂM LẠI <mã mục>: <điều khoản cần đối chiếu>`.

## Đề bài
{instruction}

## Quy chế, tài liệu người làm đã đọc
{docs}

## Sổ ghi chú của người làm
{notes}

## Kế hoạch ({path})
{plan}
"""

WRAP = (
    "\n\n[Người duyệt kế hoạch (model khác, không chạy code)]\n{text}\n"
    "Đối chiếu từng ý với đề và quy chế. Ý nào đúng thì sửa script, chạy lại để ghi lại kế hoạch rồi mới thao tác; "
    "ý nào người duyệt hiểu sai thì giữ nguyên. Số tính bằng script được ưu tiên hơn số người duyệt nêu. Kế hoạch chỉ được duyệt một lần."
)


def applies(system_prompt: str, strong_model: str | None) -> bool:
    return ENABLED and bool(strong_model) and SKILL_MARK in system_prompt


def gates_finish(instruction: str, strong_model: str | None, screen: bool) -> bool:
    """Bài không có màn hình mà đề nhắc tới quy chế, quy định, chính sách: duyệt trước khi kết thúc nếu chưa duyệt lần nào."""
    return ENABLED and bool(THINKING) and bool(strong_model) and not screen and bool(_POLICY_RE.search(instruction or ""))


def too_late(elapsed: float, screen: bool) -> bool:
    return elapsed > (LAST_SCREEN_SEC if screen else LAST_TEXT_SEC)


def touches_plan(name: str, raw_args: str) -> bool:
    return name in ("shell", "write_file") and PLAN_PATH in (raw_args or "")


def is_first_write(name: str, raw_args: str) -> bool:
    """Lệnh ghi không sửa lại được: gửi bằng gui.py (trừ --tiep) hoặc bấm nút ghi nhận trên màn hình."""
    if name == "shell":
        cmd = raw_args or ""
        return "gui.py" in cmd and "--tiep" not in cmd
    if name == "screen":
        try:
            commit = (json.loads(raw_args or "{}") or {}).get("commit")
        except (ValueError, AttributeError):
            return False
        return isinstance(commit, dict) and bool(str(commit.get("button") or "").strip())
    return False


def doc_text(docs: dict[tuple[str, int], str]) -> str:
    """Chữ các tài liệu đã đọc, quy chế/chính sách trước, cắt theo trần."""
    rank = lambda k: (0 if any(w in k[0].lower() for w in _POLICY_NAMES) else 1, k)
    parts, size = [], 0
    for path, page in sorted(docs, key=rank):
        chunk = f"[{path} trang {page}]\n{docs[(path, page)].strip()}"
        if size + len(chunk) > MAX_DOC_CHARS:
            parts.append(chunk[: max(0, MAX_DOC_CHARS - size)])
            break
        parts.append(chunk)
        size += len(chunk)
    return "\n\n".join(parts) or "(không có; tài liệu có thể nằm trên phần mềm)"


async def read_plan(environment: BaseEnvironment, deadline: float) -> str | None:
    rem = deadline - time.monotonic()
    if rem <= 1:
        return None
    try:
        res = await environment.exec(
            f"bash -c {shlex.quote(f'head -c {MAX_PLAN_CHARS} {PLAN_PATH} 2>/dev/null')}", timeout_sec=max(1, min(10, int(rem)))
        )
    except Exception:
        return None
    text = (res.stdout or "").strip()
    return text or None


async def read_saved_policies(environment: BaseEnvironment, deadline: float) -> dict[tuple[str, int], str]:
    """Chữ quy chế mà người làm đọc bằng doc.py: nằm trong tệp, không qua read_document nên không có trong bộ nhớ đệm."""
    rem = deadline - time.monotonic()
    if rem <= 1:
        return {}
    names = " -o ".join(f"-iname '*{w}*.txt'" for w in _POLICY_NAMES)
    cmd = f"find {DOC_DIR} -maxdepth 1 -type f \\( {names} \\) 2>/dev/null | sort | head -5 | while read -r f; do printf '\\n=====TEP %s\\n' \"$f\"; head -c {MAX_DOC_CHARS} \"$f\"; done"
    try:
        res = await environment.exec(f"bash -c {shlex.quote(cmd)}", timeout_sec=max(1, min(10, int(rem))))
    except Exception:
        return {}
    docs = {}
    for chunk in (res.stdout or "").split("\n=====TEP ")[1:]:
        name, _, text = chunk.partition("\n")
        if text.strip():
            docs[(name.strip(), 1)] = text
    return docs


async def review_plan(
    client: AsyncOpenAI,
    *,
    model: str,
    pool: ModelPool,
    trajectory: TrajectoryLogger,
    deadline: float,
    instruction: str,
    notes: list[str],
    plan: str,
    docs: dict[tuple[str, int], str] | None = None,
) -> str | None:
    """Câu trả lời của người duyệt đã bọc sẵn để nối vào kết quả công cụ; None nếu lỗi hay quá giờ."""
    prompt = REVIEW_PROMPT.format(
        instruction=instruction[:MAX_INSTRUCTION_CHARS],
        notes="\n".join("- " + n for n in notes) or "(trống)",
        docs=doc_text(docs or {}),
        path=PLAN_PATH,
        plan=plan,
    )
    stop = min(deadline, time.monotonic() + (THINKING_TIMEOUT_SEC if THINKING else REVIEW_TIMEOUT_SEC))
    used = pool.pick(model)
    try:
        response = await asyncio.wait_for(
            pool.send(
                client,
                used,
                deadline=stop,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=THINKING_MAX_TOKENS if THINKING else REVIEW_MAX_TOKENS,
                stream=False,
                **(thinking_args(used, THINKING) if THINKING else {}),
            ),
            timeout=max(0.1, stop - time.monotonic()),
        )
    except asyncio.CancelledError:
        raise
    except (asyncio.TimeoutError, openai.APIError, Exception):
        return None
    pool.succeeded(used)
    trajectory.record_sub_call(model=used, response=response)
    choice = response.choices[0] if getattr(response, "choices", None) else None
    text = (choice.message.content or "").strip() if choice is not None else ""
    if not text:
        return None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:10]
    if lines and lines[0].upper().rstrip(".") == "OK" and len(lines) == 1:
        return "\n\n[Người duyệt kế hoạch: OK. Làm theo kế hoạch.]"
    return WRAP.format(text="\n".join(lines))
