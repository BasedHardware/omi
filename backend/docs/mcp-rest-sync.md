# REST MCP sync and export contract

Companion to `mcp-analytics.md`. This documents the REST `/v1/mcp/*` list
endpoints' pagination and incremental-sync surface as of the Phase 2
consolidation: the list bodies keep their released top-level JSON array
shape, and pagination state travels in a response header.

## `X-Next-Cursor`

Paginated list endpoints may emit an `X-Next-Cursor` response header. When
present, pass its opaque value back as the `cursor` query parameter —
together with the **same** filter arguments — to fetch the next page. The
header is absent when no further page exists.

Endpoints carrying cursors:

| Endpoint | Cursor mode |
|---|---|
| `GET /v1/mcp/conversations` | `(created_at DESC, id DESC)` keyset |
| `GET /v1/mcp/memories` | `MemoryService.read_page` continuation or bounded offset |
| `GET /v1/mcp/action-items` | offset (list) or `(updated_at ASC, id ASC)` keyset (sync) |
| `GET /v1/mcp/chat` | offset |
| `GET /v1/mcp/screen-activity` | `(timestamp ASC, id ASC)` keyset (raw mode only) |
| `GET /v1/mcp/daily-summaries` | offset |

Cursor tokens are opaque, bound to the calling surface, the user's uid, and
the validated filter set. Replaying a cursor with different filters, a
different user, or a mangled token returns HTTP 400. `cursor` and a
non-zero `offset` are mutually exclusive.

`X-Next-Cursor` is exposed via CORS `expose_headers` in `main.py`.

## Incremental sync (`updated_since`)

`updated_since` is a strict ISO-8601 timestamp that **must** carry an
explicit timezone offset (`Z` or `±hh:mm`); naive or malformed values
return HTTP 400.

### Supported: `GET /v1/mcp/action-items`

With `updated_since`, the endpoint switches to an incremental feed ordered
`(updated_at ASC, id ASC)`:

- Every item carries its persisted `updated_at` watermark.
- `completed`, `due_start_date`, `due_end_date`, and non-zero `offset` are
  rejected with HTTP 400 (they cannot be combined truthfully).
- Firestore's automatic single-field indexes serve the same-direction
  `(updated_at ASC, __name__ ASC)` keyset (and its DESC twin); declaring
  either as a composite is rejected by the index registry.
- Items whose documents lack `updated_at` are outside the feed (the field
  is the ordering key); they predate the sync surface.

**Watermark overlap**: `updated_at` is a timestamp, not a transaction
sequence — a write can land between a page's read and the client's watermark
capture while sharing (or even preceding) the last emitted value. On each
sync pass, clients should re-read starting from
`watermark - 60 seconds` and deduplicate received items by `id`; the
`(updated_at, id)` keyset cursor guarantees no row inside the window is
skipped, and the overlap covers delayed-commit visibility.

### Unsupported: `GET /v1/mcp/conversations`, `GET /v1/mcp/memories`

Passing a valid `updated_since` to these endpoints returns HTTP **400**
with a detail string containing `incremental_sync_unsupported` — a
permanent capability gap, not a transient outage, so no `Retry-After` is
sent and clients must not retry:

- **Conversations**: `updated_at` is synthesized from the Firestore
  snapshot `update_time` at read time; generic writes do not persist a
  queryable `updated_at` field, so no revision-ordered index can be built.
  Supported alternative: page the endpoint with the `X-Next-Cursor` cursor
  (`created_at DESC, id` keyset).
- **Memories**: the read view mixes canonical and historical records, and
  legacy documents lack `updated_at`, so a revision feed would silently
  drop updates. Supported alternative: page the endpoint without
  `updated_since` (sort, offset/limit, or cursor).

## Deletion semantics

- **Action items**: deletes are hard deletes by default — a hard-deleted
  item leaves no row and is **not** emitted by the sync feed. Rows that
  persist with `deleted: true` (soft tombstones written by retirement
  flows) are emitted with `deleted: true` so clients can reconcile them.
- **Conversations**: every user deletion writes a content-free tombstone
  to `users/{uid}/deleted_conversations` with a real `deleted_at`. The
  deletion feed serves them in `(deleted_at ASC, id ASC)` order, the same
  keyset contract as the action-item feed:
  `GET /v1/mcp/conversations/deleted?deleted_since=<ISO 8601 with offset>`
  (body: array of `{id, deleted_at}`, paging in `X-Next-Cursor`) and the MCP
  tool `get_deleted_conversations`. `deleted_since` is inclusive and
  removal is idempotent. `deleted_at` is stamped when the delete is
  requested, not when the tombstone commits, so resume from
  `watermark − 60 seconds` and deduplicate by `id` (the action-item feed's
  rule). Only a timestamp `deleted_at` is read; tombstones without one
  predate the feed and are not listed. Edits are still not feedable (see
  above).
- **What the conversation feed does not list**: sources absorbed by a
  user merge (`perform_merge_async`, `delete_merged_source`) are removed
  without a tombstone, and a sync-merge donor whose tombstone write failed
  (`delete_conversation_with_sync_sources` logs and continues) is removed
  without one too. The feed is therefore a fast path, not the whole truth:
  clients that keep copies also reconcile held ids on their own cadence
  with `get_conversations_by_ids` (MCP; `not_found` lists ids that are
  gone) or `GET /v1/mcp/conversations/{id}` (404).
- **Memories**: historical memory deletes are hard deletes and deletion
  receipts are deliberately non-enumerable, so there is no memory deletion
  feed; clients must reconcile on their own cadence.

## Conversation detail bounds

`GET /v1/mcp/conversations/{id}` returns the full transcript through the
shared bounded reader: at most 4096 segments and 500,000 transcript
characters. When output is clipped, the additive `truncated` field is
`true`; `speaker_name` is populated on each segment, and `apps_results` is
preserved. List/search responses stay lean: no transcript, no photos, and
`apps_results` projected from the card field paths.

## Verbatim transcripts in the list (`include_transcript`)

`GET /v1/mcp/conversations?include_transcript=true` returns the same card page,
newest first, with each card's transcript attached: `transcript_segments`
(`speaker_name` populated) under the detail route's per-conversation bounds,
and `truncated` when that transcript was clipped. With transcripts the page
holds at most 100 cards and stops early once its transcripts reach 1,000,000
characters; `X-Next-Cursor` then
resumes at the first card not returned, so paging to the end covers every
listed conversation. A locked card carries `transcript_error: "paid_plan_required"`
and no transcript. Both the REST list and the MCP tool omit cards deleted
between listing and transcript retrieval. Continue with the returned cursor
even when the page contains fewer cards than requested.

The MCP tool `get_conversations` takes the same `include_transcript`, plus
`format`, `max_segments` and `max_chars` per card; it pages within the tool's
120000-character response budget and gives each clipped card a
`transcript_next_cursor` for `get_conversation_by_id`.

Sync recipe for clients that keep a verbatim copy: page the list with
`include_transcript=true` from the newest card back to a few days before the
newest card you already hold, dedupe by `id`, and apply the deletion feed
below. The list holds only completed conversations ordered by `created_at`,
so a long conversation, or audio the pendant syncs late, completes after
newer cards and lands behind your watermark; the overlap window catches it.
Completed conversations can still change (edits, reprocessing) without a
feed, so also re-read held ids on your own cadence.

Transcript documents are read in batches of 10 (REST) or 5 (MCP) as cards are
admitted, so a page that stops early does not read the whole card page.

For hosted MCP clients syncing newly ingested cards, call
`get_conversations(ingested_since=...)` with an ISO 8601 timestamp and offset.
Keep that timestamp on every continuation using `next_cursor`. Only the
last page returns `next_ingested_since`. Persist it for the next poll and
deduplicate overlapping results by `id`. The feed covers new cards, while
deletions use the deletion feed and edits require re-reading held IDs; every
card carries `revision`, a digest of its visible content, so a held copy whose
revision differs was rewritten. An unfinished card holds `next_ingested_since`
back only while it is being written (a write or arrival in the last 30 minutes,
and arrival in the last 24 hours). A stalled one no longer pins the watermark:
the page lists it in `pending_ids` and the feed will not redeliver it, so
re-check those ids with `get_conversations_by_ids`. Reconcile against a
date-window list for those and for historical cards with no stored server
arrival.

The hosted `get_conversations` tool lists cards as Home shows them: cards Home
hides (`home_hidden`: junk, fragments, media and background talk) are left out
unless `include_hidden=true`. Every card carries `shown_on_home` and `kind`
(`conversation` when no kind is stored). `kind` keeps one kind; `media` and
`background` include hidden cards by default because Home hides every one of
them. `kind` pages with `cursor`, not `offset`, and list cursors are bound to
both filters. The REST `GET /v1/mcp/conversations` list is unchanged.

`get_conversations` and `search_conversations` accept `start_date`/`end_date`
as `YYYY-MM-DD` (a whole local day in `timezone`) or as an ISO-8601 datetime
(an exact instant; a naive one is read in `timezone`). Hosted list and search
pages stop at the 120000-character response budget: `get_conversations` then
reports the admitted count as `effective_limit` with
`truncated_by: "response_budget"`, `search_conversations` lists the ranked ids
it left out in `omitted_ids`, and `get_action_items` resumes at the first item
left out through `next_cursor`. Action items carry `source_started_at`, the
capture time of their source conversation, because `created_at` is extraction
time and can trail late-synced audio by days.

## Conversation card timestamps

`started_at` is the capture time and is estimated when `clock` is
`estimated_device`. `arrival_at` is when Omi first stored the card, or the
time of a later reprocess for cards recorded before 2026-10-29. Cards without
stored arrival or known clock provenance have a null `arrival_at`.
`updated_at` is the Firestore document revision at read time. The REST list
and detail expose these fields alongside `clock`, which is null on legacy cards.

## Read correctness and coverage (wave 2)

Date-filtered MCP tools and REST conversation list/search, screen activity and
summary routes accept optional `timezone`: an IANA name (for example
`Asia/Ho_Chi_Minh`) or `profile` to resolve `time_zone` from the owner's profile.
**Omitting it preserves UTC** for released clients that construct UTC day windows;
this is the existing documented sync contract and is pinned by
`test_mcp_search_date_utc.py`. New local-day callers should pass `profile`.
Hosted conversation lookup by ID or IDs, action-item list/search, memory
list/search, and X-post search also accept `timezone` to format returned
timestamps. It changes display only, so an existing cursor can be resumed
with a different display zone. The ingest watermark and date-only labels
stay in their original form. For action items, `due_at` uses the requested
zone while `due.instant` keeps its stored wire form.

Date-only bounds include the entire selected local end day, including DST
transitions. Aware REST datetime bounds remain exact instants; explicit timezone
interprets naive bounds locally. Returned timestamp fields use ISO 8601 offsets,
except screen activity retains its released formatting unless timezone or timestamp_format=iso_offset is supplied. MCP keeps exact stored strings; REST keeps its existing datetime-model normalization without adding an offset.
Daily-summary date labels identify stored recaps; timezone does not regenerate or
rebucket their prose. `timezone` on the read response identifies the window used
for recording counts and missing-day classification. Historic recap creation
zones were not persisted and cannot be reconstructed reliably.

`get_memories(updated_after=...)` queries persisted `updated_at` before applying
the universal memory policies. Positive reviewed/manual and non-default category
filters also use indexed candidate predicates when no timestamp predicate is
present. Missing legacy booleans/categories retain their released defaults and
are checked after hydration. Canonical lineage/privacy/eligibility and historical
suppression are unchanged. Legacy records without `updated_at` remain outside
an `updated_after` window; without that filter the created-only leg is included.
New composite indexes are declared in the registry and generated manifest. While
an index builds, the bounded single-field fallback retains the timestamp bound,
rechecks every predicate, and emits fallback telemetry. A candidate set above
5000 rows per store returns `memory_filter_window_exceeded`, never a successful
partial empty page. Narrow the filter. Unfiltered `created_desc` and `manual_first`
retain released bounded source-window semantics: one first batch (100 rows for a
20-item request; at most 200), sorted within that newest-updated window. They
never scan all stores or fail solely because an account exceeds 5000 memories.
`scan_truncated=true`, `source_window_limit` and `coverage` explicitly identify
unknown global ordering/exhaustion; `more_in_window` and offset cursors describe
only the materialized window. The REST array reports `X-Scan-Truncated: true`.
Use `updated_desc` with a cursor for larger exports.
`scanned_count` on the indexed path counts deduplicated candidates before policy
filtering (the default bounded path counts source rows after universal policy); `matched_count` counts eligible matches in the materialized filtered
window.
`more_in_window` counts known matches already scanned; keyset pages additionally
return `more_in_window_known=false` when their continuation contains unexamined
candidates. `has_more` on that path means that a resumable candidate cursor exists,
not that another eligible match has already been proved.

`get_conversations_by_ids` accepts 1–20 IDs and pages whole per-item details
within a 120000-character serialized response budget. It preserves the requested
transcript bounds instead of shrinking all transcripts to fit the batch.
`omitted_ids`, `next_ids`, and `next_cursor` identify the remaining details.
Resume with the same IDs/filters and cursor, or request `next_ids` directly.
A single detail that exceeds the cap returns an actionable error; retry without
rosters (`include_participants=false`), with fewer fields, or smaller transcript
limits. `not_found` contains only missing IDs; short ID prefixes receive a full-ID
hint. Each item contains `id` and one nested `conversation`; the duplicate flat
card has been removed. Optional `fields` (array or comma-separated names;
`id` retained) supports `structured.title`/`overview`/`category`/`emoji` and their
short aliases. `discarded` is selectable. `summary_only=true` omits transcripts.
Locked items retain their paid-plan error and never expose transcript content.
Cards add nullable `source`, `is_call`, `call_platform`, `calendar_event_id` from
stored source/calendar context (including `external_data.calendar_meeting_context`).
Unknown call identity remains null. A linked calendar event alone does not prove
a remote call. Action items add stored provenance or `manual`, `chat`, `unknown`
when no conversation identity exists; no provenance is guessed from task prose.

Screen `group_by=app|hour|day` aggregates the window server-side, independently
of raw-page `limit`. A supplied group cursor is ignored with a `note`; groups have no next cursor. `coverage` reports a 5000-row
bound, scanned count, first/last observations and `query_complete`; truncation
is explicit. With no timezone, timestamp strings and `YYYY-MM-DD HH:00` hour labels retain the released format. Explicit `timezone` (including UTC) or `timestamp_format=iso_offset` opts into ISO offsets. Capture/sync completeness remains
unknown. These are observation counts and bounded observation seconds, not
proof of device usage duration. Raw mode remains cursor-paginated.

Daily summary reads expose `status` and `generated_at`. With **both** date bounds,
pagination counts calendar days, including stub rows: `no_recordings` (past day,
zero non-discarded recordings), `not_generated` (past day with recordings),
`failed` (persisted generation failure), or `pending` (generation marker or current/
future date). Stub `generated_at` is null. Failures before a generation marker was
persisted cannot be inferred historically and appear as `not_generated`.
Without both bounds, the released list still pages stored summaries only.
The generation schedule and automatic after-midnight regeneration are unchanged.

Newly generated recaps derive `action_items`, `action_items_count` and
`action_items_created` from **one created-in-window task read**. Historical recaps
expose `action_items_coverage=legacy_conversation_subset` and preserve the old
counter as `stored_action_items_created` when it differs; the payload counters
always equal the array length. Memories deliberately have two meanings:
`memories_created` counts stored creations (including rows ineligible for the
review card); `memories_learned` is the existing at-most-three review selection
from at most 600 newest-updated universal memories. `memories_learned_count` and
`memories_learned_coverage` expose the actual selection and its bound. An empty
review card is not evidence that no memories were stored. Legacy producers
without a recorded review payload are labeled `not_recorded_by_legacy_producer`;
existing legacy review selections have unknown coverage rather than a fabricated
scan bound.

`total_conversations` uses a Firestore aggregation over non-discarded recordings
whose `started_at` falls in the local day, with no list limit; existing recaps'
counts are corrected on read. `summarized_conversations` labels the producer's
bounded prompt subset. Duration/highlights/locations still describe that subset.
The count fallback scans at most 10000 projections and fails explicitly above
that bound while its index is unavailable.

New `watching_minutes` is the clipped union of consecutive capture intervals per
device, capped at five minutes per gap and 1440 minutes per local day. Its unit is
`minutes` and basis is `screen_observation_interval_union`; `watching_coverage`
exposes the 5000-observation bound and unknown unsynced capture coverage. It is
an **observation estimate**: stored desktop usage totals contain no intervals,
so actual elapsed watching time across devices cannot be recovered from them.
Their sum remains `reported_device_watching_minutes`. Historical values are
clamped and explicitly labeled `legacy_device_counter_sum_clamped; interval
union unavailable`, with unknown coverage; they are not claimed reconstructed.
No historical documents are rewritten by these reads.

Screen `complete_window` is false: a complete cloud query cannot establish
complete device capture. `capture_completeness=unknown` and per-device observed
bounds make that limit explicit. `synced_through` stays null until devices supply
an acknowledged sync watermark; the latest observation is not one.

Summary `covers_until` falls back to generation time as an upper bound, with
`coverage_basis` labeling late-arrival uncertainty. `stored_memories_created`
retains the storage count; `fetchable_memories_created=null` with an explicit
status avoids claiming the count describes caller-visible memories. No extra
account reads or historical rewrites are performed.

Memory API `source_at` is the earliest known evidence capture time and
`extracted_at` the earliest explicitly recorded extraction time. Legacy adapters
may synthesize evidence `created_at` from capture time, so it cannot establish
extraction time; those rows return null. Missing provenance
returns null; `created_at` remains storage insertion time and `updated_at` remains
the product edit time. KG extraction bookkeeping does not advance `updated_at`.
