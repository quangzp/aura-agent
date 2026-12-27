"""Duyệt kế hoạch một lần trước khi ghi: người làm viết /tmp/plan.json, model mạnh đọc rồi trả lời ngắn từng mục.

Người duyệt không chạy code, nên chỉ được bắt lỗi cách hiểu đề, phạm vi, điều kiện loại trừ, mã lý do;
số ngày và số tiền thì chỉ được yêu cầu người làm chạy lại script, không tự đưa số mới.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import time
from typing import TYPE_CHECKING, Any

import openai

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
REVIEW_MAX_TOKENS = 700

GATE_MSG = (
    "Error: chưa ghi nhận gì. Bài xét duyệt theo quy chế phải có kế hoạch trước lần ghi đầu tiên: "
    f"viết script tính ra `{PLAN_PATH}` theo kỹ năng 'Xét duyệt theo quy chế' (gồm `cach_hieu_de` và từng mục), "
    "kế hoạch sẽ được duyệt một lần, rồi mới thao tác. Chỉ nhắc một lần."
)

REVIEW_PROMPT = """Bạn là người duyệt kế hoạch. Người làm đã đọc đề, quy chế và dữ liệu, rồi tính bằng script ra kế hoạch dưới đây. Bạn KHÔNG chạy được code.

Chỉ kiểm bốn việc:
1. Cách hiểu đề: phạm vi (đối tượng, phòng ban, trạng thái, khoảng thời gian), và điểm mơ hồ đã chọn có căn cứ đúng câu chữ của đề hoặc quy chế không.
2. Có sót hay thừa mục nào so với phạm vi đó không (so với `thong_ke` và danh sách mục).
3. Điều kiện loại trừ, thứ tự ưu tiên mã lý do, mã lý do có đúng tên quy chế hoặc đề nêu không.
4. Quyết định từng mục có khớp với điều khoản đã ghi trong sổ không.

KHÔNG tự tính lại ngày hay tiền. Nếu nghi số sai, ghi KIỂM LẠI kèm điều khoản để người làm chạy lại script.
Trả lời bằng tiếng Việt, tối đa 10 dòng, không giải thích dài:
- Không có lỗi: đúng một dòng `OK`.
- Có lỗi: mỗi dòng `SAI <mã mục hoặc CHUNG>: <điều nào, vì sao>` hoặc `KIỂM LẠI <mã mục>: <điều khoản cần đối chiếu>`.

## Đề bài
{instruction}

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
) -> str | None:
    """Câu trả lời của người duyệt đã bọc sẵn để nối vào kết quả công cụ; None nếu lỗi hay quá giờ."""
    prompt = REVIEW_PROMPT.format(
        instruction=instruction[:MAX_INSTRUCTION_CHARS],
        notes="\n".join("- " + n for n in notes) or "(trống)",
        path=PLAN_PATH,
        plan=plan,
    )
    stop = min(deadline, time.monotonic() + REVIEW_TIMEOUT_SEC)
    used = pool.pick(model)
    try:
        response = await asyncio.wait_for(
            pool.send(
                client,
                used,
                deadline=stop,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=REVIEW_MAX_TOKENS,
                stream=False,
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
