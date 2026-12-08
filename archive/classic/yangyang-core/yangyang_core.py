"""Minimal, dependency-free routing primitives for YangYang AI Core.

No provider is contacted by this module. Network adapters must be implemented
separately and should call the budget guard before sending paid requests.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable


class BudgetExceededError(RuntimeError):
    """Raised when a request would exceed the configured spending ceiling."""


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    provider: str
    is_free_tier: bool
    input_usd_per_million_tokens: Decimal = Decimal("0")
    output_usd_per_million_tokens: Decimal = Decimal("0")
    enabled: bool = True

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("token counts must be non-negative")
        return (
            self.input_usd_per_million_tokens * Decimal(input_tokens)
            + self.output_usd_per_million_tokens * Decimal(output_tokens)
        ) / Decimal(1_000_000)


class ModelRouter:
    """Select from configured models without silently opting into paid usage."""

    def __init__(self, models: Iterable[ModelSpec]) -> None:
        self._models = tuple(models)

    def available(self, allow_paid: bool = False) -> tuple[ModelSpec, ...]:
        return tuple(
            model for model in self._models
            if model.enabled and (allow_paid or model.is_free_tier)
        )

    def select(self, preferred_model: str | None = None,
               allow_paid: bool = False) -> ModelSpec:
        choices = self.available(allow_paid=allow_paid)
        if preferred_model:
            for model in choices:
                if model.model_id == preferred_model:
                    return model
            raise LookupError(
                f"Model {preferred_model!r} is unavailable under the current policy"
            )
        if not choices:
            raise LookupError("No models are available under the current policy")
        return choices[0]


class UsageLedger:
    """In-memory spending guard; persistence is intentionally a later milestone."""

    def __init__(self, budget_usd: Decimal) -> None:
        if budget_usd < 0:
            raise ValueError("budget must be non-negative")
        self.budget_usd = budget_usd
        self.spent_usd = Decimal("0")

    @property
    def remaining_usd(self) -> Decimal:
        return max(Decimal("0"), self.budget_usd - self.spent_usd)

    def authorize(self, estimated_cost_usd: Decimal, *, is_free_tier: bool,
                  allow_paid: bool = False) -> None:
        if estimated_cost_usd < 0:
            raise ValueError("estimated cost must be non-negative")
        if is_free_tier:
            return
        if not allow_paid:
            raise PermissionError("Paid-model use requires explicit permission")
        if self.spent_usd + estimated_cost_usd > self.budget_usd:
            raise BudgetExceededError("Request would exceed the configured budget")

    def record(self, actual_cost_usd: Decimal, *, is_free_tier: bool) -> None:
        if actual_cost_usd < 0:
            raise ValueError("actual cost must be non-negative")
        if not is_free_tier:
            self.spent_usd += actual_cost_usd
