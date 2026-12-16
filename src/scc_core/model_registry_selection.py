"""SCC Model Registry — selección automática de modelo por tarea.

SCC decide qué modelo usar según capacidades verificadas y evidencia medida.
CAYU solo consume el modelo seleccionado.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .model_registry_models import RegisteredModel
from .model_registry import ModelRegistry

_TPS_RE = re.compile(r"TPS\s+(?:sostenido\s+)?([0-9]+(?:\.[0-9]+)?)")
_CONTEXT_RE = re.compile(r"([0-9]{4,})\s+prompt_tokens")


@dataclass(frozen=True)
class SelectionConstraints:
    min_tps: float | None = None
    min_context_window: int | None = None
    require_reasoning: bool = False


def _extract_tps(model: RegisteredModel) -> float | None:
    for cap in model.capabilities:
        if cap.evidence:
            m = _TPS_RE.search(cap.evidence)
            if m:
                return float(m.group(1))
    return None


def _extract_max_observed_context(model: RegisteredModel) -> int | None:
    best: int | None = None
    for cap in model.capabilities:
        if cap.evidence:
            for m in _CONTEXT_RE.finditer(cap.evidence):
                v = int(m.group(1))
                if best is None or v > best:
                    best = v
    return best


def _has_verified(model: RegisteredModel, capability: str) -> bool:
    for cap in model.capabilities:
        if cap.name == capability and cap.status == "verified":
            return True
    return False


def select_for_task(
    registry: ModelRegistry,
    task_type: str,
    constraints: SelectionConstraints | None = None,
) -> RegisteredModel | None:
    """Devuelve el mejor modelo verificado para la tarea, o None."""
    c = constraints or SelectionConstraints()
    candidates: list[RegisteredModel] = []

    for model in registry.list():
        if not _has_verified(model, task_type):
            continue
        if c.require_reasoning and not _has_verified(model, "reasoning_content"):
            continue
        if c.min_context_window is not None:
            observed = _extract_max_observed_context(model)
            if observed is None or observed < c.min_context_window:
                continue
        if c.min_tps is not None:
            tps = _extract_tps(model)
            if tps is None or tps < c.min_tps:
                continue
        candidates.append(model)

    if not candidates:
        return None

    def score(m: RegisteredModel) -> tuple[float, int]:
        tps = _extract_tps(m) or 0.0
        ctx = _extract_max_observed_context(m) or 0
        return (tps, ctx)

    candidates.sort(key=score, reverse=True)
    return candidates[0]


def rank_for_task(
    registry: ModelRegistry,
    task_type: str,
    constraints: SelectionConstraints | None = None,
) -> list[RegisteredModel]:
    """Devuelve todos los candidatos ordenados por evidencia."""
    c = constraints or SelectionConstraints()
    out: list[RegisteredModel] = []
    for model in registry.list():
        if not _has_verified(model, task_type):
            continue
        if c.require_reasoning and not _has_verified(model, "reasoning_content"):
            continue
        if c.min_context_window is not None:
            observed = _extract_max_observed_context(model)
            if observed is None or observed < c.min_context_window:
                continue
        if c.min_tps is not None:
            tps = _extract_tps(model)
            if tps is None or tps < c.min_tps:
                continue
        out.append(model)

    def score(m: RegisteredModel) -> tuple[float, int]:
        tps = _extract_tps(m) or 0.0
        ctx = _extract_max_observed_context(m) or 0
        return (tps, ctx)

    out.sort(key=score, reverse=True)
    return out
