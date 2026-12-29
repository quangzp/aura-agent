"""Single-loop tool-calling agent runner with time, step, and context budgets."""
from __future__ import annotations

import asyncio
import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from openai import AsyncOpenAI

from .context import SHELL_DIR, compact_history, drop_old_images, drop_reopened_images, shell_to_save
from .documents import DESCRIBE, save_expiring_images
from .errors import ErrorTracker
from .llm import HEDGE_AFTER_SEC, SCREEN_HEDGE_AFTER_SEC, ModelPool, create_completion
from .prompts import EARLY_OUTPUT, FALLBACK_MARK, FALLBACK_NOTE, INTERIM_OUTPUT, MISSING_OUTPUT, NOTE_REMINDER, NUDGE_CUT_TEXT, NUDGE_NO_TOOL, SCREEN_FINISH_CHECK, SCREEN_HTTP_PROMPT, SCREEN_PROMPT, SCREEN_WRAP_UP, SYSTEM_PROMPT, WRAP_UP_PROMPT
from .screen import ScreenState, screen_tool
from . import giao_viec, khao_sat, muc_luc, review, subagent
from .skills import SKILL_DIR, prepare, strip_block
from .tools import KEEP_FILE_IMAGES, KEEP_SCREEN_IMAGES, TOOLS, execute_tool, is_progress
from .trajectory import TrajectoryLogger
from .verify import _OUTPUT_PATH_RE, check, format_problems, missing_outputs, snapshot

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext

TASK_BUDGET_SEC = 585.0
WRAP_UP_AT_SEC = 480.0
# Bài màn hình có kèm tệp kết quả: ở b0003/q0004 nhiều lượt hết 600 s khi còn bấm qua lại giữa các trang,
# để lại tệp rỗng. Nhắc ghi tệp tạm giữa chừng và chốt sớm hơn để kịp làm nốt và ghi tệp.
SCREEN_OUTPUT_INTERIM_AT_SEC = 300.0
SCREEN_OUTPUT_WRAP_UP_AT_SEC = 430.0
STOP_NEW_CALLS_AT_SEC = 570.0
# Chỉ để chặn vòng lặp vô tận: bình thường giới hạn giờ dừng bài trước khi tới mức này.
MAX_MODEL_CALLS = 150
# Nhiệt độ 0 để ba lượt chấm cho cùng kết quả; khi lặp thì tăng nhẹ để thoát vòng.
TEMPERATURE = 0.0
STUCK_TEMPERATURE = 0.3
# Đủ để model thay thế đọc lại cách làm, gọi lại rồi xem kết quả.
STRONG_STEPS = 3
# Mặc định không giới hạn token mỗi bài, chỉ dừng theo giờ và số bước. Cần giữ hạn mức của đội thì đặt hai biến này:
# chạm mốc đầu thì nhắc chốt như khi gần hết giờ, chạm mốc sau thì thôi gọi model.
TOKEN_WRAP_UP = int(os.environ.get("HARNESS_TOKEN_WRAP_UP") or 0) or math.inf
TOKEN_STOP = int(os.environ.get("HARNESS_TOKEN_STOP") or 0) or math.inf
COMPACT_PROMPT_TOKENS = 24000
# v-flash nhận tới 128K token và hạn mức mỗi phút cao nhất, nên giữ được hội thoại dài hơn.
LONG_COMPACT_PROMPT_TOKENS = 48000
MAX_VERIFY_BLOCKS = 2
# Gần hết giờ mà chưa có tệp kết quả: chỉ còn các công cụ này, tối đa chừng này lượt để không bị kẹt.
OUTPUT_TOOLS = frozenset({"shell", "write_file", "finish"})
MAX_OUTPUT_ONLY_STEPS = 3
REPEAT_MSG = "\n[Bạn vừa lặp lại y hệt lệnh trước và nhận cùng kết quả. Hãy đổi cách làm.]"
LOOP_MSG = "\n[Bạn đang lặp đi lặp lại đúng mấy bước vừa rồi mà không tiến triển. Những số đã bấm không đưa tới nơi bạn nghĩ. Đừng làm lại lần nữa: đọc lại đề và sổ ghi chú, rồi chọn số khác hoặc chuyển sang việc tiếp theo.]"
LOOP_MSG_FILES = "\n[Bạn đang lặp đi lặp lại đúng mấy bước vừa rồi và nhận lại cùng kết quả, xem thêm cũng không có gì mới. Dùng những gì đã đọc được ở trên để làm bước tiếp theo của đề; chỗ nào chưa chắc thì chỉ xem lại đúng chỗ đó một lần.]"
MAX_LOOP_PERIOD = 4
SAVE_SHELL_TIMEOUT_SEC = 10
# Lượt chỉ viết chữ tới khi bị cắt thường là một đoạn lặp đi lặp lại: chỉ giữ phần đầu trong hội thoại.
CUT_TEXT_CHARS = 1500


def _is_cycle(calls: list[Any]) -> bool:
    """True nếu các bước cuối là một chuỗi 2 tới MAX_LOOP_PERIOD bước khác nhau vừa được làm lại y hệt.

    Mỗi bước gồm lệnh và dấu vân tay màn hình sau lệnh, nên lật trang (lệnh giống, màn hình khác) không bị tính.
    """
    return any(
        len(calls) >= 2 * p and calls[-p:] == calls[-2 * p : -p] and any(c != calls[-1] for c in calls[-p:])
        for p in range(2, MAX_LOOP_PERIOD + 1)
    )


def _add_user(messages: list[dict[str, Any]], text: str) -> None:
    """Thêm lời nhắc; gộp vào tin nhắn cuối nếu đó đã là tin của user."""
    if messages[-1].get("role") == "user":
        messages[-1]["content"] = f"{messages[-1]['content']}\n\n{text}"
    else:
        messages.append({"role": "user", "content": text})


async def _save_shell(messages: list[dict[str, Any]], saved: dict[str, str], environment: BaseEnvironment, deadline: float) -> None:
    """Lưu vào container bản đầy đủ của các lượt shell sắp rút gọn; chỉ ghi nhận đường dẫn khi đã lưu xong."""
    texts = shell_to_save(messages, saved=saved)
    timeout = min(SAVE_SHELL_TIMEOUT_SEC, deadline - time.monotonic())
    if not texts or timeout <= 0:
        return
    names = {tc_id: f"{n}.txt" for n, tc_id in enumerate(texts, len(saved) + 1)}
    try:
        with tempfile.TemporaryDirectory(prefix="vnpt_shell_") as tmp:
            for tc_id, text in texts.items():
                (Path(tmp) / names[tc_id]).write_text(text, encoding="utf-8", newline="\n")
            await asyncio.wait_for(environment.upload_dir(tmp, SHELL_DIR), timeout)
    except Exception:
        return  # không lưu được thì đoạn thay thế chỉ không có đường dẫn
    saved.update({tc_id: f"{SHELL_DIR}/{name}" for tc_id, name in names.items()})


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
    scan_model: str | None = None,
    long_models: frozenset[str] = frozenset(),
    fallback_models: list[str] | None = None,
    strong_model: str | None = None,
    reader_model: str | None = None,
    check_model: str | None = None,
    select_model: str | None = None,
    thinking: bool = False,
    instruction: str,
    environment: BaseEnvironment,
    context: AgentContext,
    trajectory: TrajectoryLogger,
) -> None:
    """Drive the LLM tool loop until `finish`, second consecutive no-tool reply, or budget limits."""
    started = time.monotonic()
    deadline = started + TASK_BUDGET_SEC
    has_http = "gui.local" in instruction or ".gui_token" in instruction
    has_screen = has_http or "DISPLAY=:" in instruction or "xdotool" in instruction
    base_system = f"{SYSTEM_PROMPT}{SCREEN_HTTP_PROMPT if has_http else SCREEN_PROMPT}" if has_screen else SYSTEM_PROMPT
    tools = [*TOOLS, screen_tool(has_http)] if has_screen else TOOLS
    screen_state = ScreenState(http=has_http) if has_screen else None
    # v-flash chọn số trên ảnh đúng hơn v-swift; read_document vẫn chép chữ bằng `model`.
    chat_model = screen_model if has_screen and screen_model else model
    pool = ModelPool([chat_model, *(fallback_models or [])])
    trajectory.gateway_log = pool.log
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": base_system},
        {"role": "user", "content": instruction},
    ]
    last_prompt = consecutive_no_tools = verify_blocks = 0
    wrap_up_sent = note_reminded = interim_sent = delegated = False
    plan_reviewed = plan_gated = False
    screen_output = has_screen and bool(_OUTPUT_PATH_RE.findall(instruction or ""))
    output_only_steps = 0
    doc_cache: dict[tuple[str, int], str] = {}
    doc_counts: dict[str, int] = {}
    keep_images = KEEP_SCREEN_IMAGES if has_screen else KEEP_FILE_IMAGES
    image_texts: dict[tuple[str, str], tuple[str, str]] = {}
    notes: list[str] = []
    saved_shell: dict[str, str] = {}
    stuck = False
    strong_left = 0
    errors = ErrorTracker()
    recent_calls: list[tuple[list[tuple[str, str]], str | None]] = []
    prev_step: tuple[list[tuple[str, str]], list[Any], list[dict[str, Any]]] | None = None

    completed = False
    try:
        input_snapshot, skills = await asyncio.gather(
            snapshot(environment, instruction, deadline),
            prepare(environment, instruction, deadline, screen=has_screen),
        )
        base_system += skills
        messages[0]["content"] = base_system
        reader = subagent.SubReader(instruction, reader_model or model, check_model) if subagent.applies(skills, has_screen) else None
        # Luồng agent chính tự chia việc: vẫn chép scan và tóm tắt trước, nhưng không có bước harness chọn tệp và giao việc.
        splitting = giao_viec.applies(has_screen)
        jobs: giao_viec.Dispatcher | None = None
        plan_cut = False  # bước chia việc đã một lần nghĩ hết giới hạn
        if reader is not None:
            tools = [*tools, subagent.TOOL]
        surveying = (khao_sat.ENABLED or splitting) and not has_screen
        index = await muc_luc.build(environment, deadline, excerpt_chars=khao_sat.RAW_CHARS if surveying else 0, min_files=khao_sat.MIN_FILES if surveying else muc_luc.MIN_FILES, describe=splitting) if (muc_luc.ENABLED or splitting) and not has_screen else None
        if index is not None and splitting:
            described = DESCRIBE.set(True)
            try:
                await khao_sat.survey(
                    index, instruction, environment, deadline, client=client, reader_model=reader_model or model, scan_model=scan_model or model,
                    select_model=select_model or model, pool=pool, trajectory=trajectory, doc_cache=doc_cache, doc_counts=doc_counts, summary_only=True,
                )
            finally:
                DESCRIBE.reset(described)
            jobs = giao_viec.Dispatcher(reader_model or model, index, instruction)
            await index.save(environment, deadline)
            tools = [*tools, giao_viec.TOOL]
            base_system += "\n\n" + (SKILL_DIR / "giao_viec.md").read_text(encoding="utf-8").rstrip()
            await jobs.prepare(environment, deadline)
            messages += [*jobs.opening(), {"role": "user", "content": "\n\n".join(filter(None, [jobs.ready_text(), giao_viec.PLAN_PROMPT]))}]
            messages[0]["content"] = base_system
        elif index is not None:
            base_system += muc_luc.NOTE.format(n=index.total)
            if surveying:
                await khao_sat.survey(
                    index, instruction, environment, deadline, client=client, reader_model=reader_model or model, scan_model=scan_model or model,
                    select_model=select_model or reader_model or model, pool=pool, trajectory=trajectory, doc_cache=doc_cache, doc_counts=doc_counts,
                    splitting=reader is not None,
                )
                base_system += khao_sat.note(index)
                if reader is not None:
                    reader.skip = khao_sat.skipped(index)
                    # Việc độc lập được giao ngay; kết quả vào hội thoại như một lần gọi chia_doc để về sau rút gọn được.
                    done_msgs, assigned = await khao_sat.assign(
                        index, reader, environment, deadline, client=client, pool=pool, trajectory=trajectory, doc_cache=doc_cache
                    )
                    messages += done_msgs
                    delegated = bool(done_msgs)
                    base_system += assigned
            messages[0]["content"] = base_system
        finish_gate = review.gates_finish(instruction, strong_model, has_screen)
        review_on = review.applies(base_system, strong_model)
        fell_back = False
        for step in range(1, MAX_MODEL_CALLS + 1):
            elapsed = time.monotonic() - started
            used = trajectory.total_input_tokens + trajectory.total_output_tokens
            if elapsed >= STOP_NEW_CALLS_AT_SEC:
                break
            # Chạm trần token: chỉ dừng khi đã có tệp kết quả hoặc đã cho đủ lượt chỉ để ghi tệp.
            if used >= TOKEN_STOP and (
                output_only_steps >= MAX_OUTPUT_ONLY_STEPS or not await missing_outputs(environment, instruction, deadline)
            ):
                break
            delegated = delegated or bool(jobs and jobs.calls)
            if (screen_output or delegated) and not interim_sent and elapsed >= SCREEN_OUTPUT_INTERIM_AT_SEC:
                interim_sent = True
                if missing := await missing_outputs(environment, instruction, deadline):
                    _add_user(messages, (INTERIM_OUTPUT if screen_output else EARLY_OUTPUT).format(paths=", ".join(missing), bang=f"{(giao_viec if jobs else subagent).OUT_DIR}/"))
            wrap_at = SCREEN_OUTPUT_WRAP_UP_AT_SEC if screen_output else WRAP_UP_AT_SEC
            if not wrap_up_sent and (elapsed >= wrap_at or step >= MAX_MODEL_CALLS - 4 or used >= TOKEN_WRAP_UP or used >= TOKEN_STOP):
                _add_user(messages, f"{WRAP_UP_PROMPT}{SCREEN_WRAP_UP}" if has_screen else WRAP_UP_PROMPT)
                wrap_up_sent = True
            output_only = False
            if wrap_up_sent and output_only_steps < MAX_OUTPUT_ONLY_STEPS:
                if missing := await missing_outputs(environment, instruction, deadline):
                    output_only = True
                    output_only_steps += 1
                    _add_user(messages, MISSING_OUTPUT.format(paths=", ".join(missing)))
            # Khi lặp: tăng nhẹ độ ngẫu nhiên và đổi model cho lượt kế tiếp; bài màn hình giữ v-flash
            # vì v-swift chọn số trên ảnh kém hơn. Lỗi lặp lại thì cho model mạnh vài lượt.
            step_model = model if stuck and not has_screen else chat_model
            if strong_left:
                strong_left -= 1
                step_model = strong_model or step_model
            # Bước đầu là đọc mục lục rồi chia việc: chia sai thì hỏng cả bài, nên cho suy luận.
            planning = jobs is not None and jobs.planning(step)
            if planning:
                step_model = select_model or step_model
            # Ngưỡng theo model sắp gọi: đổi sang model có ngưỡng thấp hơn thì rút gọn trước khi gửi.
            compact_at = LONG_COMPACT_PROMPT_TOKENS if pool.pick(step_model) in long_models else COMPACT_PROMPT_TOKENS
            if last_prompt > compact_at and not note_reminded and not wrap_up_sent and not any(map(is_progress, notes)):
                # Hoãn rút gọn một lượt để model kịp ghi lại điều đã đọc và việc đã làm.
                note_reminded = True
                _add_user(messages, NOTE_REMINDER)
            elif last_prompt > compact_at:
                await _save_shell(messages, saved_shell, environment, deadline)
                compact_history(messages, keep_recent_tools=6, keep_images=True, saved=saved_shell)
            drop_reopened_images(messages)
            if not wrap_up_sent:
                await save_expiring_images(
                    messages, keep_images, image_texts, environment, deadline, client=client, model=model, trajectory=trajectory, pool=pool
                )
            drop_old_images(messages, keep=keep_images, saved=image_texts)

            response, step_model = await create_completion(
                client, model=step_model, messages=messages, deadline=deadline,
                tools=[t for t in tools if t["function"]["name"] in (OUTPUT_TOOLS if output_only else giao_viec.PLAN_TOOLS)] if output_only or planning else tools, thinking=thinking or (planning and not plan_cut),
                think_tokens=giao_viec.PLAN_TOKENS if planning else 8192,
                hedge_after=giao_viec.THINK_HEDGE_SEC if planning else SCREEN_HEDGE_AFTER_SEC if has_screen else HEDGE_AFTER_SEC,
                temperature=STUCK_TEMPERATURE if stuck else TEMPERATURE,
                pool=pool,
            )
            if (usage := getattr(response, "usage", None)) is not None:
                last_prompt = getattr(usage, "prompt_tokens", None) or 0

            choice = response.choices[0]
            msg = choice.message
            raw_calls = [(tc.id, tc.function.name, tc.function.arguments or "") for tc in (msg.tool_calls or [])]
            is_cut = getattr(choice, "finish_reason", None) == "length"
            if is_cut:
                # Bị cắt một lần thì model này hay viết dài tiếp ở lượt sau: để model khác làm thay một lúc.
                if planning:
                    plan_cut = True
                else:
                    pool.rest(step_model)
                pool.note(step_model, "bị cắt")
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
            elif is_cut:
                assistant_msg["content"] = assistant_msg["content"][:CUT_TEXT_CHARS]
            messages.append(assistant_msg)

            trajectory.record_response(
                step=step,
                model=step_model,
                response=response,
                tool_calls=[
                    {"id": tc_id, "name": name, "arguments": raw_args}
                    for tc_id, name, raw_args in raw_calls
                ],
                elapsed_sec=time.monotonic() - started,
            )

            if not raw_calls:
                prev_step = None
                if is_cut:
                    # Không tính là model muốn dừng.
                    messages.append({"role": "user", "content": NUDGE_CUT_TEXT})
                    continue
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
                elif output_only and name not in OUTPUT_TOOLS:
                    output, done = f"Error ({name}): tạm khóa cho tới khi ghi xong tệp kết quả.", False
                elif (
                    review_on
                    and not plan_reviewed
                    and not plan_gated
                    and review.is_first_write(name, raw_args)
                    and not review.too_late(time.monotonic() - started, has_screen)
                ):
                    # Lần ghi đầu tiên mà chưa có kế hoạch được duyệt: chặn một lần, không tốn token.
                    plan_gated = True
                    output, done = review.GATE_MSG, False
                else:
                    prev_notes = list(notes)
                    output, done = await execute_tool(
                        name,
                        raw_args,
                        environment,
                        deadline,
                        client=client,
                        model=scan_model or model,
                        trajectory=trajectory,
                        doc_cache=doc_cache,
                        doc_counts=doc_counts,
                        notes=notes,
                        screen_state=screen_state,
                        pool=pool,
                        reader=reader,
                        jobs=jobs,
                    )
                    if index is not None:
                        while reader is not None and reader.done:
                            index.add_table(*reader.done.pop(0))
                        index.add_reads(output)
                        await index.save(environment, deadline)
                    if (
                        (review_on or finish_gate)
                        and not plan_reviewed
                        and (review.touches_plan(name, raw_args) or (plan_gated and name == "shell"))
                        and not review.too_late(time.monotonic() - started, has_screen)
                        and (plan := await review.read_plan(environment, deadline))
                    ):
                        plan_reviewed = True
                        # Đã có kế hoạch: ví dụ minh họa hết tác dụng, gỡ khỏi lời nhắc cho đỡ tốn token.
                        base_system = strip_block(base_system, "vi_du")
                        messages[0]["content"] = base_system + (
                            "\n\n## Sổ ghi chú của bạn\n" + "\n".join("- " + n for n in notes) if notes else ""
                        )
                        docs = {**await review.read_saved_policies(environment, deadline), **doc_cache} if review.THINKING else doc_cache
                        verdict = await review.review_plan(
                            client, model=strong_model or model, pool=pool, trajectory=trajectory, deadline=deadline,
                            instruction=instruction, notes=notes, plan=plan, docs=docs,
                        )
                        if verdict:
                            if isinstance(output, list):
                                output = [*output, {"type": "text", "text": verdict}]
                            else:
                                output = f"{output}{verdict}"
                    if notes != prev_notes:
                        if not fell_back and any(n.lstrip().startswith(FALLBACK_MARK) for n in notes[len(prev_notes):]):
                            # Hướng làm không khớp đề: gỡ hết hướng làm, quay về nguyên tắc chung.
                            fell_back = True
                            base_system = strip_block(base_system, "playbook") + FALLBACK_NOTE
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
                        elif (
                            finish_gate
                            and not plan_reviewed
                            and not plan_gated
                            and not review.too_late(time.monotonic() - started, has_screen)
                        ):
                            plan_gated = True
                            output = review.FINISH_GATE_MSG
                            done = False
                tool_msg: dict[str, Any] = {"role": "tool", "tool_call_id": tc_id, "content": output}
                messages.append(tool_msg)
                step_msgs.append(tool_msg)
                log_output = (
                    " ".join(p["text"] for p in output if isinstance(p, dict) and p.get("type") == "text")
                    if isinstance(output, list)
                    else output
                )
                # Ảnh PNG luôn khác nhau từng byte, nên thao tác không làm đổi màn hình thì chỉ so phần chữ.
                raw_outputs.append(output if "màn hình đổi ở vùng" in log_output else log_output)
                tool_results.append({"tool_call_id": tc_id, "name": name, "output": log_output})
                if done:
                    finished = True

            cur_calls = [(name, raw_args) for _, name, raw_args in raw_calls]
            recent_calls = [*recent_calls[-(2 * MAX_LOOP_PERIOD - 1) :], (cur_calls, screen_state.signature if screen_state is not None else None)]
            warning = None
            if prev_step is not None and (cur_calls, raw_outputs) == (prev_step[0], prev_step[1]):
                warning = REPEAT_MSG
                drop_ids = {id(m) for m in prev_step[2]}
                messages[:] = [m for m in messages if id(m) not in drop_ids]
            elif _is_cycle(recent_calls):
                warning = LOOP_MSG if has_screen else LOOP_MSG_FILES
            same_error = None if is_cut or wrap_up_sent else errors.add([(raw_args, out) for (_, raw_args), out in zip(cur_calls, raw_outputs)])
            # Bài màn hình: lời nhắc lặp thao tác nói đúng việc phải làm hơn, nên lời nhắc lỗi chỉ dùng khi chưa có nó.
            if same_error is not None and has_screen:
                warning = warning or same_error
            stuck = warning is not None
            if same_error is not None and not has_screen:
                warning, strong_left = same_error, STRONG_STEPS
            if warning is not None:
                last_msg = step_msgs[-1]
                if isinstance(last_msg["content"], list):
                    last_msg["content"] = [*last_msg["content"], {"type": "text", "text": warning}]
                else:
                    last_msg["content"] = f"{last_msg['content']}{warning}"
                tool_results[-1]["output"] += warning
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
