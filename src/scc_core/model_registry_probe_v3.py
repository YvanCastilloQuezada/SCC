"""Extended, conservative model and runtime discovery for SCC.

Provider-neutral. No CAYU imports. Model-level capabilities and runtime-level
multi-agent orchestration are deliberately separate contracts.
"""
from __future__ import annotations
import json, time
from dataclasses import asdict, dataclass
from typing import Any, Callable
from urllib import error, request
from urllib.parse import urlsplit

@dataclass
class ProbeResult:
    name: str
    status: str
    method: str
    evidence: str | None = None
    latency_ms: float | None = None
    def to_dict(self) -> dict[str, Any]: return asdict(self)

def _positive_int(data: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = data.get(key)
        if value is None:
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return None


def normalize_architecture_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Flatten common GGUF/Hugging Face metadata containers conservatively."""
    source = metadata or {}
    merged = dict(source)
    for container_key in ('architecture', 'config', 'model_config', 'gguf', 'metadata', 'model'):
        nested = source.get(container_key)
        if isinstance(nested, dict):
            merged.update(nested)
    return merged


def discover_architecture(metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Report architecture declarations without claiming runtime verification."""
    md = normalize_architecture_metadata(metadata)
    expert_count = _positive_int(
        md, 'expert_count', 'num_experts', 'num_local_experts',
        'llama.expert_count', 'gemma4.expert_count',
    )
    experts_per_token = _positive_int(
        md, 'experts_per_token', 'num_experts_per_tok', 'expert_used_count',
        'llama.expert_used_count', 'gemma4.expert_used_count',
    )
    shared_experts = _positive_int(
        md, 'shared_expert_count', 'n_shared_experts', 'num_shared_experts',
    )
    total_params = _positive_int(
        md, 'total_parameters', 'parameter_count', 'general.parameter_count',
    )
    active_params = _positive_int(md, 'active_parameters', 'active_parameter_count')
    declared = str(md.get('architecture_type') or md.get('model_architecture') or '').lower()

    if expert_count and expert_count > 1:
        kind, status = 'moe', 'declared'
    elif declared in {'mixture-of-experts', 'mixture_of_experts', 'moe'}:
        kind, status = 'moe', 'declared'
    elif declared in {'dense', 'transformer_dense'}:
        kind, status = 'dense', 'declared'
    else:
        kind, status = 'unknown', 'unknown'

    family = md.get('family') or md.get('model_type') or md.get('general.architecture')
    return {
        'architecture_type': kind,
        'status': status,
        'family': family,
        'expert_count': expert_count,
        'experts_per_token': experts_per_token,
        'shared_expert_count': shared_experts,
        'total_parameters': total_params,
        'active_parameters': active_params,
        'evidence_source': 'explicit_model_metadata' if status == 'declared' else None,
    }

def _url(base_url: str, suffix: str) -> str:
    base = base_url.strip().rstrip('/')
    parsed = urlsplit(base)
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
        raise ValueError('base_url must be an absolute http(s) URL with a hostname')
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError('base_url must not contain credentials, query or fragment')
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError('base_url contains an invalid port') from exc
    if any(part in {'.', '..'} for part in parsed.path.split('/')):
        raise ValueError('base_url path must not contain dot segments')
    return base + suffix


class _NoRedirectHandler(request.HTTPRedirectHandler):
    """Prevent bearer credentials from being forwarded through redirects."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_no_redirect(req: request.Request, timeout: float):
    return request.build_opener(_NoRedirectHandler()).open(req, timeout=timeout)

def _headers(api_key: str | None = None) -> dict[str, str]:
    result = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if api_key: result['Authorization'] = f'Bearer {api_key}'
    return result

def _post_json(url: str, payload: dict[str, Any], api_key: str | None, timeout: float) -> tuple[Any, float]:
    req = request.Request(url, data=json.dumps(payload).encode(), headers=_headers(api_key), method='POST')
    start = time.monotonic()
    with _open_no_redirect(req, timeout) as response: raw = response.read(1_048_577)
    if len(raw) > 1_048_576: raise ValueError('response too large')
    return json.loads(raw.decode()), (time.monotonic() - start) * 1000

def probe_streaming(base_url: str, model_id: str, api_key: str | None = None,
                    timeout: float = 15.0, max_tokens: int = 8) -> ProbeResult:
    url = _url(base_url, '/v1/chat/completions')
    payload = {'model': model_id, 'messages': [{'role': 'user', 'content': 'Reply with OK.'}],
               'max_tokens': max_tokens, 'stream': True}
    req = request.Request(url, data=json.dumps(payload).encode(),
        headers={**_headers(api_key), 'Accept': 'text/event-stream'}, method='POST')
    start = time.monotonic()
    try:
        with _open_no_redirect(req, timeout) as response:
            chunk = response.read(65536); content_type = response.headers.get('Content-Type', '')
        ok = 'text/event-stream' in content_type.lower() and b'data:' in chunk
        return ProbeResult('streaming', 'verified' if ok else 'not_tested', 'stream_probe',
                           'SSE event observed' if ok else 'SSE event not observed', (time.monotonic()-start)*1000)
    except error.HTTPError as exc:
        return ProbeResult('streaming', 'unsupported' if exc.code in {400,404,405,422} else 'unknown',
                           'stream_probe', f'HTTP {exc.code}')
    except Exception as exc:
        return ProbeResult('streaming', 'unknown', 'stream_probe', type(exc).__name__)

def probe_vision(base_url: str, model_id: str, api_key: str | None = None,
                 timeout: float = 15.0, max_tokens: int = 8) -> ProbeResult:
    # A deliberately tiny data URI avoids external image retrieval or file access.
    payload = {'model': model_id, 'max_tokens': max_tokens, 'messages': [{'role': 'user', 'content': [
        {'type': 'text', 'text': 'Describe this image in one word.'},
        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/pWQAAAAASUVORK5CYII='}}]}]}
    try:
        result, latency = _post_json(_url(base_url, '/v1/chat/completions'), payload, api_key, timeout)
        ok = isinstance(result, dict) and isinstance(result.get('choices'), list)
        return ProbeResult('vision', 'verified' if ok else 'unknown', 'vision_probe',
                           'multimodal response received' if ok else 'unexpected response', latency)
    except error.HTTPError as exc:
        return ProbeResult('vision', 'unsupported' if exc.code in {400,404,405,422} else 'unknown',
                           'vision_probe', f'HTTP {exc.code}')
    except Exception as exc:
        return ProbeResult('vision', 'unknown', 'vision_probe', type(exc).__name__)

def verify_multi_agent_orchestration(verifier: Callable[[], Any] | None = None) -> ProbeResult:
    if verifier is None:
        return ProbeResult('multi_agent_orchestration', 'not_tested', 'orchestration_probe',
                           'requires an external runtime-level orchestration test')
    try:
        result = verifier()
        ok = result is True or (isinstance(result, dict) and result.get('status') == 'verified')
        return ProbeResult('multi_agent_orchestration', 'verified' if ok else 'unknown',
                           'orchestration_probe', 'runtime verifier result received')
    except Exception as exc:
        return ProbeResult('multi_agent_orchestration', 'unknown', 'orchestration_probe', type(exc).__name__)

def build_discovery_v3_report(model_id: str, metadata: dict[str, Any] | None = None,
                              streaming: ProbeResult | None = None,
                              vision: ProbeResult | None = None,
                              orchestration: ProbeResult | None = None) -> dict[str, Any]:
    if not model_id.strip(): raise ValueError('model_id is required')
    architecture = discover_architecture(metadata)
    probes = [p.to_dict() for p in (streaming, vision, orchestration) if p is not None]
    return {'schema_version': '3.0', 'model_id': model_id, 'architecture': architecture,
            'streaming': streaming.to_dict() if streaming else {'status': 'not_tested'},
            'vision': vision.to_dict() if vision else {'status': 'not_tested'},
            'runtime_orchestration': orchestration.to_dict() if orchestration else {'status': 'not_tested'},
            'evidence': probes}
