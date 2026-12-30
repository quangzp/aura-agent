"""Harbor BaseAgent entrypoint for VNPT AI Track 2."""
from __future__ import annotations

import asyncio
import os

from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from .llm import make_client
from .loop import run_loop
from .trajectory import TrajectoryLogger


# Harbor cắt ở giây 600; tự dừng trước để không bị tính là lỗi.
HARD_STOP_SEC = 592.0


def parse_models(raw: str | None = None) -> dict[str, str]:
    """Map short model suffix after the last '/' to full gateway model names."""
    value = raw if raw is not None else os.environ["VNPTAI_MODELS"]
    return {m.rsplit("/", 1)[-1]: m for item in value.split(",") if (m := item.strip())}


class VnptAgent(BaseAgent):
    MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
    capabilities = AgentCapabilities(base_url=True)

    @staticmethod
    def name() -> str:
        return "vnpt-agent"

    def version(self) -> str:
        return "0.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        return

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        models = parse_models()
        # HARNESS_MODEL chỉ để so sánh model khi chạy thử; mặc định v-swift, bài màn hình dùng v-flash.
        forced = os.environ.get("HARNESS_MODEL")
        trajectory = TrajectoryLogger(self.logs_dir, self.name(), self.version())
        try:
            async with (
                asyncio.timeout(HARD_STOP_SEC),
                make_client(
                    api_key=self.model_connection.api_key,
                    base_url=self.model_connection.resolved_base_url,
                ) as client,
            ):
                await run_loop(
                    client=client,
                    model=models[forced or "v-swift"],
                    screen_model=None if forced else models.get("v-flash"),
                    scan_model=None if forced else models.get("v-flash"),
                    long_models=frozenset(m for k, m in models.items() if k == "v-flash"),
                    # v-pro tính gấp 4 token v-flash ở vòng 2 nên chỉ dùng khi hai model kia đang lỗi, hoặc vài lượt khi kẹt ở một lỗi.
                    fallback_models=[] if forced else [models[m] for m in ("v-swift", "v-flash", "v-pro") if m in models],
                    strong_model=None if forced else models.get("v-pro"),
                    # HARNESS_THINKING=1 bật suy luận khi chạy thử; mặc định tắt.
                    thinking=os.environ.get("HARNESS_THINKING") == "1",
                    instruction=instruction,
                    environment=environment,
                    context=context,
                    trajectory=trajectory,
                )
        except Exception as exc:
            # Bài được chấm theo những gì đã làm trong môi trường, còn harness dừng vì lỗi thì nhận 0 điểm.
            if not trajectory.steps or (GATEWAY_RERAISE and _gateway_ruined(exc, trajectory)):
                # track2 tự chạy lại lượt (tối đa 2 lần) khi lỗi gateway nổi lên đúng tên lớp.
                raise
            trajectory.stop_reason = type(exc).__name__
            try:
                trajectory.close()
            except OSError:
                pass


# Lỗi gateway làm hỏng cả lượt: số lần cổng chặn gấp đôi số bước đã làm được, kéo dài từ 2 phút.
# Vòng 2 BTC không chạy lại bài khi lỗi cổng, nên ném lỗi ra là mất trắng bài: mặc định tắt, chỉ bật khi chạy batch vòng 1.
GATEWAY_RERAISE = os.environ.get("HARNESS_GATEWAY_RERAISE") == "1"
GATEWAY_ERRORS = ("RateLimitError", "APIConnectionError", "ServiceUnavailableError", "InternalServerError")
RUINED_MIN_BLOCKS = 30
RUINED_MIN_SPAN_SEC = 120.0


def _gateway_ruined(exc: Exception, trajectory) -> bool:
    if type(exc).__name__ not in GATEWAY_ERRORS:
        return False
    times = [float(e.get("sec") or 0) for e in trajectory.gateway_log if _is_block(str(e.get("event", "")))]
    # Bị chặn dày và kéo dài (không phải vài lỗi lẻ) mà bài mới làm được ít bước.
    return len(times) >= max(RUINED_MIN_BLOCKS, 2 * len(trajectory.steps)) and max(times) - min(times) >= RUINED_MIN_SPAN_SEC


def _is_block(event: str) -> bool:
    return event == "429" or (event[:1] == "5" and event.isdigit()) or "Connection" in event or "Timeout" in event
