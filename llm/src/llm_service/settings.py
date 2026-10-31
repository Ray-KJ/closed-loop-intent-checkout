"""Provider-only configuration. Native commands use `uv run --env-file .env`."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

DEFAULT_CALL_BUDGET_SECONDS = 45
LIVE_CHECK_TIMEOUT_SECONDS = 50


@dataclass(frozen=True)
class GroqSettings:
    api_key: str = field(default="", repr=False)
    model: str = "qwen/qwen3.8-27b"
    timeout_seconds: float = 12
    call_budget_seconds: float = DEFAULT_CALL_BUDGET_SECONDS

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("GROQ_MODEL must not be blank")
        if not math.isfinite(self.timeout_seconds) or not 0 < self.timeout_seconds < 20:
            raise ValueError("GROQ_TIMEOUT_SECONDS must be greater than 0 and below 20")
        if not math.isfinite(self.call_budget_seconds) or not 0 < self.call_budget_seconds <= 60:
            raise ValueError("GROQ_CALL_BUDGET_SECONDS must be greater than 0 and at most 60")

    @property
    def configured(self) -> bool:
        return bool(self.api_key.strip())

    @classmethod
    def from_env(cls) -> GroqSettings:
        try:
            timeout = float(os.environ.get("GROQ_TIMEOUT_SECONDS", "12"))
        except ValueError:
            raise ValueError("GROQ_TIMEOUT_SECONDS must be a number") from None
        try:
            budget = float(
                os.environ.get("GROQ_CALL_BUDGET_SECONDS", str(DEFAULT_CALL_BUDGET_SECONDS))
            )
        except ValueError:
            raise ValueError("GROQ_CALL_BUDGET_SECONDS must be a number") from None
        return cls(
            api_key=os.environ.get("GROQ_API_KEY", "").strip(),
            model=os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b").strip(),
            timeout_seconds=timeout,
            call_budget_seconds=budget,
        )
