"""BaseAgentSkill: typed input -> typed output, timing and error capture."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Generic, TypeVar

from pydantic import BaseModel, Field, ValidationError

I = TypeVar("I", bound=BaseModel)
O = TypeVar("O", bound=BaseModel)


class SkillResult(BaseModel):
    skill: str
    ok: bool
    output: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    duration_ms: float = 0.0


class BaseAgentSkill(ABC, Generic[I, O]):
    """Every skill declares `name`, `description`, `InputModel`, `OutputModel` and implements `run`."""

    name: ClassVar[str]
    description: ClassVar[str]
    InputModel: ClassVar[type[BaseModel]]
    OutputModel: ClassVar[type[BaseModel]]

    @abstractmethod
    def run(self, data: I) -> O:  # pragma: no cover - abstract
        ...

    def execute(self, payload: dict[str, Any] | BaseModel) -> SkillResult:
        """Validate the payload, run the skill, never raise (agent nodes stay robust)."""
        t0 = time.perf_counter()
        try:
            data = payload if isinstance(payload, self.InputModel) else self.InputModel.model_validate(payload)
            out = self.run(data)
            if not isinstance(out, self.OutputModel):
                out = self.OutputModel.model_validate(out)
            return SkillResult(
                skill=self.name, ok=True, output=out.model_dump(mode="json"),
                duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            )
        except (ValidationError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            return SkillResult(
                skill=self.name, ok=False, error=f"{type(exc).__name__}: {exc}",
                duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.InputModel.model_json_schema(),
            "output_schema": self.OutputModel.model_json_schema(),
        }
