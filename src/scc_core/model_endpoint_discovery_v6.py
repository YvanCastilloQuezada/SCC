"""Bounded live discovery runner for OpenAI-compatible model endpoints.

Read-only with respect to SCC and model files. Sends small inference requests
to the configured endpoint. It never writes to Registry/SQLite.
"""
from __future__ import annotations
import json, time
from dataclasses import asdict, dataclass
from typing import Any
from urllib import error, request
from urllib.parse import urlsplit

@dataclass
class Probe:
    name: str
    status: str
    method: str
    evidence: str | None = None
    latency_ms: float | None = None
    def to_dict(self) -> dict[str, Any]: return asdict(self)

def _normalize_base(base_url: str) -> str:
    value = base_url.strip().rstrip('/')
    parsed = urlsplit(value)
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
        raise ValueError('base_url must be an absolute http(s) URL with a hostname')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError('base_url must not contain embedded credentials')
    if parsed.query or parsed.fragment:
        raise ValueError('base_url must not contain a query or fragment')
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError('base_url contains an invalid port') from exc
    if any(part in {'.', '..'} for part in parsed.path.split('/')):
        raise ValueError('base_url path must not contain dot segments')
    for suffix in ('/chat/completions', '/models'):
        if value.endswith(suffix):
            value = value[:-len(suffix)]
    return value

def _endpoint(base: str, path: str) -> str:
    prefix = '' if base.endswith('/v1') else '/v1'
    return base + prefix + (path if path.startswith('/') else '/' + path)

class _NoRedirectHandler(request.HTTPRedirectHandler):
    """Reject redirects so endpoint credentials cannot cross trust boundaries."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_no_redirect(req: request.Request, timeout: float):
    opener = request.build_opener(_NoRedirectHandler())
    return opener.open(req, timeout=timeout)


def _headers(api_key: str | None = None) -> dict[str, str]:
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if api_key: headers['Authorization'] = f'Bearer {api_key}'
    return headers

def _request_json(url: str, *, method: str = 'GET', payload: dict[str, Any] | None = None,
                  api_key: str | None = None, timeout: float = 10.0) -> tuple[Any, float]:
    body = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(url, data=body, headers=_headers(api_key), method=method)
    started = time.monotonic()
    with _open_no_redirect(req, timeout) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    elapsed = (time.monotonic() - started) * 1000
    if len(raw) > 2 * 1024 * 1024: raise ValueError('endpoint response exceeds limit')
    return json.loads(raw.decode('utf-8')), elapsed

def discover_endpoint_models(base_url: str, api_key: str | None = None,
                             timeout: float = 8.0) -> dict[str, Any]:
    base = _normalize_base(base_url)
    try:
        payload, latency = _request_json(_endpoint(base, '/models'), api_key=api_key, timeout=timeout)
        rows = payload.get('data', []) if isinstance(payload, dict) else []
        ids = sorted(str(row['id']) for row in rows if isinstance(row, dict) and row.get('id'))
        return {'status': 'verified', 'models': ids, 'latency_ms': round(latency, 2)}
    except Exception as exc:
        return {'status': 'unknown', 'models': [], 'error': type(exc).__name__}

def _chat_probe(base: str, model_id: str, payload: dict[str, Any],
                api_key: str | None, timeout: float) -> Probe:
    probe_name = payload.get('_probe_name', 'chat_completion')
    request_payload = {key: value for key, value in payload.items() if key != '_probe_name'}
    body = {'model': model_id, **request_payload}
    try:
        result, latency = _request_json(
            _endpoint(base, '/chat/completions'), method='POST', payload=body,
            api_key=api_key, timeout=timeout,
        )
        choices = result.get('choices') or [] if isinstance(result, dict) else []
        message = (choices[0].get('message') or {}) if choices and isinstance(choices[0], dict) else {}
        valid = False
        if probe_name == 'tool_calling':
            calls = message.get('tool_calls') or []
            valid_calls = []
            if isinstance(calls, list):
                for call in calls:
                    if not isinstance(call, dict):
                        continue
                    function = call.get('function')
                    if not isinstance(function, dict):
                        continue
                    call_id = call.get('id')
                    call_type = call.get('type')
                    function_name = function.get('name')
                    raw_arguments = function.get('arguments')
                    if not (isinstance(call_id, str) and call_id.strip()
                            and call_type == 'function' and function_name == 'mark_ready'
                            and isinstance(raw_arguments, str)):
                        continue
                    try:
                        arguments = json.loads(raw_arguments)
                    except (TypeError, json.JSONDecodeError):
                        continue
                    if isinstance(arguments, dict) and arguments.get('status') == 'ready':
                        valid_calls.append({'id': call_id, 'name': function_name,
                                            'arguments': arguments})
            valid = bool(valid_calls)
            evidence = (f'valid mark_ready tool call received; validated_calls={len(valid_calls)}'
                        if valid else 'no structurally valid mark_ready call with status=ready')
        elif probe_name == 'json_mode':
            raw_content = message.get('content') or ''
            finish_reason = choices[0].get('finish_reason') if choices and isinstance(choices[0], dict) else None
            if not raw_content:
                valid = False
                evidence = f'empty JSON-mode content; finish_reason={finish_reason!r}'
            else:
                try:
                    parsed_content = json.loads(raw_content)
                    valid = isinstance(parsed_content, dict)
                    if valid:
                        evidence = f'valid JSON object received; finish_reason={finish_reason!r}'
                    else:
                        evidence = (f'valid JSON but response is not an object; finish_reason={finish_reason!r}'
                                    f'; content_preview={raw_content[:240]!r}')
                except json.JSONDecodeError as exc:
                    valid = False
                    evidence = (f'invalid JSON response; error={exc.msg}; position={exc.pos}'
                                f'; finish_reason={finish_reason!r}; content_preview={raw_content[:240]!r}')
        else:
            valid = bool(message.get('content') or message.get('tool_calls'))
            evidence = 'completion content/tool call received' if valid else 'empty completion'
        return Probe(probe_name, 'verified' if valid else 'failed',
                     'live_chat_probe', evidence, round(latency, 2))
    except error.HTTPError as exc:
        detail = exc.read(1000).decode('utf-8', 'replace')
        return Probe(probe_name, 'failed', 'live_chat_probe',
                     f'HTTP {exc.code}: {detail[:180]}')
    except Exception as exc:
        return Probe(probe_name, 'failed', 'live_chat_probe',
                     f'{type(exc).__name__}: {str(exc)[:180]}')

def _stream_probe(base: str, model_id: str, api_key: str | None, timeout: float,
                  max_tokens: int) -> Probe:
    payload = {'model': model_id,
               'messages': [{'role': 'user', 'content': 'Reply OK.'}],
               'max_tokens': max_tokens, 'stream': True}
    req = request.Request(
        _endpoint(base, '/chat/completions'), data=json.dumps(payload).encode(),
        headers={**_headers(api_key), 'Accept': 'text/event-stream'}, method='POST',
    )
    started = time.monotonic()
    deadline = started + timeout
    max_stream_bytes = 1_048_576
    max_stream_lines = 256
    total_bytes = 0
    lines_read = 0
    chunks = 0
    saw_content = False
    done = False
    budget_exceeded = False
    observed_fields: set[str] = set()
    pending = bytearray()

    def consume_line(raw_line: bytes) -> None:
        nonlocal lines_read, chunks, saw_content, done, budget_exceeded
        lines_read += 1
        if lines_read > max_stream_lines:
            budget_exceeded = True
            return
        line = raw_line.decode('utf-8', 'replace').strip()
        if not line.startswith('data:'):
            return
        data = line[5:].strip()
        if data == '[DONE]':
            done = True
            return
        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            return
        chunks += 1
        choices = event.get('choices') or [] if isinstance(event, dict) else []
        if not choices or not isinstance(choices[0], dict):
            return
        delta = choices[0].get('delta') or {}
        for field in ('content', 'reasoning_content', 'tool_calls'):
            if delta.get(field):
                observed_fields.add(field)
        saw_content = saw_content or bool(observed_fields)

    try:
        with _open_no_redirect(req, timeout) as response:
            content_type = response.headers.get('Content-Type', '').lower()
            raw_socket = getattr(
                getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None),
                'settimeout', None,
            )
            incremental_reader = getattr(response, 'read1', None)
            while True:
                remaining = deadline - time.monotonic()
                if (remaining <= 0 or lines_read >= max_stream_lines
                        or total_bytes >= max_stream_bytes):
                    budget_exceeded = True
                    break
                if callable(raw_socket):
                    raw_socket(max(0.05, min(timeout, remaining)))
                if callable(incremental_reader):
                    chunk = incremental_reader(min(16384, max_stream_bytes - total_bytes + 1))
                else:
                    # A line-oriented fallback for simple response doubles and
                    # compatible file-like objects without read1().
                    chunk = response.readline(min(65536, max_stream_bytes - total_bytes + 1))
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_stream_bytes:
                    budget_exceeded = True
                    break
                if callable(incremental_reader):
                    pending.extend(chunk)
                    while b'\n' in pending:
                        raw_line, _, remainder = pending.partition(b'\n')
                        pending = bytearray(remainder)
                        consume_line(raw_line)
                        if budget_exceeded or done:
                            break
                else:
                    consume_line(chunk.rstrip(b'\r\n'))
                if budget_exceeded or done:
                    break
            ok = ('text/event-stream' in content_type and chunks > 0
                  and saw_content and done and not budget_exceeded)
            evidence = (f'content_type={content_type}; events={chunks}; lines={lines_read}; '
                        f'bytes={total_bytes}; content={saw_content}; '
                        f'fields={sorted(observed_fields)}; done={done}; '
                        f'budget_exceeded={budget_exceeded}')
            return Probe('streaming', 'verified' if ok else 'failed', 'live_sse_probe',
                         evidence, round((time.monotonic() - started) * 1000, 2))
    except Exception as exc:
        return Probe('streaming', 'failed', 'live_sse_probe',
                     f'{type(exc).__name__}: {str(exc)[:180]}',
                     round((time.monotonic() - started) * 1000, 2))

def run_endpoint_discovery(base_url: str, model_id: str, api_key: str | None = None,
                           timeout: float = 12.0, max_tokens: int = 8,
                           tool_max_tokens: int = 32, include_streaming: bool = True) -> dict[str, Any]:
    if not model_id.strip():
        raise ValueError('model_id is required')
    if not 0.2 <= timeout <= 45:
        raise ValueError('timeout must be between 0.2 and 45 seconds')
    if not 1 <= max_tokens <= 64:
        raise ValueError('max_tokens must be between 1 and 64')
    if not 32 <= tool_max_tokens <= 256:
        raise ValueError('tool_max_tokens must be between 32 and 256')
    base = _normalize_base(base_url)
    probes: dict[str, dict[str, Any]] = {}

    def run(name: str, payload: dict[str, Any]) -> None:
        payload['_probe_name'] = name
        probes[name] = _chat_probe(base, model_id, payload, api_key, timeout).to_dict()

    common = {'messages': [{'role': 'user', 'content': 'Reply with OK.'}],
              'max_tokens': max_tokens, 'stream': False}
    run('chat_completion', common)
    run('temperature_acceptance', {**common, 'temperature': 0.2})
    run('top_p_acceptance', {**common, 'top_p': 0.8})
    run('top_k_acceptance', {**common, 'top_k': 20})

    tool_payload = {
        'messages': [{'role': 'user', 'content':
                      'Call mark_ready with status set to ready. Do not reply with ordinary text.'}],
        'max_tokens': tool_max_tokens,
        'stream': False,
        'tools': [{'type': 'function', 'function': {
            'name': 'mark_ready', 'description': 'Mark readiness',
            'parameters': {'type': 'object',
                           'properties': {'status': {'type': 'string', 'enum': ['ready'],
                                                     'description': 'Readiness status'}},
                           'required': ['status'], 'additionalProperties': False}}}],
        'tool_choice': {'type': 'function', 'function': {'name': 'mark_ready'}},
    }
    run('tool_calling', tool_payload)

    json_payload = {
        **common,
        'response_format': {'type': 'json_object'},
        'messages': [{'role': 'user', 'content': 'Return {"ready":true} as JSON.'}],
    }
    run('json_mode', json_payload)

    if include_streaming:
        probes['streaming'] = _stream_probe(base, model_id, api_key, timeout, max_tokens).to_dict()
    else:
        probes['streaming'] = Probe('streaming', 'not_tested',
                                    'disabled_by_request').to_dict()
    probes['vision'] = Probe('vision', 'not_tested', 'requires_image_fixture').to_dict()
    probes['reasoning'] = Probe('reasoning', 'unknown',
                                'requires_reasoning_contract').to_dict()
    probes['multi_agent_orchestration'] = Probe(
        'multi_agent_orchestration', 'not_applicable', 'cayu_runtime_owned',
        'Must be tested by a CAYU runtime scenario, not a single model endpoint.',
    ).to_dict()
    return {
        'schema_version': 6,
        'model_id': model_id,
        'endpoint': base,
        'generated_at_epoch': time.time(),
        'probes': probes,
        'limitations': [
            'Parameter acceptance does not prove sampling effect.',
            'JSON mode does not prove arbitrary JSON Schema compliance.',
            'Tool calling must be validated from tool_calls, not message content.',
            'Vision requires a controlled image fixture.',
            'Multi-agent orchestration is a CAYU runtime property.',
            'Context window requires progressive boundary testing.',
        ],
    }
