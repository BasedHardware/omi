"""Record what the Python gateway answers for the gateway parity cases.

Run from `backend/`, inside the Firestore emulator:

    ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.go_port_vectors.gateway_http.record_python

This is the lane's own thin recorder, not the parity harness: it does not write `then` into
the corpus. It drives the real `llm_gateway.main:app` in process for each case, with the
real OpenAI-compatible provider class pointed at a scripted loopback stub, and writes what
it observed to `recorded/python_recorded.json`. A Go test replays the same cases against the
Go unit and compares (`backend-go/cmd/gatewayd/oracle_test.go`).

It refuses to run with cloud credentials in the environment or against a store that is not
a loopback emulator. Every id, token and secret is synthetic.
"""

from __future__ import annotations

import base64
from contextlib import nullcontext
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

for _name, _value in os.environ.items():
    # The emulator wrapper sets GCLOUD_PROJECT to its demo project; nothing else is allowed.
    if _name == 'GCLOUD_PROJECT' and _value.startswith('demo-'):
        continue
    if any(marker in _name.upper() for marker in ('GOOGLE_APPLICATION', 'CLOUDSDK', 'GCLOUD')):
        sys.exit(f'refusing to run with {_name} set: this recorder uses the emulator only')
_EMULATOR = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
if urlsplit('http://' + _EMULATOR).hostname not in {'127.0.0.1', 'localhost', '::1'}:
    sys.exit('FIRESTORE_EMULATOR_HOST must be a loopback emulator')

SECRET = 'synthetic-idempotency-secret-0123456789abcdef'
os.environ.update(
    {
        'OMI_LLM_GATEWAY_SERVICE_TOKEN': 'test-gateway-service-token',
        'LLM_GATEWAY_ALLOWED_CALLERS': 'backend',
        'LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT': 'local',
        'LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET': SECRET,
        'LLM_GATEWAY_ACCOUNTING_ENABLED': 'true',
        'OPENAI_API_KEY': 'test-provider-key',
    }
)
for _key in ('OPENROUTER_API_KEY', 'ANTHROPIC_API_KEY', 'PERPLEXITY_API_KEY', 'LLM_GATEWAY_IDEMPOTENCY_ENABLED'):
    os.environ.pop(_key, None)

from fastapi.testclient import TestClient  # noqa: E402
from google.auth.credentials import AnonymousCredentials  # noqa: E402
from google.cloud import firestore  # noqa: E402

from database import _client as firestore_clients, llm_gateway_accounting  # noqa: E402
from llm_gateway.gateway import idempotency_store  # noqa: E402
from llm_gateway.gateway.accounting_sink import drain_accounting_persistence_tasks  # noqa: E402
from llm_gateway.gateway.executor import ProviderRegistry  # noqa: E402
from llm_gateway.gateway.providers import OpenAICompatibleChatCompletionProvider  # noqa: E402
from llm_gateway.main import app  # noqa: E402
from llm_gateway.routers import dependencies  # noqa: E402

REPO = Path(__file__).resolve().parents[4]
CORPUS = REPO / 'backend-go/parity/corpus/gateway'
OUT = Path(__file__).resolve().parent / 'recorded/python_recorded.json'
HEADERS = ('x-omi-idempotency-key', 'cache-control', 'retry-after', 'www-authenticate', 'x-omi-request-id')
ATTEMPT_FIELDS = (
    'retry_ordinal',
    'outcome',
    'error_class',
    'usage_status',
    'api_surface',
    'payer',
    'user_uid',
    'feature',
    'provider',
    'total_tokens',
    'cost_attribution_status',
    'request_id',
)


class Stub:
    """A scripted OpenAI-compatible provider on loopback that records every call."""

    def __init__(self) -> None:
        self.script: list[dict[str, Any]] = []
        self.calls: list[dict[str, str]] = []
        self.lock = Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                self.rfile.read(int(self.headers.get('content-length', '0')))
                with stub.lock:
                    stub.calls.append({'path': self.path, 'authorization': self.headers.get('authorization', '')})
                    respond = stub.script.pop(0) if stub.script else {'status': 599, 'json': {}}
                body = json.dumps(respond.get('json', {}), separators=(',', ':')).encode()
                self.send_response(respond['status'])
                for name, value in respond.get('headers', {}).items():
                    self.send_header(name, value)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: Any) -> None:
                return

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        Thread(target=self.server.serve_forever, daemon=True).start()


def decode(value: dict[str, Any]) -> Any:
    """One Firestore REST Value as the Python client's type."""
    (kind, raw), *_ = value.items()
    if kind == 'timestampValue':
        return datetime.fromisoformat(raw.replace('Z', '+00:00'))
    if kind == 'bytesValue':
        return base64.b64decode(raw)
    if kind == 'integerValue':
        return int(raw)
    if kind == 'mapValue':
        return {name: decode(item) for name, item in raw.get('fields', {}).items()}
    return raw


def record(case: dict[str, Any], index: int, stub: Stub) -> dict[str, Any]:
    client = firestore.Client(project=f'demo-gp11-rec-{os.getpid()}-{index}', credentials=AnonymousCredentials())
    os.environ[idempotency_store.DATA_PLANE_ENV] = client.project
    firestore_clients.get_pinned_data_plane_firestore_client = lambda project: client  # type: ignore[assignment]
    llm_gateway_accounting.get_data_plane_firestore_client = lambda: client  # type: ignore[assignment]
    llm_gateway_accounting.get_firestore_client = lambda: client  # type: ignore[assignment]
    clock = datetime.fromisoformat(case['given']['clock'].replace('Z', '+00:00'))

    class Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return clock

    idempotency_store.datetime = Frozen  # type: ignore[attr-defined]
    for path, document in case['given']['firestore'].items():
        client.document(path).set({name: decode(item) for name, item in document['fields'].items()})
    stub.script = [dict(row['respond']) for row in case['given']['providers']]
    stub.calls = []
    when = case['when']
    content = (
        when['body_text'].encode()
        if 'body_text' in when
        else json.dumps(when['json']).encode() if 'json' in when else None
    )
    fault = nullcontext()
    if case['given']['faults']:
        if case['given']['faults'] != [{'kind': 'panic', 'target': 'handler'}]:
            raise ValueError('unsupported gateway fault')
        route = next(r for r in app.routes if r.path == when['path'] and when['method'] in r.methods)
        fault = patch.object(route.dependant, 'call', side_effect=RuntimeError('injected handler fault'))
    with TestClient(app, raise_server_exceptions=False) as http, fault as injected:
        response = http.request(
            when['method'], when['path'], headers=[tuple(pair) for pair in when['headers']], content=content
        )
        if injected is not None:
            injected.assert_called_once()
        if case['id'] == 'gateway-keyed-first-post-commits-result-and-attempt':
            replay = http.request(
                when['method'], when['path'], headers=[tuple(pair) for pair in when['headers']], content=content
            )
            if (
                response.status_code != 200
                or replay.status_code != 200
                or replay.content != response.content
                or len(stub.calls) != 1
            ):
                raise AssertionError('duplicate key must replay the same success with one provider call')
            print(f'duplicate-key provider_calls={len(stub.calls)}')
        assert http.portal is not None
        http.portal.call(drain_accounting_persistence_tasks)
    attempts = sorted(
        (doc.to_dict() or {} for doc in client.collection('llm_gateway_attempts').stream()),
        key=lambda data: (data.get('retry_ordinal', 0), data.get('provider', '')),
    )
    uid = dict(tuple(pair) for pair in when['headers']).get('x-omi-user-uid', '')
    claims: list[dict[str, Any]] = []
    results = 0
    if uid and '/' not in uid:
        user = client.collection('users').document(uid)
        claims = [
            {'state': (doc.to_dict() or {}).get('state')} for doc in user.collection(idempotency_store.CLAIMS).stream()
        ]
        results = len(list(user.collection(idempotency_store.RESULTS).stream()))
    out = {
        'status': response.status_code,
        'headers': {name: response.headers[name] for name in HEADERS if name in response.headers},
        'body': response.text,
        'provider_calls': [call['path'] for call in stub.calls],
        'provider_authorization': sorted({call['authorization'] for call in stub.calls}),
        'attempts': [{name: data.get(name) for name in ATTEMPT_FIELDS} for data in attempts],
        'user_days': len(list(client.collection('llm_gateway_user_days').stream())),
        'claims': claims,
        'results': results,
    }
    client.close()
    return out


def source_digest(rel: str) -> str:
    """Match tools/parity.sourceDigest, including the case inputs in the freshness check."""
    root = REPO / rel
    if root.is_file():
        return hashlib.sha256(root.read_bytes()).hexdigest()
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc' or path.name == '.DS_Store':
            continue
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        digest.update(f'{path.relative_to(REPO)}\0{sha}\n'.encode())
    return digest.hexdigest()


def main() -> None:
    stub = Stub()
    provider = OpenAICompatibleChatCompletionProvider(base_url=stub.url + '/v1')
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry(
        {'openai': provider, 'openrouter': provider}
    )
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    recorded: dict[str, Any] = {}
    unit = json.loads((REPO / 'backend-go/parity/units.json').read_text())['units']['gateway']
    sources = {rel: source_digest(rel) for rel in [*unit['python_sources'], 'backend-go/parity/corpus/gateway']}
    for index, path in enumerate(sorted(CORPUS.glob('*.json'))):
        case = json.loads(path.read_text())
        if case['id'] != path.stem:
            raise ValueError('case id does not match file name')
        recorded[case['id']] = record(case, index, stub)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({'python_commit': commit, 'sources': sources, 'cases': recorded}, indent=1, sort_keys=True) + '\n'
    )
    print(f'recorded {len(recorded)} cases, skipped 0 -> {OUT.relative_to(REPO)}')


if __name__ == '__main__':
    main()
