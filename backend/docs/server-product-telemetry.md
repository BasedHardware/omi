# Server product analytics

`utils/product_telemetry.py` owns the shared `emit_product_event` seam for
integration, hosted MCP, conversation memory extraction, and product/billing
emitters. It lazily constructs at most one SDK per admitted family (product,
billing, MCP). No client construction or I/O occurs on import. Product and MCP
capture enqueue without blocking onto independent SDK queues (1,000 events
each); consumer failures report privacy-safe fallback telemetry. Queue rejection
is observable and cannot change the owning operation's response.

Credential admission remains scoped to each emitter family. Product, integration
and memory extraction use `POSTHOG_PROJECT_API_KEY`, with the legacy
`POSTHOG_API_KEY` only when the project setting is absent. A present invalid
project setting such as `disabled` remains disabled even if a legacy key exists.
Billing uses only `POSTHOG_BILLING_API_KEY`; MCP uses only
`POSTHOG_EVENTS_API_KEY`. Missing/invalid keys disable their family. There is no
cross-family fallback: Cloud Run's `project=disabled` plus a valid billing token
never enables product/integration/extraction or MCP events.

The capture day mark (below) is one product event with its own admission key,
`POSTHOG_CAPTURE_MARK_TOKEN`, read ahead of the product keys. It exists because
the prod Cloud Run `backend` service stores most first completions and has the
product family off. The token admits `Capture Day Marked` and nothing else; a
present invalid value such as `disabled` keeps the mark off even where a product
key exists. GKE listen and pusher need no new setting: they admit the mark
through their product token.

Server experiments use `POSTHOG_EXPERIMENT_CAPTURE_TOKEN` ahead of product keys.
On the Cloud Run `backend` service it admits only the five `Subscription Auto Monthly`
events below. The notifications job uses the same experiment transport for deferred
notices and skips. It also records `$feature_flag_called`, `First Week Silence Day Recorded`,
`First Week Recording Days`, `Skip Day Silence Day Recorded`, `Skip Day Recording Days`,
`Wear Morning Push Experiment Result`, `Wear Reactivation Push Result` and
`Wear Reactivation Recorded`. PostHog keeps `$feature_flag_called` in full; an event that is
not on the keep list of `contracts/analytics/posthog.json` (the three `Wear` events are not) is
stored for the stable 2% per-account sample only, so their full counts are read from the job's
pass lines.
The silence experiments require successful synchronous capture before sending a push.
The yearly decline experiment never gates payment or notice behavior on analytics.

| Event suffix | Properties | Source |
|---|---|---|
| Assigned | arm | First successful arm write for either group. Stable event UUID per account and experiment. |
| Notice Sent | deferred | Accepted notification, immediate or deferred. |
| Paid | attempt | Confirmed monthly move. |
| Declined | decline_class | Declined monthly move. |
| Skipped | reason | Skipped move or unavailable notice. |

These five events carry `experiment=yearly-decline-step-down`. Only the app reports
the payment row impression. See the [experiment protocol](../../product/experiments/yearly-decline-step-down.md).

Each SDK retains its own construction-time key; no capture mutates credentials
or holds a process-wide lock over network I/O. Key rotation requires a process
restart. Flag SDKs stay read-only with their separate admission contracts.
Billing uses synchronous capture in its existing post-response worker.
Its durable webhook delivery record must observe capture acceptance/failure
before settling or retrying. Its deterministic insert ID and timestamp remain
unchanged. Product and MCP queued acceptance is not proof of ingestion; queues
are best effort and can lose pending events on process termination.

Every server event has `emitter=server`, `environment`, boolean `test` and
closed `source_platform=macos|ios|android|windows|web|mcp|server|unknown`.
Explicit originating context wins over request metadata. The existing HTTP
BYOK middleware propagates `X-App-Platform` and `X-Build-Channel` (also
`X-App-Build-Channel` / `X-Release-Channel`) to sync/async handlers and executor
work. The async listen auth dependency binds the WebSocket headers. This is
analytics metadata, never an authorization signal. No server OS, viewer's
last-used device, or user-agent inference is used. Stored conversation
`client_platform` is supplied for task/memory extraction. Missing provenance
stays unknown; background jobs must explicitly supply their originating source.

`build_channel` is emitted only for a supplied closed channel; missing or
unrecognized channels are omitted. Owner-supplied comma-separated
`POSTHOG_INTERNAL_UIDS` / `POSTHOG_TEST_UIDS` rosters mark known staff/test
identities. Absence from these incomplete rosters does not imply external:
`internal` is omitted unless known. Exact `omi-release-probe` and `cfc_*`
principals have `test=true`. TestFlight alone never marks a person as test.
These rosters need an approved owner and runtime configuration before they
cover staff accounts; do not infer membership from email domains.

Emitters retain closed property dictionaries. The common boundary additionally
removes raw identity/content fields and `*_id` / `*_ids` properties; the existing
hashed billing `$insert_id` is retained for idempotency. Existing code-owned
experiment names remain closed enum dimensions under `experiment_id`; raw
person/device/conversation IDs are never exempted. Identity goes only in
`distinct_id`. Do not add free text, tool arguments, results, or raw IDs.

## Capture day mark

`Capture Day Marked` (schema 1) is at most one row per account per captured UTC
day. `utils/capture_day_mark.py` sends it from
`observe_completed_conversation_shape` the first time a kept `live`, `sync` or
`desktop` conversation from that day is stored. Imports, integration rows and
discarded conversations do not count. The day and the event timestamp are the
conversation's start time (finish time, then now, when it is missing or more
than a day ahead), so audio a phone held for days marks the day it was captured.

Phone capture events take the 2% ingestion default
(`web/admin/docs/posthog-events.md`), which samples whole accounts. Per-account
questions such as "captured on 3 of the first 7 days" need every account, and
this event answers them for one row per account-day instead of one per capture.

The only state is a Redis key `users:{uid}:capture_day:{YYYY-MM-DD}`
(set-if-absent, 8 days). Nothing is accumulated and no job runs at day end. The
send is synchronous (2 s timeout, no retries) and happens after the conversation
is stored: when PostHog does not accept it the key is deleted, so the account's
next conversation from that day sends it again. A Redis error sends the mark
unclaimed and records `omi_fallback_total` with `component="capture_day_mark"`;
readers count distinct account-days, so a repeat changes cost, not the metric.
A service with no admission key does nothing, without a Redis call.

Properties: `source` (`live` | `sync` | `desktop`, the conversation that claimed
the day), `capture_day`, `schema_version`. Kill switch:
`CAPTURE_DAY_MARK_ENABLED` (on unless `0`/`false`/`off`/`no`).

Ingestion: `contracts/analytics/posthog.json` lists the event in the keep-list
and marks it `preserve_coverage`, so PostHog keeps every row once the
checked-in file is applied (`scripts/posthog/apply.py`). Until that apply it
takes the 2% default.

## Hosted MCP success

The server no longer emits `MCP Tool Use Succeeded` (MCP-RAW-100); the
`MCP Daily Activity` rollup below is the PostHog record, and historical raw rows
remain. The rollup counts what that event did: schema **2** covered **every** authenticated,
authorized application-successful registered `tools/call`, unsampled. Empty
successful reads and registered list tools count. Protocol initialize,
`tools/list`, notifications, validation/auth/rate-limit errors, JSON-RPC failures
and tool `isError` outcomes emit no success event.

Closed properties are `surface=mcp`, registry `tool`, `op_type` in
`list|read|search|write|other`, `client` from the tool message's `clientInfo`
(including protocol `_meta`), `initiator`, `schema_version=2`,
`source_platform=mcp`, and shared defaults. Operation class comes from the
registry's operation/write metadata. Identity is only `distinct_id`; no content,
arguments, or result payloads are emitted. The SDK timestamp is captured at
application success in UTC; there is no daily claim or deterministic daily UUID.
The success event has no Redis dependency. The independent SDK queue preserves
per-call events and timestamps for threshold and cadence queries.

This stateless server cannot recover clientInfo sent only on a prior initialize
request, so clients should repeat it in per-message metadata. User-Agent is not
a marker client source. No present authenticated workflow signal verifies
initiation; transport always uses `initiator=unknown`. Do not trust an arbitrary
header or tool argument to assert `user` or `scheduled_agent`.

The orchestrator's **2026-10-15 threshold ruling** qualifies a person's UTC day at
**at least 2** successful authorized registered calls with `initiator=user` or
`unknown`, excluding `scheduled_agent` and cadence-flagged unattended streams.
`MCP_QUALIFYING_INITIATORS` and `MCP_QUALIFYING_CALLS_PER_UTC_DAY` live together in
`utils/mcp_analytics.py` as the dashboard policy source. Unknown counts until a
trusted initiator exists. This explicit ruling supersedes the earlier evidence
recommendation of one call and user-only qualification. Scheduled-agent
successes remain in the raw stream; apply policy and cadence exclusions in the
dashboard before grouping by person and UTC date. The server does not infer
cadence or human intent. Changing qualification requires no instrumentation
change. Verify deployed identity, ingestion and coverage before metric cutover;
unsampled best-effort delivery is not a durable outbox or proof of ingestion.

`MCP Tool Call` remains the stable 25%-per-UID sampled diagnostic; `MCP Active`
remains authenticated transport presence and never qualifies by itself.

### MCP key lifecycle and agent labels

`MCP Key Created` and `MCP Key First Used` (family `mcp`) count keys made and
keys first used, per bounded `agent` label (`config/mcp_agents.py`). The label
also rides on `MCP Tool Call` and the daily rollup. Details:
[`mcp-analytics.md`](mcp-analytics.md#agent-labels-and-key-lifecycle).

### `MCP Daily Activity` rollup (SCA-3665)

The per-call stream is about 71k PostHog events a day, 80% of them from a few
always-on streams. `utils/mcp_daily_rollup.py` keeps, per uid/client/UTC day, the
counters the Omi TV reader needs in a Redis hash `mcp:roll:{YYYYMMDD}:{client}:{uid}`:
raw calls, qualifying calls (`user`/`unknown`), first/last call second,
positive-gap count, sum and sum of squares, and the dominant tool's count. Each
success queues one atomic Lua call on `postprocess_executor` (hash, TTL 3 days,
and a `ZADD NX` on the day's dirty set `mcp:roll:dirty:{YYYYMMDD}`). A
managed task on each API-serving process sweeps every 60 seconds on the DB
executor and is cancelled during backend shutdown. It emits a cumulative
`MCP Daily Activity` snapshot (schema 1, `$process_person_profile: false`) at
most once per 30 minutes per key through the first snapshot with at least two
qualifying calls. The setup and activation funnels use day presence. The wall
uses two calls for daily qualification and reads the largest cumulative snapshot.
After that claim, new dirty cycles wait two hours unless that would reach the
next UTC day, in which case they keep the 30-minute delay. Repeat call times
and cadence reclassification can lag by this interval plus sweep time.
Every key still dirty after its day ends flushes regardless of its deadline.

Set `MCP_ROLLUP_COALESCE_ENABLED=false` to restore 30 minutes for new cycles.
Pending deadlines drain normally. Leave `MCP_DAILY_ROLLUP_ENABLED` on. Redis reads and claims a snapshot atomically. A rejected
capture is requeued. Redis and scheduling failures emit the shared
`omi_fallback_total` signal with `component="mcp_daily_rollup"`.

`web/admin/lib/wall-mcp.ts` reads, per actor/client/day, whichever source saw
more qualifying calls (raw on a tie; the largest snapshot by `raw_calls`). The
counts and the UTC day match the raw stream (the day comes from the success
time). Gaps use Redis TIME, one clock ordered across instances, so they can
differ from the raw event clock by queue delay.

Kill switch: `MCP_DAILY_ROLLUP_ENABLED` (on unless `0`/`false`/`off`/`no`).
Redis errors fail open. With the rollup on, the server does not emit the raw event;
`contracts/analytics/posthog.json` also drops it at ingestion for replicas that
still run older code. With the rollup off, the server falls back to the raw event:
re-enable it at ingestion first, or MCP DAU/WAU/MAU go blind.

From `web/admin`, use the existing read-only PostHog credential and set
`OMI_TV_MCP_RECONCILE_DAY` to the first UTC date served by the rollup from
00:00 through 24:00. Run the comparison after the closing snapshots arrive.

```sh
OMI_TV_LIVE_CHECK=1 OMI_TV_MCP_RECONCILE_DAY=YYYY-MM-DD \
  npx vitest run lib/__tests__/wall-mcp-live.test.ts -t 'first complete production UTC day'
```

The check runs the same reader independently for raw events and numeric
snapshots. Record the UTC date, input rows, qualifying actor counts and
eligible call totals. Both sources must have input rows and agree on actor
and call counts before step B.

## Non-Python library labels

`posthog-capture-v1-internal` comes from PostHog's own Django internal capture
client, whose `SDK_INFO` and `PostHog-Sdk-Info` header use that label:
[PostHog capture source](https://github.com/PostHog/posthog/blob/master/posthog/api/capture.py).
It publishes events on behalf of customer projects. No Omi backend emitter
constructs this library. The aggregate library label alone cannot identify
which PostHog job/workflow submitted the observed events; inspect those event
names and project-side jobs before assigning them to a product surface.

Other repository HTTP capture paths live in web share analytics (including
server-side preview bot analytics) and the Windows client; they do not use the
Python SDK. They need source-owned defaults and bot/exclusion handling in their
own lanes. No historical records are rewritten by this change.
