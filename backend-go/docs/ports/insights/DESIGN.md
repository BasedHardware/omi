# Insights direct port

Foundation `3e2cf08ed29f5694326cc3c4c719fe76c226b5f9`. Audited against Python on `origin/main` at `a4d6bca7aa414e2e053e3770e411cfd0c07fb91c`.

For D4, the four GET routes below read user data. Gate the two POST routes, PATCH and both DELETE routes as writes. The canonical GET also consumes the per-user rate limit.

| Go route | Python route | Store contract |
| --- | --- | --- |
| POST /v1/advice | `backend/routers/advice.py:93-116` | Generate an ID and write a new item with explicit defaults. `backend/database/advice.py:29-47` |
| GET /v1/advice | `backend/routers/advice.py:119-136` | Descending creation order, category and dismissal filters, offset before validation. Drop malformed rows. Use the document ID only if the stored ID is absent (`backend/database/read_boundary.py:115`). `backend/database/advice.py:50-66` |
| PATCH /v1/advice/{advice_id} | `backend/routers/advice.py:139-166` | Update only supplied booleans and the timestamp. Missing or malformed result returns 404. `backend/database/advice.py:69-88` |
| DELETE /v1/advice/{advice_id} | `backend/routers/advice.py:169-184` | Delete an existing owner-scoped document. Missing returns 404. `backend/database/advice.py:91-96` |
| POST /v1/advice/mark-all-read | `backend/routers/advice.py:187-196` | Mark all explicitly unread records, including dismissed items. `backend/database/advice.py:99-115` |
| GET /v1/wrapped/{year} | `backend/routers/wrapped.py:52-89` | Read the 2025 status document and use a fixed public error message. `backend/database/wrapped.py:57-83` |
| GET /v1/knowledge-graph | `backend/routers/knowledge_graph.py:167-225` | Prefer the canonical page. The bounded fallback merges stored legacy rows with fenced assertions and suppresses superseded citations. `backend/database/knowledge_graph.py:536-579,668-850` |
| GET /v1/knowledge-graph/canonical | `backend/routers/knowledge_graph.py:228-272` | Page the stored atlas at one revision and derive records from existing assertions. Preserve signed cursor and rate-limit contracts. `backend/utils/memory/canonical_graph.py:155-566` |
| DELETE /v1/knowledge-graph | `backend/routers/knowledge_graph.py:347-351` | Require confirmed absence of the canonical head and graph assertions before deleting legacy rows. `backend/routers/knowledge_graph.py:65-109`, `backend/database/knowledge_graph.py:853-871` |

## Python generation

| Route | Python source | Reason |
| --- | --- | --- |
| POST /v1/wrapped/{year}/generate | `backend/routers/wrapped.py:41-49,92-148` | Compute admission and background annual recap generation |
| POST /v1/knowledge-graph/rebuild | `backend/routers/knowledge_graph.py:44-52,275-304` | Compute admission, memory read, and background LLM rebuild |
| POST /v1/knowledge-graph/extract | `backend/routers/knowledge_graph.py:307-344` | Managed LLM extraction, with optional stored graph context |

There is no standalone feedback route in these three routers. Read and dismissal feedback is carried by advice PATCH.

## Boundaries

`insights` owns the route policies, typed inputs, response fields, and public error envelopes. `insightstore` uses the authenticated UID and an `apix.Call` in `docstore.ReadTenant` or `docstore.Fenced`. It owns transaction sequencing and decoding of stored records. Giving HTTP handlers a document API would couple wire validation to tenant paths and transaction retries.

Firestore already holds all state. The graph read uses a single consistent snapshot for the head, items, assertions, and citations. The delete checks authority inside each bounded write transaction. Retries reread the current marker and graph authority. Advice bulk updates count committed rows only. No job, new collection, cache, or provider is involved.

This package declares routes only. Registration and canonical cursor configuration belong to the host binary.

## Implicit state

Advice pagination applies filters and offsets before validating stored rows. Absent advice flags default to false in responses, but the Firestore filters match explicit false values. Wrapped has no stored row before its first generation. A canonical head, or the presence of any graph assertion, prevents legacy deletion. A canonical cursor carries account generation, commit identity, sequence, tenant, and expiry.

## Crash and race table

| Event | Result |
| --- | --- |
| Deletion marker changes after HTTP admission | The store checks the marker inside every transaction. |
| A competing request deletes or patches advice | The transaction retries before returning the response. An update cannot recreate a missing row. |
| A batch operation stops after commit | The next call scans remaining rows. Writes and the reported count are scoped to that call. |
| Canonical state appears during legacy deletion | The next transaction refuses the operation. Canonical records are outside the delete paths. |
| Canonical revision changes during a page | The response uses one snapshot. Its continuation is checked against the next request's revision. |

## Read-only admission and cost

Advice and canonical graph scans have a 5,000-row budget. Advice fails with 503 when the requested page cannot be determined. The graph uses the last physical row as a continuation boundary and probes for one more row. Catalog-only items without graph readiness skip assertion reads.
