"""Shared helpers for the gateway-policy vector generators. No network, no credentials."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[4] / 'backend'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from llm_gateway.gateway.config_loader import GatewayConfig, load_gateway_config  # noqa: E402
from llm_gateway.gateway.errors import GatewayError  # noqa: E402
from llm_gateway.gateway.schemas import FailureClass, RouteArtifact  # noqa: E402

SCHEMA = 'gateway-policy-vectors/v1'
VECTOR_DIR = BACKEND.parent / 'backend-go' / 'internal' / 'gatewaypolicy' / 'testdata' / 'vectors'
FAILURE_CLASSES = [item.value for item in FailureClass]


def load_config() -> GatewayConfig:
    return load_gateway_config(prod_mode=True)


def rejection(error: GatewayError) -> dict[str, Any]:
    """The four fields of a gateway error that a caller can observe."""
    return {
        'code': error.code.value,
        'failure_class': error.failure_class.value if error.failure_class is not None else '',
        'param': error.param or '',
        'message': error.message,
    }


def synthetic_route(base: RouteArtifact, route_id: str, **changes: Any) -> RouteArtifact:
    """A schema-valid variant of a real route. Nested keys use ``a__b`` paths."""
    payload = base.model_dump(mode='json', exclude={'content_digest', 'artifact_digest'})
    payload['route_artifact_id'] = route_id
    for path, value in changes.items():
        target = payload
        keys = path.split('__')
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = value
    return RouteArtifact.model_validate(payload)


def compress(value: Any) -> Any:
    """Replace a long string that is one short unit repeated with ``{"$repeat": [unit, count]}``.

    Limits (96,000-character states, 4,096-character prefixes) need long inputs; the Go
    test expands the marker before use. No real request carries a ``$repeat`` key.
    """
    if isinstance(value, str) and len(value) > 200:
        for size in range(1, 65):
            if len(value) % size == 0 and value == value[:size] * (len(value) // size):
                return {'$repeat': [value[:size], len(value) // size]}
        return value
    if isinstance(value, dict):
        return {key: compress(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [compress(item) for item in value]
    return value


def _line(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def render_document(document: dict[str, Any]) -> str:
    """Canonical text: sorted keys, one list item or table entry per line."""
    lines = ['{']
    keys = sorted(document)
    for index, key in enumerate(keys):
        value = document[key]
        comma = ',' if index < len(keys) - 1 else ''
        if isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f' {_line(key)}:[')
            lines.extend(
                f'  {_line(item)}{"," if position < len(value) - 1 else ""}' for position, item in enumerate(value)
            )
            lines.append(f' ]{comma}')
        elif isinstance(value, dict) and value and all(isinstance(item, dict) for item in value.values()):
            names = sorted(value)
            lines.append(f' {_line(key)}:{{')
            lines.extend(
                f'  {_line(name)}:{_line(value[name])}{"," if position < len(names) - 1 else ""}'
                for position, name in enumerate(names)
            )
            lines.append(f' }}{comma}')
        else:
            lines.append(f' {_line(key)}:{_line(value)}{comma}')
    lines.append('}')
    return '\n'.join(lines) + '\n'


def render(rule: str, python: list[str], vectors: list[dict[str, Any]], **extra: Any) -> str:
    document = {'schema': SCHEMA, 'rule': rule, 'python': sorted(python), **extra, 'vectors': compress(vectors)}
    return render_document(document)
