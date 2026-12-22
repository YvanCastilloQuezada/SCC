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
    got=_v6_to_evidence('m', {'probes': [
        {'name':'tool_calling','status':'verified','method':'live_chat_probe'},
        {'name':'streaming','status':'verified','method':'live_sse_probe'}]})
    assert [x.method for x in got]==['tool_call_probe','stream_probe']

def test_coordinator_persists_reports_without_touching_selector_capabilities(monkeypatch):
    from types import SimpleNamespace
    import scc_core.model_discovery_coordinator as coordinator
    model = SimpleNamespace(model_id='m', base_url='http://127.0.0.1:11800',
                             metadata={'preserve_me': {'x': 1}}, capabilities=['unchanged'])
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


def test_v6_parameter_acceptance_maps_to_v5_capability_names():
    from scc_core.model_discovery_coordinator import _v6_to_evidence
    from scc_core.model_capability_reconciliation_v5 import build_capability_report
    evidence = _v6_to_evidence('m', {'probes': {
        'temperature_acceptance': {'status': 'verified', 'method': 'live_chat_probe'},
        'top_p_acceptance': {'status': 'verified', 'method': 'live_chat_probe'},
        'top_k_acceptance': {'status': 'verified', 'method': 'live_chat_probe'},
    }})
    report = build_capability_report('m', evidence)
    assert [item.subject for item in evidence] == ['temperature', 'top_p', 'top_k']
    assert all(report['capabilities'][name]['status'] == 'verified'
               for name in ('temperature', 'top_p', 'top_k'))
    assert evidence[0].details['original_capability'] == 'temperature_acceptance'


def test_hf_directory_symlink_is_rejected_by_public_inspector(tmp_path):
    target = tmp_path / 'real-model'
    target.mkdir()
    (target / 'config.json').write_text('{}')
    link = tmp_path / 'linked-model'
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        inspect_hf_directory(link)


def test_discovery_root_symlink_is_rejected(tmp_path):
    from scc_core.model_artifact_discovery_v4 import discover_local_artifacts
    target = tmp_path / 'models'
    target.mkdir()
    link = tmp_path / 'models-link'
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match='symlink'):
        discover_local_artifacts([link])


def test_hf_index_size_is_bounded(tmp_path):
    from scc_core.model_artifact_discovery_v4 import inspect_hf_directory
    (tmp_path / 'config.json').write_text(json.dumps({'model_type': 'llama'}))
    index = tmp_path / 'model.safetensors.index.json'
    with index.open('wb') as stream:
        stream.truncate(16 * 1024 * 1024 + 1)
    result = inspect_hf_directory(tmp_path)
    assert result.status == 'metadata_read'
    assert any('16 MiB read limit' in warning for warning in result.warnings)
    assert '_weight_shard_count' not in result.metadata


def test_v6_sse_stream_is_bounded_by_line_budget(monkeypatch):
    from scc_core import model_endpoint_discovery_v6 as v6

    class EndlessResponse:
        headers = {'Content-Type': 'text/event-stream'}

        def __init__(self):
            self.read_count = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def readline(self, limit):
            self.read_count += 1
            return b'data: {"choices":[{"delta":{"content":"x"}}]}'

    response = EndlessResponse()
    monkeypatch.setattr(v6, '_open_no_redirect', lambda *args, **kwargs: response)

    probe = v6._stream_probe('http://localhost/v1', 'm', None, 2, 4)

    assert probe.status == 'failed'
    assert response.read_count == 256
    assert 'budget_exceeded=True' in probe.evidence



def test_gguf_array_item_budget_is_enforced(tmp_path):
    p = tmp_path / 'oversized-array.gguf'
    p.write_bytes(
        b'GGUF' + struct.pack('<IQQ', 3, 0, 1)
        + gguf_string('test.array') + struct.pack('<I', 9)
        + struct.pack('<IQ', 4, 100001)
    )
    with pytest.raises(GGUFParseError, match='array or total metadata item budget'):
        read_gguf_metadata(p)


def test_gguf_metadata_entry_count_budget_is_enforced(tmp_path):
    p = tmp_path / 'too-many-entries.gguf'
    p.write_bytes(b'GGUF' + struct.pack('<IQQ', 3, 0, 100001))
    with pytest.raises(GGUFParseError, match='entry count exceeds aggregate budget'):
        read_gguf_metadata(p)


def test_v6_rejects_unsafe_base_urls():
    from scc_core.model_endpoint_discovery_v6 import _normalize_base
    for url in (
        'http://user:secret@localhost:8000/v1',
        'http://localhost:8000/v1?token=x',
        'http://localhost:8000/v1#fragment',
        'http://localhost:bad/v1',
    ):
        with pytest.raises(ValueError):
            _normalize_base(url)


def test_v6_redirect_handler_rejects_redirects():
    from urllib.request import Request
    from scc_core.model_endpoint_discovery_v6 import _NoRedirectHandler
    handler = _NoRedirectHandler()
    assert handler.redirect_request(
        Request('http://trusted.local/v1/models'), None, 302, 'Found',
        {'Location': 'http://other.local/steal'}, 'http://other.local/steal'
    ) is None
