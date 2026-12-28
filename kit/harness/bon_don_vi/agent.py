"""Agent của bản bốn đơn vị: `harness.bon_don_vi.agent:BonDonViAgent`."""
from __future__ import annotations

import asyncio
import os
from typing import TYPE_CHECKING

from ..agent import HARD_STOP_SEC, VnptAgent, parse_models
from ..llm import ModelPool, make_client
from ..trajectory import TrajectoryLogger
from .dieu_phoi import lam_bai

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext


def la_man_hinh(de: str) -> bool:
    return any(x in de for x in ("gui.local", ".gui_token", "DISPLAY=:", "xdotool"))


class BonDonViAgent(VnptAgent):
    @staticmethod
    def name() -> str:
        return "bon-don-vi"

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        # Thực thi chưa biết dùng công cụ màn hình, nên bài màn hình chạy bằng luồng của `main`.
        if la_man_hinh(instruction):
            return await super().run(instruction, environment, context)
        models = parse_models()
        # Thứ tự làm thay khi một model hết hạn mức; v-pro đắt nhất nên đứng cuối.
        pool = ModelPool([models[m] for m in ("v-swift", "v-flash", "v-pro") if m in models])
        trajectory = TrajectoryLogger(self.logs_dir, self.name(), self.version())
        trajectory.gateway_log = pool.log
        try:
            async with (
                asyncio.timeout(HARD_STOP_SEC),
                make_client(api_key=self.model_connection.api_key, base_url=self.model_connection.resolved_base_url) as client,
            ):
                await lam_bai(
                    instruction=instruction, environment=environment, client=client, pool=pool, trajectory=trajectory,
                    model=models["v-swift"], model_nhanh=models.get("v-flash", models["v-swift"]),
                    model_manh=models.get("v-pro"),
                    # HARNESS_SUY_LUAN=1: hỏi đơn vị suy luận trước mọi bước, để so sánh. Mặc định chỉ hỏi khi bước hỏng.
                    giai_truoc=os.environ.get("HARNESS_SUY_LUAN") == "1",
                )
        except Exception as exc:
            # Bài được chấm theo những gì đã làm trong container, còn harness dừng vì lỗi thì nhận 0 điểm.
            if not trajectory.steps:
                raise
            trajectory.stop_reason = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            context.n_input_tokens = trajectory.total_input_tokens
            context.n_output_tokens = trajectory.total_output_tokens
            if trajectory.steps:
                try:
                    trajectory.close()
                except OSError:
                    pass
