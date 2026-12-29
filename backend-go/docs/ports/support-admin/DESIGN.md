DESIGN: Port the 19 admin, support and diagnostics routes of the public API behind one fail-closed operator-auth contract with an audit record written before any access. Leave the 16 routes of the IAM-only support service on Python.

Rev 2 (2026-12-11), after independent review of `e957a67d8389`:
- B1: `TargetState` (deletion marker, legal hold) and `support_actions` use the pinned data-plane client. Only `users/{uid}/...` reads follow the target's directory plane (C6, P6, `requests/account-deletion-custody.md` §1–2).
- B2: `args_digest` is omitted for this unit, and so is the `email_sha256` of `support_audit_log`. No email, uid or other identifier is hashed without a secret (C4, C7, P4).
- B3: routes whose target comes from a stored record resolve the owner first and run the `TargetState` fence before returning or decrypting anything (C6a, rows 5, 6, 10, 11).
- N1: the key comparison does not reveal the key's length (C2).
- N2: row 12 keeps Python's uid pattern (C6).
- N3: what `ActorVerified` covers, and what the assertion check verifies (C3).

Python reference: `a09850cd62db753029556299a53e7c46a9582b2a` (`origin/main`). Integration base: `08132ca50cdc4c366d2d6e3e55a9dea72c2f53aa`. Production configuration, traffic and data were not read. Paths below are under `backend/` unless they start with `internal/` or `cmd/`, which are under `backend-go/`.

Unit `support-admin`. Packages: `internal/api/supportadmin`, `internal/adapters/supportadminstore`. Slice 1 has a staged Go draft. See [WIRING.md](WIRING.md) for registration and dependencies.


## Python behaviour being replaced

### Where the routers serve

| Router | Routes | Process | Mount |
| --- | ---: | --- | --- |
| `routers/support.py` | 2 | public API (`main.py`, role `api`) | `app_roles.py:229` |
| `routers/feedback_admin.py` | 5 | public API | `app_roles.py:232` |
| `routers/device_diagnostics.py` | 4 | public API | `app_roles.py:235` |
| `routers/fair_use_admin.py` | 8 | public API | `app_roles.py:285` |
| `routers/support_ops.py` | 16 | `omi-support-api`, its own Cloud Run service, IAM-only and never served by `main.py` | `support_api.py:26,56`; `support_ops.py:1-11` |

The 8 fair-use routes are absent from `route_policy_manifest.yaml` and listed in `route_policy_legacy_missing_routes.txt:70-72,125-126,324-326`. The other 11 public-API routes have manifest entries. The support service's routes are outside the manifest.

### The six operator-auth mechanisms

| # | Mechanism | Python | Accepts | Identity it yields | Audit |
| --- | --- | --- | --- | --- | --- |
| M1 | fair-use admin key | `fair_use_admin.py:112-119` → `utils/admin_key.py:7-14` | `X-Admin-Key` only (required header). `hmac.compare_digest` against `ADMIN_KEY`; unset key refuses | `admin:` + first 8 hex of the key's SHA-256 | none |
| M2 | feedback admin key | `feedback_admin.py:36-56` | M1 plus optional `X-Admin-User` (truncated to 64) | `admin:<key8>/<user>` or `admin:<key8>/unattributed` | INFO log line (`:122,:140,:191-193`) |
| M3 | diagnostics admin key | `device_diagnostics.py:99-106`, plus `:160-161` on one route | copy of M2. Chunk lookup refuses `/unattributed` with 403 | same as M2 | INFO log line (`:136,:162-164`) |
| M4 | support role | `utils/support_auth.py:11-38` | `Authorization: Bearer <Firebase ID token>`, then `supportData/{uid}.role == "support:read"` and, if present, a timezone-aware future `expires_at` | the caller's Firebase uid | `support_audit_log/{auto}` after the reads (`support.py:39-43,72,117`; `database/support.py:29-47`) |
| M5 | support service | `utils/support_api_auth.py:76-122` | Google OIDC ID token. Audience `SUPPORT_API_AUDIENCE` (unset → 503). Issuer Google, `email_verified`, email in `SUPPORT_API_ALLOWED_CALLERS` (unset → one default account, empty → 503). Plus `X-Support-Ticket`, `-Actor`, `-Reason`, optional `-Agent` | service-account email plus the operator context | `support_actions/{action_id}` started before any read and finished after (`support_ops.py:152-207`; `database/support_actions.py:90-156`) |
| M6 | admin-key impersonation on user routes | `utils/other/endpoints.py:170-189`, reached through `get_current_user_uid` | `Authorization: <key><uid>` when `ADMIN_KEY_AUTH_ENABLED` (default true) | the impersonated uid | WARNING log line |

Outside these six: `GET /v1/fair-use/case/{case_ref}/status` takes no credential and is limited to 10 per 60 s per client address in a per-process cache (`fair_use_admin.py:226-231`; `utils/other/endpoints.py:700-751`). admin.omi.me checks `adminData/{uid}` before it adds the key server-side (`feedback_admin.py:3-9`). That check runs outside this backend.

### What `apix` offers today

| Piece | State at the integration base | Gap for this unit |
| --- | --- | --- |
| `AuthAdminKey` (`internal/platform/apix/auth_admin.go:39-49`) | Constant-time. Reads `Secret-Key` or `X-Admin-Key`. Keys under 16 bytes refuse to start (`:13,:31-36`). Wired only when configured (`cmd/apid/auth.go:27-35`) | Accepts a header that M1–M3 never read. Yields `Principal{Class}` with no operator identity. A missing header answers 403 (`rules/respond.go:128-133`) where Python answers 422 |
| `AuthAdminKeyUID` (`auth_admin.go:50-76`) | M6. Served requests are labelled `admin_impersonation` (`pipeline.go:252-254`) | Never accepted on an operator route of this unit |
| `AuthSupportCaller` (`policy.go:65-66`) | Declared with kind `either` (`policy.go:91`). No authenticator, so no route can mount with it | Needs defined semantics: M4. A support caller is never the tenant, so its kind is `service` |
| Deletion gate (`policy.go:110-125`) | Gates the principal's tenant | An operator route has no tenant (`GateNone`). The *target* uid needs its own fence, inside the unit |
| Audit | none | The unit owns the audit store (below) |

## Unified operator-auth contract

The unit accepts one value, `Operator`, built by the authenticator before the handler runs. A handler cannot run without one.

```go
type Operator struct {
    Mechanism     OperatorMechanism // admin_key | support_role (support_service is reserved; see Subtract)
    Principal     string            // verified: "admin_key:<key id>", Firebase uid, or service-account email
    Actor         string            // the human; equals Principal for support_role
    ActorVerified bool
    Ticket        string            // "" only on aggregate routes (C5)
    Reason        string
}
```

| Rule | Contract |
| --- | --- |
| C1 One mechanism per route | Each route declares exactly one of `AuthAdminKey` (with the C3 attribution rule) or `AuthSupportCaller` (M4). Nothing falls through to user auth. `AuthAdminKeyUID` is never accepted on `SurfaceAdmin` or `SurfaceInternalControlPlane`. |
| C2 Constant-time, configured or absent | A key comparison must not reveal the configured key's length. `subtle.ConstantTimeCompare` returns early when its two inputs differ in length, so the raw comparison at `auth_admin.go:46` is not used on this unit. The authenticator computes HMAC-SHA256 of the presented value and of the configured key under a random key drawn at process start. It then compares the two 32-byte MACs with `subtle.ConstantTimeCompare`. A presented value over 1 KiB is refused before hashing with the same 403 and body as a wrong key. The key is read from `X-Admin-Key` only; `Secret-Key` is refused on this unit's routes. A missing key, or a key under 16 bytes, means the route does not mount: no request-time 503 and no default caller. |
| C3 Attribution | Every `admin_key` request carries `X-Admin-User`: one line, 1–64 bytes, at most 64 bytes before any truncation. Missing or invalid → 403 `operator_required`. There is no `unattributed`. `ActorVerified` is true only when `X-Admin-Assertion` holds a Firebase ID token whose uid has an `adminData/{uid}` document and equals `X-Admin-User`. Routes that return user content (P2) require `ActorVerified`. Other routes record `actor_verified=false`. The assertion check verifies four things. (1) The token's signature, against the Secure Token keys. (2) `aud` equals the Firebase project id and `iss` is `https://securetoken.google.com/<project>`, as `internal/adapters/firebaseauth/verifier.go:47-48,143-146` already checks. (3) `exp`, `iat` and `auth_time`. (4) Revocation: the account is not disabled and `auth_time` is not before its `tokensValidAfterTime`, which is what the Admin SDK's `VerifyIDTokenAndCheckRevoked` checks. The Go verifier has no revocation check today; `requests/apix-operator-principal.md` §3 asks for one. Scope: `ActorVerified` covers operator reads through this unit only. Until M6 is retired, an admin-key holder can still act as any uid on ordinary user routes without a named actor (`utils/other/endpoints.py:170-189`, `ADMIN_KEY_AUTH_ENABLED` default true). C3 does not bound that path. |
| C4 Audit before access | Before any read or write of tenant data, the handler commits a `support_actions/{action_id}` document. It uses schema `support_action.v1` (`database/support_actions.py:25-26,109-123`), adds `mechanism`, `actor_verified` and `target_uid` (P4), and **omits `args_digest`**. Python's `args_digest` is an unsalted SHA-256 of the arguments (`:64-68,120`). For these routes the arguments are an email, a uid or an identifier, so an unsalted hash of them can be reversed by guessing. The arguments the record needs are stored in clear as content-free `attributes` instead. These are the route template, the stage value, the report date, the window, and the case, event or ticket id the request opened. A free-text `admin_notes` is recorded by its length only. An email (row 1) is never recorded in any form. Before and after digests, where Slice 2 keeps them, cover only the fields written (stage, windows, `resolved`), never a uid or email. The record is written through the pinned data-plane client, as Python's is (`database/support_actions.py:85-87` → `database/account_deletion_marker.py:15-26`), whatever the target's directory plane. If that write fails, the answer is 503 `support_audit_unavailable` and nothing is read. After the handler, the same document gets `succeeded` or `failed` with a content-free summary. A failed finish after a committed write answers 500 `support_audit_incomplete` with the `action_id`, as `support_ops.py:184-190` does. Content reads also record the conversation or event id they opened. |
| C5 Ticket and reason | `X-Support-Ticket` (≤128) and `X-Support-Reason` (≤300): one line each, percent-decoded, with Python's limits and refusals (`support_api_auth.py:36,99-108`). Required on every route that names a target uid, ticket, case or event. Optional only on the three aggregate reads (`flagged`, report dates, one report). |
| C6 Explicit target | A target uid from the path, query or body is parsed once into `TargetUID`: 1–128 bytes of valid UTF-8 with no `/`, whitespace or control characters. It is not trimmed. Row 12 keeps Python's stricter rule: 1–128 bytes matching `^[A-Za-z0-9_-]+$` (`models/chunk_diagnostics.py:140`), with 422 on a mismatch, as Python does. Then `TargetState` is read in two parts. The deletion marker (`account_deletions/{uid}`) and the legal hold (`legal_holds/{uid}`) are always read through the pinned data-plane client. Python pins them there (`database/account_deletion_marker.py:15-26`; `database/legal_holds.py:26,204`), and Go's `apigate` and `docstore` read the marker from that same store (`internal/adapters/apigate/gate.go:1-3`, `internal/platform/docstore/docstore.go:159-162`). Only the user-document existence check and other `users/{uid}/...` reads use the target's directory plane (P6). A marker read on the directory plane would be a clean miss for an account whose plane is not the data plane. Inspection reads serve and report the deletion state. Content reads (decrypted chat, diagnostics bundles, chunk pages, fair-use evidence) on a target with a blocking marker answer 409 `target_deleting`. Writes refuse a missing target (404) or a blocking marker (409), and never create `users/{uid}` or any document under it. When the target's directory plane is the data plane, the write transaction re-reads the marker and writes the state in one transaction. When it is another plane, no single Firestore transaction spans both databases. Slice 2 then answers 503 `target_plane_unsupported` until G2's port names a cross-plane write fence (`requests/account-deletion-custody.md` §2). |
| C6a Target from a stored record | Rows 5, 6, 10 and 11 get the target uid from a stored record, not from the request. Row 5 takes it from the case event's document path (`users/{uid}/fair_use_events/...`). Row 6 does the same through its case status lookup. Row 10 takes it from the feedback event's `uid` field. Row 11 takes it from the ticket index object `diagnostics/tickets/{ticket}.json`. These routes run in this order. (1) Rows 5, 10 and 11 commit the C4 `started` record with `target_uid` unset and `target_source` set to `case_ref`, `feedback_event` or `diagnostics_ticket`. Row 6 is not an operator route and writes no audit record. (2) Read the stored record, then parse only its owner into `TargetUID`. No other field is returned or retained yet. (3) Run the C6 `TargetState` fence. (4) Only then read further, decrypt (row 10 chat, after the fence) or fetch the bundle (row 11, after the fence), then project and return. A record that does not resolve answers 404 and leaves `target_uid` unset. A record whose owner fails `TargetUID` parsing answers 404 and is counted. The finishing write stamps `target_uid` on every outcome where an owner was resolved, including a 409 `target_deleting` refusal. Row 6 is unauthenticated and has no actor: its fence result changes only whether its conditional write runs (P5). |
| C7 Hygiene | Logs carry route, mechanism, outcome and `action_id` only: never a uid, email, ticket, key material or a hash of the key. Refusal bodies carry no content. Audit records hold no unsalted digest of an email, uid or other identifier. There is no `args_digest` (C4), and summary values never contain a uid or email, so `_content_free_summary` never digests one. The `support_audit_log` row the two `support.py` routes write keeps Python's fields except `email_sha256`, an unsalted email hash (`database/support.py:38-44`). Go omits it, and `target_uid` stays in clear. The remaining fields stay until the row's readers are named (request). |
| C8 Refusals | Bad key: 403 `Invalid admin key`. Bad support token: 401 `Invalid support authentication`. No support role, or an expired one: 403 `Support access denied`. Role store unreadable: 503 `Support authorization unavailable`. These are Python's bodies. A missing `X-Admin-Key` answers FastAPI's 422. A present empty key answers 403. |

The key id in `Principal` is a configured label, `ADMIN_KEY_ID`, not derived from the key. Stored actor fields (`resolved_by`, `reset_by`) become `admin:<key id>/<actor>`.

## Route inventory and slices

Auth column: M1–M6 as above, or `Firebase`/`none`. Python business reads and writes (R/W) exclude authentication.

### Slice 1 inspection routes with write effects (12)

All ten operator routes write an audit. Rows 6 and 7 may normalize state and invalidate the stage cache. The staged API declares these effects in the route table.

| # | Method | Path | Python | Auth → Go | State read | PII returned | Depends on |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | GET | `/v1/support/lookup` | `support.py:46` | M4 → `AuthSupportCaller` | Firebase Auth by email. `users/{uid}`: subscription, then `last_active_*` field mask. Monthly usage. `fair_use_state/current`. ~5R/1W (`support_audit_log`) | uid, email echo, plan, last activity, usage, stage | G2, subscription projection |
| 2 | GET | `/v1/support/trace` | `support.py:76` | M4 | conversations metadata-only, `started_at` window ≤7 d, ≤51 docs (`:97-105`). ≤51R/1W | lifecycle rows only (`utils/support_trace.py`) | G2, conversations-read query |
| 3 | GET | `/v1/admin/fair-use/flagged` | `fair_use_admin.py:127` | M1 → admin_key | collection group `fair_use_state`, `stage in (…)` by `updated_at`, ≤200 (`database/fair_use.py:227-246`) | uids and state rows | — |
| 4 | GET | `/v1/admin/fair-use/user/{uid}` | `fair_use_admin.py:141` | M1 | state 1R, events ≤50R, Redis speech sets (`utils/fair_use.py:247-290`) | state, events including classifier evidence (conversation ids, titles, model reasons; `utils/llm/fair_use_classifier.py:65-74`) | C3 verified actor (evidence) |
| 5 | GET | `/v1/admin/fair-use/case/{case_ref}` | `fair_use_admin.py:204` | M1 | collection group `fair_use_events` by `case_ref`, limit 1 (`database/serving_query_reads.py:38-40`) | the whole event document (`extra='allow'`, `:100-107`) | C3 verified actor; C6a owner from the event path |
| 6 | GET | `/v1/fair-use/case/{case_ref}/status` | `fair_use_admin.py:226` | none, IP limit → `AuthNone`, `SubjectIP` | as #5, plus state read. **May write**: `normalize_expired_restriction_state` expires a lapsed stage, by compare-and-update on the decay path or by a merge write on the restrict path, then a Redis `DEL` (`utils/fair_use.py:668-762`) | stage, timestamps, support email; no identity | shared Redis limiter; C6a owner from the event path |
| 7 | GET | `/v1/fair-use/status` | `fair_use_admin.py:268` | Firebase (+M6) → `AuthFirebaseUser` | state (may write, as #6), Redis speech, DG budget (`:856`) | the caller's own | G1–G3 |
| 8 | GET | `/v1/admin/feedback/reports` | `feedback_admin.py:83` | M2 | `feedback_reports` ≤90 by date | dates | — |
| 9 | GET | `/v1/admin/feedback/reports/{report_date}` | `feedback_admin.py:92` | M2 | one `feedback_reports/{date}` (≤800 KiB, ≤500 entries; `database/feedback.py:61-77`) | uids, user free-text `comment`, pointer windows (`models/feedback.py:136-182,271-291`) | — |
| 10 | GET | `/v1/admin/feedback/events/{event_id}/context` | `feedback_admin.py:149` | M2 | event 1R, optional report 1R, chat messages around the target. **Decrypts** (`utils/feedback_context.py:237-265`) | decrypted chat turns | chat-decrypt port; C3 verified; C6a owner from the event's `uid`, fenced before decrypt |
| 11 | GET | `/v1/admin/device-diagnostics/{ticket}` | `device_diagnostics.py:129` | M3 | GCS `diagnostics/tickets/{ticket}.json`, then the bundle ≤4 MiB (`utils/other/device_diagnostics_storage.py:25-40`) | device bundle | GCS port; C3 verified; C6a owner from the ticket index, fenced before the bundle read |
| 12 | POST | `/v1/admin/chunk-diagnostics/lookup` | `device_diagnostics.py:158` | M3 + named operator | `users/{uid}/mobile_chunk_diagnostics` page plus ledger/job evidence via `get_all` (`database/chunk_diagnostics.py:41-95`) | per-owner recording diagnostics | sync-ledger read port; C3 verified |

Rows 1–2 serve the same need as support-service rows 21–23, with weaker audit ordering. They stay in Slice 1 until the support owner names their callers (request `captain.md`).

### Slice 2: mutations (7)

| # | Method | Path | Python | Auth → Go | Writes | Depends on |
| --- | --- | --- | --- | --- | --- | --- |
| 13 | POST | `/v1/admin/fair-use/user/{uid}/resolve-event/{event_id}` | `fair_use_admin.py:161` | M1 | `update` of the event: `resolved`, `resolved_at`, `resolved_by`, `admin_notes` (`database/fair_use.py:190-200`). A missing event surfaces as 500 | C6 target fence |
| 14 | POST | `/v1/admin/fair-use/user/{uid}/reset` | `fair_use_admin.py:168` | M1 | `set(merge)` of 10 state fields (`database/fair_use.py:203-224`), then Redis `DEL fair_use:stage:{uid}` (`utils/fair_use.py:452-457`) | C6 |
| 15 | POST | `/v1/admin/fair-use/user/{uid}/set-stage` | `fair_use_admin.py:176` | M1 | `set(merge)` of stage and windows. 30-day restrict; decay fields when `FAIR_USE_THROTTLE_DECAY_ENABLED` (`:183-199`). Redis `DEL` | C6, decay config |
| 16 | POST | `/v1/admin/feedback/reports/{report_date}/generate` | `feedback_admin.py:105` | M2 | ≤2000 events read, context pointers resolved, one `feedback_reports/{date}` set (`jobs/feedback_daily_report.py:83-183`) | feedback ledger query |
| 17 | POST | `/v1/admin/feedback/reports/generate-yesterday` | `feedback_admin.py:131` | M2 (Cloud Scheduler holds the key) | as #16 for the previous UTC day | scheduler move to `AuthInternalOIDC` |
| 18 | POST | `/v1/mobile/device-diagnostics` | `device_diagnostics.py:109` | Firebase (+M6) → `AuthFirebaseUser`, `memories:modify`/uid | ≤4 MiB JSON bundle to `diagnostics/{uid}/{ticket}.json`, then the ticket index, under `owner_storage_write_gate` (`device_diagnostics_storage.py:12-22`) | owner storage write gate; G1–G3 |
| 19 | POST | `/v1/mobile/chunk-diagnostics` | `device_diagnostics.py:140` | Firebase + M6 → manifest's two classes, `diagnostics:chunk-upload`/uid | env gate, enrolment flag, one transactional page under `external_write_fence`, 30-day TTL (`database/chunk_diagnostics.py:45-60`) | flag reader, external write fence |

Rows 18 and 19 are owner uploads, not operator actions. They are here because their router is.

### Subtract / Python-kept (16): the support service

All 16 routes of `support_ops.py` stay on Python. The service is a thin adapter over `utils/support/*` handlers that the operator CLI also runs (`support_ops.py:9-11`). It serves one IAM-gated caller. Its writes are legal-hold placement with GCS object holds (`utils/support/holds.py:267-305`), DSAR zip export with decrypted audio and V4 signed URLs (`utils/support/dsar_export.py:522-606`), and held-upload cancellation inside a destructive-operation gate (`utils/support/held_uploads.py:218-259`). A Go copy would be a second implementation of legal-hold and erasure semantics. Revisit when `utils/support/*` gets a Go owner or Python serving is scheduled to retire. M5 is then ported as `support_service` under this same contract.

| # | Method | Path | Python | Kind |
| --- | --- | --- | --- | --- |
| 20 | GET | `/v1/support/health` | `support_ops.py:358` | health |
| 21 | GET | `/v1/support/account/resolve` | `:367` | read (Firebase Auth by email) |
| 22 | GET | `/v1/support/account/{uid}` | `:387` | read (dossier: profile subset, subscription, hold, deletion marker, usage, credits, health) |
| 23 | GET | `/v1/support/trace/{uid}` | `:418` | read |
| 24 | GET | `/v1/support/conversation/{uid}/{conversation_id}` | `:450` | content read (decrypts, ≤2000 segments) |
| 25 | GET | `/v1/support/holds` | `:494` | read (all holds, bounded scan) |
| 26 | GET | `/v1/support/holds/{uid}` | `:503` | read (+ GCS staging scan) |
| 27 | POST | `/v1/support/holds/{uid}/place` | `:512` | legal hold |
| 28 | POST | `/v1/support/holds/{uid}/release` | `:532` | legal hold |
| 29 | GET | `/v1/support/retention/{uid}` | `:551` | read (+ GCS versions, Firestore admin API) |
| 30 | GET | `/v1/support/credits/{uid}` | `:575` | read |
| 31 | POST | `/v1/support/credits/{uid}/grant` | `:591` | write (transaction, deletion-marker check `utils/support/transcription_credit.py:195-204`) |
| 32 | POST | `/v1/support/credits/{uid}/revoke` | `:619` | write |
| 33 | POST | `/v1/support/dsar/{uid}/export` | `:638` | DSAR |
| 34 | GET | `/v1/support/held-uploads/{uid}` | `:663` | read |
| 35 | POST | `/v1/support/held-uploads/{uid}/cancel` | `:672` | erasure under hold gate |

No route of the 35 is proven dead at `a09850cd62d`. None calls Intercom or an LLM in the request path. The DSAR `approval_note_id` is an Intercom note reference string. The fair-use classifier output read by rows 4–5 was written earlier by the enforcement path.

**Counts: Slice 1 = 12, Slice 2 = 7, Python-kept = 16 (total 35).**

## PII, audit-log and legal-hold custody invariants

| Invariant | Rule |
| --- | --- |
| P1 Projection | Every Go response is an explicit field allowlist. Rows 4–5 replace the raw passthrough with the fields written at `utils/fair_use.py:545-575` and `database/fair_use.py:142-149,190-224`. Fields added later are dropped until listed. |
| P2 Content classes | *Inspection*: rows 1–3, 6–9. *Content*: rows 4–5 (classifier evidence), 10 (decrypted chat), 11 (bundle), 12 (chunk pages). Content routes require C3 verified actor, C5 ticket and reason, and C6 `target_deleting` refusal. The audit record carries the opened id. |
| P3 No persistence of decrypted text | Row 10 decrypts per request and returns. Nothing decrypted is cached, logged or stored, as in Python (`feedback_admin.py:11-13`). |
| P4 Audit is content-free | `support_actions` holds the content-free `attributes` and the bounded summary of `_content_free_summary` (`database/support_actions.py:71-82`). It has no `args_digest` (C4). The Go record never holds a uid-derived or email-derived hash. Go adds the target uid in clear as `target_uid`, so an account's audit trail can be found. For C6a routes it is stamped when the owner is resolved. Python holds the uid only inside `args_digest`. The collection lives on the data plane (C4). That makes the records account data, retained per the account-deletion owner's ruling (request). |
| P5 Account deletion (`account_deletions/{uid}`) | Uploads (rows 18–19) use `GateEnforced` on the caller. Operator routes are `GateNone` on the principal and apply C6 to the target. Rows 5, 6, 10 and 11 resolve the target from a stored record and fence it before any content leaves (C6a). Row 6 applies the inspection rule to what it returns, and the write rule to its conditional normalization. No Go route creates a document for a target whose user document is missing. |
| P6 Planes | Two planes, never mixed. (a) Custody state is always on the data plane, through the pinned client, whatever the target's plane. This covers `account_deletions/{uid}`, `legal_holds/{uid}` and `support_actions/*` (`database/account_deletion_marker.py:15-26`; `database/legal_holds.py:26,204`; `database/support_actions.py:85-87`). Go reads the marker the same way through `apigate` and `docstore`. (b) Reads under `users/{uid}/...` use the target uid's directory plane, resolved as `utils/other/endpoints.py:57-68` resolves the caller's. This covers the user document, fair-use state and events, messages and chunk diagnostics. That is the G2 gate applied to a target. Until G2 is ported or shown to be off in production (`docs/ports/README.md`), no target route takes traffic. |
| P7 Legal hold | No Go route places, releases or reads around a hold. A hold does not change Go reads. Fair-use writes are not destructive and proceed under a hold. Content reads of an account that is both held and deleting stay on the Python support service (rows 24, 33). |
| P8 Upload custody | Row 18 keeps Python's object order: bundle, then ticket index. A ticket never resolves to a missing bundle. Row 19 keeps the transactional fence and the 30-day `expires_at` (`database/chunk_diagnostics.py:52-57`). |

## Reads, writes and cost

| Store | Read by | Written by |
| --- | --- | --- |
| `supportData/{uid}` | auth M4 (every row 1–2 request) | — |
| `adminData/{uid}` | C3 assertion check (1R per verified request) | — |
| `support_actions/{id}` (data plane) | — | every operator request: 1 create + 1 merge |
| `support_audit_log/{auto}` | — | rows 1–2 (Python parity) |
| `users/{uid}` (field masks) | 1, C6 | — |
| `users/{uid}/fair_use_state/current` | 1, 3 (group), 4, 6, 7 | 6–7 (conditional expiry), 14, 15 |
| `users/{uid}/fair_use_events/*` | 4, 5–6 (group by `case_ref`) | 13 |
| `feedback_events/*`, `feedback_reports/*` | 8–10, 16–17 | 16–17 |
| `users/{uid}/messages/*` | 10, 16–17 (pointer resolution) | — |
| `users/{uid}/mobile_chunk_diagnostics/*` + ledger/jobs | 12 | 19 |
| `account_deletions/{uid}`, `legal_holds/{uid}` (data plane) | C6, C6a | — |
| Redis `fair_use:speech:*`, `fair_use:bucket:*` | 4, 7 | — |
| Redis `fair_use:stage:{uid}` | — | 14, 15, conditional on 6–7 (DEL) |
| GCS private bucket `diagnostics/**` | 11 | 18 |

Cost per request in Go, business I/O only: each operator request adds 2 audit writes. Target routes add 2–3 point reads (user document, deletion marker, legal hold). Verified-actor routes add 1 `adminData` read, one Firebase token verification and one Firebase Auth user read for the revocation check (C3). Bounded maxima come from Python: row 3 ≤200 documents per configured plane plus directory resolution for multiple planes, row 4 ≤51, row 8 ≤90, rows 16–17 ≤2000 event reads plus pointer reads and one write of up to 800 KiB, row 11 ≤4 MiB egress. No paid API calls. Row 6 is the only unauthenticated route with a database read; it also writes, and its limiter moves to the shared Redis counter. Metrics: `omi_api_requests_total` and `omi_api_request_seconds` per route, plus audit outcomes by `mechanism`/`actor_verified`.

## Implicit state

- `GET` routes 6 and 7 can write. A lapsed stage is normalized by a compare-and-update transaction on the decay path, or by a merge write when a restriction expires (`utils/fair_use.py:668-762`). A Redis `DEL` follows. Go keeps this. A pure read would leave a restriction that has already expired in force for enforcement readers of the cached stage.
- The enforcement cache `fair_use:stage:{uid}` is invalidated, not updated. A lost `DEL` serves the old stage until the key's TTL. Go deletes after commit and labels a failed delete `cache_invalidate_failed`.
- `FAIR_USE_ENABLED`, `FAIR_USE_THROTTLE_DECAY_ENABLED`, the stage quiet period and the three speech limits are process env in Python (`fair_use_admin.py:16-27`). Go reads the same values from config. Row 7's limits must equal what enforcement uses, or the user sees the wrong numbers.
- The case reference is 48 random bits (`database/fair_use.py:133-139`). Row 6's safety depends on that. Go does not shorten it.
- Row 17 is the scheduler's target. Its credential is the shared admin key, so the scheduler is also an operator under C3. It sends `X-Admin-User: scheduler:feedback-nightly` until it moves to `AuthInternalOIDC`.
- `MOBILE_CHUNK_DIAGNOSTICS_ENABLED` and the enrolment flag (`device_diagnostics.py:144-147`) gate row 19. Go reads both on each request.

## Crash and race table

| Interleaving | Durable state and recovery |
| --- | --- |
| Audit `started` commits, the handler crashes | The record stays `started`. Reads have no effect. The operator reruns, which creates a new record. Slice 2 writes are absolute (stage, reset fields, `resolved=true`), so a rerun converges. |
| Write commits, the audit finish fails | 500 `support_audit_incomplete` with `action_id`. State has changed. A rerun is idempotent and finishes a fresh record. |
| `set-stage`/`reset` racing escalation | For a data-plane target, Go writes in one transaction: deletion marker, user document, state (C6). Escalation compares the complete row (`database/fair_use.py:68-125`), so it re-reads after the admin commit. The admin's value stands at its commit, as in Python. |
| Deletion starts between `TargetState` and the write | The transaction re-reads the marker on the data plane and refuses (409). Nothing is created. A target on another plane is not written (C6, 503). |
| Deletion starts after a C6a owner resolution, before the response | The fence passed before any content was read, so this is the same window as an inspection read racing deletion. Row 10 decrypts only after the fence. A marker that lands mid-request does not stop that one response. The next request is refused. |
| Redis `DEL` lost after commit | Firestore holds the truth. Enforcement reads the old cached stage until TTL. Counted, not retried in a loop. |
| Two `resolve-event` calls | Both update. The later notes win. `resolved` stays true. |
| Two report generations for one day | Both read the same ledger window. The last write wins. Content differs only by events recorded in between. |
| Upload crashes after the bundle, before the index | Orphan bundle under `diagnostics/{uid}/`, unreachable by ticket. Erasure is the account-deletion owner's prefix coverage (request). |
| Concurrent row 6/7 normalizations | On the decay path, the compare-and-update lets one commit and the other is a no-op. On the restrict-expiry path, both merge the same values, so the result is identical. Go keeps both paths and applies C6 only to their writes. |
| Support role revoked mid-session | Each request re-reads `supportData/{uid}`. Revocation is immediate on the next request. The ID token's own lifetime does not extend access. |

## Departures from Python

| Id | Departure | Oracle case |
| --- | --- | --- |
| SA-D1 | `X-Admin-Key` only. `Secret-Key` refused on this unit | `supportadmin-secret-key-refused` |
| SA-D2 | Retired by B7. Missing `X-Admin-Key` returns 422 | `supportadmin-missing-key` |
| SA-D3 | `X-Admin-User` required on every admin-key route. No `unattributed` | `supportadmin-operator-required` |
| SA-D4 | Durable `support_actions` record before access on every operator route | `supportadmin-audit-unavailable` |
| SA-D5 | Ticket and reason required on target, case, event and content routes | `supportadmin-ticket-required` |
| SA-D6 | Target writes refuse a missing (404) or deleting (409) target and never create | `fairuse-set-stage-missing-target` |
| SA-D7 | Content reads refuse a deleting target (409) | `feedback-context-target-deleting` |
| SA-D8 | `resolve-event` on a missing event → 404 (Python 500) | `fairuse-resolve-missing-event` |
| SA-D9 | Rows 4–5 return an explicit projection | `fairuse-case-projection` |
| SA-D10 | Row 18 accepts Firebase only, as its manifest entry says | `diagnostics-upload-admin-uid-refused` |
| SA-D11 | Row 6 limiter on the shared Redis counter by client address, fail-open | `fairuse-case-status-limit` |
| SA-D12 | Stored actor `admin:<key id>/<actor>`; no key-hash prefix | `fairuse-reset-actor` |
| SA-D13 | `support_actions` records omit `args_digest`; arguments are kept as clear content-free `attributes` (C4) | `supportadmin-audit-no-args-digest` |
| SA-D14 | Slice 2 writes to a target whose directory plane is not the data plane → 503 `target_plane_unsupported` (C6) | `fairuse-set-stage-cross-plane` |
| SA-D15 | `support_audit_log` rows omit `email_sha256` (C7) | `support-admin-support-lookup-audit-no-email-hash` |

Every departure is stricter than Python or replaces an internal value. None changes a success body.

## Decision

Chosen: one `Operator` contract in the unit, enforced in this order: authenticator, attribution, audit, target fence, handler. Routes that resolve the target from a stored record put owner resolution between audit and fence (C6a). The 19 public-API routes are ported in two slices. The support service stays on Python.

Rejected:
- Port all 35 into `apid`. That puts IAM-only legal-hold and DSAR routes behind public ingress, and forks the CLI's handlers.
- Keep per-router checks, as Python does. That keeps six mechanisms and three audit behaviours.
- Trust `X-Admin-User` unverified for content routes. The claimed name could not be tied to a person.

ETA: 14 h for Slice 1, its emulator oracle and the target fence. 10 h for Slice 2 once the cross-lane ports in `requests/` exist. Gated on an independent `DESIGN OK` before any code.
