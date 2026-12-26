DESIGN: Port the six small ingestion routers (client telemetry, fleet telemetry, mobile feedback, CSAT, email unsubscribe, announcements; 22 routes) to one Go API unit `telemetry` whose decisions are pure rules, whose tenant writes all pass the deletion fence, and whose metric labels come only from closed sets.

## D4 allowlist audit

At `bc6ed5f363` the seven read candidates below remain pure. The adapter
restricts global point reads to announcements, product CSAT configuration,
telemetry days and channel roster entries. Scans cover announcements,
day shards and the roster. The purge path also scans expired observations
and deduplication records. Tenant dismissals use `ReadTenant`.


At `origin/main` a4d6bca7aa all 22 method/path pairs match. All 25 Python
source manifest entries from gp-14 are unchanged since e9e08bd04a. The
departures T1–T14 below still apply. This slice does not mount routes.

- Read-only candidates are 3, 11, 13–15, 18 and 19. Preserve admin checks and
  token verification. Aggregate reads use the Go roster rules T3 and T14.
- Gate 9 and 16 as writes even though both use GET. Like 1, 2, 8, 10 and 17,
  they can register the caller's platform and device through the shared
  activity writer. Python skips registration for fleet (7). Fleet consumes
  Redis quota and emits metrics. Home rows (2) also updates local metrics.
- All POST, PUT and DELETE routes require the write gate, including the
  unsubscribe POST. The unsubscribe GET only renders confirmation.

The sections below describe the original port and its design decisions.

Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was written at `325ade58b06`). Line numbers below are at that commit, paths relative to `backend/`.

Could not read: production environment values (`ADMIN_KEY`, `LIFECYCLE_EMAIL_SIGNING_SECRET`, `POSTHOG_*`, the `maintenance_notice` flag rule), production traffic, and the shell (`internal/platform/apix`) and harness, which were not on `origin` when this was written.

## Routes

All six routers mount in the `api` role only (`app_roles.py:231-284`, default `roles=API`).

| # | Method and pattern | Auth class | Python | Manifest |
| --- | --- | --- | --- | --- |
| 1 | `POST /v1/telemetry/client/batches` | Firebase user | `routers/client_telemetry.py:85` | yes |
| 2 | `POST /v1/telemetry/home-rows` | Firebase user | `:123` | yes |
| 3 | `GET /v1/telemetry/client/aggregates` | admin key, header `X-Admin-Key` | `:143` | yes |
| 4 | `POST /v1/telemetry/client/ops/seal-day` | admin key, header `x-admin-key` | `:214` | yes |
| 5 | `POST /v1/telemetry/client/ops/purge-expired` | admin key | `:240` | yes |
| 6 | `POST /v1/telemetry/client/ops/enroll-channel` | admin key | `:256` | yes |
| 7 | `POST /v1/telemetry/fleet` | Firebase user | `routers/fleet_telemetry.py:78` | yes |
| 8 | `POST /v1/mobile/feedback` | Firebase user, rate limit `memories:modify` | `routers/mobile_feedback.py:54` | yes |
| 9 | `GET /v1/csat/config` | Firebase user | `routers/csat.py:40` | yes |
| 10 | `POST /v1/csat/ratings` | Firebase user | `routers/csat.py:51` | yes |
| 11 | `GET /email/unsubscribe` | none; signed token in the query | `routers/email_preferences.py:107` | yes (`public`) |
| 12 | `POST /email/unsubscribe` | none; signed token in the query | `:119` | yes (`public`) |
| 13 | `GET /v1/announcements/changelogs` | none | `routers/announcements.py:36` | no |
| 14 | `GET /v1/announcements/features` | none | `:70` | no |
| 15 | `GET /v1/announcements/general` | none | `:90` | no |
| 16 | `GET /v1/announcements/pending` | Firebase user | `:120` | no |
| 17 | `POST /v1/announcements/{announcement_id}/dismiss` | Firebase user | `:183` | no |
| 18 | `GET /v1/announcements/all` | admin key, header `secret-key` (required) | `:250` | no |
| 19 | `GET /v1/announcements/{announcement_id}` | admin key, header `secret-key` | `:271` | no |
| 20 | `POST /v1/announcements` | admin key, header `secret-key` | `:289` | no |
| 21 | `PUT /v1/announcements/{announcement_id}` | admin key, header `secret-key` | `:328` | no |
| 22 | `DELETE /v1/announcements/{announcement_id}` | admin key, header `secret-key` | `:373` | no |

Routes 13 to 22 have no entry in `route_policy_manifest.yaml` (they are on `route_policy_legacy_missing_routes.txt`): their policy is **first stated in Go** (`routes.go`), from the Python dependencies above. Routes 1 to 12 take the manifest's values.

## Python behaviour being replaced

### Client telemetry (`routers/client_telemetry.py`, `config/client_telemetry.py`, `database/client_telemetry.py`, `database/client_telemetry_ops.py`, `database/device_signals.py`)

- **Batch ingest** (route 1). Body bound 128 KiB checked on `content-length` and again on the read body (`routers/client_telemetry.py:59-82`); non-JSON is 422 (`:88-95`). `accept_batch` (`database/client_telemetry.py:114`) validates with `validate_batch` (`config/client_telemetry.py:640`): envelope keys exactly `schema_version`, `batch_id`, `observations`; 1 to 100 observations; each at most 4 KiB as canonical JSON; each with `event_id` (UUID), `occurred_at` (at most 5 minutes ahead, at most 24 hours old), `platform`, `channel`, `family` from closed sets and family-specific `attributes` (nine families, `:697-1068`). Required enums reject (422); descriptive enums fold to `unknown` (`_bucket`, `:549`). Every failure is `{"detail":{"code":"telemetry_invalid","message":…}}`.
- One Firestore transaction (`_accept`, `database/client_telemetry.py:145`) reads the owner's rate document, one dedup document per event, one attempt document per upload attempt, the day documents and day-shard documents the batch touches, and the signal membership and hour-shard documents (`database/device_signals.py:46`); `plan_batch` (`config/client_telemetry.py:1173`) decides; `_write_plan` (`database/client_telemetry.py:211`) writes. Rate limit is 10 batches per owner per 60-second window, stored in Firestore, answered 429 with `Retry-After` before any write. An `event_id` seen within 48 hours with the same content hash is a duplicate (counted, not re-applied); with a different hash the batch is 409 and only the rate document is written. Response: `schema_version`, `batch_id`, `accepted_count`, `duplicate_count`.
- **Home rows** (route 2). Validates `row_count` as an integer 0 to 500 (`routers/client_telemetry.py:133-138`) and raises a pod-local daily peak per uid into two unlabelled counters (`utils/home_rows_metric.py:40`). Nothing is stored.
- **Aggregates** (route 3). `days` 1 to 90 and `channel` in `production|beta|all`; loads each day document and its shard documents, merges shards additively (`database/client_telemetry.py:250`), projects rows and voice rows (`config/client_telemetry.py:1397`), marks the feed `partial` unless every day is sealed, classified and fresh. Voice rows are classified against a channel roster looked up for "owners worth a lookup": a process-local set of recently ingesting uids plus the ids of up to 256 rate documents (`routers/client_telemetry.py:171-197`, `database/client_telemetry.py:58`).
- **Seal day** (route 4) refuses today, a malformed day, and a day whose last acceptance is younger than 15 minutes, then sets `rollup_sealed` (`database/client_telemetry_ops.py:55`, `database/client_telemetry.py:332`). **Purge** (route 5) streams the dedup, observation and attempt collections and deletes up to 300 expired documents from each (`client_telemetry_ops.py:155`). **Enroll** (route 6) writes one roster document keyed by the raw owner id (`:104`).

### Fleet telemetry (`routers/fleet_telemetry.py`, `config/fleet_telemetry.py`, `utils/observability/fleet.py`)

Redis rate limit `rl:telemetry:fleet:{uid}`, 12 per hour, reserved before the body is read; a Redis error is 503 `limiter_unavailable` with `Retry-After: 60` (`routers/fleet_telemetry.py:31-38`). Body: identity encoding only (415), at most 64 KiB (413), read within 10 seconds (408). `validate_summary` (`config/fleet_telemetry.py:72`) checks event, outcome and histogram names against `telemetry/fleet_registry.json`, the whole payload against `telemetry/fleet_schema.json` (JSON Schema 2020-12), the window (positive, at most one hour long, started at most 24 hours ago, ending at most 5 minutes ahead; hour-aligned when a backlog snapshot is present), uniqueness, monotone bucket counts and a total at most 1,000,000; counts above 10,000 are clamped and reported as `clamped: true`. Accepted summaries only add to process-local Prometheus series (`utils/observability/fleet.py:106`). Rejections are `{"detail":{"code":<reason>}}` with one of ten reasons (`config/fleet_telemetry.py:17`) and count `omi_client_telemetry_rejected_total{reason}`.

### Mobile feedback (`routers/mobile_feedback.py`, `models/feedback.py`, `database/feedback.py`)

Validates the body (`models/feedback.py:183-226`), resolves the target (a conversation the caller owns that is not a tombstone, or a recording-session binding under `users/{uid}/recording_sessions/{id}`; `routers/mobile_feedback.py:72-102`), copies six provenance fields from the conversation when present (`:27-46`), and creates `feedback_events/mobile-feedback-{sha256(uid:feedback_id)}` create-only (`database/feedback.py:227-348`). A repeat with identical immutable fields returns `created: false`; a repeat that differs is 409. On first creation it emits the product event `Product Feedback Submitted` through the in-process PostHog client (`routers/mobile_feedback.py:146-169`, `utils/product_telemetry.py:260`).

After admission and before validating feedback fields, Go records platform and device
activity from the request headers using the same fenced, Redis-throttled writer as user
notifications. Malformed JSON produces no activity writes. A recording request that
names its target kind explicitly needs a binding. Only an older request with no target
kind can fall back to a conversation ID when the binding is missing.

### CSAT (`routers/csat.py`, `database/csat.py`)

`GET` returns the normalized singleton `csat_config/product`, defaults when missing or unreadable, cached 60 seconds per process (`database/csat.py:79-123`). `POST` validates platform, score 1 to 5 and revision, trims and clamps `app_version` (32) and `comment` (500), drops the comment when the score is above the configured `comment_max_score`, and creates `csat_ratings/{platform}_{uid}` create-only: 201 with `created: true`, or 409 `{"id":…,"created":false}` when one exists (`routers/csat.py:51-81`, `database/csat.py:126-159`).

### Email unsubscribe (`routers/email_preferences.py`, `utils/email/lifecycle.py`)

The token is `b64url(uid).b64url(HMAC-SHA256(secret, "uid:lifecycle"))` and never expires, by design (`utils/email/lifecycle.py:23-26,81-110`). `GET` verifies and returns a confirm page that posts the token back; it never writes (`routers/email_preferences.py:107-116`). `POST` verifies and merges `email_preferences.lifecycle_opted_out = true` and `lifecycle_opted_out_at` into `users/{uid}` (`utils/email/lifecycle.py:149-159`). Every failure, including a missing signing secret and a failed write, is the same neutral HTML 400.

### Announcements (`routers/announcements.py`, `models/announcement.py`, `database/announcements.py`, `utils/maintenance_notice.py`)

Three public lists filter the root `announcements` collection in memory after an equality query (changelogs by version range or most recent, features by exact app or firmware version, general by creation and expiry time). `pending` (authenticated) filters active announcements by dismissal, time window, trigger, platform, version range, device model and test uids, sorts by priority, and prepends the maintenance notice when the flag rule admits the caller and it is not dismissed (`routers/announcements.py:156-169`). `dismiss` writes `users/{uid}/dismissed_announcements/{id}`. Five admin routes list, read, create, update and soft- or hard-delete announcement documents. A stored document that fails to parse is skipped; a failed query returns an empty list (`database/announcements.py`, every `except Exception`).

### Prod configuration that decides behaviour

- `ADMIN_KEY` unset makes every admin route 403 (`utils/admin_key.py:9`).
- `LIFECYCLE_EMAIL_SIGNING_SECRET` unset makes every unsubscribe token invalid (`utils/email/lifecycle.py:103-106`).
- The maintenance notice is the flag rule `maintenance_notice` in the flag store; absent or inactive is off (`utils/maintenance_notice.py:1-4`).
- `CLIENT_TELEMETRY_TRANSPORT`, `_READER`, `_RETIREMENT` are read by `migration_flags` (`config/client_telemetry.py:445`), which no serving code calls: they decide nothing (see Subtract).

## Subtract: Python not ported

| Python | Evidence | Disposition |
| --- | --- | --- |
| `database/client_telemetry.py:419` `purge_expired_aggregates` | `git grep -w` finds it only in its own file outside `tests/` | not ported; day documents older than 90 days stay hidden by `aggregate_visible` |
| `database/client_telemetry.py:357` `query_aggregates` | only its own file; the route calls `query_is_stale` | not ported |
| `database/client_telemetry.py:448` `observation_visible` | only its own file | not ported |
| `config/client_telemetry.py:445` `migration_flags` and the three `CLIENT_TELEMETRY_*` variables | only its own file | not ported; Go reads none of them |
| `database/client_telemetry.py:94-110` `manual_telemetry_transaction` and `StrictFirestore` branches, `RetryableTransaction` | test-fixture seams inside serving code | not ported; Go has one transaction path |
| `models/announcement.py` `get_changelog_content`, `get_feature_content`, `get_announcement_content`, `ChangelogResponse`, `FeatureResponse`, `AnnouncementListResponse` (the last three used by `routers/users.py` only) | no caller in these routers | not ported |
| `utils/observability/fleet.py:132` `record_upload` and `omi_sync_upload_total` | called from the sync and pusher paths (frozen), not from these routers | stays with its callers' units |
| `database/device_signals.py:90` `load_hour_snapshot` | read side, called from `utils/device_signal_metrics.py` (metrics router) | not this unit; the write side `plan_hour_writes` is ported because it runs inside the batch transaction |
| `utils/email/lifecycle.py:162-263` send ledger and Resend dispatch | used by lifecycle send jobs, not by the two routes | not this unit |
| `routers/client_telemetry.py:182-197` `_ROSTER_HINTS`, `note_roster_hint`, and `recent_owner_ids` | replaced, see Departure T3 | not ported |

## Reads

| Store | Path or key | Route | Access |
| --- | --- | --- | --- |
| Firestore | `account_deletions/{uid}` | every tenant route | first read of `Fenced`/`FencedRead` |
| Firestore | `client_telemetry_rate/{sha256(uid)}` | 1 | `Fenced` |
| Firestore | `client_telemetry_dedup/{sha256(uid\0event_id)}` | 1 | `Fenced`, one per event |
| Firestore | `client_telemetry_attempts/{sha256(uid\0attempt_id)}` | 1 | `Fenced`, one per upload attempt |
| Firestore | `client_telemetry_days/{YYYY-MM-DD}` | 1, 3, 4 | `Fenced` (1); `TelemetryDay` (3), `Global` (4) |
| Firestore | `client_telemetry_day_shards/{day}#s{0..15}` | 1, 3 | `Fenced` (1); `TelemetryDayShards` with `day ==`, kept when the day's manifest names the shard (3) |
| Firestore | `client_telemetry_signal_memberships/{sha256(uid)}-{hour}`, `client_telemetry_signal_hour_shards/{day}-{0..15}` | 1 | `Fenced`, only for `device_signal` and `fallback` observations |
| Firestore | `client_telemetry_channel_roster` (one row, to learn whether it holds any document), `/{actor uid}` | 3 | `ScanGlobal` limit 1; `ReadGlobal` (T14) |
| Firestore | `client_telemetry_dedup`, `client_telemetry_observations` where `expires_at <= now` | 5 | bounded projected scan |
| Firestore | `users/{uid}/conversations/{id}` (fields `recording`, `deleted`, provenance names) | 8 | `Fenced` |
| Firestore | `users/{uid}/recording_sessions/{id}` | 8 | `Fenced` |
| Firestore | `feedback_events/mobile-feedback-{sha256(uid:feedback_id)}` | 8 | `Fenced` |
| Firestore | `csat_config/product` | 9, 10 | `ReadGlobal` behind a 60-second adapter cache, outside the rating transaction |
| Firestore | `csat_ratings/{platform}_{uid}` | 10 | `Fenced` |
| Firestore | `users/{uid}` (existence) | 12 | `Fenced` |
| Firestore | `announcements` (equality queries on `type`, `active`, `app_version`, `firmware_version`) | 13 to 16, 18 | bounded projected scan |
| Firestore | `announcements/{id}` | 17, 19 to 22 | `Fenced` (17); `ReadGlobal` (19 to 22) |
| Firestore | `users/{uid}/dismissed_announcements` | 16 | `FencedRead` child scan |
| Redis | `rl:telemetry:fleet:{uid}` | 7 | the Python Lua script, unchanged |
| Flag store | rule `maintenance_notice` | 16, 17 | port filled by the flags unit (request `omi-flags-port`) |

## Writes

| Store | Path or key | Route | How |
| --- | --- | --- | --- |
| Firestore | `client_telemetry_rate/{…}` | 1 | `Fenced` set; also on a 409 |
| Firestore | `client_telemetry_dedup/{…}`, `client_telemetry_observations/{…}` | 1 | `Fenced` set, one pair per accepted event |
| Firestore | `client_telemetry_attempts/{…}`, `client_telemetry_days/{day}`, `client_telemetry_day_shards/{…}`, the two signal collections | 1 | `Fenced` set, same transaction |
| Firestore | `client_telemetry_days/{day}` | 4 | global transaction |
| Firestore | `client_telemetry_dedup/*`, `client_telemetry_observations/*` (delete) | 5 | global delete, at most 300 each |
| Firestore | `client_telemetry_channel_roster/{owner}` | 6 | global set |
| Firestore | `feedback_events/{…}` | 8 | `Fenced` create |
| Firestore | `csat_ratings/{platform}_{uid}` | 10 | `Fenced` create |
| Firestore | `users/{uid}` fields `email_preferences.lifecycle_opted_out`, `email_preferences.lifecycle_opted_out_at` | 12 | `Fenced` update of an existing document |
| Firestore | `users/{uid}/dismissed_announcements/{id}` | 17 | `Fenced` set |
| Firestore | `announcements/{id}` | 20, 21, 22 | global transaction: create, update, delete |
| Redis | `rl:telemetry:fleet:{uid}` (INCR, EXPIRE) | 7 | Lua script |
| External | PostHog capture, event `Product Feedback Submitted` | 8 | best-effort, in-request, see Implicit state |
| Queue, buckets | none | | |

Stored field names and types are Python's exactly (both runtimes read the same collections during a ramp): the stored structs are unexported in `internal/adapters/telemetrystore` with `firestore` tags. Telemetry timestamps are the ISO strings `iso_z` writes; announcement and feedback timestamps are Firestore timestamps; `csat_ratings.created_at` is integer seconds.

Outside the dedicated day and shard accessors, global reads use `docstore.ReadGlobal` for one document and `docstore.ScanGlobal` for a bounded, projected equality scan; both refuse `users/` and `account_deletions/`. The aggregates route makes one read per day, one scan per day's shards and one read per roster actor; Python makes one read per day, per shard and per owner (`database/client_telemetry.py:303-310`, `client_telemetry_ops.py:144-149`). Global writes for routes 4, 5, 6, 20, 21 and 22 use `docstore.Global` on its allowlisted root collections. The channel roster is the operator's classification record and uses the account id as its document key. `apid`'s builder does not hand out the process metrics registry yet (`requests/builder-dependencies.md`).

## Cost per unit

Firestore document reads (R) and writes (W) per request; `n` events, `u` distinct upload attempts, `d` days (1 or 2), `s` shards touched (at most `min(n,16·d)`), `h` hour buckets with signals.

| Route | Python today | Go | Paid calls |
| --- | --- | --- | --- |
| 1 batch | R `1 + n + u + d + s + (h to 2h)`; W `1 + 2n + u + d + s + (h to 2h)` | the same, plus R 1 (deletion marker) | none |
| 1 batch, rate limited | R as above, W 0 | R 2 (marker, rate), W 0: the limit is decided before the other reads | none |
| 2 home rows | 0 | 0 | none |
| 3 aggregates, `D` days | R `D + shards` + up to 256 rate documents + 1 anchor + one per hinted owner | R `D + shards`, and when the window has voice rows 1 roster row + one per distinct actor in them | none |
| 4 seal | R 2, W 1 | R 1, W 1 | none |
| 5 purge | R every document in three collections on every call; W up to 900 deletes | R up to 600 index-matched rows plus one transactional reread apiece (before retries); W up to 600 deletes | none |
| 6 enroll | W 1 | W 1 | none |
| 7 fleet | Redis 1 script | Redis 1 script | none |
| 8 feedback | R 1 to 3 (binding, conversation, read-back), W 1 | R 1 marker + 1 to 3, W 0 or 1 | PostHog capture, free tier event |
| 9 csat config | R 0 or 1 (60 s cache) | R 0 or 1 (60 s cache) | none |
| 10 csat rating | R 0 or 1, W 1 | R 2 (marker, existing rating) + 1 when the configuration cache is cold, W 0 or 1 | none |
| 11 unsubscribe GET | 0 | 0 | none |
| 12 unsubscribe POST | W 1 | R 2 (marker, user), W 0 or 1 | none |
| 13 to 15 public lists | R one per matching document | the same | none |
| 16 pending | R all dismissals + all active announcements + 0 or 1 | R 1 marker + the same | none |
| 17 dismiss | R 1, W 1 | R 1 marker + 1, W 1 | none |
| 18 to 22 admin | R 1 to 3, W 0 or 1 | 18: R one per returned document; 19: R 1; 20 to 22: R 1, W 0 or 1 | none |

The fenced marker read is the one systematic increase: one read per tenant request, the price of Departure D1. The batch route's own read count dominates it (a 20-event batch reads about 25 documents).

## The production number that would prove it

- Cost: Firestore reads and writes per accepted client-telemetry batch, from the store's accounting series `collection × operation` for the seven `client_telemetry_*` collections divided by `omi_client_telemetry_ingest_events_total{result="accepted"}`, Go against Python over the same hour.
- Correctness: the aggregates feed for a sealed day read through Go equals the same day read through Python (`rows` and `voice_rows` identical), and `omi_api_requests_total{unit="telemetry",reason="unknown"}` stays at zero.
- Contention: the transaction retry rate on `client_telemetry_days/{day}` (attempts per committed batch). Every batch of every owner writes the same day document, so this is the number that says whether ingestion is cheap at volume; it is Python's stored shape and this port does not change it.

## Per-route validation, storage and series

Validation tables for route 1 are **generated**, not copied: `internal/api/telemetry/rules/gen/gen_tables.py` imports `config.client_telemetry` and writes `rules/tables_gen.go` (every `frozenset`, alias map, tuple and limit, as functions with exhaustive `switch` membership, because the tree forbids package globals). The file's header records the SHA-256 of the Python source; `TestGeneratedTablesMatchPythonSource` recomputes it from `backend/config/client_telemetry.py` and fails when Python changed without a regeneration. `docs/ports/telemetry/sources.yaml` lists the same path for the port-drift hook. The fleet contract is not generated: Go embeds byte copies of `backend/telemetry/fleet_schema.json` and `fleet_registry.json` and evaluates the schema with a small interpreter for the 18 keywords it uses; `TestFleetContractCopiesMatchPython` compares the copies with the Python files.

Prometheus series this unit owns (label values only from the closed sets named):

| Metric | Labels | Values | Series |
| --- | --- | --- | --- |
| `omi_client_telemetry_ingest_events_total` | `result` | `accepted`, `invalid`, `too_large`, `conflict`, `rate_limited`, `unavailable`, `truncated`, `stale`, `sealed`, `purged`, `enrolled` (`forbidden` moves to the shell's request counter) | 11 |
| `omi_home_rows_user_day_sum_total`, `omi_home_rows_user_day_count_total` | none | | 2 |
| `omi_client_telemetry_rejected_total` | `reason` | the ten fleet reasons | 10 |
| `omi_client_events_total` | `event`, `outcome`, `platform`, `build_channel` | 91 registry pairs × 5 × 3 | 1,365 |
| `omi_client_<histogram>_bucket`, `_count` | `platform`, `build_channel`, `le` | six registry histograms | bounded by the registry |
| `omi_client_sync_backlog_*`, `omi_client_pendant_ring_*`, `omi_client_sync_backlog_snapshots_total`, `omi_client_pendant_ring_transfer_pass_total` | `platform`, `build_channel`, `build_band` or `drain_cohort`, `fw_band`, `le`, `outcome` | registry sets; `build_band` is a registry build, `older` or `unknown` | bounded by the registry |
| `omi_client_upload_files_reports_total`, `omi_client_upload_files_total`, `omi_client_upload_files_phones_total` | `platform`, `build_channel`, `state` | registry `upload_files` states | bounded by the registry |
| `omi_telemetry_product_event_total` (new) | `result` | `sent`, `failed`, `not_configured` | 3 |
| `omi_announcements_store_fault_served_empty_total` (new, T8) | none | | 1 |

Python's own bound for the fleet families is `max_series()` = 9,330 at this commit (`config/fleet_telemetry.py:53`, evaluated with the worktree's interpreter; it counts Python's `_created` series, which Go does not emit). The Go adapter computes its own bound from the embedded registry (7,371: Python's formula without the `_created` series and the server-observed upload series) and `TestFleetSeriesStayWithinTheRegistryBound` records every beacon the validator can admit and asserts the exposed series equal that bound and stay under Python's. An event, outcome, histogram, platform or channel outside the registry never becomes a label: the request is refused with the declared reason (`unknown_event`, `unknown_outcome`, `unknown_histogram`, `invalid_schema`) and only `omi_client_telemetry_rejected_total{reason}` moves. That is already Python's behaviour (`config/fleet_telemetry.py:79-92`), so it is parity, not a departure. For client telemetry the same holds through `_enum` (422) and `_bucket` (folds to `unknown`), and nothing from a client batch is a Prometheus label at all.

HTTP request metrics are the shell's (`omi_api_requests_total{unit,route,method,status_class,reason}`); the unit's reasons are in `reasons.go`.

## Implicit state

| State | Python | Go |
| --- | --- | --- |
| Executor submissions (`utils.executors` in `client_telemetry.py:30` and `fleet_telemetry.py:14`) | Seven `run_blocking(db_executor|critical_executor, …)` sites (`client_telemetry.py:97,161,232,248,275`; `fleet_telemetry.py:80,82`). Each is **awaited**: it moves blocking I/O off the event loop and the response waits for it. None outlives the request. | Every site is an **in-request** call through a port. No queue job is needed and none is added. |
| PostHog capture after the feedback write (`mobile_feedback.py:146`) | Queued in the client library's background thread with `max_retries=0`; lost if the pod dies before the flush. | In-request, best-effort, bounded by its own short timeout, identity `call.Operation("feedback-product-event")` so a client retry does not double count. Counted by `omi_telemetry_product_event_total{result}`. Never fails the request. At-most-once in both runtimes; no work outlives the request. |
| Home-row peaks (`utils/home_rows_metric.py:32`, a module dict and lock) | Pod-local, capped at 50,000 keys, fail-open, double counts a user who hits two pods (`:1-7`). | The same, owned explicitly: one `HomeRows` value built in the mount file, a mutex and a map inside the adapter, the day taken from the injected clock. Declared at-most-once and pod-local. |
| Fleet counters and histogram deltas (`utils/observability/fleet.py`, module collectors) | Process-local Prometheus state; no persistence (`routers/fleet_telemetry.py:1`). | The same series, registered once in the mount file. Until the builder hands out the process registry they sit on a registry of their own and are not scraped (`requests/builder-dependencies.md`). |
| Ingest result counter (`utils/client_telemetry_metrics.py`) | Process-local; "accepted counters live in Firestore, not here". | The same. |
| Roster hints (`client_telemetry.py:182`, a module set cleared at 512 entries) | Which owners get a roster lookup depends on which pod served their ingest. | Removed (T3): the roster is read for exactly the actors present in the rows being returned. |
| CSAT config cache (`database/csat.py:118`, 60 s process cache) | Admin edits appear within 60 s per pod. | One cached value in the adapter with the injected clock, same 60 s; key `csat_config/product`, owner the adapter instance, epoch the fetch time. An unreadable document is the defaults and is not cached. A stale value changes copy text and the comment threshold only. |
| App-build label cache (`utils/product_metrics.py:95`, at most 128 distinct builds per process) | Bounds metric cardinality; the feedback route uses it only to derive the stored `app_build`. | Not process state: the stored value is derived per request by the pure rule. Past 128 distinct builds Python stores `unknown` and Go stores the real build (T6). |
| Maintenance-notice parse cache (`utils/maintenance_notice.py`, `lru_cache`) | Parses a payload once per process. | Pure rule, parsed per request; the flag snapshot is the flags unit's state. |
| Unsubscribe signing key | `LIFECYCLE_EMAIL_SIGNING_SECRET`, read per call. | Read once through `b.Env` in the mount file into the unit's config; an empty key refuses every token, as Python does. |
| Unsubscribe token expiry | None, by design (`utils/email/lifecycle.py:23-26`): a link in an old email must keep working. | None. There is no expired case; the oracle covers valid, tampered signature, tampered uid, wrong purpose, undecodable and missing. A leaked token can only opt its owner out of lifecycle mail. |
| Clock | `datetime.now` in validation, rate windows, retention and seal checks. | `clock.Clock`, read once per request and passed to the rules as a value. |
| Write order inside the batch | One transaction; no order dependence. | One `Fenced` transaction. |
| Day-document size guard (`database/client_telemetry.py:223`, `len(repr(document)) > 900_000`) | A proxy for the 1 MiB document limit using Python's `repr`. | The same threshold on the canonical JSON length of the document. The proxy differs by a few percent; the store's own `DocumentSizeError` is the real limit and maps to the same 503. |

## Crash and race table

| Step | Durable at that point | Who finishes | A retry sees | A concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| Batch: process dies before the transaction commits | nothing | the client (no 200 was sent) | a clean first attempt | nothing of this batch |
| Batch: commit succeeded, response lost | rate, dedup, observations, attempts, days, shards, signals, atomically | the client retries the same `batch_id` | every event is a duplicate: `accepted_count 0`, `duplicate_count n`, no counter moves (the rate document counts the retry) | see next row |
| Batch: marker written while the transaction runs | Firestore aborts and reruns the callback; the rerun reads the marker and refuses | nobody: the batch is refused with the shell's gate response | the same refusal | no write after the marker (D1). Python has no marker read in this transaction (`database/client_telemetry.py:145-208`) |
| Batch: two batches of one owner in the same window | the rate document is read in both transactions | Firestore serialises them | the second sees the first's count | n/a |
| Batch: same `event_id` in two concurrent batches | the dedup document is read in both | Firestore aborts one; its rerun sees the other's dedup row | duplicate or 409 by content hash | n/a |
| Batch: batches of different owners on one day | both write `client_telemetry_days/{day}` and maybe one shard | Firestore retries the loser; counters never lose an increment | n/a | n/a |
| Is client telemetry at-most-once? | **No.** A batch is acknowledged only after its transaction commits (`routers/client_telemetry.py:97-120`), the client retries on anything else, and the 48-hour dedup makes the retry safe: effectively once per `event_id`. | | | |
| Fleet summary accepted, pod dies before the next scrape | nothing | nobody | a client retry adds the counts again (no dedup) | n/a: no tenant data |
| Is fleet telemetry at-most-once? | **Yes, by design**: "No event-level persistence" (`routers/fleet_telemetry.py:1`), process-local counters (`utils/observability/fleet.py:14-22`); a duplicate submission double counts, bounded by the 12-per-hour limit and the 10,000 clamp. Go keeps this explicitly. Home rows likewise (`utils/home_rows_metric.py:1-7`). | | | |
| Fleet: Redis slot reserved, then validation fails | the slot is spent | nobody; Python does not refund it either (`routers/fleet_telemetry.py:80-82`) | one fewer request this hour | n/a |
| Feedback: create committed, process dies before the product event | the feedback row | nobody: the event is lost in both runtimes | `created: false`, no event (it is emitted only on creation) | the row is the deletion job's to remove; no event is sent for a blocked owner |
| Feedback: duplicate submission, same `feedback_id` | one row (create-only inside the transaction) | n/a | identical payload → 201 `created: false`; different → 409 | refused by the fence |
| CSAT: two submissions race | one row | Firestore aborts one transaction; its rerun reads the existing row | 409 with the existing id | refused by the fence |
| Unsubscribe link replayed | the opt-out flag | n/a | 200 again; the timestamp is refreshed (Python does the same) | no write; the page still confirms (T2) |
| Unsubscribe: token for an account that no longer exists | nothing | n/a | 200 each time, no document created (T1) | n/a |
| Dismiss: announcement deleted between the existence check and the write | Go reads the announcement inside the same fenced transaction; a global document is not locked against an admin delete, so a dismissal of a just-deleted id can land. It is harmless (the id is never listed again). | | 200 again | refused by the fence |
| Announcement edited while being listed | A list is a non-transactional query: each returned document is one committed version; the list may mix versions across documents. Sorting and filtering run on what was read. Same in both runtimes. | | | |
| Announcement created twice concurrently | Go: one create wins, the other is 409 (T4). Python: both pass the existence check and the later `set` overwrites. | | 409 | n/a |
| Announcement updated and deleted concurrently | Go: read, update and re-read are one transaction, so the update is 404 or applies before the delete. Python: an update after the delete is caught as `NotFound` → 404; an update racing a soft delete can interleave field-wise in either runtime. | | | |
| Seal: batch accepted between the freshness check and the seal | Go: check and write are one transaction, so the seal reruns and sees the new `last_accepted_at` (409). Python reads outside the transaction (`client_telemetry_ops.py:80-93`) and can seal over a fresh batch. | the operator reseals later | 409 until 15 minutes quiet | n/a |
| Purge: dies midway | the deletes already made | the next run | fewer expired rows | n/a |

Custody: this unit hands no work to another actor and holds none. Every write is decided from documents read in the same transaction; no absence is treated as proof of anything except "no row yet" inside that transaction.

## Departures from Python

Shared departures that have an instance here: **D1** (cases below), **D3** (`reasons.go`; store faults that Python swallows are counted), **D4** (routes 13 to 22 get a policy), **D6** (Python logs the uid at `routers/client_telemetry.py:109-114`, `database/client_telemetry.py:138`, `routers/csat.py:75`, `database/announcements.py` warnings; Go logs none), **D9**, **D10**.

| Id | Python | Go | Why healthier | Case |
| --- | --- | --- | --- | --- |
| D1 | No deletion-marker read in the batch transaction (`database/client_telemetry.py:145`), the feedback create (`database/feedback.py:205-207`), the CSAT create (`database/csat.py:154-156`) or the dismissal set (`database/announcements.py`, `dismiss_announcement`); the gate is only the auth dependency, before the handler runs | Each is one `docstore.Fenced` transaction; a blocked owner gets the shell's gate response and nothing is written | the write and "not being deleted" are one atomic step | `telemetry-d1-batch-owner-deleting`, `telemetry-d1-feedback-owner-deleting`, `telemetry-d1-csat-rating-owner-deleting`, `telemetry-d1-dismiss-owner-deleting`, `telemetry-d1-pending-owner-deleting`; emulator: `TestAcceptRefusesAnOwnerBeingDeletedAndWritesNothing`, `TestTenantWritesRefuseAnOwnerBeingDeleted` |
| T1 | `set_lifecycle_opted_out` merges into `users/{uid}` whether or not the document exists (`utils/email/lifecycle.py:149-159`) | Go updates only an existing user document and rotates its privacy memo in the same transaction; with no user document it writes nothing and returns the same 200 page | a link kept in an old mailbox cannot create a user document for an account that is gone; senders already treat a missing document as opted out (`:143-144`) | `telemetry-t1-unsubscribe-no-user-document`; emulator: `TestOptOutWritesOnlyToAUserDocumentThatExists` |
| T2 | The same write runs for an owner whose deletion marker blocks | no write; the same 200 page | D1 for a route whose caller is identified by token | `telemetry-t2-unsubscribe-owner-deleting` |
| T3 | Roster lookups cover process-local hints plus the ids of up to 256 rate documents, which are hashes while the roster is keyed by raw owner id (`routers/client_telemetry.py:185-189`, `database/client_telemetry.py:58-71`, `client_telemetry_ops.py:118-124`) | the roster is read for exactly the distinct `actor_id`s of the voice rows in the window | the same request gives the same answer on every pod; no collection scan | `telemetry-t3-aggregates-roster-by-row-actor`; `TestAggregatesReadTheRosterForTheActorsOfTheRows` |
| T4 | Create is read-then-`set` (`routers/announcements.py:306-324`) | one transaction with create semantics: the loser of a race is 409 | no silent overwrite | sequential parity `telemetry-announcements-create-duplicate`. The adapter emulator test covers sequential conflict and persistence |
| T5 | Seal checks freshness outside the sealing transaction (`client_telemetry_ops.py:80-93`) | check and seal in one transaction | no seal over an in-flight batch | sequential parity `telemetry-seal-day-recent-acceptance`; the decision is `TestSealCheckRefusesUnsettledMalformedAndFreshDays`. The adapter emulator test covers sequential conflict and persistence |
| T6 | Stored `app_build` falls to `unknown` once the process has seen 128 distinct builds (`utils/product_metrics.py:140-146`) | always the value derived from the request | the stored value does not depend on pod history | `TestAppBuildDoesNotDependOnProcessHistory` (no parity case: a fresh Python process agrees with Go) |
| T7 | Purge streams three whole collections per call and counts `client_telemetry_attempts`, whose documents carry no `expires_at` and are never deleted (`client_telemetry_ops.py:170-194`) | a bounded query `expires_at <= now` on the two collections that have the field, the expiry rechecked by the pure rule before each delete; the response keeps all three keys with `client_telemetry_attempts: 0` | read cost is bounded by the batch size, not the collection | `telemetry-purge-expired-deletes-only-expired` (same response and `firestore_after`; the cost column shows the difference) |
| T8 | A failed announcements query or dismissal read is logged and served as an empty list or "not dismissed" (`database/announcements.py`, every `except Exception`) | the same wire response, counted on `omi_announcements_store_fault_served_empty_total` (`apix.Output` carries no reason, so the count is the unit's own series) | the outage is countable without changing what released apps receive | `TestPendingAnnouncementsCountAStoreFaultServedEmpty` |
| T9 | Non-JSON literals `NaN`, `Infinity` in a batch body are parsed by `json.loads` and then rejected by a field rule with a field-specific message | rejected as `request body is not valid JSON` | same status and code (`422 telemetry_invalid`); Go's decoder does not admit non-JSON | `TestBatchBodyWithANonJSONLiteralIsNotJSON` (no parity case: `parity-case/v1` carries a JSON body only) |
| T10 | Enroll returns the stored document, which holds a `datetime`, through `JSONResponse` (`routers/client_telemetry.py:280`, `database/client_telemetry_ops.py:120`) | `200` with `owner`, `channel` and `updated_at` as an ISO string | the operator gets the receipt of the write that was made | `telemetry-t10-enroll-channel-beta` |
| T11 | FastAPI validates the declared query, header and body parameters before the handler compares the key (`routers/client_telemetry.py:144-150`, `routers/announcements.py:290-303`), so a malformed request with no valid key is answered `422` | the shell authenticates first: no valid key is `403` whatever the body | validation detail is given only to an authenticated operator | `telemetry-t11-aggregates-malformed-and-unauthenticated`, `telemetry-t11-admin-create-malformed-and-unauthenticated` |
| T12 | Store errors in the announcement admin routes and the dismissal are not caught (`routers/announcements.py:183-211`, `:250-396`); a create id that is blank goes to the store as given | a store fault is `503` with the declared reason `announcement_unavailable`; a blank create id is `422` | a fault is countable and retryable; no document under a blank id | `telemetry-t12-admin-create-blank-id`; `TestAdminUpdateAnswersMissingBeforeEmpty`, `TestDismissNeedsAnAnnouncementOrANoticeID` |
| T13 | The batch transaction reads the attempt and aggregate documents before it knows the owner is over the rate limit (`database/client_telemetry.py:145-208`) | the rate document is read and checked first; a limited owner costs two reads | the limit bounds the cost of the request it refuses | `telemetry-batch-rate-limited` (same response; the cost column shows the difference); `TestNextRateLimitsTheEleventhBatchOfAWindow` |
| T14 | The roster counts as seeded when `client_telemetry_channel_roster/__anchor__` exists (`database/client_telemetry_ops.py:144`); nothing writes that document | seeded when the collection holds any document, which is the rule the function's own comment states | the store reserves ids of the form `__x__` (the emulator refuses both the read and the write with `InvalidArgument`), so the anchor cannot exist | `telemetry-t3-aggregates-roster-by-row-actor`; emulator: `TestAggregatesAreReadBackThroughDaysAndRoster` |

Not a departure: unknown telemetry names. See "Per-route validation": both runtimes refuse or fold them and neither creates a series.

Approximations the vectors do not cover, stated so nobody reads parity into them: ISO week dates (`2026-W50-4`) in announcement timestamps are refused where pydantic accepts them; the `le_seconds` floats in the aggregates response are formatted by Go's JSON encoder (`1.0` in Python is `1` in Go); a request whose `Content-Length` is not an integer is answered by the HTTP server, not the unit.

Open points, filed as requests rather than decided here: `requests/apix-shapes.md` (HTML bodies, per-route admin denial bodies and header names, unit-defined 413 bodies, the manifest's auth class for the feedback route), `requests/builder-dependencies.md`, `requests/omi-flags-port.md`, `requests/rules-crypto-allowlist.md`.

## Decision

Two shapes were considered.

**A. Six units**, one per Python router (`internal/api/clienttelemetry`, `fleettelemetry`, …), each with its own adapter and mount file. Clean boundaries, but six registration files, six reason sets and six READMEs for 22 routes and about 1,100 router lines, and the brief assigns one unit, one adapter and one mount file.

**B. One unit, six surfaces** (chosen). `internal/api/telemetry` is one package with one file group per surface and one `rules` package holding every decision:

```
internal/api/telemetry/
  unit.go        Unit(Ports, Config, clock.Clock) (apix.Unit, error); the embedded fleet contract
  routes.go      22 apix.Route values with full Policy
  ports.go       Batches, Aggregates, Operations, FleetLimiter, Metrics, Feedback, ProductEvents,
                 CSAT, Preferences, Announcements, AnnouncementAdmin, Notices
                 (each ≤ 6 methods; every context-taking method takes apix.Call)
  handlers_client.go, handlers_fleet.go, handlers_user.go,
  handlers_announcements.go, handlers_admin.go      thin: decode, rules, ports, encode
  decode.go      the pydantic-shaped body and query decoders
  token.go       the unsubscribe token (HMAC) and its pages
  wire.go        unexported JSON structs; decode/encode only
  reasons.go     Reason constants and Reasons()
  rules/         canonical JSON and hashing inputs, batch validation (generated tables),
                 batch planning, aggregate projection, signal hours, fleet schema and window,
                 feedback, CSAT, versions and announcement targeting, notice payload,
                 the stored document shapes; gen/ holds the Python vector generators
internal/adapters/telemetrystore/
  store.go, batches.go, feedback.go, announcements.go   docstore (fenced transactions, global reads and scans)
  limiter.go                                            redisx; product events; NoNotices
  metrics.go                                            Prometheus and the home-row peaks, in-process
cmd/apid/mount_telemetry.go                             builds the unit from the builder
```

Domain types carry no JSON or Firestore tags; `wire.go` and the adapter's `stored…` structs are the only translations. The batch transaction is the one non-trivial port: the family gives the adapter a pure `plan` function (`rules.PlanBatch`) and the adapter owns the read set and the writes, so the decision is testable as a table and the transaction as an emulator test. SHA-256 and HMAC are not on the `rules` import allowlist, so hashing is a function parameter of the rules that need it (`rules.Digest func([]byte) string`), supplied by the family from `crypto/sha256`; request `rules-crypto-allowlist` asks for the direct import.

Why B: the surfaces share the auth classes, the error body for telemetry (`{"code","message"}`), the clock and the metric adapter; one reason set keeps the request-series count small (22 routes × about 30 reasons, before the shell's own); and the registration rule is one file per unit.
