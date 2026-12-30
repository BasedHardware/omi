# Memory, task, and conversation list reads

## Decision and contract

Use an indexed **candidate** gate over existing required canonical fields, with
page-sized keyset batches. Do not create a second visibility authority or a
separately maintained list collection. The released row policy, identity checks,
device/archive scope, lineage resolution, historical suppression, and response
serialization remain authoritative (INV-MEM-1, INV-MEM-3, INV-MEM-5).

The default-off `OMI_INDEXED_LIST_READS_ENABLED` switch enables the candidate gate,
adaptive canonical batch sizing, and the main conversation list's slim field mask.
An unset/false switch restores the previous query builders and batch sizes.
Deadline enforcement and sibling-route budget coverage are correctness fixes and
remain enabled independently of this optimization switch.

Released canonical candidates are the sorted union of:

- Active, processed Short-term/Long-term rows whose source state is active **or missing**.
- When pending processing is requested: active, source-active, pending Short-term
  rows with `promotion.required == true`.

Each branch uses an explicit repository query spec and composite index. Merge at
most one bounded window from each branch by `updated_at DESC, __name__ ASC`, then
apply the unchanged row policy. Both queries resume from the same existing raw
keyset. Mutations moving an item between branches cannot duplicate its identity
within a window. Partial branches contribute only a prefix proven by every branch's
frontier; an unread branch cannot establish a complete prefix.

**Expiry is not a query exclusion.** Current released policy retains processed
Short-term rows after expiry pending adjudication. A pending expired row with
required processing also remains eligible. An expiry-only gate would silently
change visibility. Source `missing` is also readable under the existing policy;
source tombstones and purges are excluded. Absent required fields already fail
MemoryItem validation; optional missing promotion fields still admit processed rows.

Explicit Archive and temporal history/all views retain the existing raw query.
Archive can admit pending Archive rows without required processing, so it must
not use the default candidate gate. Ledger history keeps
its separate reader. The developer memory adapter and `_parity_memory_payload`
are unchanged. Existing signed `uml` tokens, JSON arrays, legacy visible offsets,
capability headers, and next-cursor/truncation rules remain in place. Legacy
`limit=5000` still receives the existing 500-row route cap; offsets retain their
existing 5000-row compatibility window and visible-row slicing.

## Read and write economics

For the measured 1,878 stored / 348 visible account, full raw enumeration has
5.40x amplification; 100 uniformly distributed visible rows would require about
540 raw reads. Holding 348 visible rows in a 2,600-row account raises that to
7.47x, or about 747 reads per 100 visible rows. A hidden prefix can be worse:
2,252 rejected candidates before 348 visible rows costs 2,352 raw downloads to
reach the first 100 visible rows.

The hermetic 2,600-row regression has 1,913 expired pending rows without required
processing, 339 tombstones, and 348 processed visible rows. Complete canonical
enumeration downloads 348 documents instead of 2,600 (86.6% fewer). A 100-row
canonical cursor page plus lookahead downloads 101 candidates; an empty pending
query adds Firestore's one-read minimum, for 102 document-read charges before
historical, authority, and lineage reads. Index-entry read charges, where
applicable, add one read per 1,000 index entries; confirm the actual plan with
Query Explain during rollout. These are document-read economics, not a claim
of complete request billing. See [Firestore pricing](https://firebase.google.com/docs/firestore/pricing). With both branches populated a window can download
up to twice its requested candidate count. Remaining review, archive, device,
malformed-payload, and lineage exclusions can still amplify candidate reads:
348 is fixture evidence, not a guarantee that every account costs exactly its
visible count. Processed expired rows are deliberately retained.

A new materialized `list_gate` would require complete mutation coverage, state
repair/backfill, and a stale-gate migration protocol while preserving account
availability. Existing required fields already express this safe coarse gate,
so that additional document-write and migration burden is unnecessary. The two
composites add up to two scalar index entries per document with the indexed
fields; Firestore maintains them on existing mutations. There are no additional
application document writes, projection writes, or scheduled expiry writes.
Index storage/fan-out still has a cost. Existing documents enter indexes through
Firestore's index build, without an application backfill prerequisite.

A separate canonical slim projection would add write synchronization and
validation risk while the released memory response still needs full content and
provenance. Cursor protocol changes would strand old clients. Budget tuning
alone would retain scan amplification and cannot stop SDK retries from extending
a per-attempt timeout. These are not the chosen solution.

## Sibling paths and deadlines

Developer API/MCP caching, offset bounds and route outcome measurement are documented in
[external list reads](external-list-reads.md); their default-on kill switches are independent of the
indexed-list rollout above.

Every budgeted Firestore stream, batch get, document get, and action-item count
RPC disables SDK retries; the supplied remaining timeout must bound the whole
attempt. Completed stream prefixes are retained when a deadline interrupts a
materialized read. Other provider failures retain their existing error behavior.

Developer action-item lists and both action-item ID modes now share the same
request-start deadline and document allowance as the other list routes. Their
existing bare-array/object bodies stay unchanged; partial results carry
`X-Omi-List-Truncated: true`. ID consumers must not treat a marked partial census
as proof of deletion. Unbudgeted export/deletion callers retain complete scans.

## Mobile Home conversation compatibility

The existing `/v1/home/feed` card uses a bounded preview from the notes gist or
overview. The conversation list's discarded and deferred previews show the
spoken words. The Home list uses the same encrypted display codec for a separate
revision-bound receipt with owner speech, speech span, and a preview prefix
when needed. The list formatter continues to apply the existing 160-character
preview rule. The Daily Recap background section also opts in and requires
explicit negative owner-speech evidence to include a row. The day drill-in
continues to request full rows.

Projection requires the serving switch, the client header
`X-Omi-Home-List-Transcript: 1`, and account admission by either setting below.

- `OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS` takes a comma-separated list
  of full lowercase SHA-256 hex digests of authenticated UIDs (UTF-8).
- `OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT` admits accounts whose stable, independently
  salted UID bucket falls below the percentage. Unset, malformed or out-of-range
  values add no accounts. At 100 every account qualifies.

Other accounts use the full reader without a projection probe or compact
hydration. Admission is independent of the Home visibility-index cutoff.

A compact row omits `transcript_segments` and includes `home_list_transcript_evidence`.
For an admitted account, missing, stale, or ineligible rows use full-document
hydration by ID. A newer snapshot can keep its place if its ordering and query
fields match and it still passes visibility. If that cannot be established,
the reader replays the full scan for that page (or the affected branch of a
hybrid page) under the same request budget. The list meter's `docs` includes
the projected scan, hydration reads, and full replay work including charged
offsets. `storage_rows` reports pagination advances from the resulting scan.
Detail fetches still hydrate the transcript. Receipt construction is limited to inline
private transcripts, and locked rows keep the existing redaction.

Published builds without this capability send the legacy wire:

| Platform | Evidence | List contract |
| --- | --- | --- |
| iOS | U.S. App Store lookup reported 1.0.597 on 2026-11-24. The tagged 1.0.577/1520 source at `e2924da5a762` uses transcript segments for both owner speech and previews. | Full |
| Android | The Nov 23 Release investigation records 1.0.573 production with 1.0.595 staged at 1% in its observation window. The 1.0.573/1502 and /1504 tags at `a98115af12f5` and the 1.0.577/1516 tag at `54584f3d7e2e` use transcript segments for both. | Full |
| Candidate iOS and Android builds | Build from source containing the Home capability and verify its exact version, build ID and serving revision in Release. | Eligible for a canary after verification |
| Other callers and unknown builds | No recognized capability. The [support policy](../../../contracts/client-compat/support-policy.json) has no enforced minimum build. | Full |

The public [App Store listing](https://apps.apple.com/us/app/omi-smart-meeting-notes/id6502156163)
does not identify the binary build. The public [Google Play listing](https://play.google.com/store/apps/details?id=com.friend.ios)
does not identify the production or staged build codes. Use App Store Connect
and Play Console receipts before graduating the rollout.

### Owners affected by slow first pages

For each UTC day, count distinct `owner_alias` values in
`event=slow_home_first_page`, grouped by `utc_day`. Count events separately
to see repeat requests. Filter `status=200` to match the Python
`conversation_list_read` meter for default Home, no offset or cursor and integer
`total_ms > 10000`. Both indexed and legacy pages count, including truncated
pages. Known list 503 exits, including marker failures, emit at WARNING
so they survive stdout INFO sampling. Search both streams by event name.
The timer excludes serialization, delivery and failures before the reader starts.

For standard first pages filter on `limit=50`. Split by `v1_projection`, which
records whether the reader entered the projected scan, even if it produced
no rows. `v1_refill_rows` counts attempts to hydrate missing evidence and
`v1_replay=True` means the reader started a full-page fallback. Neither
the client header alone nor a zero compact-row count identifies the read path.
`reason=deadline_queries` means a truncated page used late marker queries.
It does not identify which operation consumed the budget. Check `exhaustion`,
`sdk_deadline` and the worker timings below. A dash means no recorded cause.

`scan_ms` is time pulling and filtering candidate batches, including both visible
and hidden rows. If a scan is still waiting at the response deadline, the
measurement includes the wait through the snapshot. `marker_ms` covers
nonempty deletion checks and retries.
The rest of `total_ms` includes executor waits, work outside those batches,
hydration and page preparation. Durations are rounded down to milliseconds.
The read and finish queue timers run from dispatch until worker entry or cancellation.
The synchronous SDK probe counts document gets, batches and queries inside
those workers. Each `reads` entry gives kind, cumulative SDK wait in ms, first
result wait in ms and a bit for still waiting at the snapshot. A first result
can be an empty end or error. Consumer pauses between results do not count.
`longest_ms` includes any entries beyond the first 128, counted in `omitted`.
`marker_retries` counts explicit retries that reached the read after reserving
the document budget. SDK transport retries and connection acquisition are
opaque and included in wait time. Never add these times to overlapping
phase totals. Use aggregates only. Successful pages still log at INFO, so
raw event counts across the two severities cannot give a failure rate.

The alias is a 128-bit HMAC-SHA256 prefix under a purpose-specific UTC day key
derived from the existing `ENCRYPTION_SECRET`. If the alias is unavailable,
successful pages skip the event and 503s omit the alias and day. Exclude
alias-free events from owner counts. A failed timing snapshot emits
`timings=unavailable` without exception data.
Report aggregates only. Do not sum distinct counts across days or key rotations
to estimate unique owners across those boundaries.

## Coordinator rollout

1. Apply the generated index manifest through the repository's schema workflow;
   require both new composites READY before enabling the switch.
2. Ship with the switch unset. David approved the guarded ramp to 100% on
   2026-12-12 and 2026-12-16 (SCA-4128). R-20261215-01 shortens longer holds
   to 60 minutes.

   **2a. Enable indexed reads alone.** Release sets `OMI_INDEXED_LIST_READS_ENABLED=true`
   through the omi-deployer guarded canary and leaves `OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT`
   unset. A `guard_eval` TRIP restores traffic to the previous revision. For
   60 minutes on the serving revision, Release compares latency, 5xx errors
   (including 504s), truncation and `docs` against baseline for both memories
   and conversation lists.

   **2b. Expand transcript projection.** Only after a clean 2a, Release sets
   `OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT` to 5, then 25, then 100. Repeat the
   same guarded canary and 60-minute readback at each step. Advance only
   after a clean readback. To roll back, unset the percentage or the switch
   as described in step 4.

3. Compare list latency, 504/500 counts, truncation, `docs`, `storage_rows`,
   and `compact_rows` for first pages, legacy offsets, and cursor pages.
   Check that clients without the capability still receive full rows.
4. Unset the percentage to restore digest-only admission. Unset the serving
   switch to restore the full list path for everyone.

This implementation provides hermetic query/route evidence, not production
latency or deployment acceptance. No production reads, writes, index creation,
remote Git operations, or deployment are required for its local verification.

## Default Home for v3 owners (SCA-4102)

The collection index for `discarded`, `status`, `home_list_visible`, and descending
`created_at` filters out raw recordings and hidden v3 windows before reading
conversation documents. The API still checks row visibility after the query.
The rollout is independent of `OMI_INDEXED_LIST_READS_ENABLED`.

Rows written before the stamping writers have no bit, so the read is a hybrid and
needs no backfill. On first use an admitted owner's cutoff is certified: one
descending probe reads the newest `created_at` across all of that owner's
conversations, raises it to the writer fence if the fence is later, and stores it
at `users/{uid}/home_list_index/cutoff`. Every row above the cutoff was created
or moved there by a stamping writer. A newest key in the future or not a
timestamp keeps the owner on legacy, and certification is retried after ten
minutes. A stored cutoff never moves.

The writer fence, `OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT`, is the time by
which every conversation writer serves the stamping code. While it is unset,
malformed or in the future, `cutoff()` returns nothing without reading Firestore:
no owner is served from the index and the audit is idle. A cutoff stored while
some writer still skipped the bit would hide that writer's later rows for good.

A negotiated page reads `created_at > cutoff` through the index. Once that slice
is exhausted, the rest of the page comes from the legacy scan positioned at the
cutoff, inclusive. Cursors bind the branch and the cutoff. An `indexed` continuation
whose cursor is unknown or expired gets page one, still `indexed`, and the app goes on
from there. Each one adds to `omi_home_index_cursor_refused_total`; a jump means the
signing key or the cutoffs changed. A cursorless `indexed` or an `auto` continuation
gets page one and `X-Omi-Home-Page-Mode: legacy`. The app then re-fetches from page one.

Controls:

- `OMI_HOME_VISIBILITY_INDEX_ENABLED`: kill switch, on unless set off. Off serves
  every owner from the legacy scan on the next request.
- `OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT`: the writer fence above. Unset by
  default. Never move it earlier once cutoffs are stored.
- `OMI_HOME_VISIBILITY_INDEX_STAGE=beta`: admits owners whose TestFlight app was
  seen (the same beta client marker v3 beta admission reads). Off by default.
- `OMI_HOME_VISIBILITY_INDEX_OWNERS` (named) and `OMI_HOME_VISIBILITY_INDEX_PERCENT`
  (stable hash): further served cohorts, empty and 0 by default. The named list is
  in the backend `forbidden_env` list and stays unused.
- `OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT`: legacy-served v3 owners whose pages
  check each visible row above their cutoff for `home_list_visible == true`.
  It reads no extra rows; it certifies the owner's cutoff once, at one read and
  one write. It cannot validate an owner already served from the index.

Rollout (David 2026-11-30, SCA-4102: TestFlight owners served, audit on for
everyone else):

1. Backend carries `OMI_HOME_VISIBILITY_INDEX_STAGE=beta` and
   `OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT=100` with no fence, so nothing changes
   yet. The index is READY.
2. Read SERVING receipts showing every runtime that writes conversations
   (`backend`, `backend-integration`, `backend-sync`, `backend-sync-backfill`,
   `backend-listen`, `batch-pipeline-worker`, `record-seal-worker`) on a build
   containing omi#26204. Then set the fence to a UTC time after the latest of
   those reads, in one config change. TestFlight owners on an app that negotiates
   `X-Omi-Home-Page-Mode` are served from the index; older builds stay legacy.
3. Watch `omi_home_index_audit_rows_total`. Any `missing` or `false` row is a
   writer that did not stamp, so the index would hide that row. Turn the kill
   switch off and fix the writer. Watch `omi_home_index_cutoff_total`,
   `omi_home_index_pages_total` and `omi_home_index_storage_rows_total` by arm
   and branch, plus `conversation_list_read` `home_branch`, `docs` and `rows`.
   Indexed `recent` pages should read about one document per row; also watch list
   latency, truncation and 5xx.
4. After a clean day and TestFlight QA, ramp store owners with
   `OMI_HOME_VISIBILITY_INDEX_PERCENT` through 10, 50 and 100, one full lookback
   per stage.
5. Roll back with `OMI_HOME_VISIBILITY_INDEX_ENABLED=false`, or `STAGE=off`, in one
   config train. Keep the index, writer stamps, fence and stored cutoffs.

The owner-level backfill (`scripts/backfill_home_visibility_index.py`) is no longer
needed for admission. It remains available to repair bits a writer missed.
