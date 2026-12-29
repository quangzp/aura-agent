"""AsyncOpenAI client wrapper with timeout capping, retry policy, and 400 compaction."""
from __future__ import annotations

import asyncio
import math
import random
import re
import statistics
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn

import openai
from openai import AsyncOpenAI

from .context import compact_hard

# Vòng chấm không chạy lại bài khi cổng lỗi, nên cứ thử lại tới khi hết giờ; quá cuối bảng thì lặp lại giá trị cuối.
RETRY_DELAYS = (2.0, 5.0, 10.0, 20.0, 30.0)
# 429: cổng trả lời ngay (0,2 giây) và mở lại theo từng phút, nên dò đều tay thay vì chờ dài dần.
RATE_LIMIT_DELAYS = (10.0,)
# Hạn mức token chia riêng cho từng model: model vừa bị 429 nghỉ chừng này, model khác làm thay ngay.
RATE_LIMIT_REST_SEC = 20.0
# Hạn mức chung mở lại theo từng phút.
SHARED_LIMIT_SEC = 60.0
# Vòng 2 cho mỗi bài 5 request đồng thời và 30 request mỗi phút, tính chung ba model.
MAX_IN_FLIGHT = 5
# Đã gửi chừng này lượt trong 60 giây thì thôi gửi trùng, để dành chỗ cho lượt chính.
HEDGE_MAX_PER_MIN = 15
MODEL_REST_SEC = 60.0
# Còn ít hơn chừng này giây thì một lượt gọi mới không kịp trả lời.
MIN_CALL_SEC = 5.0
# Gateway thỉnh thoảng treo hẳn một lượt; ở b0001 khoảng 98% lượt xong trong 35 giây.
REQUEST_TIMEOUT_SEC = 60.0
# Khoảng 1/6 lượt bị treo, độc lập với nhau: cứ quá mốc này mà chưa xong thì gửi thêm một lượt giống hệt, lấy lượt xong trước.
# Bài màn hình trả lời ngắn (1-8 giây) nên gửi thêm sớm; bài khác có lượt viết dài nên chờ lâu hơn để đỡ tốn token.
# Có lúc cổng giữ mọi lượt khoảng 10 giây; khi đó gửi thêm vô ích, nên mốc này còn phải gấp đôi thời gian thường gặp gần đây.
HEDGE_AFTER_SEC = 35.0
SCREEN_HEDGE_AFTER_SEC = 9.0
MAX_HEDGE_REQUESTS = 3
MAX_COMPACT_RETRIES = 3
COMPACT_AFTER_500S = 7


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


def retry_after(exc: Exception) -> float | None:
    """Số giây cổng bảo chờ, nếu có."""
    try:
        return min(60.0, max(1.0, float(exc.response.headers["retry-after"])))
    except (AttributeError, KeyError, ValueError):
        return None


_SECRET = re.compile(r"(?i)\b(?:sk|pk|key|bearer)[-_ ][\w.*-]{6,}|[0-9a-f]{24,}|[\w-]{40,}")


def limit_reason(exc: Exception) -> dict[str, Any]:
    """Lý do cổng ghi trong lỗi 429 (hết token hay hết lượt gọi) để đưa vào nhật ký; che chuỗi giống khóa API."""
    try:
        body, headers = exc.body, exc.response.headers
        err = body.get("error", body) if isinstance(body, dict) else body
        text = err.get("message") if isinstance(err, dict) else err
        out: dict[str, Any] = {"ly_do": _SECRET.sub("***", " ".join(str(text or exc).split()))[:400]}
        if limits := {k.lower(): _SECRET.sub("***", v)[:80] for k, v in headers.items() if "ratelimit" in k.lower() or k.lower() == "retry-after"}:
            out["header"] = limits
        return out
    except Exception:
        return {}  # chỉ để ghi nhật ký, không được làm hỏng lượt thử lại


def retry_delay(exc: Exception, attempt: int) -> float:
    """Số giây chờ trước lần thử lại thứ `attempt` (tính từ 0)."""
    if isinstance(exc, openai.RateLimitError):
        if (sec := retry_after(exc)) is not None:
            return sec
        delays = RATE_LIMIT_DELAYS
    else:
        delays = RETRY_DELAYS
    # Lệch ngẫu nhiên để các task chạy song song không gọi lại cùng lúc.
    return delays[min(attempt, len(delays) - 1)] * random.uniform(0.8, 1.2)


def is_refused(exc: openai.APIStatusError) -> bool:
    """True khi cổng từ chối model hoặc key này, gọi lại đúng model đó cũng vô ích."""
    if exc.status_code in (401, 403, 404):
        return True
    code = _error_code(exc) or ""
    return exc.status_code == 400 and (code.startswith("IDG-") or code == "policy_service_error")


class ModelPool:
    """Chọn model và gửi từng lượt gọi: model đang lỗi hoặc hết hạn mức được nghỉ một lúc, model khác làm thay."""

    def __init__(self, models: list[str]) -> None:
        self.models = list(dict.fromkeys(models))
        self._rest_until: dict[str, float] = {}
        self._failures: dict[str, int] = {}
        self._in_flight = asyncio.Semaphore(MAX_IN_FLIGHT)
        self._limited: set[str] = set()
        self._sent: deque[float] = deque()
        self._latency: deque[float] = deque(maxlen=7)
        self._shared_until = 0.0
        self._started = time.monotonic()
        # Lỗi cổng và lượt gửi trùng, ghi vào trajectory.json để biết vì sao chậm hoặc đổi model.
        self.log: list[dict[str, Any]] = []

    def note(self, model: str, event: str, **more: Any) -> None:
        self.log.append({"sec": round(time.monotonic() - self._started, 1), "model": model, "event": event, **more})

    async def send(self, client: AsyncOpenAI, model: str, *, deadline: float, **kwargs: Any) -> Any:
        """Gửi một lượt, giữ số lượt đồng thời trong hạn mức."""
        async with self._in_flight:
            started = time.monotonic()
            self._sent.append(started)
            try:
                # Tính lúc gửi: lượt gửi thêm mà dùng lại số cũ thì kéo quá giờ của bài.
                response = await client.chat.completions.create(
                    model=model, timeout=max(0.1, min(REQUEST_TIMEOUT_SEC, deadline - started)), **kwargs
                )
            except openai.APIError as exc:
                self.note(model, str(getattr(exc, "status_code", None) or type(exc).__name__), **(limit_reason(exc) if isinstance(exc, openai.RateLimitError) else {}))
                raise
            self._latency.append(time.monotonic() - started)
            return response

    def hedge_after(self, base: float) -> float:
        """Chờ bao lâu mới gửi trùng: ít nhất `base`, và gấp đôi thời gian trả lời thường gặp gần đây."""
        return max(base, 2 * statistics.median(self._latency)) if self._latency else base

    def can_hedge(self) -> bool:
        while self._sent and self._sent[0] < time.monotonic() - 60:
            self._sent.popleft()
        return len(self._sent) < HEDGE_MAX_PER_MIN and not self._in_flight.locked()

    def pick(self, preferred: str) -> str:
        if preferred not in self.models:
            self.models.insert(0, preferred)
        now = time.monotonic()
        order = [preferred, *(m for m in self.models if m != preferred)]
        return min(order, key=lambda m: max(self._rest_until.get(m, 0.0), now))

    def failed(self, model: str, exc: Exception) -> None:
        if isinstance(exc, openai.RateLimitError):
            now = time.monotonic()
            if now < self._shared_until:
                return
            self.rest(model, retry_after(exc) or RATE_LIMIT_REST_SEC)
            self._limited.add(model)
            if all(self._rest_until.get(m, 0.0) > now for m in self.models):
                # Model nào cũng hết thì là hạn mức chung: đổi model vô ích, chờ rồi gọi lại đúng model đang làm.
                self._shared_until = now + SHARED_LIMIT_SEC
                for m in self._limited:
                    self._rest_until.pop(m, None)
                self._limited.clear()
            return
        self._failures[model] = self._failures.get(model, 0) + 1
        # Hết giờ chờ đã mất cả phút nên đổi model ngay; lỗi khác thì cho thử lại một lần.
        if isinstance(exc, openai.APITimeoutError) or self._failures[model] >= 2:
            self.rest(model)

    def rest(self, model: str, sec: float | None = None) -> None:
        self._rest_until[model] = time.monotonic() + (MODEL_REST_SEC if sec is None else sec)

    def delay(self, exc: Exception, attempt: int) -> float:
        """Số giây chờ trước lượt kế; hết hạn mức một model mà model khác còn dùng được thì khỏi chờ."""
        now = time.monotonic()
        if isinstance(exc, openai.RateLimitError) and now >= self._shared_until and any(self._rest_until.get(m, 0.0) <= now for m in self.models):
            return 0.0
        return retry_delay(exc, attempt)

    def succeeded(self, model: str) -> None:
        self._failures.pop(model, None)
        self._rest_until.pop(model, None)
        self._limited.discard(model)
        self._shared_until = 0.0

    def drop(self, model: str) -> bool:
        """Bỏ hẳn `model` trong bài này; trả True nếu còn model khác dùng được."""
        self._rest_until[model] = math.inf
        return any(self._rest_until.get(m, 0.0) != math.inf for m in self.models)


def _raise_final(exc: Exception) -> NoReturn:
    # Harbor retries trials by exact class name; APITimeoutError is not in INFRA_ERRORS.
    if isinstance(exc, openai.APITimeoutError):
        raise openai.APIConnectionError(message=str(exc), request=exc.request) from exc
    raise exc


async def _hedged(
    send: Callable[[], Awaitable[Any]], after: float, *, deadline: float = math.inf, allowed: Callable[[], bool] = lambda: True
) -> Any:
    tasks = [asyncio.ensure_future(send())]
    try:
        pending = set(tasks)
        while True:
            can_add = len(tasks) < MAX_HEDGE_REQUESTS
            done, pending = await asyncio.wait(pending, timeout=after if can_add else None, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                if deadline - time.monotonic() < MIN_CALL_SEC:
                    after = None
                    continue
                if not allowed():
                    continue
                tasks.append(asyncio.ensure_future(send()))
                pending.add(tasks[-1])
                continue
            ok = next((t for t in done if t.exception() is None), None)
            if ok is not None or not pending:
                return (ok or done.pop()).result()
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def thinking_args(model: str, effort: str = "medium") -> dict[str, Any]:
    """Tham số bật suy luận: v-pro nhận `reasoning_effort`, v-flash và v-swift nhận `enable_thinking`."""
    if model.rsplit("/", 1)[-1] == "v-pro":
        return {"reasoning_effort": effort}
    return {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}


async def create_completion(
    client: AsyncOpenAI,
    *,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    deadline: float,
    thinking: bool = False,
    hedge_after: float = HEDGE_AFTER_SEC,
    temperature: float = 0.1,
    pool: ModelPool | None = None,
    think_tokens: int = 8192,
) -> tuple[Any, str]:
    """Gọi model tới khi có trả lời hoặc hết giờ; trả về (phản hồi, model đã trả lời). `think_tokens`: giới hạn câu trả lời khi v-flash suy luận."""
    pool = pool or ModelPool([model])
    attempt = server_errors = 0
    compactions = 0
    last_exc: Exception | None = None

    while True:
        if deadline - time.monotonic() <= 0:
            if last_exc is not None:
                _raise_final(last_exc)
            raise RuntimeError("Task time budget exhausted before model call")
        used = pool.pick(model)

        def may_hedge() -> bool:
            if ok := pool.can_hedge():
                pool.note(used, "gửi trùng")
            return ok

        try:
            response = await _hedged(lambda: pool.send(
                client,
                used,
                deadline=deadline,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=temperature,
                max_tokens=think_tokens if thinking and used.endswith("v-flash") else 8192,
                stream=False,
                **(thinking_args(used) if thinking else {}),
            ), pool.hedge_after(hedge_after), deadline=deadline, allowed=may_hedge)
            pool.succeeded(used)
            return response, used
        except asyncio.CancelledError:
            raise
        except openai.BadRequestError as exc:
            last_exc = exc
            if is_refused(exc) and pool.drop(used):
                continue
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
            last_exc = exc
            if exc.status_code < 500:
                if is_refused(exc) and pool.drop(used):
                    continue
                raise
            server_errors += 1
            # Cổng cũng trả 500 cho yêu cầu nó không xử lý được. Mọi model đều lỗi nhiều lần thì mới thử rút gọn hội thoại,
            # vì khi cổng chỉ hỏng tạm thời, rút gọn là mất thông tin vô ích.
            if exc.status_code == 500 and server_errors == COMPACT_AFTER_500S:
                compact_hard(messages, drop_turns=False)

        pool.failed(used, last_exc)
        spare = deadline - time.monotonic() - MIN_CALL_SEC
        if spare <= 0:
            _raise_final(last_exc)
        await asyncio.sleep(min(pool.delay(last_exc, attempt), spare))
        attempt += 1
