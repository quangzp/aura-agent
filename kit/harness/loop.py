"""Single-loop tool-calling agent runner with time, step, and context budgets."""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import openai
from openai import AsyncOpenAI

from .context import compact_history, drop_old_images
from .llm import create_completion
from .prompts import NUDGE_NO_TOOL, SCREEN_FINISH_CHECK, SCREEN_PROMPT, SYSTEM_PROMPT, WRAP_UP_PROMPT
from .screen import SCREEN_TOOL, ScreenState
from .tools import TOOLS, execute_tool
from .trajectory import TrajectoryLogger
from .verify import check, format_problems, snapshot

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext

TASK_BUDGET_SEC = 585.0
WRAP_UP_AT_SEC = 480.0
STOP_NEW_CALLS_AT_SEC = 570.0
MAX_MODEL_CALLS = 90
COMPACT_PROMPT_TOKENS = 24000
MAX_VERIFY_BLOCKS = 2
REPEAT_MSG = "\n[Bạn vừa lặp lại y hệt lệnh trước và nhận cùng kết quả. Hãy đổi cách làm.]"


def _cut_message(name: str) -> str:
    return (
        f"Error ({name}): lời gọi bị cắt vì quá dài nên chưa được thực hiện. "
        "Chia nhỏ: ghi tệp thành nhiều phần, mỗi phần dưới 150 dòng "
        "(phần đầu bằng write_file, các phần sau nối thêm bằng shell với cat >> tệp <<'EOF')."
    )


def _history_args(raw: str | None) -> str:
    if not raw:
        return "{}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return "{}"
    return raw if isinstance(parsed, dict) else "{}"


async def run_loop(
    *,
    client: AsyncOpenAI,
    model: str,
    screen_model: str | None = None,
    thinking: bool = False,
    instruction: str,
    environment: BaseEnvironment,
    context: AgentContext,
    trajectory: TrajectoryLogger,
) -> None:
    """Drive the LLM tool loop until `finish`, second consecutive no-tool reply, or budget limits."""
    started = time.monotonic()
    deadline = started + TASK_BUDGET_SEC
    has_screen = "DISPLAY=:" in instruction or "xdotool" in instruction
    base_system = f"{SYSTEM_PROMPT}{SCREEN_PROMPT}" if has_screen else SYSTEM_PROMPT
    tools = [*TOOLS, SCREEN_TOOL] if has_screen else TOOLS
    screen_state = ScreenState() if has_screen else None
    # v-flash chọn số trên ảnh đúng hơn v-swift; read_document vẫn chép chữ bằng `model`.
    chat_model = screen_model if has_screen and screen_model else model
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": base_system},
        {"role": "user", "content": instruction},
    ]
    last_prompt = consecutive_no_tools = verify_blocks = 0
    wrap_up_sent = False
    doc_cache: dict[tuple[str, int], str] = {}
    doc_counts: dict[str, int] = {}
    notes: list[str] = []
    prev_step: tuple[list[tuple[str, str]], list[Any], list[dict[str, Any]]] | None = None

    completed = False
    try:
        input_snapshot = await snapshot(environment, deadline)
        for step in range(1, MAX_MODEL_CALLS + 1):
            elapsed = time.monotonic() - started
            if elapsed >= STOP_NEW_CALLS_AT_SEC:
                break
            if not wrap_up_sent and (elapsed >= WRAP_UP_AT_SEC or step >= MAX_MODEL_CALLS - 4):
                if messages and messages[-1].get("role") == "user":
                    messages[-1]["content"] = f"{messages[-1]['content']}\n\n{WRAP_UP_PROMPT}"
                else:
                    messages.append({"role": "user", "content": WRAP_UP_PROMPT})
                wrap_up_sent = True
            if last_prompt > COMPACT_PROMPT_TOKENS:
                compact_history(messages, keep_recent_tools=6)
            drop_old_images(messages, keep=2)

            try:
                response = await create_completion(
                    client, model=chat_model, messages=messages, tools=tools, deadline=deadline, thinking=thinking
                )
            except openai.APIError:
                if time.monotonic() - started >= WRAP_UP_AT_SEC:
                    break
                raise
            if (usage := getattr(response, "usage", None)) is not None:
                last_prompt = getattr(usage, "prompt_tokens", None) or 0

            choice = response.choices[0]
            msg = choice.message
            raw_calls = [(tc.id, tc.function.name, tc.function.arguments or "") for tc in (msg.tool_calls or [])]
            is_cut = getattr(choice, "finish_reason", None) == "length" and bool(raw_calls)
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content if raw_calls else (msg.content or ""),
            }
            if raw_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc_id,
                        "type": "function",
                        "function": {"name": name, "arguments": "{}" if is_cut else _history_args(raw_args)},
                    }
                    for tc_id, name, raw_args in raw_calls
                ]
            messages.append(assistant_msg)

            trajectory.record_response(
                step=step,
                model=chat_model,
                response=response,
                tool_calls=[
                    {"id": tc_id, "name": name, "arguments": raw_args}
                    for tc_id, name, raw_args in raw_calls
                ],
                elapsed_sec=time.monotonic() - started,
            )

            if not raw_calls:
                prev_step = None
                consecutive_no_tools += 1
                if consecutive_no_tools >= 2:
                    break
                messages.append({"role": "user", "content": NUDGE_NO_TOOL})
                continue

            consecutive_no_tools = 0
            finished = False
            tool_results: list[dict[str, str]] = []
            raw_outputs: list[Any] = []
            step_msgs: list[dict[str, Any]] = [assistant_msg]
            for tc_id, name, raw_args in raw_calls:
                if is_cut:
                    output: str | list[dict[str, Any]] = _cut_message(name)
                    done = False
                else:
                    prev_notes = len(notes)
                    output, done = await execute_tool(
                        name,
                        raw_args,
                        environment,
                        deadline,
                        client=client,
                        model=model,
                        trajectory=trajectory,
                        doc_cache=doc_cache,
                        doc_counts=doc_counts,
                        notes=notes,
                        screen_state=screen_state,
                    )
                    if len(notes) > prev_notes:
                        messages[0]["content"] = (
                            base_system + "\n\n## Sổ ghi chú của bạn\n" + "\n".join("- " + n for n in notes)
                        )
                    if (
                        name == "finish"
                        and done
                        and not wrap_up_sent
                        and time.monotonic() - started < WRAP_UP_AT_SEC
                        and step < MAX_MODEL_CALLS - 4
                    ):
                        if verify_blocks < MAX_VERIFY_BLOCKS and (
                            problems := await check(environment, input_snapshot, instruction, deadline)
                        ):
                            verify_blocks += 1
                            output = format_problems(problems)
                            done = False
                        elif screen_state is not None and not screen_state.finish_checked:
                            screen_state.finish_checked = True
                            output = SCREEN_FINISH_CHECK
                            done = False
                tool_msg: dict[str, Any] = {"role": "tool", "tool_call_id": tc_id, "content": output}
                messages.append(tool_msg)
                step_msgs.append(tool_msg)
                raw_outputs.append(output)
                log_output = (
                    " ".join(p["text"] for p in output if isinstance(p, dict) and p.get("type") == "text")
                    if isinstance(output, list)
                    else output
                )
                tool_results.append({"tool_call_id": tc_id, "name": name, "output": log_output})
                if done:
                    finished = True

            cur_calls = [(name, raw_args) for _, name, raw_args in raw_calls]
            if prev_step is not None and (cur_calls, raw_outputs) == (prev_step[0], prev_step[1]):
                drop_ids = {id(m) for m in prev_step[2]}
                messages[:] = [m for m in messages if id(m) not in drop_ids]
                last_msg = step_msgs[-1]
                if isinstance(last_msg["content"], list):
                    last_msg["content"] = [*last_msg["content"], {"type": "text", "text": REPEAT_MSG}]
                else:
                    last_msg["content"] = f"{last_msg['content']}{REPEAT_MSG}"
                tool_results[-1]["output"] += REPEAT_MSG
            prev_step = (cur_calls, raw_outputs, step_msgs)

            trajectory.record_tool_results(tool_results, elapsed_sec=time.monotonic() - started)
            if finished:
                break
        completed = True
    finally:
        context.n_input_tokens = trajectory.total_input_tokens
        context.n_output_tokens = trajectory.total_output_tokens
        try:
            trajectory.close()
        except Exception:
            if completed:
                raise
