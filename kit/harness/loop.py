"""Single-loop tool-calling agent runner with time, step, and context budgets."""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import openai
from openai import AsyncOpenAI

from .context import compact_history, drop_old_images
from .llm import create_completion
from .prompts import NUDGE_NO_TOOL, SYSTEM_PROMPT, WRAP_UP_PROMPT
from .tools import TOOLS, execute_tool
from .trajectory import TrajectoryLogger

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext

TASK_BUDGET_SEC = 585.0
WRAP_UP_AT_SEC = 480.0
STOP_NEW_CALLS_AT_SEC = 570.0
MAX_MODEL_CALLS = 60
COMPACT_PROMPT_TOKENS = 24000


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
    instruction: str,
    environment: BaseEnvironment,
    context: AgentContext,
    trajectory: TrajectoryLogger,
) -> None:
    """Drive the LLM tool loop until `finish`, second consecutive no-tool reply, or budget limits."""
    started = time.monotonic()
    deadline = started + TASK_BUDGET_SEC
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": instruction},
    ]
    total_in = total_out = last_prompt = consecutive_no_tools = 0
    wrap_up_sent = False

    try:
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
                    client, model=model, messages=messages, tools=TOOLS, deadline=deadline
                )
            except openai.APIError:
                if time.monotonic() - started >= WRAP_UP_AT_SEC:
                    break
                raise
            if (usage := getattr(response, "usage", None)) is not None:
                last_prompt = getattr(usage, "prompt_tokens", None) or 0
                total_in += last_prompt
                total_out += getattr(usage, "completion_tokens", None) or 0

            msg = response.choices[0].message
            raw_calls = [(tc.id, tc.function.name, tc.function.arguments or "") for tc in (msg.tool_calls or [])]
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content if raw_calls else (msg.content or ""),
            }
            if raw_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc_id,
                        "type": "function",
                        "function": {"name": name, "arguments": _history_args(raw_args)},
                    }
                    for tc_id, name, raw_args in raw_calls
                ]
            messages.append(assistant_msg)

            trajectory.record_response(
                step=step,
                model=model,
                response=response,
                tool_calls=[
                    {"id": tc_id, "name": name, "arguments": raw_args}
                    for tc_id, name, raw_args in raw_calls
                ],
                elapsed_sec=time.monotonic() - started,
            )

            if not raw_calls:
                consecutive_no_tools += 1
                if consecutive_no_tools >= 2:
                    break
                messages.append({"role": "user", "content": NUDGE_NO_TOOL})
                continue

            consecutive_no_tools = 0
            finished = False
            tool_results: list[dict[str, str]] = []
            for tc_id, name, raw_args in raw_calls:
                output, done = await execute_tool(name, raw_args, environment, deadline)
                messages.append({"role": "tool", "tool_call_id": tc_id, "content": output})
                log_output = (
                    " ".join(p["text"] for p in output if isinstance(p, dict) and p.get("type") == "text")
                    if isinstance(output, list)
                    else output
                )
                tool_results.append({"tool_call_id": tc_id, "name": name, "output": log_output})
                if done:
                    finished = True

            trajectory.record_tool_results(tool_results, elapsed_sec=time.monotonic() - started)
            if finished:
                break
    finally:
        context.n_input_tokens = total_in
        context.n_output_tokens = total_out
