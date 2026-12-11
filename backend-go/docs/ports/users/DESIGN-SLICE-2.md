DESIGN: Move the consent toggles that have owner ports to Go, keep every data-protection writer single-writer in Python, and move only the migration status scan.

Python reference: `a09850cd62d` (`backend/routers/users.py` line numbers match Slice 1's `27e89f32a434`). Integration base: `08132ca50cdc4c366d2d6e3e55a9dea72c2f53aa`. Production configuration, data and traffic were not read.

SECURITY-FINDING: count=5 (redacted — see private tracker SCA-8351)

## Route inventory

All 13 routes use `Depends(auth.get_current_user_uid)`. That dependency applies the account-deletion fence once, at request entry (`backend/utils/other/endpoints.py:121`). R/W counts are Python business Firestore reads and writes per request. Authentication is not included.

| # | Method | Path | Python | State and side effects | R/W | Destination |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | GET | `/v1/users/store-recording-permission` | `routers/users.py:670` → `database/users.py:297` | `store_recording_permission`, missing → false | 1/0 | 2a (Slice 1 draft) |
| 2 | POST | `/v1/users/store-recording-permission` | `routers/users.py:664` → `database/users.py:303` | `update` (missing user → error) or legacy projection write | 0/1+ | 2a (Slice 1 draft) |
| 3 | DELETE | `/v1/users/store-recording-permission` | `routers/users.py:675` → `utils/other/storage.py:581` | sets false, then lists and deletes every `{uid}/` object in the recordings bucket and proves the prefix empty | 0/1 + N GCS deletes | Python-kept (recording lifecycle) |
| 4 | GET | `/v1/users/private-cloud-sync` | `routers/users.py:733` → `database/users.py:327` | `private_cloud_sync_enabled`, missing → true (legacy) | 1/0 | 2a (Slice 1 draft) |
| 5 | POST | `/v1/users/private-cloud-sync` | `routers/users.py:727` → `database/users.py:334` → `database/speaker_auto_enroll.py:208` | one transaction: external write fence, privacy version +1, opt-out clears people pools and recurring-voice index, account-authority epoch and receipt (`database/batch_account_authority.py:60`); after commit `push_owner_privacy` (`database/batch_go_privacy.py:147`) and opt-out transcript scrub | ≥5/≥3, + people | 2a-1 (port-gated) |
| 6 | GET | `/v1/users/training-data-opt-in` | `routers/users.py:1244` → `database/users.py:2671` | `training_data_opt_in` map; missing → `{opted_in:false,status:null}` | 1/0 | 2a (Slice 1 draft) |
| 7 | POST | `/v1/users/training-data-opt-in` | `routers/users.py:1253` → `database/users.py:2738` | overwrites `{status:'pending_review', requested_at}` with `update`; if `enable_cloud_sync` and sync is off → route 5's writer; Firebase Auth name lookup + push (`utils/notifications.py:570`) | 0–1/1 (+route 5) | 2a-2 (port-gated) |
| 8 | GET | `/v1/users/location-context-consent` | `routers/users.py:1270` → `database/users.py:2678` | field-masked uncached read, active-expiry projection (`routers/users.py:323`) | 1/0 | 2a (Slice 1 draft) |
| 9 | PUT | `/v1/users/location-context-consent` | `routers/users.py:1276` → `database/users.py:2697` | 422 without disclosure; `set(merge)` grant/revoke record; revoke then best-effort Redis geolocation DEL | 0/1 | 2a (Slice 1 draft) |
| 10 | POST | `/v1/users/migration/requests` | `routers/users.py:1090` | body union: `{type,id,target_level}` re-encrypts one object; `{target_level}` starts a migration (`database/users.py:2288`: authority transaction with `begin_purge`, migration bound to the purge generation, then batch purge) | varies | Python-kept |
| 11 | GET | `/v1/users/migration/requests` | `routers/users.py:1135` → `conversations.py:4113`, `memories.py:1883`, `chat.py:955` | three projected full-collection scans; conversations skip `public`/`shared`; doc level missing → `standard` | C+M+K/0 | 2b |
| 12 | POST | `/v1/users/migration/batch-requests` | `routers/users.py:1148` → `conversations.py:4135`, `memories.py:1905`, `chat.py:974` | decrypt-and-re-encrypt per object; conversations per-doc transaction plus batched photos and prior purge; memories/chats batched | varies | Python-kept |
| 13 | POST | `/v1/users/migration/requests/data-protection-level/finalize` | `routers/users.py:1183` → `database/users.py:2298` | authority transaction that sets level and deletes `migration_status`, validates supersession (409); `push_owner_privacy`; then Redis `user:{uid}:data_protection_level` set, fail-open, no TTL (`database/redis_db.py:801`) | ~4/~3 | Python-kept |

Result: 2a = 8 routes (6 already in the Slice 1 Go draft, 2 new, both gated on ports). 2b = 1 route. Python-kept = 4 routes.

## Phased plan

| Step | Routes | Precondition | Oracle cases | ETA |
| --- | --- | --- | --- | --- |
| 2a-0 | 1, 2, 4, 6, 8, 9 | Slice 1 review; no new code | existing Slice 1 corpus | 0h |
| 2a-1 | 5 | `AccountAuthority.SetPrivateCloudSync` port (request A1) | `users-private-sync-optin`, `-optout-clears-pools`, `-deleting`, `-replay-same-op` | 6h after port |
| 2a-2 | 7 | 2a-1 plus `Notify.TrainingSubmitted` dispatch port (request N1) | `users-training-optin`, `-with-sync`, `-missing-user`, `-deleting` | 4h after ports |
| 2b | 11 | captain mounts a fenced-read route | `users-migration-scan-empty`, `-mixed`, `-shared-skipped`, `-bad-level` | 4h |

2a-1 is first because route 7 calls route 5's writer when the user opts in with `enable_cloud_sync=true`. If Go owns route 7 and Python owns route 5, one consent action would be split between two writers.

### Why the migration writers stay in Python

1. Python is the only place that writes ciphertext. It holds the codecs that routes 10 and 12 re-encrypt: transcript multipart manifests with retirement fingerprints, match scores, open-loop extractions, manual speaker assignments, photos and backfill priors (`conversations.py:4135–4256`). A second writer would need byte-identical ciphertext and identical retirement and prior-purge behaviour. Two writers re-encrypting the same document produce interleaved formats that a crash leaves unresolvable.
2. A migration start and its finalize are one state machine bound to the batch purge generation (`batch_account_authority.py` migration binding; `database/users.py:2314–2325` validation). The start, the finalize and `purge_batch_owner` have to stay in one runtime. Otherwise a Go finalize could validate against a binding that Python is still writing.
3. Route 10 is a body union on one path. Splitting it means routing on the body at the gateway. Ownership of the whole path stays with Python.
4. Finalize also maintains a Redis level cache that Python write decorators read (`database/helpers.py:85–93`). Go does not read or write that key.

Route 11 moves because it only reads. It projects `data_protection_level` and `visibility` and decrypts nothing. Until the writers move, it is the only migration route Go can own without a second writer.

## Encryption, consent audit and deletion-fence invariants

- **Key custody.** Enhanced protection is server-side AES with a per-user key derived by HKDF from one process secret, salted with the uid (`utils/encryption.py:25`). No KMS envelope exists and no rotation API exists, so key rotation is not a state in this slice. Go code in 2a/2b never decrypts or encrypts. Route 11 returns ids and types only.
- **Level vocabulary.** User level is `enhanced` (default) or `e2ee` (`database/users.py:2231,2283`). Document level is `standard` (missing) or `enhanced`. Only target `enhanced` is accepted on routes 10 (target form), 11 and 13. Go route 11 keeps the exact 400 text for any other `target_level`.
- **Migration state machine.** `none → in_progress{target_level, started_at, batch_purge_binding{started_at, generation}} → none + data_protection_level=target`. A new start re-binds to a new purge generation. Finalize raises 409 when the target changed or the purge generation moved. It also raises 409 when leaving `e2ee` with no active migration. Go adds no transition.
- **Consent toggles versus migration.** Route 5 goes through `mutate_account_authority` without `begin_purge`. It bumps the account epoch, not the purge `generation`, so a sync toggle mid-migration does not supersede finalize. Go 2a-1 must keep that distinction: the port must not start a purge for a sync toggle.
- **Consent audit.** Location consent stores `granted_at`, `expires_at` and `revoked_at` in the record (`database/users.py:2697`). Training stores `requested_at` and overwrites any earlier `approved`/`rejected` status. Private sync leaves an account-authority receipt keyed by `sha256(family/operation_id)` (`batch_account_authority.py:93`). Python allocates the operation ID per request, so an HTTP retry is a new operation. Go allocates one ID per request before the transaction and reuses it across transaction retries.
- **Deletion fence.** Every Go write in 2a runs in `docstore.Fenced`, which reads `account_deletions/{uid}` inside the transaction. Route 5's port must also refuse a permanently erased account (`ErasedAccountMutationRefused`, `batch_account_authority.py:104`). Route 11 uses `docstore.FencedRead` and returns 403 or 503 under the same policy as Python auth. A fenced read is a point-in-time check: a scan that overlaps the start of a deletion can still return ids, and those ids grant nothing.
- **Privacy memo version.** A Go fenced write to `store_recording_permission`, `private_cloud_sync_enabled`, `migration_status` or `data_protection_level` rotates `batch_pipeline_privacy/{sha256(uid)}` (`internal/platform/docstore/privacy_token.go:34`). The 2a-1 port write must be the one certified authority write. An extra raw write in the same transaction is not certified (`batch_account_authority.py:132`).
- **Downstream caches and readers.** Private sync: Go `pushdsettings` and `sessionprivacy` read the committed document; after commit Python pushes `push_owner_privacy` to the Go batch target. The 2a-1 port must perform the same push or a stronger one. Location: the Redis geolocation key (30 min TTL) is not authority, and a failed DEL is acceptable. Protection level: Python-only Redis key `user:{uid}:data_protection_level`, with no TTL. Go never reads it, and any Go reader of a protection level reads Firestore.

## Implicit state

- Route 4's default is true when the field is absent. Route 1's default is false when absent. Route 6 reports `opted_in:true` for any present map, including `rejected`.
- Route 7 uses `update`, so a missing user document fails. It must not create one. Calling it again resets a reviewed status to `pending_review`.
- Route 7's notification looks up the Firebase Auth display name. Its failure falls back to "there" and never fails the request.
- Route 3 runs in two non-transactional steps: Firestore first, then GCS. When a run fails, the client retries the DELETE, and the GCS listing proves the prefix empty.
- Route 11's response order is conversations, then memories, then chats. Within each it follows Firestore stream order, which is document-id order. Shared and public conversations never appear.
- Route 13's response does not depend on the Redis write.

## Reads, writes and cost (Go)

| Route | Firestore R | Firestore W | Other |
| --- | --- | --- | --- |
| 5 | 1 marker + port's reads (user, privacy owner, head, receipt, people on opt-out) | port's writes (user, owner, head, receipt, people updates) | 1 post-commit privacy push; transcript scrub stays a Python job the port triggers |
| 7 | 1 marker + 1 user (only when `enable_cloud_sync`) | 1 user + route 5 when enabling | 1 Auth lookup + 1 push through N1 |
| 11 | 1 marker + C + M + K (projected; 1 per empty query) | 0 | none |

Route 11 has no upper bound: its cost grows with the user's history, and chat messages dominate. Go keeps the field projection, decodes nothing and streams the JSON. Paging it would change the wire format and needs the app owner (request P1). Metrics: `omi_api_requests_total`, `omi_api_request_seconds` per route, and Firestore reads per request for route 11 with a p99 alert.

## Crash and race matrix

| Interleaving | Owner | Required outcome |
| --- | --- | --- |
| Sync opt-out (route 5) while a migration is `in_progress` | port + Python finalize | Epoch bump only; finalize still valid; opt-out pool clearing commits atomically with the consent bit |
| Training opt-in with sync enable, crash after training write | Go 2a-2 | Training `pending_review` durable, sync unchanged; client retry repeats both (sync write is idempotent on value); notification may repeat |
| Two migration starts concurrently | Python | Last start re-binds; finalize validates against the latest binding; per-object writers skip documents already at target |
| Finalize racing a new start with another target | Python | 409 `Migration is no longer current.` |
| Crash mid re-encryption (route 10/12) | Python | Each conversation row commits alone; client re-runs scan (route 11) and batch; see SECURITY-FINDING for residue cases |
| Crash between finalize commit and Redis set | Python | Firestore level authoritative; see SECURITY-FINDING for cache residue |
| Account deletion starts during route 5/7 | Go fenced txn | Marker read in-txn aborts and refuses; no partial consent write |
| Account deletion starts during route 11 scan | Go | Point-in-time read; ids returned grant nothing; next request 403 |
| Account deletion during an object migration | Python | Out of Go scope; see SECURITY-FINDING |
| Location revoke commits, Redis DEL fails | Go (Slice 1) | Revocation blocks disclosure; cached geolocation expires ≤30 min |
| Two devices toggle sync opposite values | port | Firestore transaction serializes; last commit wins; each leaves a receipt |

## Departures from Python

- USERS-S2-FENCED-SCAN. Route 11 adds an in-transaction deletion-marker read. Oracle case `users-migration-scan-deleting`.
- USERS-S2-OP-ID. Route 5 uses one operation ID per request across transaction retries. Python's `uuid4` default behaves the same; this departure is recorded for parity review only.

## Decision

Option A was to port all 13 routes and give Go a re-encryption worker. It was rejected: two ciphertext writers, a split state machine, and no Go owner for the codecs. Option B was to keep all 13 routes in Python. It was rejected because the consent toggles already have Go readers and fenced writers in Slice 1, and the status scan is a pure read. Option C is chosen: 2a toggles behind owner ports, 2b scan, four writers kept in Python until a later design moves codecs and migration together, or deletes the per-object API.
