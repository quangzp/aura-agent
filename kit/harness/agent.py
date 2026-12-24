"""Harbor BaseAgent entrypoint for VNPT AI Track 2."""
from __future__ import annotations

import os

from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from .llm import make_client
from .loop import run_loop
from .trajectory import TrajectoryLogger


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
        trajectory = TrajectoryLogger(self.logs_dir, self.name(), self.version())
        async with make_client(
            api_key=self.model_connection.api_key,
            base_url=self.model_connection.resolved_base_url,
        ) as client:
            await run_loop(
                client=client,
                # HARNESS_MODEL chỉ để so sánh model khi chạy thử; mặc định v-swift.
                model=models[os.environ.get("HARNESS_MODEL", "v-swift")],
                instruction=instruction,
                environment=environment,
                context=context,
                trajectory=trajectory,
            )
