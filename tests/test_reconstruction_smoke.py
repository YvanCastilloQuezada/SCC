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
    assert not any(e['subject'] == 'architecture'
                   for e in model.metadata['discovery_v5'].get('evidence', []))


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
