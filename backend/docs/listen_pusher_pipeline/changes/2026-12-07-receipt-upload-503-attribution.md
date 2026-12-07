# Receipt-upload final 503s carry a route-scoped reason, branch and memo

Log-only change; no status, body, header, custody or retry behavior changes.

- `POST /v2/capture-receipts/upload` writes exactly one stdout line per final
  503 response: `{"event":"capture_receipt_upload_503","route":"/v2/capture-receipts/upload","status_code":503,"reason":...,
  "branch":...,"memo":...}` with a closed vocabulary. The event is emitted by
  the sync router's existing multipart route class, which wraps the route's
  final answer after every dependency and the handler, so the pre-handler
  coverage limiter and a raised 503 are counted like a returned one. Other
  paths using that route class pass through untouched.
- `_pending()` carries `reason`, `branch` (`conversation`, `coverage`,
  `settle`, `capacity`, `privacy`, `wal_invalid`, `exact_original_write`,
  `limiter`, `-`) and `memo` (`hit`, `miss`, `off`, `-`) on the response object
  that becomes the final answer. A wrapper that replaces the response drops the
  marker, and the event reports `reason=unknown` instead of a stale reason.
- The exact-original handoff catch (both the main and recovery
  `record_wal_handoff.handoff` paths) names the exit by cause rather than
  folding every exception into a write failure: `CapacityExceeded` ->
  `branch=capacity`, `BatchPrivacyBlocked` -> `branch=privacy`, malformed WAL
  (`ValueError` from inspection) -> `branch=wal_invalid`, and any other
  exception -> `branch=exact_original_write`, so the write count stays
  separable from a genuine `audio_coverage_unproven` coverage miss. The 503
  body, headers and client retention are unchanged.
- The limiter exit in `shared_receipt_http.expand_upload` names
  `reason=coverage_limiter_unavailable, branch=limiter`.
- No uid, conversation, recording, request, header, body or audio value is
  emitted; every token is bounded to `[a-z0-9_-]{1,48}` and folds to `unknown`.
- Rollback is removing the event and its marker plumbing.

Why (SCA-7276, following SCA-7236 and SCA-7232): from 02:18 to 09:29 UTC on
2026-12-07 the route returned 1,141 503s; only 105 joined a designed-refusal
trace (101 `audio_coverage_unproven`, four `record_jobs_missing`) and 1,036
stayed unattributed. The existing `sync_record_upload` reason/memo counters
aggregate every caller and carry no route label, and response size cannot
separate the branches (the four failure reasons and the marked wait share one
271-byte response size). This event makes the final route-scoped 503 split
countable against the Cloud Run request-log 503 denominator for the same UTC
window.

Acceptance is the Cloud Logging reconciliation described in SCA-7276: event
count versus the exact-route 503 count, plus reason/branch/memo counts and any
unmatched remainder (kept in the incident count).
