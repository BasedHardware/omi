# User content Slice B design

Rev 2 (2026-12-11), after the first Opus review:
- Public-doc hygiene: one redacted security line; Go bounds stated on their own terms.
- Webhook Redis key bytes corrected (§1): toggle and URL keys end in `WebhookType.{name}`; health keys end in the value. Fixtures pin both, and the existing `devwebhook` key strings are checked against them before B2 serves.
- Person DELETE on a missing person keeps Python's `204` (D1).
- Speech-sample DELETE: Go's added marker and gate reads, and the resulting `409`, are declared as a departure (D9).
- `Retry-After: 2` on every `409 account_gate_busy` (D3, D4, D9).
- D5 names the object with Python's `split('/')[-1]` last segment, not `path.Base`.

DESIGN: Port Slice B in three sub-slices behind independent Opus `DESIGN: OK`, smallest custody surface first. B1 ports four owner DELETEs inside `docstore.Fenced`. Two of them (person, speech sample) wait for speaker-learning twins. B2 ports the six developer-webhook routes on the existing `internal/adapters/devwebhook` egress path and `safehttp.PublicDial`, with no second HTTP client. B3 ports `GET /v1/users/export` last, gated on an admission decision and a byte-parity corpus. `DELETE /v1/joan/{memory_id}/followup-question` calls an LLM and stays in Python.

This is a design only. It changes no Go or Python code. Python baseline: `BasedHardware/omi` `origin/main` at `a09850cd62d`. Go baseline: `origin/go-port/integration` at `86d97bfbbd9`. It covers the same routes as `DESIGN.md` "Scope boundaries". All paths below are under `backend/` unless marked Go.

SECURITY-FINDING: count=4 (redacted — see private tracker SCA-8351)

## 1. Route inventory and sub-slices

| Sub-slice | Method and path | Python source | Effect |
| --- | --- | --- | --- |
| B1a | `DELETE /v1/users/daily-summaries/{summary_id}` | `routers/users.py:2447-2457`; `database/daily_summaries.py:133-151` (get), `:271-286` (delete); `database/redis_db.py:574-575` | Read the recap, 404 when missing. Delete the doc, then `DEL daily-summary:{id}`. `{"status":"ok"}` |
| B1a | `DELETE /v1/users/ai-profile` | `routers/users.py:2924-2928`; `database/users.py:3333-3335`; `database/firestore_cache.py:66-77`; policy `database/users.py:136` | `users/{uid}.update({ai_user_profile: DELETE_FIELD})`, then a best-effort Redis delete of the `user_ai_profile` v1 cache key. 204. A missing user doc raises NotFound, which becomes a 500 |
| B1b | `DELETE /v1/users/people/{person_id}/speech-samples/{sample_index}` | `routers/users.py:836-868`; `database/users.py:1215` (get), `:1438-1478` (txn); `utils/other/storage.py:424-431`; `utils/speakers/person_pool.py:157-168` | Non-transactional person read. Unknown person or index → 404. GCS delete of `{uid}/people_profiles/{person_id}/{path.split('/')[-1]}` first, then a transaction that removes the sample by value, its aligned transcript and the pool vector, nulls `speaker_embedding` and `speech_sample_source`, and bumps the people generation. The transaction reads only the person doc |
| B1b | `DELETE /v1/users/people/{person_id}` | `routers/users.py:821-833`; `database/users.py:1296-1299`; `database/speaker_auto_enroll.py:352-387`; `database/people_generation.py:33-42`; `utils/other/storage.py:434-441`; `utils/other/account_gate_http.py:9-20` | Txn 1 `revoke_person`: inside `external_write_fence`, read both the deletion marker and `legal_hold_deletion_gates/{uid}`; update the root `users/{uid}` authority and owner index; mark the person revoked; bump the generation. Txn 2 deletes the person and bumps the generation. Then delete every object under the GCS prefix. 204, also when the person does not exist. Gate refusal, `Aborted` or exhausted commit retries → 409 `account_gate_busy` with `Retry-After: 2` |
| B2 | `POST /v1/users/developer/webhook/{wtype}` | `routers/users.py:567-589`; `models/users.py:20-32`; `utils/http_client.py:43-61,64-99,160-166`; `database/redis_db.py:673-682`; `database/webhook_health.py:458-477` | Validate the configured target (public http(s), resolvable) → 400 on failure. `SET` the raw URL, then set the toggle, then on enable reset health |
| B2 | `GET /v1/users/developer/webhook/{wtype}` | `routers/users.py:592-594`; `database/redis_db.py:692-696` | `{"url": raw stored setting}` or `""` |
| B2 | `POST /v1/users/developer/webhook/{wtype}/disable` | `routers/users.py:597-600`; `database/redis_db.py:677-678` | Toggle `false` |
| B2 | `POST /v1/users/developer/webhook/{wtype}/enable` | `routers/users.py:603-607`; `database/redis_db.py:681-682`; `database/webhook_health.py:458-477` | Toggle `true` and reset health. No URL re-validation, because delivery re-validates |
| B2 | `POST /v1/users/developer/button-event` | `routers/users.py:610-629`; `utils/webhooks.py:166-289,573-651` | Body: `button_event` in {single,double,long}_tap; `device_id` 1–128; `event_id` UUID; an aware `timestamp`; optional `session_id` 1–128. Deliver under a per-`uid:device_id` lock, then answer `{"status":"ok"}` whatever the delivery outcome |
| B2 | `GET /v1/users/developer/webhooks/status` | `routers/users.py:632-656`; `utils/webhooks.py:654-663` | Five toggles (`audio_bytes_websocket` is not reported). **A GET that writes**: a missing toggle is initialised from whether a URL is configured |
| B3 | `GET /v1/users/export?stream=` | `routers/users.py:2724-2759`; `services/users/data_export.py:248-491`; `services/users/data_export_response.py:31-119`; `utils/other/portability_read.py` | DSAR document. `stream=false` returns the complete document in one body. `stream=true` streams with the `"export_complete": true` suffix. Client disconnect cancels the reads |
| Python | `DELETE /v1/joan/{memory_id}/followup-question` | `routers/users.py:882-895`; `utils/llm/followup.py:29-54` | Reads a conversation (`memory_id == '0'` → the in-progress one) and returns `get_llm('followup').invoke(...)` under `track_usage` (`:53-54`). Deletes nothing. **Python-retained** |

`wtype` is the closed set `audio_bytes`, `audio_bytes_websocket`, `realtime_transcript`, `memory_created`, `day_summary`, `button_event` (`models/users.py:11-17`). The per-type routes accept all six; any other value → 422. For every member the name equals the value.

Webhook Redis key bytes. `WebhookType` is a `(str, Enum)`. Under CPython 3.11 (`backend/.python-version` = 3.11.15), formatting such a member in an f-string yields `WebhookType.<name>`, not its value (checked on 3.11.15 and 3.12.13). The routes and readers pass the member, so Python reads and writes:

- `users:{uid}:developer:webhook:WebhookType.<name>` and `users:{uid}:developer:webhook_status:WebhookType.<name>` (`database/redis_db.py:674-693`);
- `dev_webhook_health:{uid}:<value>`, because `webhook_health.py:434,461` formats `wtype.value` explicitly.

Go writes the same bytes as Python. Recorded Python parity fixtures pin the exact key bytes on the wire for every family and all six types; no key format is taken from this text alone. The existing Go `devwebhook` builds the toggle and URL keys as `"users:"+uid+":developer:webhook[_status]:"+string(hook)` (Go `internal/adapters/devwebhook/webhook.go:221,228`); those strings are checked against the recorded fixtures, and corrected if they differ, before B2 serves (request `slice-b-registration.md`).

Ordering: B1a → B1b → B2 → B3. Each sub-slice is a separate lane PR with its own fixtures. A sub-slice whose request (§5) is open serves no route.

## 2. Outbound SSRF and webhook custody (B2)

Reuse Go `internal/adapters/devwebhook` and `internal/platform/safehttp`. B2 extends `devwebhook.Webhook` with `ButtonEvent` and adds one config-validation function. It adds no transport.

| # | Invariant | Mechanism and test |
| --- | --- | --- |
| E1 | Every resolved address must be public, at configuration **and** at every delivery attempt. One private answer refuses the whole host | Config: `net.Resolver.LookupNetIP` + `safehttp.ValidateAddresses`. Delivery: `safehttp.PublicDial` (Go `safehttp/dial.go:22-78`). Test the mixed public+private answer, an empty answer and NXDOMAIN → 400 at config and a synthetic 400 at delivery |
| E2 | Close DNS rebinding: dial only the addresses just validated, never re-resolve | `PublicDial` validates and dials inside one `DialContext`. TLS verifies the URL host. Pooled connections are keyed by host, so a connection never carries a second hostname |
| E3 | Block-list departure from Python: Go refuses all of `2002::/16`, `2001::/23`, `64:ff9b::/96` (outside `2000::/3`), CGNAT, the benchmark and doc ranges, and zoned addresses. Python accepts a 6to4 address with a public embedded IPv4 | Document it as a parity departure (Python 200, Go 400). Recorder cases cover both |
| E4 | No redirects | `CheckRedirect: ErrUseLastResponse` (`devwebhook/webhook.go:137`). A 3xx is a failed attempt, as Python counts it |
| E5 | No proxy from the environment | Literal `http.Transport{}` with `Proxy` nil (Python `trust_env=False`, `http_client.py:549-582`). A test asserts `Proxy == nil` |
| E6 | Bounded time: 2 s connect, 30 s total per request attempt, at most 4 attempts with 1/5/30 s gaps, and the caller's context bounds everything | `devwebhook` Config. Test: an attempt ends at the 30 s total bound |
| E7 | Bounded memory: read at most 64 KiB of any response body, then discard and close | `io.LimitReader` (`devwebhook/post.go:125`). Test: a response larger than 64 KiB is read to at most 64 KiB + 1 bytes |
| E8 | Bounded concurrency: a process-wide pool of 64 delivery slots, of which one uid holds at most 4. Any further wait is bounded by the request context | New per-uid slot cap in `devwebhook`. Test: a uid's 5th concurrent acquire waits while another uid acquires a slot |
| E9 | Nothing secret leaves in a request or a log. The only outbound headers are `Content-Type`, `Idempotency-Key` (=`event_id` for button events) and the `uid` query param (Python's documented contract). Userinfo in the configured URL is sent as Basic auth, as httpx does. Logs and metrics never carry the URL, query, userinfo, uid or remote body. The URL is persisted raw only in the config key and the DLQ entry (`webhook_url[:500]`, as Python) | Observer labels come from closed sets only (`devwebhook/webhook.go` `Observer`). A test greps captured logs for a userinfo/query canary |
| E10 | The config write is atomic and owner-gated: the URL, toggle and health reset go in one `MULTI/EXEC`. The deletion marker is checked before the write (FencedRead) and **re-checked after it**. If it now blocks, Go deletes what it wrote (gp-28 G3.2 pattern applied to Redis) | Test: the marker flips between the write and the re-check → keys are absent afterwards |
| E11 | Button-event delivery: the 2xx response does not depend on the delivery outcome. Same-device gestures stay ordered under the per-`uid:device_id` lock. `event_id` is the Idempotency-Key on every retry. Health, auto-disable at the 100th failure, the breaker and the DLQ follow the existing `devwebhook` rules | Extend the `devwebhook` README table with button-event rows |
| E12 | The status GET's first-time write runs only for an allowed owner, and only `SET`s a toggle that is absent (`SET NX`), so it never overwrites a concurrent enable or disable | Test: an enable that races the status GET is preserved |

## 3. Deletion and export custody

### Deletion (B1)

| # | Invariant |
| --- | --- |
| D1 | Every Firestore mutation runs in `docstore.Fenced` for the caller's uid (gp-28 G2.1). The handler-level read is moved into the same transaction: the missing-target answer is decided on the transactional read, not on an earlier read. Missing targets answer as Python does: summary → 404 and speech sample (unknown person or index) → 404, with no write; person → 204, with the same root owner-index cleanup Python applies when it is non-empty and the GCS prefix purge. AI profile: D7 |
| D2 | Every Redis mutation is owner-conditional. B1a removes `daily-summary:{id}` with a compare-and-delete Lua script, only when the value equals the caller's uid, and only after the Firestore commit. Slice A's visibility `DEL` uses the same helper (request `slice-b-share-index.md`) |
| D3 | The person DELETE transaction also reads `legal_hold_deletion_gates/{uid}` and refuses on a live destructive gate that this request does not own. That is `external_write_fence`'s second authority (`database/legal_holds.py:1026-1048`), which `Fenced` alone does not read. Refusal → 409 `account_gate_busy` with `Retry-After: 2` (`account_gate_http.py:9-20`) |
| D4 | SCA-6131: concurrent person deletes on one account contend on `users/{uid}` (the revoke step writes the root authority and owner index). Go uses `FencedLimited(..., 5)`. Exhausted attempts or `Aborted` → 409 `account_gate_busy` with `Retry-After: 2` (`account_gate_http.py:9-20`), never 500. Go merges revoke and delete into **one** transaction (one root write instead of two transactions). It writes the root doc only when the computed authority, owner-index or recurring-voice update is non-empty. End state equals Python's. The generation rises by ≥1, not exactly 2: an accepted departure, and fixtures compare it monotonically |
| D5 | Speech sample: keep Python's order. The GCS delete is idempotent (`exists` then `delete`) and comes first. The fenced transaction then removes the sample by **value**, read inside the transaction, never by the stale index. A crash between the two leaves a reference to a missing object, and a client retry repairs it fully. The reverse order would leave unreferenced voice audio that no retry can find. The object name is `{uid}/people_profiles/{person_id}/{last}`, built only from the authenticated uid, a person id that exists under that uid, and `last` = the stored path's text after its final `/` (the whole path when it has none), exactly Python's `split('/')[-1]`. Go does not use `path.Base`, which differs for a trailing `/` (`"a/b/"`: Python `""`, `path.Base` `"b"`) and for an empty path (Python `""`, `path.Base` `"."`). Fixtures cover both edge values |
| D6 | Person GCS purge: after the commit, list and delete `{uid}/people_profiles/{person_id}/`. A purge error after the commit returns 500, as Python does; the retry finds the person gone and re-runs the purge. Speaker tags in conversations are **not** cascaded (Python does not cascade). Go matches this, so the stored `person_id` reference stays as it is |
| D7 | AI profile: one fenced update of `users/{uid}` (`ai_user_profile` → delete field). An absent user doc → 404 (a departure from Python's 500; it needs DESIGN OK). After the commit, best-effort `DEL` of the `user_ai_profile` v1 key, only while that cache policy is enabled (`firestore_cache.py:66-77`); a failure is counted, not raised |
| D8 | The gp-28 G3.1 extension to Redis and GCS: every per-tenant key or object that a B1/B2 route writes is erased by the account wipe or expires on its own. Inventory and ask: request `slice-b-wipe-coverage.md` |
| D9 | Speech-sample DELETE departure (needs DESIGN OK). Python's speech-sample transaction reads only the person doc and never answers 409. Go reads the deletion marker and `legal_hold_deletion_gates/{uid}` (FencedRead) before the GCS delete, and again inside the fenced transaction together with the person doc. A refusal at either point → 409 `account_gate_busy` with `Retry-After: 2`; a refusal before the GCS delete changes nothing. Recorder cases mark the 409 as Go-only |

### Export (B3)

| # | Invariant |
| --- | --- |
| X1 | Admission: FencedRead the marker, then take a per-uid single-flight lease (Redis `SET NX` with a TTL, renewed while the export runs). At most one export per uid runs at a time, and a per-process cap bounds concurrent exports. The status for a second concurrent export is decided in request `slice-b-export-admission.md` |
| X2 | Bounded memory: `stream=true` writes each section through a fixed buffer and never holds a whole collection. `stream=false` spools to a scratch with a hard byte cap. Above the cap the export fails closed before headers; the error status is decided in the same request |
| X3 | Completeness and fail-closed: an encrypted field that fails to decrypt aborts the export (`portability_read.py` `verified_encrypted_read`). A missing or malformed retained image aborts before headers in spool mode. In stream mode it aborts without the `export_complete` suffix. Never 200 with a truncated spool-mode body |
| X4 | The deletion fence covers the whole run: re-read the marker at every section boundary. If it now blocks, stop reading, so stream mode ends without the suffix and spool mode fails before headers |
| X5 | Cancellation: a client disconnect cancels the context. Every Firestore iterator and GCS read is closed. No read starts after the disconnect (parity with `data_export_response.py:31-119`) |
| X6 | Headers match Python: `Content-Disposition: attachment; filename="omi-export.json"`, `Cache-Control: private, no-store`, and in stream mode `X-Accel-Buffering: no`. The route is excluded from gzip (`utils/other/response_gzip.py:43`). Nothing from the export body is logged |
| X7 | Key order, section presence (sections omitted when empty) and JSON encoding are byte-equal to Python on the corpus. That includes `indent` and the `_json_default` datetime rendering |

## 4. Reads, writes, cost, implicit state, crash and race

### Per-request cost (before retries; Python → Go)

| Route | Python | Go |
| --- | --- | --- |
| Summary DELETE | 1 doc read, 1 delete, 1 Redis DEL | 1 marker + 1 doc read, 1 delete, 1 Redis EVAL |
| AI profile DELETE | 1 root update, ≤1 Redis DEL | 1 marker + 1 root read, 1 update, ≤1 Redis DEL |
| Speech sample DELETE | 1 person read; GCS exists+delete; txn: 1 read, 2 writes | marker + gate pre-read (D9); GCS exists+delete; txn: marker, person, gate; 2 writes |
| Person DELETE | txn1: marker, gate, root, person + recurring reads, ≤3 writes; txn2: 2 writes; GCS list + N deletes | one txn: marker, gate, root, person + recurring reads, ≤3 writes; GCS list + N deletes |
| Webhook set | DNS lookup; 2–3 Redis writes + health HSET/EXPIRE | 1 marker read; DNS; 1 MULTI; 1 marker re-read |
| Webhook get/enable/disable | 1–3 Redis ops | 1 marker read + same Redis ops |
| Status | 5 GET + ≤5 (GET + SET) | 1 marker read + 5 GET + ≤5 SET NX |
| Button event | 2 Redis GETs; ≤4 attempts × N addresses; health; ≤1 DLQ; ≤1 push | same, bounded by E6–E8 |
| Export | Every owner collection once, plus GCS photo bytes | same reads, plus 1 lease and a marker read per section; spool bounded by X2 |

### Implicit state

| State | Store | Writer → reader | TTL |
| --- | --- | --- | --- |
| Webhook URL and toggle | Redis `users:{uid}:developer:webhook[_status]:WebhookType.<name>` (§1) | B2 config routes, auto-disable → every delivery (`devwebhook`, Python `utils/webhooks.py`) | none (D8) |
| Webhook health and DLQ | Redis `dev_webhook_health:{uid}:<value>`, `dev_webhook_dlq:{uid}` | delivery → support replay | 7 d |
| Breaker and per-device lock | process memory | delivery | idle eviction |
| Recap share index | Redis `daily-summary:{id}` → uid | visibility PATCH, B1a (owner-scoped helper, D2) → shared-recap GET | Slice A |
| AI profile projection | Redis `user_ai_profile` v1 | Python reader → GET | 300 s |
| People generation | `users/{uid}/people_meta/generation` | every People mutation → hint caches | none |
| Export lease | Redis (B3 new) | B3 → B3 | lease TTL |

### Crash and race matrix

| Event | Required result |
| --- | --- |
| The deletion marker commits after admission and before the B1 commit | `Fenced` aborts with `ErrOwnerDeleting`; nothing is written; the shell maps the error per gp-28 G2 |
| Crash after the summary doc delete and before the index DEL | The shared-recap GET finds no doc → 404 (Slice A rule) |
| Two concurrent person deletes on one account (SCA-6131) | The loser retries ≤5 times, then gets 409 with `Retry-After: 2`. Neither shape ever yields a 500 or a partial commit |
| Person delete races a speech-profile replace | The replace's `expected_updated_at` / revoked check fails, so it writes nothing (`database/users.py:1350-1353`) |
| Two concurrent speech-sample deletes at shifting indices | Each removes the value it read. A second remove of the same value is a no-op and still answers ok |
| Crash after the speech-sample GCS delete, before the transaction | A dangling reference remains; a retry at the same index completes it (D5) |
| Crash after the person commit, before the GCS purge | The client retry re-runs the purge (D6). Account wipe step 10 also covers the owner prefix |
| The legal-hold destructive gate is taken during a person delete | The gate read is in the transaction's conflict set: abort, re-read, then 409 with `Retry-After: 2` |
| The marker flips during a webhook config write | Re-check-after-write deletes the keys (E10) |
| An enable races a status first-time init | `SET NX` keeps the enable (E12) |
| DNS changes between config and delivery | Delivery re-validates on every attempt (E1). A now-private target is a synthetic 400: dead-lettered, counted toward auto-disable |
| A delivery attempt reaches the 30 s bound or returns a 3xx | The attempt ends at the bound (E6); the 3xx is not followed (E4) |
| Export: the marker flips mid-stream | Stop at the next section boundary, without the suffix (X4) |
| Export: the client disconnects | Reads stop and the lease is released (X5, X1) |
| Export: the pod dies mid-run | The lease expires by TTL. Stream mode ends without the suffix, and the client must treat that as failed (Python contract) |

### Oracle cases (recorded against Python after registration)

B1a: delete an existing recap / a missing recap / a shared recap, then the shared-recap GET; AI-profile delete when present / absent / with a missing user doc. B1b: delete a middle sample, then an out-of-range index; a stored path with a trailing `/` and an empty stored path (D5); person delete with samples, then GET; person delete of a missing person (204); two concurrent person deletes. B2: set a public / private-resolving / unresolvable / malformed / empty / audio `,5` URL, recording the exact Redis key bytes written for each of the six types; get; enable on unconfigured; disable; status first call versus a later call; button event to 2xx / 400 / 503 then 2xx / a redirect. B3: a small account with an encrypted field, a retained photo, and the frame-request manifest, in both modes.

## 5. Requests

- [`requests/slice-b-speaker-learning-twins.md`](requests/slice-b-speaker-learning-twins.md): Go twins of `revoke_person` and `person_pool.remove_sample` (gates B1b).
- [`requests/slice-b-wipe-coverage.md`](requests/slice-b-wipe-coverage.md): G3.1 coverage of Redis and GCS state that B1/B2 write (gates B2).
- [`requests/slice-b-share-index.md`](requests/slice-b-share-index.md): one owner-conditional share-index helper for B1a and Slice A (gates B1a and Slice A cutover).
- [`requests/slice-b-export-admission.md`](requests/slice-b-export-admission.md): the export single-flight and size-cap statuses (gates B3).
- [`requests/slice-b-registration.md`](requests/slice-b-registration.md): unit, manifest and route-policy registration for B1–B3, and the `devwebhook` key-bytes check before B2 serves.
