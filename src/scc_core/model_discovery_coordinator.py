"""Orchestrates SCC model discovery V3-V6 without duplicating the Registry.

V4 inspection is opt-in and constrained to administrator-configured roots.
V5 does not automatically mutate selector-facing ModelCapability entries.
"""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import math
import json
from .model_artifact_discovery_v4 import inspect_gguf, inspect_hf_directory
from .model_capability_reconciliation_v5 import Evidence, build_capability_report
from .model_registry_probe_v3 import ProbeResult, build_discovery_v3_report
from .model_endpoint_discovery_v6 import run_endpoint_discovery

def _utc_now() -> str: return datetime.now(timezone.utc).isoformat()

def _inside(path: Path, root: Path) -> bool:
    try: path.relative_to(root); return True
    except ValueError: return False

def _resolve_authorized_artifact(artifact_path: str | Path,
                                 allowed_roots: list[str | Path]) -> Path:
    raw = Path(artifact_path).expanduser()
    if raw.is_symlink():
        raise ValueError('artifact path must not be a symlink')
    resolved = raw.resolve(strict=True)
    if resolved.is_symlink():
        raise ValueError('resolved artifact path must not be a symlink')

    roots: list[Path] = []
    for raw_root in allowed_roots:
        root_path = Path(raw_root).expanduser()
        if root_path.is_symlink():
            raise ValueError('allowed artifact root must not be a symlink')
        try:
            resolved_root = root_path.resolve(strict=True)
        except FileNotFoundError as exc:
            raise PermissionError('configured artifact root does not exist') from exc
        if not resolved_root.is_dir():
            raise PermissionError('configured artifact root must be a directory')
        roots.append(resolved_root)
    if not roots:
        raise ValueError('artifact inspection requires configured allowed_roots')
    if not any(_inside(resolved, root) for root in roots):
        raise ValueError('artifact path is outside configured allowed_roots')
    if not resolved.exists():
        raise ValueError('artifact path does not exist')
    if resolved.is_file() and resolved.suffix.lower() == '.gguf':
        return resolved
    if resolved.is_dir() and (resolved / 'config.json').is_file():
        if (resolved / 'config.json').is_symlink():
            raise ValueError('artifact config.json must not be a symlink')
        return resolved
    raise ValueError('artifact must be a GGUF file or Hugging Face directory')

def _inspect_explicit_artifact(artifact_path: str | Path | None,
                               allowed_roots: list[str | Path]) -> dict[str, Any]:
    if artifact_path is None:
        return {'status': 'not_inspected', 'format': 'unknown', 'path': None,
                'architecture': {}, 'metadata': {},
                'warnings': ['No explicit artifact path was supplied.']}
    path = _resolve_authorized_artifact(artifact_path, allowed_roots)
    result = inspect_gguf(path) if path.is_file() else inspect_hf_directory(path)
    payload = result.to_dict()
    payload['path'] = str(path)
    return payload

def _normalize_v6_status(status: str) -> str:
    normalized = (status or '').strip().lower()
    if normalized == 'verified':
        return 'verified'
    if normalized in {'unsupported'}:
        return 'unsupported'
    if normalized in {'declared'}:
        return 'declared'
    if normalized in {'skipped', 'not_applicable', 'not_tested'}:
        return 'not_tested'
    if normalized in {'error', 'timeout', 'unknown', 'failed'}:
        return 'unknown'
    return 'unknown'

def _v6_probe_records(result: Any) -> list[dict[str, Any]]:
    probes = result.get('probes', []) if isinstance(result, dict) else getattr(result, 'probes', result)
    if isinstance(probes, dict):
        records = []
        for name, value in probes.items():
            if isinstance(value, dict):
                records.append({'capability': name, **value})
        return records
    if isinstance(probes, list):
        records = []
        for item in probes:
            if isinstance(item, dict):
                records.append(item)
            elif hasattr(item, 'to_dict'):
                records.append(item.to_dict())
            elif hasattr(item, '__dict__'):
                records.append(dict(vars(item)))
        return records
    return []

def _v6_observed_at(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    epoch = result.get('generated_at_epoch')
    if isinstance(epoch, bool) or not isinstance(epoch, (int, float)):
        return None
    if not math.isfinite(epoch):
        return None
    try:
        return datetime.fromtimestamp(epoch, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _v6_to_evidence(model_id: str, result: Any) -> list[Evidence]:
    observations: list[Evidence] = []
    observed_at = _v6_observed_at(result)
    generated_at_epoch = (
        result.get('generated_at_epoch')
        if isinstance(result, dict) else None
    )
    for probe in _v6_probe_records(result):
        raw_capability = str(probe.get('capability') or probe.get('name') or '').strip()
        if not raw_capability:
            continue
        capability = {
            'temperature_acceptance': 'temperature',
            'top_p_acceptance': 'top_p',
            'top_k_acceptance': 'top_k',
        }.get(raw_capability, raw_capability)
        status = _normalize_v6_status(str(probe.get('status', 'unknown')))
        original_method = str(probe.get('method') or 'live_probe')
        if original_method == 'live_chat_probe':
            if capability == 'tool_calling':
                method = 'tool_call_probe'
            elif capability == 'streaming':
                method = 'stream_probe'
            elif raw_capability in {'temperature_acceptance', 'top_p_acceptance', 'top_k_acceptance'}:
                method = 'parameter_probe'
            else:
                method = 'live_probe'
        elif original_method == 'live_sse_probe':
            method = 'stream_probe'
        else:
            method = original_method
        if method not in {'context_probe', 'orchestration_probe', 'live_probe', 'stream_probe',
                          'tool_call_probe', 'vision_probe', 'parameter_probe'}:
            method = 'live_probe'
        observations.append(Evidence(
            subject=capability, status=status, method=method,
            source='model_endpoint_discovery_v6', observed_at=observed_at,
            details={'model_id': model_id, 'original_capability': raw_capability,
                     'discovery_generated_at_epoch': generated_at_epoch,
                     'original_status': probe.get('status'),
                     'original_method': probe.get('method'), 'evidence': probe.get('evidence'),
                     'latency_ms': probe.get('latency_ms'), 'raw_probe': probe},
        ))
    return observations

def _evidence_identity(record: dict[str, Any]) -> str:
    """Identify one observation by valid discovery execution or exact content."""
    details = record.get('details')
    if not isinstance(details, dict):
        details = {}

    # V4 artifact inspections have no stable execution identifier.
    # Use semantic artifact identity so repeated inspections do not
    # duplicate equivalent architecture evidence merely due to timestamps.
    if (
        record.get('source') == 'model_artifact_discovery_v4'
        and record.get('subject') == 'architecture'
        and record.get('method') == 'artifact_metadata'
    ):
        return json.dumps(
            [
                record.get('source'),
                record.get('subject'),
                record.get('method'),
                details.get('artifact_path'),
                details.get('format'),
                details.get('artifact_status'),
                details.get('architecture_type'),
            ],
            separators=(',', ':'),
            ensure_ascii=False,
        )

    epoch = details.get('discovery_generated_at_epoch')
    valid_epoch = (
        isinstance(epoch, (int, float))
        and not isinstance(epoch, bool)
    )

    if valid_epoch:
        try:
            valid_epoch = math.isfinite(epoch)
        except (TypeError, ValueError, OverflowError):
            valid_epoch = False

    if valid_epoch:
        return json.dumps(
            [record.get('source'), record.get('subject'), epoch],
            separators=(',', ':'),
            ensure_ascii=False,
            allow_nan=False,
        )

    return json.dumps(
        record,
        sort_keys=True,
        separators=(',', ':'),
        ensure_ascii=False,
        default=str,
    )



def _merge_v5_report(
    model_id: str,
    existing: dict[str, Any],
    observations: list[Evidence],
    artifact: dict[str, Any],
) -> dict[str, Any]:
    from copy import deepcopy
    from .model_capability_reconciliation_v5 import (
        CAPABILITIES, evidence_from_dicts, reconcile_subject,
    )

    if not isinstance(existing, dict):
        raise TypeError("Existing V5 report must be a dictionary")
    if existing.get("model_id") != model_id:
        raise ValueError("Existing V5 report belongs to another model")
    if not isinstance(existing.get("capabilities"), dict):
        raise ValueError("Existing V5 report has invalid capabilities")
    if not isinstance(artifact, dict):
        raise TypeError("Artifact report must be a dictionary")

    merged = deepcopy(existing)
    capabilities = merged["capabilities"]

    architecture_record = merged.get("architecture")
    if not isinstance(architecture_record, dict):
        raise ValueError("Existing V5 architecture record is invalid")

    architecture_evidence = architecture_record.get("evidence", [])
    if not isinstance(architecture_evidence, list):
        raise ValueError("Existing V5 architecture evidence must be a list")

    # Validate all historical evidence before any identity comparison.
    evidence_by_subject = {}

    for capability_name, capability_record in capabilities.items():
        if not isinstance(capability_record, dict):
            raise ValueError(
                "Malformed V5 capability record: " + str(capability_name)
            )

        records = capability_record.get("evidence", [])
        if not isinstance(records, list):
            raise ValueError(
                "Malformed V5 evidence list: " + str(capability_name)
            )

        evidence_by_subject[capability_name] = evidence_from_dicts(records)

    architecture_historical = evidence_from_dicts(architecture_evidence)

    appended_count = 0

    for observation in observations:
        if not isinstance(observation, Evidence):
            raise TypeError("New observations must be Evidence instances")

        subject = observation.subject
        new_record = observation.to_dict()

        if subject == "architecture":
            target_records = architecture_evidence
            historical = architecture_historical
        elif subject in CAPABILITIES:
            current = capabilities.get(
                subject,
                {"status": "not_tested", "evidence": []},
            )
            if not isinstance(current, dict):
                raise ValueError("Malformed V5 capability record: " + subject)

            target_records = current.get("evidence", [])
            if not isinstance(target_records, list):
                raise ValueError("Malformed V5 evidence list: " + subject)

            historical = evidence_by_subject.get(subject)
            if historical is None:
                historical = evidence_from_dicts(target_records)
                evidence_by_subject[subject] = historical
        else:
            continue

        # Identity calculation is allowed only after complete validation.
        known = {_evidence_identity(item) for item in target_records}
        identity = _evidence_identity(new_record)

        if identity in known:
            continue

        combined = historical + [observation]

        if subject == "architecture":
            architecture_evidence.append(new_record)
            architecture_historical.append(observation)
        else:
            reconciled = reconcile_subject(subject, combined)

            # Keep original historical dictionaries and extension fields.
            reconciled["evidence"] = deepcopy(target_records) + [new_record]

            preserved = deepcopy(current)
            preserved.update(reconciled)
            capabilities[subject] = preserved

            evidence_by_subject[subject] = combined

        appended_count += 1

    explicit_inspection = artifact.get("status") not in {
        None, "not_inspected"
    }

    if explicit_inspection:
        merged["artifact_status"] = artifact.get("status")

    architecture = artifact.get("architecture", {})

    if (
        explicit_inspection
        and isinstance(architecture, dict)
        and architecture.get("architecture_type") in {"dense", "moe"}
    ):
        merged_architecture = {
            "type": architecture["architecture_type"],
            "expert_count": architecture.get("expert_count"),
            "experts_per_token": architecture.get("experts_per_token"),
            "evidence_source": artifact.get("format", "unknown"),
        }

        if architecture_evidence or "evidence" in architecture_record:
            merged_architecture["evidence"] = architecture_evidence

        architecture_record.update(merged_architecture)

    elif architecture_evidence or "evidence" in architecture_record:
        architecture_record["evidence"] = architecture_evidence

    # Validate every persisted evidence list before counting.
    total = 0

    for capability_name, capability in capabilities.items():
        if not isinstance(capability, dict):
            raise ValueError(
                "Malformed V5 capability record: " + str(capability_name)
            )

        records = capability.get("evidence", [])
        if not isinstance(records, list):
            raise ValueError(
                "Malformed V5 evidence list: " + str(capability_name)
            )

        evidence_from_dicts(records)
        total += len(records)

    evidence_from_dicts(architecture_evidence)
    total += len(architecture_evidence)

    merged["evidence_count"] = total

    return merged


def _artifact_metadata_for_v3(model: Any, artifact: dict[str, Any]) -> dict[str, Any]:
    metadata = artifact.get('metadata')
    if isinstance(metadata, dict) and metadata:
        return metadata
    registered_metadata = getattr(model, 'metadata', {}) or {}
    candidate = registered_metadata.get('architecture_metadata', {})
    return candidate if isinstance(candidate, dict) else {}

def run_model_discovery(registry: Any, model_id: str, artifact_path: str | Path | None = None,
                        allowed_roots: list[str | Path] | None = None, api_key: str | None = None,
                        timeout: float = 12.0, max_tokens: int = 8,
                        include_streaming: bool = True,
                        tool_max_tokens: int = 32) -> dict[str, Any]:
    if not model_id.strip(): raise ValueError('model_id is required')
    model = registry.get(model_id)
    if model is None: raise KeyError('model not registered: ' + model_id)
    roots = list(allowed_roots or [])
    artifact = _inspect_explicit_artifact(artifact_path, roots)
    architecture_metadata = _artifact_metadata_for_v3(model, artifact)
    v3_streaming = ProbeResult('streaming', 'not_tested', 'coordinator_v3_streaming_deferred',
        'V3 streaming probe was not executed by this coordinator. Endpoint streaming is tested independently by V6.')
    v3_report = build_discovery_v3_report(model_id=model_id, metadata=architecture_metadata,
                                          streaming=v3_streaming)
    base_url = getattr(model, 'base_url', None)
    if not base_url: raise ValueError('registered model has no base_url')
    v6_report = run_endpoint_discovery(base_url=base_url, model_id=model.model_id, api_key=api_key,
        timeout=timeout, max_tokens=max_tokens, tool_max_tokens=tool_max_tokens,
        include_streaming=include_streaming)
    observations = _v6_to_evidence(model_id, v6_report)
    architecture = artifact.get('architecture', {})
    if artifact.get('status') not in {'not_inspected', None}:
        if not isinstance(architecture, dict):
            architecture = {}
        architecture_type = architecture.get('architecture_type', 'unknown')
        if architecture_type not in {'dense', 'moe'}:
            architecture_type = 'unknown'

        observations.append(Evidence(
            subject='architecture',
            status='declared' if architecture_type in {'dense', 'moe'} else 'unknown',
            method='artifact_metadata',
            source='model_artifact_discovery_v4',
            observed_at=_utc_now(),
            details={
                'artifact_status': artifact.get('status'),
                'architecture_type': architecture_type,
                'artifact_path': artifact.get('path'),
                'format': artifact.get('format'),
                'warnings': artifact.get('warnings', []),
            },
        ))
    existing_v5 = (getattr(model, 'metadata', {}) or {}).get('discovery_v5')
    if existing_v5 is None:
        v5_report = build_capability_report(
            model_id, observations, artifact=artifact
        )
    else:
        v5_report = _merge_v5_report(
            model_id, existing_v5, observations, artifact
        )
    updates = {'discovery_v3': v3_report, 'discovery_v4': artifact,
        'discovery_v5': v5_report, 'discovery_v6': v6_report,
        'discovery_coordinator': {'schema_version': '1.0', 'generated_at': _utc_now(),
            'model_id': model_id, 'artifact_association': (
                'explicit' if artifact_path is not None else 'not_associated'
            ),
            'selector_capabilities_modified': False}}
    update_metadata = getattr(registry, 'update_metadata', None)
    if not callable(update_metadata):
        raise TypeError('Registry must provide atomic update_metadata(); register(model) is not safe for discovery persistence')
    update_metadata(model_id, updates)
    persisted = registry.get(model_id)
    if persisted is None: raise RuntimeError('Registry did not return the persisted model')
    persisted_metadata = dict(getattr(persisted, 'metadata', {}) or {})
    expected_reports = {
        'discovery_v3': v3_report,
        'discovery_v4': artifact,
        'discovery_v5': v5_report,
        'discovery_v6': v6_report,
    }
    missing_or_mismatched = [
        key for key, expected in expected_reports.items()
        if persisted_metadata.get(key) != expected
    ]
    if missing_or_mismatched:
        raise RuntimeError(
            'Registry read-back mismatch for discovery reports: '
            + ', '.join(sorted(missing_or_mismatched))
        )
    return {'status': 'completed', 'model_id': model_id,
        'reports': {'v3': v3_report, 'v4': artifact, 'v5': v5_report, 'v6': v6_report},
        'persisted_metadata_keys': sorted(k for k in persisted_metadata if k.startswith('discovery_')),
        'selector_capabilities_modified': False}
