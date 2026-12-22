"""SCC Model Registry — descubrimiento de modelos locales resiliente."""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass

logger = logging.getLogger("scc.registry.discovery")


@dataclass(frozen=True)
class DiscoveredModel:
    model_id: str
    provider_name: str
    base_url: str
    raw_id: str


def discover_endpoint(
    base_url: str, provider_name: str, timeout: float = 5.0
) -> list[DiscoveredModel]:
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        TimeoutError,
        json.JSONDecodeError,
    ) as exc:
        logger.warning("discovery failed for %s: %s", base_url, exc)
        return []
    out: list[DiscoveredModel] = []
    for item in data.get("data", []):
        raw_id = item.get("id", "")
        if not raw_id:
            continue
        name = raw_id.rsplit("/", 1)[-1]
        if name.endswith(".gguf"):
            name = name[:-5]
        out.append(
            DiscoveredModel(
                model_id=name,
                provider_name=provider_name,
                base_url=base_url.rstrip("/"),
                raw_id=raw_id,
            )
        )
    return out


def discover_dual(
    primary_url: str = "http://127.0.0.1:11800/v1",
    reviewer_url: str = "http://127.0.0.1:11801/v1",
) -> dict[str, list[DiscoveredModel]]:
    return {
        "primary": discover_endpoint(primary_url, "scc_local_coder"),
        "reviewer": discover_endpoint(reviewer_url, "scc_local_reviewer"),
    }
