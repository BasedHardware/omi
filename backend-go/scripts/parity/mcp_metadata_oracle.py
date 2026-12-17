"""Record Python's MCP OAuth discovery responses as the Go `mcp-metadata` unit's golden.

Runs the real ``routers.mcp_sse`` handlers in-process for host ``api.omi.me`` (both
URL env vars unset, so Python's production defaults apply), sends the load
balancer's forwarded host and scheme headers, and counts every Firestore read
call. Writes ``internal/api/mcpoauth/testdata/metadata_golden.json``.

    cd backend-go && ../backend/.venv/bin/python -I scripts/parity/mcp_metadata_oracle.py
    cd backend-go && ../backend/.venv/bin/python -I scripts/parity/mcp_metadata_oracle.py --prod

``--prod`` sets both URL env vars to the values production serves (read from the public
documents on api.omi.me, 2026-12-15T06:09Z) and writes ``metadata_golden_prod.json``.
"""

import json
import os
import sys
from pathlib import Path

go = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(go.parent / 'backend'))
PROD = {'MCP_AUTHORIZATION_SERVER_URL': 'https://api.omi.me', 'MCP_RESOURCE_URL': 'https://api.omi.me/v1/mcp/sse'}
prod = sys.argv[1:] == ['--prod']
for name in PROD:
    os.environ.pop(name, None)
if prod:
    os.environ.update(PROD)
# Any real Firestore call fails fast instead of reaching a project.
os.environ.update(
    FIRESTORE_EMULATOR_HOST='127.0.0.1:1',
    GOOGLE_CLOUD_PROJECT='demo-oracle',
    ENCRYPTION_SECRET='oracle-placeholder-not-a-secret-32b',  # import-time check only
)

from google.cloud.firestore_v1 import client, collection, document, query  # noqa: E402

reads = []


def counted(cls, method):
    original = getattr(cls, method)

    def wrapper(self, *args, **kwargs):
        reads.append(f'{cls.__name__}.{method}')
        return original(self, *args, **kwargs)

    setattr(cls, method, wrapper)


for cls, method in [
    (document.DocumentReference, 'get'),
    (collection.CollectionReference, 'get'),
    (collection.CollectionReference, 'stream'),
    (collection.CollectionReference, 'list_documents'),
    (query.Query, 'get'),
    (query.Query, 'stream'),
    (client.Client, 'get_all'),
    (client.Client, 'collections'),
]:
    counted(cls, method)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import routers.mcp_sse as mcp_sse  # noqa: E402

app = FastAPI()
app.include_router(mcp_sse.router)
http = TestClient(app, base_url='http://internal-backend:8080')
paths = [
    '/.well-known/oauth-protected-resource',
    '/.well-known/oauth-protected-resource/v1/mcp',
    '/.well-known/oauth-protected-resource/v1/mcp/sse',
    '/.well-known/oauth-authorization-server',
]
headers = {'Host': 'api.omi.me', 'X-Forwarded-Host': 'api.omi.me', 'X-Forwarded-Proto': 'https'}
cases = []
for path in paths:
    for method in ('GET', 'HEAD'):
        before = len(reads)
        reply = http.request(method, path, headers=headers)
        cases.append({
            'method': method,
            'path': path,
            'status': reply.status_code,
            'content_type': reply.headers.get('content-type'),
            'content_length': reply.headers.get('content-length'),
            'body': reply.content.decode(),
            'firestore_reads': len(reads) - before,
        })
out = go / ('internal/api/mcpoauth/testdata/metadata_golden' + ('_prod' if prod else '') + '.json')
record = {'source': 'backend/routers/mcp_sse.py', 'host': 'api.omi.me', 'env': PROD if prod else {}, 'cases': cases}
out.write_text(json.dumps(record, indent=1) + '\n')
print(f'{len(cases)} cases, {len(reads)} Firestore read calls -> {out.relative_to(go)}')
