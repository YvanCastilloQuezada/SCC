"""Read-only local model artifact discovery for SCC (GGUF + Hugging Face).

Inspects metadata only; never loads weights, executes models, changes files,
contacts the network, or claims runtime capabilities from metadata.
"""
from __future__ import annotations

import json
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, BinaryIO

@dataclass
class ArtifactResult:
    path: str
    format: str
    status: str
    architecture: dict[str, Any]
    metadata: dict[str, Any]
    warnings: list[str]
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

class GGUFParseError(ValueError):
    pass

GGUF_VALUE_TYPES = {
    0: ('B', 1), 1: ('b', 1), 2: ('H', 2), 3: ('h', 2),
    4: ('I', 4), 5: ('i', 4), 6: ('f', 4), 7: ('?', 1),
    10: ('Q', 8), 11: ('q', 8), 12: ('d', 8),
}

def _read_exact(stream: BinaryIO, size: int) -> bytes:
    if size < 0 or size > (1 << 40):
        raise GGUFParseError('invalid read size')
    data = stream.read(size)
    if len(data) != size:
        raise GGUFParseError('unexpected end of GGUF file')
    return data

def _u32(stream: BinaryIO) -> int:
    return struct.unpack('<I', _read_exact(stream, 4))[0]

def _u64(stream: BinaryIO) -> int:
    return struct.unpack('<Q', _read_exact(stream, 8))[0]

def _gguf_string(stream: BinaryIO, max_bytes: int = 16 * 1024 * 1024) -> str:
    size = _u64(stream)
    if size > max_bytes:
        raise GGUFParseError('GGUF string exceeds limit')
    try:
        return _read_exact(stream, size).decode('utf-8')
    except UnicodeDecodeError as exc:
        raise GGUFParseError('invalid UTF-8 in GGUF string') from exc

def _gguf_value(stream: BinaryIO, value_type: int, depth: int = 0,
                budget: dict[str, int] | None = None) -> Any:
    if depth > 8:
        raise GGUFParseError('GGUF array nesting exceeds limit')
    if budget is None:
        budget = {'items': 0}
    if value_type == 8:
        budget['items'] += 1
        if budget['items'] > 250_000:
            raise GGUFParseError('GGUF total metadata item budget exceeded')
        return _gguf_string(stream, 1 * 1024 * 1024)
    if value_type == 9:
        item_type = _u32(stream)
        count = _u64(stream)
        budget['items'] += count
        if count > 100_000 or budget['items'] > 250_000:
            raise GGUFParseError('GGUF array or total metadata item budget exceeded')
        return [_gguf_value(stream, item_type, depth + 1, budget) for _ in range(count)]
    spec = GGUF_VALUE_TYPES.get(value_type)
    if spec is None:
        raise GGUFParseError(f'unsupported GGUF value type: {value_type}')
    fmt, size = spec
    return struct.unpack('<' + fmt, _read_exact(stream, size))[0]

def read_gguf_metadata(path: str | Path, *, max_file_bytes: int = 1 << 40) -> dict[str, Any]:
    p = Path(path)
    if p.is_symlink():
        raise GGUFParseError('symlink artifacts are not accepted')
    size = p.stat().st_size
    if size > max_file_bytes:
        raise GGUFParseError('GGUF file exceeds configured size limit')
    with p.open('rb') as stream:
        if _read_exact(stream, 4) != b'GGUF':
            raise GGUFParseError('invalid GGUF magic')
        version = _u32(stream)
        if version not in {2, 3}:
            raise GGUFParseError(f'unsupported GGUF version: {version}')
        tensor_count, kv_count = _u64(stream), _u64(stream)
        if kv_count > 1_000_000:
            raise GGUFParseError('GGUF metadata entry count exceeds limit')
        if kv_count > 100_000:
            raise GGUFParseError('GGUF metadata entry count exceeds aggregate budget')
        metadata: dict[str, Any] = {}
        budget = {'items': 0}
        metadata_start = stream.tell()
        for _ in range(kv_count):
            if stream.tell() - metadata_start > 64 * 1024 * 1024:
                raise GGUFParseError('GGUF aggregate metadata byte budget exceeded')
            key = _gguf_string(stream, 1 * 1024 * 1024)
            value_type = _u32(stream)
            metadata[key] = _gguf_value(stream, value_type, budget=budget)
            if stream.tell() - metadata_start > 64 * 1024 * 1024:
                raise GGUFParseError('GGUF aggregate metadata byte budget exceeded')
    metadata['_gguf_version'] = version
    metadata['_gguf_tensor_count'] = tensor_count
    return metadata

def _architecture(metadata: dict[str, Any]) -> dict[str, Any]:
    # Keep one architecture interpretation contract in V3, as in the recovered source.
    from scc_core.model_registry_probe_v3 import discover_architecture
    return discover_architecture(metadata)

def inspect_gguf(path: str | Path, max_file_bytes: int = 1 << 40) -> ArtifactResult:
    raw_path = Path(path).expanduser()
    if raw_path.is_symlink(): raise ValueError('GGUF path must not be a symlink')
    p = raw_path.resolve(strict=True)
    if not p.is_file(): raise ValueError('GGUF path must be a regular file')
    size = p.stat().st_size
    if size > max_file_bytes: raise ValueError(f'file exceeds configured size limit: {size}')
    try:
        metadata = read_gguf_metadata(p)
        arch = _architecture(metadata)
        warnings = [] if arch.get('architecture_type') != 'unknown' else ['Architecture not established by recognized metadata keys.']
        return ArtifactResult(str(p), 'gguf', 'metadata_read', arch, metadata, warnings)
    except (OSError, UnicodeError, GGUFParseError, ValueError) as exc:
        return ArtifactResult(str(p), 'gguf', 'metadata_error', {}, {}, [f'{type(exc).__name__}: {str(exc)[:240]}'])

def inspect_hf_directory(path: str | Path) -> ArtifactResult:
    raw_path = Path(path).expanduser()
    if raw_path.is_symlink():
        raise ValueError('Hugging Face artifact path must not be a symlink')
    p = raw_path.resolve(strict=True)
    if not p.is_dir(): raise ValueError('Hugging Face artifact path must be a directory')
    config_path = p / 'config.json'
    warnings: list[str] = []
    if not config_path.is_file():
        return ArtifactResult(str(p), 'huggingface', 'config_missing', {}, {},
                              ['config.json not found; no architecture inference performed.'])
    if config_path.is_symlink() or config_path.stat().st_size > 16 * 1024 * 1024:
        return ArtifactResult(str(p), 'huggingface', 'config_rejected', {}, {},
                              ['config.json is a symlink or exceeds the size limit.'])
    try:
        data = json.loads(config_path.read_text(encoding='utf-8'))
        if not isinstance(data, dict): raise ValueError('config.json root must be an object')
        metadata = dict(data)
        arch = _architecture(metadata)
        if arch.get('architecture_type') == 'unknown':
            warnings.append('Architecture not established by recognized config fields.')
        for index_name in ('model.safetensors.index.json', 'pytorch_model.bin.index.json'):
            index_path = p / index_name
            if index_path.is_file() and not index_path.is_symlink():
                try:
                    if index_path.stat().st_size > 16 * 1024 * 1024:
                        warnings.append(f'Optional index {index_name} exceeds the 16 MiB read limit.')
                        break
                    index_data = json.loads(index_path.read_text(encoding='utf-8'))
                    weight_map = index_data.get('weight_map', {}) if isinstance(index_data, dict) else {}
                    if isinstance(weight_map, dict): metadata['_weight_shard_count'] = len(set(weight_map.values()))
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    warnings.append(f'Could not parse optional index: {type(exc).__name__}: {str(exc)[:240]}')
                break
        return ArtifactResult(str(p), 'huggingface', 'metadata_read', arch, metadata, warnings)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        return ArtifactResult(str(p), 'huggingface', 'metadata_error', {}, {},
                              [f'{type(exc).__name__}: {str(exc)[:240]}'])

def discover_local_artifacts(roots: list[str | Path], *, max_files: int = 10000,
                             max_gguf_bytes: int = 1 << 40) -> list[ArtifactResult]:
    if max_files < 1: raise ValueError('max_files must be positive')
    found: list[ArtifactResult] = []
    seen: set[Path] = set()
    inspected = 0
    for raw_root in roots:
        input_root = Path(raw_root).expanduser()
        if input_root.is_symlink():
            raise ValueError('artifact discovery root must not be a symlink')
        root = input_root.resolve(strict=True)
        candidates = [root] if root.is_file() else root.rglob('*')
        for candidate in candidates:
            inspected += 1
            if inspected > max_files: return found
            if candidate.is_symlink(): continue
            if candidate.is_file() and candidate.suffix.lower() == '.gguf':
                resolved = candidate.resolve(strict=True)
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(inspect_gguf(resolved, max_file_bytes=max_gguf_bytes))
            elif candidate.is_dir() and (candidate / 'config.json').is_file():
                resolved = candidate.resolve(strict=True)
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(inspect_hf_directory(resolved))
    return found
