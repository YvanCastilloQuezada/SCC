"""Canonical identifiers for the nine general SCC-CAYU lifecycle stages."""
from __future__ import annotations

from .errors import ValidationError

LIFECYCLE_STAGE_IDS = frozenset({
    "RECEPCION_CONTINUIDAD",
    "INVESTIGACION_CLASIFICACION",
    "DEFINICION",
    "PLANIFICACION",
    "PREPARACION_ENCARGO",
    "EJECUCION",
    "SUPERVISION_VERIFICACION",
    "ACEPTACION_ENTREGA",
    "REPLANIFICACION_CONTINUIDAD",
})


def require_lifecycle_stage_id(value: str, field: str = "lifecycle_stage_id") -> str:
    if not isinstance(value, str) or value not in LIFECYCLE_STAGE_IDS:
        raise ValidationError(f"{field} must be one of the nine canonical lifecycle stage IDs")
    return value
