# D4 Batch 1 wire parity, 2026-12-12

**Fixture replay only.** The Go listener matched 135/155 cases before the
authorization fix and 153/155 after it. All 44 eligible routes ran. The
number of routes with every case matching rose from 27 to 42. The two
remaining differences identify the runtime. This is not live Python parity.

## Reproduce

Run from `backend-go` with the repository's emulator tools and cached Go modules.

```sh
source ~/.local/omi-env.sh
scripts/parity/run.sh /tmp/parity-1.json
```

The script starts private Firestore and Redis instances, seeds the demo
project and release caches, and starts read-only apid and a loopback Python
fixture server. It passes the four-unit manifest to `apiddiff --require-coverage`.
The JSON report retains the raw differences. Exit 1 is expected while the
runtime fields differ. No route is enabled for production.

Python 3.11 was unavailable locally. In a Python 3.12 diagnostic venv,
`uv pip install --offline -r requirements.txt` could not obtain PyOgg commit
`6871a4f234e8a3a346c4874a12509bfa02c4c63a`. Importing `backend/main.py`
stopped at line 31 with `ModuleNotFoundError: firebase_admin`. The localhost
restriction precluded fetching the missing dependencies. The CLI has no
native recording reader. Only Go read the live stores during replay.

## Evidence and limits

- Updates use Python release and policy vectors under
  `internal/api/updates/rules/testdata`, including malformed releases and
  missing installers. Preview and manifest errors come from `routers/updates.py`.
- Edge uses the recorded GET validation vectors. The recorder drops
  constraint context, so the seed restores it from Python constraints.
  All 29 complete error bodies were cross-checked with the isolated
  FastAPI generator using FastAPI 0.141.1 and Pydantic 2.13.4, outside the
  pinned application. Other edge responses follow the corresponding routers
  and `database/trends.py`. Feed coverage includes validation and auth
  errors only. The successful feed contains a changing server timestamp.
- Catalog static lists come from the Python AST. The remaining expectations
  are source-derived examples from `routers/apps.py`, `utils/apps.py` and
  `utils/other/endpoints.py`. Fixtures cover empty, single and multiple
  enabled IDs, a deleting creator, malformed app, private app with tester
  and ordinary viewers, and deletion refusal. Private app access returns
  404 or 403. No 402 contract was found in these four read units. The
  corpus does not cover every data state for every route.
- Desktop follows `routers/desktop_core.py` and the retired VM contract.
  [Decision D-5](../desktop/DESIGN.md#implicit-state) requires Go to report
  `go` where Python reports `python`. Both differences remain unfiltered.
- Comparison checks status, media type, Cache-Control, JSON values and
  types, array order, and non-JSON bytes. It ignores JSON object order,
  equivalent float spellings and media type parameters.
- The pre-fix run used the merged server with the new Cache-Control check.
  Eighteen 401 cases returned `Invalid authorization token` for absent
  credentials. Go now returns `Authorization header not found` as specified
  in `_resolve_current_user_uid`. Malformed tokens retain their original error.

## Route results

Counts are matches / cases. A route passes only if all its cases match.
The six POSTs are reported by the CLI as unsupported and excluded from totals.

| Unit | Method and path | Before | After |
| --- | --- | ---: | ---: |
| appscatalog | `GET /v1/app-capabilities` | 1/1 | 1/1 |
| appscatalog | `GET /v1/app-categories` | 1/1 | 1/1 |
| appscatalog | `GET /v1/app/payment-plans` | 1/1 | 1/1 |
| appscatalog | `GET /v1/app/plans` | 1/2 | 2/2 |
| appscatalog | `GET /v1/app/proactive-notification-scopes` | 1/1 | 1/1 |
| appscatalog | `GET /v1/approved-apps` | 1/1 | 1/1 |
| appscatalog | `GET /v1/apps` | 1/2 | 2/2 |
| appscatalog | `GET /v1/apps/enabled` | 4/5 | 5/5 |
| appscatalog | `GET /v1/apps/popular` | 1/2 | 2/2 |
| appscatalog | `GET /v1/apps/tester/check` | 3/4 | 4/4 |
| appscatalog | `GET /v1/apps/{app_id}` | 5/9 | 9/9 |
| appscatalog | `GET /v1/apps/{app_id}/reviews` | 4/4 | 4/4 |
| appscatalog | `GET /v2/apps` | 1/1 | 1/1 |
| appscatalog | `GET /v2/apps/capability/{capability_id}/grouped` | 1/1 | 1/1 |
| appscatalog | `GET /v2/apps/search` | 1/2 | 2/2 |
| desktop | `GET /.well-known/apple-developer-domain-association.txt` | 1/1 | 1/1 |
| desktop | `GET /health` | 0/1 | 0/1 |
| desktop | `GET /ready` | 1/1 | 1/1 |
| desktop | `GET /v2/agent/status` | 1/1 | 1/1 |
| desktop | `GET /{$}` | 0/1 | 0/1 |
| desktop | `POST /v2/agent/provision` | unsupported_method | unsupported_method |
| desktop | `POST /v2/agent/vm/stop-self` | unsupported_method | unsupported_method |
| edge | `GET /metrics` | 1/1 | 1/1 |
| edge | `GET /v1/flags` | 5/6 | 6/6 |
| edge | `GET /v1/frame-requests/temporary/{request_id}/image` | 3/4 | 4/4 |
| edge | `GET /v1/health` | 1/1 | 1/1 |
| edge | `GET /v1/jit/knowledge-ledger/mirror-snapshot` | 3/4 | 4/4 |
| edge | `GET /v1/jit/knowledge-ledger/prompt-snapshot` | 1/2 | 2/2 |
| edge | `GET /v1/jit/rollout-decision` | 1/2 | 2/2 |
| edge | `GET /v1/jit/trigger-snapshot` | 1/2 | 2/2 |
| edge | `GET /v1/proactivity/feed` | 6/7 | 7/7 |
| edge | `GET /v1/static-map` | 15/16 | 16/16 |
| edge | `GET /v1/trends` | 1/1 | 1/1 |
| edge | `HEAD /v1/health` | 1/1 | 1/1 |
| edge | `POST /v1/jit/proactivity/reservations` | unsupported_method | unsupported_method |
| edge | `POST /v1/jit/trigger-feedback` | unsupported_method | unsupported_method |
| edge | `POST /v1/proactivity/items/{item_id}/outcomes` | unsupported_method | unsupported_method |
| edge | `POST /v3/memories/{memory_id}/use` | unsupported_method | unsupported_method |
| updates | `GET /v2/desktop/appcast.xml` | 4/4 | 4/4 |
| updates | `GET /v2/desktop/download/beta` | 2/2 | 2/2 |
| updates | `GET /v2/desktop/download/latest` | 6/6 | 6/6 |
| updates | `GET /v2/desktop/download/windows` | 2/2 | 2/2 |
| updates | `GET /v2/desktop/previews/{slug}` | 1/1 | 1/1 |
| updates | `GET /v2/desktop/previews/{slug}/{source_sha}` | 1/1 | 1/1 |
| updates | `GET /v2/desktop/releases/{release_id}` | 1/1 | 1/1 |
| updates | `GET /v2/desktop/update-feed/windows` | 2/2 | 2/2 |
| updates | `GET /v2/desktop/update-policy` | 1/1 | 1/1 |
| updates | `GET /v2/firmware/latest` | 25/25 | 25/25 |
| updates | `GET /v2/firmware/stable` | 10/10 | 10/10 |
| updates | `GET /v2/firmware/version` | 11/11 | 11/11 |

## python_bug

**App detail with no private field** (isolated helper, outside the 155 cases).
Using the repository's `edge/rules/testdata/lift.py` to load
`models/app.py:has_mcp_integration` and `utils/apps.py:_app_is_available`,
calling `_app_is_available({"id": "malformed", "approved": True}, "empty")`
raised `KeyError: 'private'` at the direct subscript in the return statement.
This happens before the route validates the app. No HTTP status was inferred
from the exception. Go retains its malformed-record handling. The replay's
malformed document has explicit `private=false` and lacks required display fields.

The runtime marker is intentional. The six firmware 500 responses match explicit
HTTP exceptions in `routers/firmware.py` for incomplete release assets.
