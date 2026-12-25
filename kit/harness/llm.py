"""AsyncOpenAI client wrapper with timeout capping, retry policy, and 400 compaction."""
from __future__ import annotations

import asyncio
import random
import time
from typing import Any, NoReturn

import openai
from openai import AsyncOpenAI

from .context import compact_hard

RETRY_DELAYS = (2.0, 5.0, 12.0)
# 429 là giới hạn theo cửa sổ thời gian: chờ lâu hơn, trong phần thời gian còn lại của task.
RATE_LIMIT_DELAYS = (10.0, 20.0, 40.0, 60.0, 60.0, 60.0)
# Gateway thỉnh thoảng treo hẳn một lượt; ở b0001 khoảng 98% lượt xong trong 35 giây.
REQUEST_TIMEOUT_SEC = 60.0
MAX_COMPACT_RETRIES = 3


def make_client(*, api_key: str, base_url: str) -> AsyncOpenAI:
    return AsyncOpenAI(api_key=api_key, base_url=base_url, max_retries=0)


def _error_code(exc: openai.APIStatusError) -> str | None:
    if exc.code:
        return exc.code
    if isinstance(exc.body, dict):
        err = exc.body.get("error")
        if isinstance(err, dict) and err.get("code") is not None:
            return str(err["code"])
        if exc.body.get("code") is not None:
            return str(exc.body["code"])
    return None


def _raise_final(exc: Exception) -> NoReturn:
    # Harbor retries trials by exact class name; APITimeoutError is not in INFRA_ERRORS.
    if isinstance(exc, openai.APITimeoutError):
        raise openai.APIConnectionError(message=str(exc), request=exc.request) from exc
    raise exc


async def create_completion(
    client: AsyncOpenAI,
    *,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    deadline: float,
    thinking: bool = False,
) -> Any:
    """Call Chat Completions with `v-swift` defaults, retries, and up to 3 400 hard-compaction retries."""
    transient_attempt = 0
    compactions = 0
    last_exc: Exception | None = None

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if last_exc is not None:
                _raise_final(last_exc)
            raise RuntimeError("Task time budget exhausted before model call")
        try:
            return await client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=0.1,
                max_tokens=8192,
                stream=False,
                timeout=min(REQUEST_TIMEOUT_SEC, remaining),
                **({"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}} if thinking else {}),
            )
        except asyncio.CancelledError:
            raise
        except openai.BadRequestError as exc:
            last_exc = exc
            if (
                compactions < MAX_COMPACT_RETRIES
                and _error_code(exc) in ("bad_request", "context_length_exceeded")
                and compact_hard(messages, drop_turns=compactions > 0)
            ):
                compactions += 1
                continue
            raise
        except openai.RateLimitError as exc:
            last_exc = exc
        except openai.APIConnectionError as exc:
            last_exc = exc
        except openai.APIStatusError as exc:
            if exc.status_code < 500:
                raise
            last_exc = exc

        delays = RATE_LIMIT_DELAYS if isinstance(last_exc, openai.RateLimitError) else RETRY_DELAYS
        if transient_attempt >= len(delays):
            _raise_final(last_exc)
        # Jitter để các task chạy song song không gọi lại cùng lúc.
        delay = delays[transient_attempt] * random.uniform(0.8, 1.2)
        transient_attempt += 1
        if deadline - time.monotonic() <= delay:
            _raise_final(last_exc)
        await asyncio.sleep(delay)
