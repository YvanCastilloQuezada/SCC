import json, struct, tempfile
from pathlib import Path
import pytest
from scc_core.model_artifact_discovery_v4 import read_gguf_metadata, inspect_hf_directory, GGUFParseError
from scc_core.model_capability_reconciliation_v5 import Evidence, reconcile_subject, build_capability_report
from scc_core.model_endpoint_discovery_v6 import run_endpoint_discovery
from scc_core.model_discovery_coordinator import _resolve_authorized_artifact, _v6_to_evidence

def gguf_string(s):
    b=s.encode(); return struct.pack('<Q',len(b))+b

def test_gguf_metadata_reader_reads_header_only(tmp_path):
    p=tmp_path/'m.gguf'
    # GGUF v3, zero tensors, one string metadata item: general.architecture = llama
    p.write_bytes(b'GGUF'+struct.pack('<IQQ',3,0,1)+gguf_string('general.architecture')+struct.pack('<I',8)+gguf_string('llama'))
    got=read_gguf_metadata(p)
    assert got['general.architecture']=='llama'
    assert got['_gguf_tensor_count']==0

def test_hf_config_is_declared_not_runtime_verified(tmp_path):
    (tmp_path/'config.json').write_text(json.dumps({'model_type':'mixtral','num_local_experts':8,'num_experts_per_tok':2}))
    result=inspect_hf_directory(tmp_path)
    assert result.status=='metadata_read'
    assert result.architecture['architecture_type']=='moe'
    assert result.architecture['status']=='declared'

def test_conflicting_live_evidence_is_conflict():
    items=[Evidence('vision','verified','vision_probe','v6'), Evidence('vision','unsupported','vision_probe','v6b')]
    assert reconcile_subject('vision',items)['status']=='conflict'

def test_invalid_endpoint_bounds_rejected():
    with pytest.raises(ValueError):
        run_endpoint_discovery('http://127.0.0.1:1','model',timeout=0.1)

def test_artifact_path_requires_authorized_root(tmp_path):
    p=tmp_path/'model.gguf'; p.write_bytes(b'')
    with pytest.raises(PermissionError): _resolve_authorized_artifact(p,[tmp_path/'other'])

def test_v6_tool_and_sse_mapping():
    got=_v6_to_evidence('m', {'probes': [{'capability':'tool_calling','status':'verified','method':'live_chat_probe'},
                         {'capability':'streaming','status':'verified','method':'live_sse_probe'}]})
    assert [x.method for x in got]==['tool_call_probe','stream_probe']

def test_coordinator_persists_reports_without_touching_selector_capabilities(monkeypatch):
    from types import SimpleNamespace
    import scc_core.model_discovery_coordinator as coordinator
    model = SimpleNamespace(base_url='http://127.0.0.1:11800', model_id='m', metadata={'preserve_me': {'x': 1}}, capabilities=['unchanged'])
    class Registry:
        def get(self, model_id): return model if model_id == 'm' else None
        def update_metadata(self, model_id, updates): model.metadata.update(updates)
        def register(self, value): raise AssertionError('coordinator must not call register()')
    registry = Registry()
    monkeypatch.setattr(coordinator, 'run_endpoint_discovery', lambda **kwargs: {
        'model_id': 'm', 'status': 'completed', 'probes': [
            {'name': 'chat_completion', 'status': 'verified', 'method': 'live_probe'}]})
    result = coordinator.run_model_discovery(registry, 'm')
    assert result['status'] == 'completed'
    assert result['selector_capabilities_modified'] is False
    assert model.capabilities == ['unchanged']
    assert model.metadata['preserve_me'] == {'x': 1}
    assert {'discovery_v3', 'discovery_v4', 'discovery_v5', 'discovery_v6',
            'discovery_coordinator'} <= set(model.metadata)

def test_artifact_symlink_rejected_before_resolution(tmp_path):
    target = tmp_path / 'real.gguf'
    target.write_bytes(b'')
    link = tmp_path / 'linked.gguf'
    link.symlink_to(target)
    with pytest.raises(ValueError, match='symlink'):
        _resolve_authorized_artifact(link, [tmp_path])

def test_artifact_extension_and_hf_config_are_enforced(tmp_path):
    bad = tmp_path / 'model.bin'
    bad.write_bytes(b'')
    with pytest.raises(ValueError, match='GGUF'):
        _resolve_authorized_artifact(bad, [tmp_path])
    hf = tmp_path / 'hf'
    hf.mkdir()
    (hf / 'config.json').write_text('{}')
    assert _resolve_authorized_artifact(hf, [tmp_path]) == hf.resolve()

def test_artifact_root_symlink_rejected(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    link = tmp_path / 'root-link'
    link.symlink_to(root, target_is_directory=True)
    artifact = root / 'model.gguf'
    artifact.write_bytes(b'')
    with pytest.raises(ValueError, match='root must not be a symlink'):
        _resolve_authorized_artifact(artifact, [link])


def test_v6_probe_dictionary_is_expanded_for_v5():
    from scc_core.model_discovery_coordinator import _v6_probe_records
    records = _v6_probe_records({'probes': {
        'tool_calling': {'status': 'verified', 'method': 'live_chat_probe'},
        'streaming': {'status': 'failed', 'method': 'live_sse_probe'},
    }})
    assert [row['capability'] for row in records] == ['tool_calling', 'streaming']


def test_v6_failed_status_is_not_promoted_to_unsupported():
    from scc_core.model_discovery_coordinator import _normalize_v6_status
    assert _normalize_v6_status('failed') == 'unknown'
    assert _normalize_v6_status('unsupported') == 'unsupported'
    assert _normalize_v6_status('not_applicable') == 'not_tested'


def test_v6_chat_probe_validates_tool_call_structure(monkeypatch):
    from scc_core import model_endpoint_discovery_v6 as v6
    monkeypatch.setattr(v6, '_request_json', lambda *a, **k: ({'choices': [{
        'message': {'tool_calls': [{'id': 'call_1', 'type': 'function',
            'function': {'name': 'mark_ready', 'arguments': '{"status":"ready"}'}}]}
    }]}, 12.5))
    probe = v6._chat_probe('http://localhost', 'm', {
        '_probe_name': 'tool_calling', 'messages': [], 'tools': []}, None, 2)
    assert probe.status == 'verified'
    assert probe.method == 'live_chat_probe'


def test_v6_json_mode_rejects_non_object_json(monkeypatch):
    from scc_core import model_endpoint_discovery_v6 as v6
    monkeypatch.setattr(v6, '_request_json', lambda *a, **k: ({'choices': [{
        'message': {'content': '[1,2]'}, 'finish_reason': 'stop'}]}, 8.0))
    probe = v6._chat_probe('http://localhost', 'm', {
        '_probe_name': 'json_mode', 'messages': [], 'response_format': {'type': 'json_object'}}, None, 2)
    assert probe.status == 'failed'
    assert 'not an object' in probe.evidence


def test_v6_runner_emits_schema_six_probe_map(monkeypatch):
    from scc_core import model_endpoint_discovery_v6 as v6
    monkeypatch.setattr(v6, '_chat_probe', lambda base, model, payload, key, timeout:
        v6.Probe(payload.get('_probe_name', 'chat_completion'), 'verified', 'live_chat_probe', 'mock'))
    monkeypatch.setattr(v6, '_stream_probe', lambda *a: v6.Probe('streaming', 'verified', 'live_sse_probe'))
    report = v6.run_endpoint_discovery('http://localhost/v1', 'm')
    assert report['schema_version'] == 6
    assert isinstance(report['probes'], dict)
    assert {'chat_completion', 'tool_calling', 'json_mode', 'streaming',
            'vision', 'reasoning', 'multi_agent_orchestration'} <= set(report['probes'])


def test_v6_endpoint_builder_does_not_duplicate_v1():
    from scc_core.model_endpoint_discovery_v6 import _endpoint, _normalize_base
    assert _endpoint(_normalize_base('http://localhost:8000/v1'), '/chat/completions') == 'http://localhost:8000/v1/chat/completions'
    assert _endpoint(_normalize_base('http://localhost:8000'), '/models') == 'http://localhost:8000/v1/models'
    assert _normalize_base('http://localhost:8000/v1/chat/completions') == 'http://localhost:8000/v1'


def test_v6_probe_dict_records_preserve_capability_name():
    from scc_core.model_discovery_coordinator import _v6_to_evidence
    result = {'probes': {
        'tool_calling': {'status': 'verified', 'method': 'live_chat_probe', 'evidence': 'validated'},
        'json_mode': {'status': 'failed', 'method': 'live_chat_probe', 'evidence': 'bad JSON'},
        'streaming': {'status': 'verified', 'method': 'live_sse_probe'},
    }}
    evidence = _v6_to_evidence('model-x', result)
    assert [(e.subject, e.status, e.method) for e in evidence] == [
        ('tool_calling', 'verified', 'tool_call_probe'),
        ('json_mode', 'unknown', 'live_probe'),
        ('streaming', 'verified', 'stream_probe'),
    ]
    assert evidence[0].details['raw_probe']['evidence'] == 'validated'


def test_v6_sse_requires_content_and_done_marker(monkeypatch):
    from scc_core import model_endpoint_discovery_v6 as v6
    class FakeResponse:
        headers = {'Content-Type': 'text/event-stream'}
        def __init__(self, lines): self.lines = iter(lines)
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def readline(self, limit): return next(self.lines, b'')
    good = FakeResponse([
        b'data: {"choices":[{"delta":{"content":"OK"}}]}\n',
        b'data: [DONE]\n',
    ])
    monkeypatch.setattr(v6, '_open_no_redirect', lambda *a, **k: good)
    assert v6._stream_probe('http://localhost/v1', 'm', None, 2, 4).status == 'verified'
    incomplete = FakeResponse([b'data: {"choices":[{"delta":{"content":"OK"}}]}\n'])
    monkeypatch.setattr(v6, '_open_no_redirect', lambda *a, **k: incomplete)
    assert v6._stream_probe('http://localhost/v1', 'm', None, 2, 4).status == 'failed'


def test_coordinator_does_not_claim_unknown_artifact_architecture(monkeypatch):
    from types import SimpleNamespace
    import scc_core.model_discovery_coordinator as coordinator
    model = SimpleNamespace(base_url='http://127.0.0.1:11800', model_id='m', metadata={})
    class Registry:
        def get(self, model_id): return model if model_id == 'm' else None
        def update_metadata(self, model_id, updates): model.metadata.update(updates)
        def register(self, value): raise AssertionError('coordinator must not call register()')
    registry = Registry()
    monkeypatch.setattr(coordinator, '_inspect_explicit_artifact', lambda *a: {
        'status': 'metadata_read', 'format': 'gguf', 'path': '/models/m.gguf',
        'architecture': {'architecture_type': 'unknown'}, 'metadata': {}, 'warnings': []})
    monkeypatch.setattr(coordinator, 'run_endpoint_discovery', lambda **kwargs: {
        'model_id': 'm', 'status': 'completed', 'probes': {}})
    coordinator.run_model_discovery(registry, 'm', artifact_path='/models/m.gguf', allowed_roots=['/models'])
    report = model.metadata['discovery_v5']
    architecture = report['architecture']

    assert architecture['type'] == 'unknown'
    assert len(architecture['evidence']) == 1

    evidence = architecture['evidence'][0]
    assert evidence['subject'] == 'architecture'
    assert evidence['status'] == 'unknown'
    assert evidence['method'] == 'artifact_metadata'
    assert evidence['source'] == 'model_artifact_discovery_v4'
    assert report['evidence_count'] == 1


def test_coordinator_reports_only_readback_persisted_metadata(monkeypatch):
    from types import SimpleNamespace
    import scc_core.model_discovery_coordinator as coordinator
    model = SimpleNamespace(base_url='http://127.0.0.1:11800', model_id='m', metadata={'old': True})
    persisted = SimpleNamespace(metadata={'discovery_v3': {}, 'discovery_v4': {}})
    class Registry:
        def __init__(self): self.calls = 0; self.registered = False
        def get(self, model_id):
            self.calls += 1
            if self.calls <= 1: return model
            return persisted
        def update_metadata(self, model_id, updates):
            # Simulate a write that is not reflected by the subsequent Registry read.
            model.metadata.update(updates)
        def register(self, value):
            raise AssertionError('coordinator must not call register()')
    monkeypatch.setattr(coordinator, 'run_endpoint_discovery', lambda **kwargs: {
        'model_id': 'm', 'status': 'completed', 'probes': {}})
    with pytest.raises(RuntimeError, match='read-back mismatch'):
        coordinator.run_model_discovery(Registry(), 'm')


def test_v3_architecture_contract_preserves_extended_metadata():
    from scc_core.model_registry_probe_v3 import discover_architecture
    result = discover_architecture({
        'model_type': 'mixtral', 'num_local_experts': 8,
        'num_experts_per_tok': 2, 'num_shared_experts': 1,
        'parameter_count': 46_000_000_000,
        'active_parameter_count': 12_000_000_000,
    })
    assert result == {
        'architecture_type': 'moe', 'status': 'declared', 'family': 'mixtral',
        'expert_count': 8, 'experts_per_token': 2, 'shared_expert_count': 1,
        'total_parameters': 46_000_000_000, 'active_parameters': 12_000_000_000,
        'evidence_source': 'explicit_model_metadata',
    }


def test_v4_uses_shared_v3_architecture_interpreter_for_hf_metadata(tmp_path):
    (tmp_path / 'config.json').write_text(json.dumps({
        'model_type': 'mixtral', 'num_local_experts': 8,
        'num_experts_per_tok': 2,
    }))
    result = inspect_hf_directory(tmp_path)
    assert result.architecture['architecture_type'] == 'moe'
    assert result.architecture['status'] == 'declared'
    assert result.metadata['model_type'] == 'mixtral'


def test_evidence_identity_uses_discovery_execution():
    from scc_core.model_discovery_coordinator import _evidence_identity

    first = {
        "source": "model_endpoint_discovery_v6",
        "subject": "chat_completion",
        "status": "verified",
        "details": {
            "discovery_generated_at_epoch": 1000,
            "evidence": "first representation",
        },
    }
    same_execution = {
        **first,
        "status": "unknown",
        "details": {
            "discovery_generated_at_epoch": 1000,
            "evidence": "slightly different representation",
        },
    }
    later_execution = {
        **first,
        "details": {
            "discovery_generated_at_epoch": 2000,
            "evidence": "new execution",
        },
    }

    assert _evidence_identity(first) == _evidence_identity(same_execution)
    assert _evidence_identity(first) != _evidence_identity(later_execution)


def test_evidence_identity_uses_exact_content_without_epoch():
    from scc_core.model_discovery_coordinator import _evidence_identity

    first = {
        "source": "historical",
        "subject": "tool_calling",
        "details": {"evidence": "record"},
    }
    same = {
        "subject": "tool_calling",
        "details": {"evidence": "record"},
        "source": "historical",
    }
    changed = {
        "source": "historical",
        "subject": "tool_calling",
        "details": {"evidence": "different record"},
    }

    assert _evidence_identity(first) == _evidence_identity(same)
    assert _evidence_identity(first) != _evidence_identity(changed)


def test_v6_observed_at_uses_historical_epoch():
    from datetime import datetime, timezone
    from scc_core.model_discovery_coordinator import _v6_observed_at

    epoch = 1797535517.9534721
    expected = datetime.fromtimestamp(epoch, timezone.utc).isoformat()

    assert _v6_observed_at({"generated_at_epoch": epoch}) == expected
    assert _v6_observed_at({"probes": []}) is None
    assert _v6_observed_at({"generated_at_epoch": True}) is None
    assert _v6_observed_at({"generated_at_epoch": float("inf")}) is None


def test_v5_incremental_merge_is_idempotent_and_preserves_unrelated_fields():
    from copy import deepcopy
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    historical = Evidence(
        subject="chat_completion",
        status="declared",
        method="metadata",
        source="historical_registry",
        observed_at="2026-01-01T00:00:00+00:00",
        details={"origin": "historical"},
    )
    untouched = Evidence(
        subject="tool_calling",
        status="verified",
        method="tool_call_probe",
        source="historical_registry",
        observed_at="2026-01-02T00:00:00+00:00",
        details={"origin": "historical"},
    )

    report = build_capability_report(
        "model-x", [historical, untouched]
    )
    report["context"] = {"status": "verified", "verified_window": 72473}
    report["performance"] = {"status": "verified", "tokens_per_second": 23.17}
    report["architecture"] = {
        "type": "moe",
        "expert_count": 8,
        "experts_per_token": 2,
        "evidence_source": "gguf",
    }
    report["artifact_status"] = {"status": "inspected", "format": "gguf"}
    report["runtime_orchestration"] = {"status": "not_tested"}
    report["generated_at"] = "2026-01-01T00:00:00+00:00"
    report["custom_historical_field"] = {"preserve": [1, 2, 3]}

    original = deepcopy(report)
    artifact = {"status": "not_inspected", "architecture": {}}

    observation = Evidence(
        subject="chat_completion",
        status="verified",
        method="live_probe",
        source="model_endpoint_discovery_v6",
        observed_at="2026-12-17T00:00:00+00:00",
        details={
            "model_id": "model-x",
            "discovery_generated_at_epoch": 1797535517.9534721,
            "evidence": "completion received",
        },
    )

    first = _merge_v5_report(
        "model-x", report, [observation], artifact
    )
    second = _merge_v5_report(
        "model-x", first, [observation], artifact
    )

    assert first == second
    assert first["generated_at"] == original["generated_at"]
    assert first["context"] == original["context"]
    assert first["performance"] == original["performance"]
    assert first["architecture"] == original["architecture"]
    assert first["artifact_status"] == original["artifact_status"]
    assert first["runtime_orchestration"] == original["runtime_orchestration"]
    assert first["custom_historical_field"] == original["custom_historical_field"]

    old_tool_record = original["capabilities"]["tool_calling"]
    assert first["capabilities"]["tool_calling"] == old_tool_record

    chat_records = first["capabilities"]["chat_completion"]["evidence"]
    assert len(chat_records) == 2
    assert chat_records[0] == historical.to_dict()
    assert chat_records[1] == observation.to_dict()


def test_v5_incremental_merge_records_new_execution_without_duplicate():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    report = build_capability_report("model-x", [])
    artifact = {"status": "not_inspected", "architecture": {}}

    def observation(epoch, evidence_text):
        return Evidence(
            subject="tool_calling",
            status="verified",
            method="tool_call_probe",
            source="model_endpoint_discovery_v6",
            observed_at="2026-12-17T00:00:00+00:00",
            details={
                "model_id": "model-x",
                "discovery_generated_at_epoch": epoch,
                "evidence": evidence_text,
            },
        )

    first_run = observation(1000, "first run")
    second_run = observation(2000, "second run")

    first = _merge_v5_report(
        "model-x", report, [first_run], artifact
    )
    repeated = _merge_v5_report(
        "model-x", first, [first_run], artifact
    )
    second = _merge_v5_report(
        "model-x", repeated, [second_run], artifact
    )

    records = second["capabilities"]["tool_calling"]["evidence"]
    assert len(records) == 2
    assert records[0] == first_run.to_dict()
    assert records[1] == second_run.to_dict()


def test_v5_incremental_merge_detects_verified_unsupported_conflict():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    verified = Evidence(
        subject="tool_calling",
        status="verified",
        method="tool_call_probe",
        source="discovery-run-a",
        observed_at="2026-12-17T00:00:00+00:00",
        details={"run": "a"},
    )
    unsupported = Evidence(
        subject="tool_calling",
        status="unsupported",
        method="tool_call_probe",
        source="discovery-run-b",
        observed_at="2026-12-18T00:00:00+00:00",
        details={"run": "b"},
    )

    report = build_capability_report("model-x", [verified])
    merged = _merge_v5_report(
        "model-x",
        report,
        [unsupported],
        {"status": "not_inspected", "architecture": {}},
    )

    assert merged["capabilities"]["tool_calling"]["status"] == "conflict"
    assert len(merged["capabilities"]["tool_calling"]["evidence"]) == 2


def test_v5_architecture_unknown_merge_is_idempotent():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    historical_artifact = {
        "status": "metadata_read",
        "format": "gguf",
        "architecture": {
            "architecture_type": "moe",
            "expert_count": 8,
            "experts_per_token": 2,
        },
    }
    report = build_capability_report(
        "model-x", [], artifact=historical_artifact
    )

    unknown = Evidence(
        subject="architecture",
        status="unknown",
        method="artifact_metadata",
        source="model_artifact_discovery_v4",
        observed_at="2026-12-22T20:00:00+00:00",
        details={"architecture_type": "unknown"},
    )
    artifact = {
        "status": "metadata_read",
        "format": "gguf",
        "architecture": {"architecture_type": "unknown"},
    }

    first = _merge_v5_report("model-x", report, [unknown], artifact)
    repeated = _merge_v5_report("model-x", first, [unknown], artifact)

    assert first == repeated
    assert first["architecture"]["type"] == "moe"
    assert len(first["architecture"]["evidence"]) == 1
    assert first["architecture"]["evidence"][0] == unknown.to_dict()
    assert first["evidence_count"] == 1


def test_v5_architecture_dense_and_moe_update_summary():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    for architecture_type in ("dense", "moe"):
        report = build_capability_report("model-x", [])
        observation = Evidence(
            subject="architecture",
            status="declared",
            method="artifact_metadata",
            source="model_artifact_discovery_v4",
            observed_at="2026-12-22T20:01:00+00:00",
            details={"architecture_type": architecture_type},
        )
        artifact = {
            "status": "metadata_read",
            "format": "gguf",
            "architecture": {
                "architecture_type": architecture_type,
                "expert_count": 8 if architecture_type == "moe" else None,
                "experts_per_token": 2 if architecture_type == "moe" else None,
            },
        }

        merged = _merge_v5_report(
            "model-x", report, [observation], artifact
        )

        assert merged["architecture"]["type"] == architecture_type
        assert len(merged["architecture"]["evidence"]) == 1
        assert merged["architecture"]["evidence"][0] == observation.to_dict()
        assert merged["evidence_count"] == 1


def test_v5_architecture_error_status_preserves_historical_summary():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    for error_status in ("metadata_error", "config_missing"):
        historical_artifact = {
            "status": "metadata_read",
            "format": "gguf",
            "architecture": {
                "architecture_type": "moe",
                "expert_count": 8,
                "experts_per_token": 2,
            },
        }
        report = build_capability_report(
            "model-x", [], artifact=historical_artifact
        )

        observation = Evidence(
            subject="architecture",
            status="unknown",
            method="artifact_metadata",
            source="model_artifact_discovery_v4",
            observed_at="2026-12-22T20:02:00+00:00",
            details={"artifact_status": error_status},
        )
        artifact = {
            "status": error_status,
            "format": "gguf",
            "architecture": {},
        }

        merged = _merge_v5_report(
            "model-x", report, [observation], artifact
        )

        assert merged["artifact_status"] == error_status
        assert merged["architecture"]["type"] == "moe"
        assert len(merged["architecture"]["evidence"]) == 1
        assert merged["evidence_count"] == 1


def test_v5_evidence_count_includes_capability_and_architecture_records():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    capability = Evidence(
        subject="chat_completion",
        status="verified",
        method="live_probe",
        source="model_endpoint_discovery_v6",
        observed_at="2026-12-22T20:03:00+00:00",
        details={"run": "capability"},
    )
    architecture = Evidence(
        subject="architecture",
        status="unknown",
        method="artifact_metadata",
        source="model_artifact_discovery_v4",
        observed_at="2026-12-22T20:03:01+00:00",
        details={"run": "architecture"},
    )

    report = build_capability_report("model-x", [capability])
    merged = _merge_v5_report(
        "model-x",
        report,
        [architecture],
        {
            "status": "metadata_read",
            "format": "gguf",
            "architecture": {"architecture_type": "unknown"},
        },
    )

    capability_count = sum(
        len(item.get("evidence", []))
        for item in merged["capabilities"].values()
    )
    architecture_count = len(merged["architecture"]["evidence"])

    assert merged["evidence_count"] == capability_count + architecture_count
    assert merged["evidence_count"] == 2

def test_v5_incremental_merge_preserves_custom_capability_fields():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    report = build_capability_report("model-x", [])
    report["capabilities"]["chat_completion"]["custom_policy"] = {
        "owner": "historical_registry",
        "priority": 7,
        "metadata": {"preserve": True},
    }

    observation = Evidence(
        subject="chat_completion",
        status="verified",
        method="live_probe",
        source="model_endpoint_discovery_v6",
        observed_at="2026-12-22T00:00:00+00:00",
        details={
            "model_id": "model-x",
            "discovery_generated_at_epoch": 1797535517.9534721,
            "evidence": "completion received",
        },
    )

    merged = _merge_v5_report(
        "model-x",
        report,
        [observation],
        {"status": "not_inspected", "architecture": {}},
    )

    capability = merged["capabilities"]["chat_completion"]

    assert capability["status"] == "verified"
    assert capability["custom_policy"] == {
        "owner": "historical_registry",
        "priority": 7,
        "metadata": {"preserve": True},
    }
    assert len(capability["evidence"]) == 1
    assert capability["evidence"][0] == observation.to_dict()

def test_v5_architecture_identity_ignores_observed_at():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    report = build_capability_report("model-x", [])

    first = Evidence(
        subject="architecture",
        status="declared",
        method="artifact_metadata",
        source="model_artifact_discovery_v4",
        observed_at="2026-12-22T10:00:00+00:00",
        details={
            "artifact_path": "/models/model-x",
            "format": "safetensors",
            "artifact_status": "inspected",
            "architecture_type": "dense",
        },
    )

    repeated = Evidence(
        subject="architecture",
        status="declared",
        method="artifact_metadata",
        source="model_artifact_discovery_v4",
        observed_at="2026-12-22T11:00:00+00:00",
        details={
            "artifact_path": "/models/model-x",
            "format": "safetensors",
            "artifact_status": "inspected",
            "architecture_type": "dense",
        },
    )

    artifact = {
        "status": "not_inspected",
        "architecture": {},
    }

    merged = _merge_v5_report(
        "model-x", report, [first], artifact
    )
    merged = _merge_v5_report(
        "model-x", merged, [repeated], artifact
    )

    records = merged["architecture"]["evidence"]

    assert len(records) == 1
    assert records[0] == first.to_dict()
    assert merged["evidence_count"] == 1


def test_v5_architecture_identity_changes_with_artifact_semantics():
    from scc_core.model_capability_reconciliation_v5 import Evidence
    from scc_core.model_discovery_coordinator import _evidence_identity

    base = Evidence(
        subject="architecture",
        status="declared",
        method="artifact_metadata",
        source="model_artifact_discovery_v4",
        observed_at="2026-12-22T10:00:00+00:00",
        details={
            "artifact_path": "/models/model-x",
            "format": "safetensors",
            "artifact_status": "inspected",
            "architecture_type": "dense",
        },
    ).to_dict()

    base_identity = _evidence_identity(base)

    for field, changed_value in (
        ("architecture_type", "moe"),
        ("artifact_status", "inspection_error"),
        ("artifact_path", "/models/model-y"),
        ("format", "gguf"),
    ):
        changed = {
            **base,
            "details": {
                **base["details"],
                field: changed_value,
            },
        }
        assert _evidence_identity(changed) != base_identity, field


def test_v6_identity_remains_execution_based():
    from scc_core.model_discovery_coordinator import _evidence_identity

    first = {
        "source": "model_endpoint_discovery_v6",
        "subject": "chat_completion",
        "observed_at": "2026-12-22T10:00:00+00:00",
        "details": {
            "discovery_generated_at_epoch": 1797933600.0,
            "raw_probe": {"latency_ms": 100},
        },
    }

    same_execution = {
        **first,
        "observed_at": "2026-12-22T10:05:00+00:00",
        "details": {
            "discovery_generated_at_epoch": 1797933600.0,
            "raw_probe": {"latency_ms": 250},
        },
    }

    different_execution = {
        **first,
        "details": {
            "discovery_generated_at_epoch": 1797933660.0,
            "raw_probe": {"latency_ms": 100},
        },
    }

    assert _evidence_identity(first) == _evidence_identity(same_execution)
    assert _evidence_identity(first) != _evidence_identity(different_execution)


def test_v5_evidence_rejects_invalid_field_types():
    import pytest
    from scc_core.model_capability_reconciliation_v5 import Evidence

    valid = {
        "subject": "chat_completion",
        "status": "verified",
        "method": "live_probe",
        "source": "test",
    }

    for field, value in (
        ("subject", None),
        ("method", 123),
        ("source", None),
        ("status", None),
        ("details", []),
        ("observed_at", 123),
    ):
        payload = dict(valid)
        payload[field] = value

        with pytest.raises((TypeError, ValueError)):
            Evidence(**payload)


def test_v5_evidence_loader_rejects_malformed_records():
    import pytest
    from scc_core.model_capability_reconciliation_v5 import evidence_from_dicts

    with pytest.raises(TypeError):
        evidence_from_dicts([None])

    with pytest.raises(ValueError):
        evidence_from_dicts([{"subject": "chat_completion"}])

    with pytest.raises(TypeError):
        evidence_from_dicts([{
            "subject": "chat_completion",
            "status": "verified",
            "method": "live_probe",
            "source": "test",
            "details": [],
        }])


def test_v5_merge_validates_historical_evidence_before_duplicate_skip():
    import pytest
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    epoch = 1797535517.9534721

    report = build_capability_report("model-x", [])
    report["capabilities"]["chat_completion"]["evidence"] = [{
        "subject": "chat_completion",
        "status": None,
        "method": "live_probe",
        "source": "model_endpoint_discovery_v6",
        "observed_at": None,
        "details": {"discovery_generated_at_epoch": epoch},
    }]

    observation = Evidence(
        subject="chat_completion",
        status="verified",
        method="live_probe",
        source="model_endpoint_discovery_v6",
        details={"discovery_generated_at_epoch": epoch},
    )

    with pytest.raises(TypeError, match="status"):
        _merge_v5_report(
            "model-x", report, [observation],
            {"status": "not_inspected"},
        )


def test_v5_merge_preserves_historical_extension_fields():
    from scc_core.model_capability_reconciliation_v5 import (
        Evidence, build_capability_report,
    )
    from scc_core.model_discovery_coordinator import _merge_v5_report

    report = build_capability_report("model-x", [])

    old_capability = {
        "subject": "chat_completion",
        "status": "verified",
        "method": "live_probe",
        "source": "historical_source",
        "observed_at": "2026-12-22T00:00:00+00:00",
        "details": {"historical": True},
        "legacy_extension": {"owner": "historical_registry"},
    }

    old_architecture = {
        "subject": "architecture",
        "status": "declared",
        "method": "artifact_metadata",
        "source": "model_artifact_discovery_v4",
        "observed_at": "2026-12-22T00:00:00+00:00",
        "details": {
            "artifact_path": "/models/old.gguf",
            "format": "gguf",
            "artifact_status": "inspected",
            "architecture_type": "dense",
        },
        "legacy_architecture_extension": "preserve-me",
    }

    report["capabilities"]["chat_completion"]["evidence"] = [old_capability]
    report["architecture"]["evidence"] = [old_architecture]

    new_capability = Evidence(
        subject="chat_completion",
        status="verified",
        method="live_probe",
        source="model_endpoint_discovery_v6",
        details={"discovery_generated_at_epoch": 1797535517.0},
    )

    new_architecture = Evidence(
        subject="architecture",
        status="unknown",
        method="artifact_metadata",
        source="model_artifact_discovery_v4",
        details={
            "artifact_path": "/models/new.gguf",
            "format": "gguf",
            "artifact_status": "inspected",
            "architecture_type": "unknown",
        },
    )

    merged = _merge_v5_report(
        "model-x",
        report,
        [new_capability, new_architecture],
        {"status": "not_inspected"},
    )

    capability_records = merged["capabilities"]["chat_completion"]["evidence"]
    architecture_records = merged["architecture"]["evidence"]

    assert capability_records[0] == old_capability
    assert architecture_records[0] == old_architecture
    assert capability_records[0]["legacy_extension"] == {
        "owner": "historical_registry"
    }
    assert architecture_records[0]["legacy_architecture_extension"] == "preserve-me"
    assert merged["evidence_count"] == 4
