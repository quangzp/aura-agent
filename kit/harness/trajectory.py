"""Atomic trajectory persistence after every model response and tool result."""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from .tools import truncate_text

TRAJECTORY_RESULT_LIMIT = 4000


def _write_atomic(
    path: Path, payload: dict[str, Any], *, retry_sec: float = 1.0, raise_on_busy: bool = False
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".traj_", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        deadline, delay, waited = time.monotonic() + retry_sec, 0.05, 0.0
        while True:
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                rem = min(deadline - time.monotonic(), retry_sec - waited)
                if rem <= 1e-6:
                    if raise_on_busy:
                        raise
                    return tmp_path.unlink(missing_ok=True)
                step = min(delay, rem)
                time.sleep(step)
                waited, delay = waited + step, min(delay * 2, 0.2)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _extract_usage(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    return {
        "prompt_tokens": (getattr(usage, "prompt_tokens", None) or 0) if usage is not None else 0,
        "completion_tokens": (getattr(usage, "completion_tokens", None) or 0) if usage is not None else 0,
        "total_tokens": (getattr(usage, "total_tokens", None) or 0) if usage is not None else 0,
    }


class TrajectoryLogger:
    """Incrementally writes `logs_dir / 'trajectory.json'` without storing secrets."""

    def __init__(self, logs_dir: Path, agent_name: str, version: str) -> None:
        self.path = logs_dir / "trajectory.json"
        self.agent_name = agent_name
        self.version = version
        self.steps: list[dict[str, Any]] = []
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.stop_reason: str | None = None
        self.gateway_log: list[dict[str, Any]] = []
        # Các lượt gọi và số liệu của phần khảo sát tệp, chạy trước bước đầu tiên.
        self.prep_calls: list[dict[str, Any]] = []
        self.prep_info: dict[str, Any] = {}

    def _save(self, *, retry_sec: float = 1.0, raise_on_busy: bool = False) -> None:
        _write_atomic(
            self.path,
            {
                "agent": self.agent_name,
                "version": self.version,
                "total_input_tokens": self.total_input_tokens,
                "total_output_tokens": self.total_output_tokens,
                **({"stop_reason": self.stop_reason} if self.stop_reason else {}),
                **({"gateway": self.gateway_log} if self.gateway_log else {}),
                **({"khao_sat": {**self.prep_info, "sub_calls": self.prep_calls}} if self.prep_calls or self.prep_info else {}),
                "steps": self.steps,
            },
            retry_sec=retry_sec,
            raise_on_busy=raise_on_busy,
        )

    def close(self) -> None:
        self._save(retry_sec=10.0, raise_on_busy=True)

    def record_response(
        self, *, step: int, model: str, response: Any, tool_calls: list[dict[str, Any]], elapsed_sec: float
    ) -> None:
        choice = response.choices[0]
        usage_dict = _extract_usage(response)
        self.total_input_tokens += usage_dict["prompt_tokens"]
        self.total_output_tokens += usage_dict["completion_tokens"]
        self.steps.append(
            {
                "step": step,
                "model": model,
                "response_id": getattr(response, "id", None),
                "content": choice.message.content,
                "tool_calls": tool_calls,
                "tool_results": [],
                "finish_reason": choice.finish_reason,
                "usage": usage_dict,
                "elapsed_sec": round(elapsed_sec, 3),
            }
        )
        self._save()

    def record_sub_call(self, *, model: str, response: Any, **more: Any) -> None:
        usage_dict = _extract_usage(response)
        self.total_input_tokens += usage_dict["prompt_tokens"]
        self.total_output_tokens += usage_dict["completion_tokens"]
        content = response.choices[0].message.content if getattr(response, "choices", None) else None
        calls = self.steps[-1].setdefault("sub_calls", []) if self.steps else self.prep_calls
        calls.append(
            {
                "response_id": getattr(response, "id", None),
                "model": model,
                "content": content,
                "usage": usage_dict,
                **more,
            }
        )
        self._save()

    def record_tool_results(self, results: list[dict[str, str]], elapsed_sec: float) -> None:
        self.steps[-1]["tool_results"] = [
            {
                "tool_call_id": r["tool_call_id"],
                "name": r["name"],
                "output": truncate_text(r["output"], TRAJECTORY_RESULT_LIMIT),
            }
            for r in results
        ]
        self.steps[-1]["elapsed_sec"] = round(elapsed_sec, 3)
        self._save()
