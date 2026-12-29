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
                    # Chỉ dùng khi HARNESS_SUBAGENT=1; HARNESS_SUBAGENT_MODEL đổi model để so sánh.
                    reader_model=models.get(os.environ.get("HARNESS_SUBAGENT_MODEL") or forced or "v-flash"),
                    # Lượt đọc chéo dùng model khác, để hai bên không cùng nhầm một kiểu.
                    check_model=None if forced else models.get("v-swift"),
                    # Model chọn tệp có suy luận, chỉ dùng khi HARNESS_CHON_TEP=1.
                    select_model=models.get(os.environ.get("HARNESS_CHON_MODEL") or forced or "v-flash"),
                    # HARNESS_THINKING=1 bật suy luận khi chạy thử; mặc định tắt.
                    thinking=os.environ.get("HARNESS_THINKING") == "1",
                    instruction=instruction,
                    environment=environment,
                    context=context,
                    trajectory=trajectory,
                )
        except Exception as exc:
            # Bài được chấm theo những gì đã làm trong môi trường, còn harness dừng vì lỗi thì nhận 0 điểm.
            if not trajectory.steps:
                raise
            trajectory.stop_reason = type(exc).__name__
            try:
                trajectory.close()
            except OSError:
                pass
