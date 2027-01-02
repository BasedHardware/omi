# Fleet telemetry v1

`POST /v1/telemetry/fleet` uses the existing Firebase ID-token dependency
(`Authorization: Bearer <Firebase ID token>`). Optional platform/device registration and locked-content recovery hooks in
the shared auth dependency are skipped on this content-free endpoint; token
verification, QA admission, deletion/cutover fences and BYOK checks still apply.
The public wire contract is
[fleet_schema.json](fleet_schema.json); [fleet_registry.json](fleet_registry.json)
owns allowed event/outcome pairs and histogram edges. Generate/check it with
`python3 backend/scripts/generate_fleet_schema.py [--check] [--inventory <KB export>]`.
The inventory coverage helper selects the client-side ops mapping rows, excludes
only the three upload events assigned to server observation, and checks exact
name equality. The registry retains inventory names, not arbitrary metric names.

Clients aggregate exact deltas over non-overlapping windows, normally 15 minutes,
and flush on background/exit when the budget permits. Across all devices for one
UID the hard budget is 12 requests in an hour beginning at the first request.
Foreground/background churn must coalesce into that same budget; do not retry 429
before `Retry-After`. Rejected reservations do not increment the Redis budget. This handler emits no
per-attempt logs or customer-store writes; authentication/security-fence reads
still run. Invalid admitted requests consume a slot. Redis
failure returns 503 (fails closed), independent of rate-limit boost/shadow flags.
The limiter uses a dedicated Redis client with one-second socket/connect limits.
The body is limited to 64 KiB while streaming, including chunked/false-length
requests, and a 10-second body-read deadline. Compressed payloads are rejected.

Example (replace timestamps with the current UTC window):

```json
{
  "schema_version": 1,
  "platform": "ios",
  "build_channel": "stable",
  "app_version": "1.0.554",
  "window_start": "2026-10-15T12:00:00Z",
  "window_end": "2026-10-15T12:15:00Z",
  "counters": [{"event": "Device Connected", "outcome": "observed", "count": 3}],
  "histograms": []
}
```

All fields are required; extra fields at every level are rejected. Platforms
are `ios|android|macos|windows|linux`; channels are `stable|beta|dev` (mobile
production maps to stable). `app_version` is bounded metadata and is discarded;
it is never a label or persisted. Times must include an offset; UTC `Z` is
recommended. Windows must be positive, at most one hour, start within 24 hours,
and end no more than five minutes in the future. No uid/device/session IDs,
free text, raw errors, dimensions, or custom labels may be sent. UID is used only
by the shared auth dependency and the expiring Redis rate-limit key.

`observed` counts occurrences without interpreting event properties. For the
seven outcome-bearing names listed in the registry, clients may additionally
classify into `success|failure|skipped`. Emit exactly one of those outcomes per
occurrence; use `observed` for an outcome without a registered classification.
Do not copy arbitrary upstream outcome text. Other events accept only `observed`.
These coarse dimensions are not a replacement for readers needing stage, reason,
unique people, or specific product outcomes; keep those readers on PostHog.

Counters must have unique `(event,outcome)` pairs (maximum 100); histogram names
must be unique (six families maximum). Counts are nonnegative integers. Values
above 10,000 are clamped per window; above 1,000,000, or a total of over 1,000,000
(counter deltas plus each histogram's final bucket), reject the entire summary.
Validation finishes before any event/histogram increments. Success returns
`{"schema_version":1,"accepted":true,"clamped":false}`; clamping sets `clamped`
to true. Errors return bounded `detail.code`, with 422 for schema/allowlist/window
failures, 413 for size, 408 for body timeout, 415 for compression, 429 for the
budget, and 503 for an unavailable limiter. Missing auth returns 401.

Histogram `name` and every ordered `le` must match the registry exactly. Finite
edges are JSON numbers; the final edge is the string `"+Inf"`. Bucket counts
are **cumulative within this window**, nondecreasing and including all samples
in `+Inf`. Submit per-window bucket deltas, never lifetime totals or per-bin
counts. Only include a histogram if its source actually measured that numeric
quantity in the documented unit (seconds, percent, or ratio). Include its associated event
counter from the registry in the same summary; missing pairs are rejected. The server adds bucket counts atomically and exposes
`omi_client_<name>_bucket_total{le,platform,build_channel}` and `_count_total`
as independent Prometheus counters. GMP drops a histogram family without
a sum; these counters preserve every bucket without inventing that missing value.
There is no `_sum`: the payload contains no exact sum, so averages cannot be recovered.
`histogram_quantile` remains available using the cumulative `_bucket_total` counters.

Transport is best effort: no durable event storage, deduplication, per-UID daily
rollup, or exactly-once delivery is provided. Consume each local window once;
do not replay an ambiguously acknowledged window. Crash/restart and scrape
boundaries can lose deltas; retries can double-count. This transport alone
cannot establish the inventory's seven-day production parity gate or authorize
any PostHog filter. No filtering, client changes or reader cutovers ship here.

## Metric contract and cardinality

- `omi_client_events_total{event,outcome,platform,build_channel}` increments by
  each accepted counter delta, not by request count.
- `omi_client_telemetry_rejected_total{reason}` uses the ten closed reasons in
  `config/fleet_telemetry.py`; error bodies contain no submitted values.
- Six client histogram families have only platform/channel and fixed buckets.
- `omi_sync_upload_total{outcome,platform,build_channel}` observes POST requests
  reaching `/v1/sync-local-files` or `/v2/sync-local-files`, including admission
  refusals. `started` is request entry, `accepted` is HTTP 202 custody admission,
  `completed` is synchronous HTTP 2xx other than 202/207, and `failed` is rejection, partial HTTP 207, or
  exception. It does not count client-only network failures or prove async job
  completion. Existing `omi_sync_lane_jobs_total` and conversation-shape
  histograms describe backend work after admission; `omi_sync_intake_total`
  counts created/merged conversations, not upload attempts, so it is not reused.
  Platform comes from bounded `X-App-Platform`, channel from optional bounded
  `X-Build-Channel`. Missing/unsupported headers map to `unknown`; existing
  clients generally lack channel, so do not infer it from a version string.
- Processing is on the backend and already exports completed conversation-shape
  histogram counts. The named desktop Processing Completed/Stalled events are
  emitted by `ProcessingConversationWatcher` for visible rows and its ten-minute
  threshold, including client fetch delay/reopening. Backend completion or stale
  reconciliation is not equivalent. They remain eligible client observations
  here; this lane does not claim their replacement or server/client parity.

Worst-case application series **per scrape target**: 96 event/outcome pairs ×
5 platforms × 3 channels × 2 (`_total`, `_created`) = 2,880; six histograms'
60 bucket/count children × 15 = 900; upload 4 outcomes × 6 platforms × 4
channels × 2 = 192; rejection 10 reasons × 2 = 20; total **3,992**.
The legacy-only bound above excludes the offline-sync pilot. The executable
`max_series()` includes both contracts.
Only populated children are exposed; Cloud Run mandatory per-instance target
labels multiply this bound across instances. Do not preinitialize all client
pairs: fleet metrics share the Backend GMP scrape limit with other metrics.

## Hourly offline-sync pilot

Mobile clients may add a `sync_backlog` object to a v1 summary. The v1 event and
bucket-delta contract stays compatible with existing callers. A backlog snapshot
carries scalar observations for up to twelve fixed histogram families. The
backend maps each observation into one cumulative bucket delta. Unknown
observations are omitted. `omi_client_sync_backlog_snapshots_total` counts each
accepted installation-hour. Each observation family has its own eligible
`_count_total`.
No user or device identifier is included in the payload or metric labels.
Build attribution uses the existing `X-App-Build` header with the checked-in
allowlist and the `older` and `unknown` bands. The initial pins cover the observed
iOS builds 1597 and 1650 and Android builds 1500 and 1651. Before enabling the
pilot, verify the exact beta and stable builds being compared are pinned in
`fleet_registry.json`, retaining the six-build budget.

The app honors product analytics consent and requires a positive
`sync-backlog-fleet-snapshot` answer from the authenticated flag store. A flag
refresh must succeed before sending. Limit admission to the pilot cohort after
Backend is serving the 25,000-sample GMP profile from #26689 and the Omi Core
Features fleet panels are serving. Disable the same flag to stop new transmissions. The app
reserves the UTC installation-hour
on local storage before POST and sends it once, including on a timeout, transport
failure, 401, 429, or uncertain response. The reservation holds only the last UTC
hour. A crash after reservation can lose a sample. The backend has no replay
deduplication and uses the existing authentication and rate limiter.

The phone includes empty inventories after initial admission. Oldest phone age
starts at seal and settlement age starts at upload, using the same pending
settlement expiry as Offline Sync. Unknown ages are omitted. Ring INFO exposes
record counts, packet size and drop counts. It contains no timestamp for the
oldest packet, so pendant age is unavailable. Bytes use unread count times packet
size. Audio is estimated only with a known codec and packet layout, except a
known-empty ring contributes zero. Ring statistics use passive connection
observations and omit INFO older than two minutes. Duty cycle uses intervals
between fresh INFO samples with unread data at interval entry. Net drain removes
overwritten records from the reduction in unread records and needs a continuous,
identified ring. The foreground variant needs sampled phone-backlog eligibility
throughout the interval. Rate and duty-cycle coverage can differ by cohort,
especially when one scheduler requests INFO less frequently. For the same beta,
compare `on` and `holdout` at `fw_band="ge_3_0_20"` alongside eligible samples,
and report drop increases and full observations per 1,000 eligible installation-hours.

The full fleet exporter and upload counters together have a **7,808-sample**
worst case per process with the four checked-in build numbers, including legacy
families and `_created` samples where present. At the six-build budget the upper
bound is 8,432 samples, up to 4,440 additional samples per instance. Before
expanding the pilot, record total post-relabel scrape size,
active instances, reporting and eligible counts by build, rate limiter outcomes,
per-request auth read load, and a verified remote stop. Save a production
dashboard readback and the exact serving revision. Collect seven days of
dashboard-only data before choosing warning/page thresholds, provisioning them
through `backend/scripts/provision_monitoring_alerts.py`, and verifying alert drift.

### Refused recording files

Once per installation and UTC day a pilot phone adds `sync_backlog.upload_files` to its hourly
summary: file counts for the signed-in account, by the states listed in `fleet_registry.json`.
Zero states are omitted and `{}` reports none. The server adds them to three counters, labelled
by platform and channel only:

- `omi_client_upload_files_reports_total`: phones that reported that day.
- `omi_client_upload_files_phones_total{state}`: phones with at least one file in the state.
- `omi_client_upload_files_total{state}`: the files.

The share of phones with such files on a day is `increase(phones[1d]) / increase(reports[1d])`.
Do not sum longer ranges: the same phone and the same waiting file report every day.

| State | Files on the phone |
|---|---|
| `stopped_sync_off` | not sent while cloud sync is off for the account. Sent after it is turned on if the phone stored proof of the file, which this count does not tell |
| `stopped_privacy_or_deleted` | never sent again: the server gave its privacy refusal, which is also its answer for a deleted recording |
| `stopped_own_key` | never sent again: the recording belongs to an own-key or custom provider setup |
| `stopped_age` | never sent again: a 503 at least 72 hours after the first refusal, only with `mobile-wal-temporary-503-retry-off` |
| `stopped_recheck_refused` | stopped without a reason, then the permission check said no |
| `stopped_refused_unlabelled` | the server's answer stopped the file, and the phone has no stored reason: an earlier build, an answer without a known code, analytics off at the time, or a sign-out since |
| `stopped_unknown` | stopped by a build that stored no reason |
| `too_old` | not sent again by itself: the server said a recording is older than it accepts. One such answer also retires the older waiting files, which were never sent |
| `unsupported_audio` | not sent again by itself: the server took the file and could not read its audio |
| `unreadable` | never sent again: the phone has the entry but no usable file |
| `rejected_retrying` | refused for this file alone. The app still tries it again, daily for a week, or weekly after that for a wrong recording time |
| `rejected_final` | refused for this file alone. The app no longer tries it by itself |
| `retries_used_up` | the automatic tries are spent, or the last answer was 401 or 403, which the phone stores the same way. The app may start again when the connection returns |
| `daily_retry` | one try a day. Can also be in `retries_used_up` |
| `recheck_no_answer` | part of `stopped_unknown`: the permission check was sent and got no usable answer |
| `recheck_reopened` | running total since this account last signed in: files the permission check moved to the daily retry |
| `refused_<status>` | files the server refused with that status for the first time since the last delivered report; a file counts once per status, so do not add statuses up to files. 400, 413 and 422 count only when the request held one file: a refused batch does not say which file was meant |

A file is in at most one of the states from `stopped_sync_off` to `retries_used_up`. `too_old` to
`retries_used_up` come from the phone's own list, so they include files from before the app counted.

A report that fails is not repeated that day, so its `stopped_*` and other waiting files are missing for
the day; its `refused_*` counts wait for the next report. If the server took a report and the answer was
lost, those `refused_*` counts arrive twice. The phone enforces one report a day, the server does not:
judge a high file count by the phones counter.

An older server answers 422 to the whole summary, so deploy this schema before a build that sends the
field. The states add up to 424 series per instance, bringing the fleet ceiling to 9,480.

## WAL Custody Audit

Phones with `custody_durable_audio_release` on report how the audio-receipt audit judged whole
recordings (WALs) in `omi_client_events_total{event="WAL Custody Audit"}`. The flag is also the
stop. No other phone sends this event, so the counts describe the release cohort only.

| Outcome | One WAL |
|---|---|
| `agree` | receipt intervals cover it and every local frame matches its receipt digest |
| `disagree` | the interval check and the digest audit gave different answers |
| `digest_mismatch` | a local frame differs from its receipt, or two receipts contradict each other, and the interval check refused it too |
| `unknown` | too little evidence, including a missing stream, failed or unreadable journal, or unreadable local file |
| `released` | moved to synced retention, after the WAL index was saved |

A WAL counts once per outcome for each app start, so it can be `unknown` first and `agree` later.
Requests are at least 15 minutes apart, or 6 with a `disagree` or `digest_mismatch`. A longer
`Retry-After` on 429 or 503 takes precedence. A timer sends counts when the wait ends. The phone
saves unsent totals and deadlines for the signed-in account so the next release-enabled pass can
resume after restart, even without pending WALs. Opting out clears the totals and cancels the timer.

A lost response can count twice. A WAL still pending is judged again at the next start.
Zero `disagree` is evidence only beside
positive `agree` and `released` in the same window, and no rejections as `unknown_event`.
`released` is the phone's statement that receipts issued after both objects committed cover the WAL.
It does not read the stored objects back, so it does not prove that they still exist.

Pair these totals with server-side flag exposure by build before advancing the ramp. The counters
have no build label or reporting-phone denominator. Builds before this event send nothing. Deploy
the server first. An older one answers 422 `unknown_event` and the phone keeps the counts for retry.

## Deploy and verify

The existing `gcp_backend.yml` calls the shared deploy action. All four services
create a `-base` no-traffic revision, attach the pinned GMP sidecar using the
existing helper plus rendered env-state verification, and validate/promote the
final revision. Sync/backfill/integration now declare port 9090 and receive the
same `omi_.*` allowlist, startup/shutdown scrapes, always-allocated CPU, and
collector resources (1 vCPU/512Mi per active instance) as backend. The helper
accepts a single unnamed ingress (legacy backfill) but rejects ambiguous ones.
The legacy `omi_sync_phase_*` custom export remains intact. The isolated
Cloud Run exporter also includes `backend-integration`; monitoring-plane owners
may instead query these plain, job-agnostic metric names directly through GMP.

Run focused tests through `backend/test.sh`; use the normal auto-dev rollout
and explicit prod dispatch with `environment=prod`, `deploy_targets=cloud-run-only`,
`mode=deploy`, and an exact eligible merged `release_sha`. Record all four
predeploy traffic revisions before dispatch. After promotion, observe 15+
minutes and compare 5xx and container startup/restart signals to the preceding
24–48 hours. Query GMP `sum by(outcome,platform,build_channel)
(rate(omi_sync_upload_total[5m]))` and verify series originate from sync. A live
sidecar or `up=1` alone is insufficient evidence of ingestion. The existing manual dev transcription-candidate probe also sends one counter/histogram
summary using its short-lived release-probe token, after checking the candidate
URL against the dev service. A shared-UID 429 fails acceptance without retrying.
Test authenticated summaries only locally/dev; an unauthenticated fleet POST may check 401 in prod.
Rollback uses the recorded four-service traffic snapshot via the existing
release workflow/runbook, preserving the previous images and collector config.

### Mobile recording resource observations

The phone samples process CPU time, resident memory and whole-phone battery on
capture transitions and eligible app wakes during active recording or upload
(15-minute target). A sampled maximum is a lower bound on peak RSS. Intervals
over 20 minutes, crossing a process restart, or with inconsistent clocks have
no coverage. Battery endpoints can miss a charger between readings. WAL bytes
cover instrumented Dart writes. Batch bytes are attempted HTTP body sizes,
including repeats. WebSocket and BLE count application bytes. These quantities
have different meanings from OS-wide traffic and physical disk writes.

Consenting phones in the sync backlog pilot can attach one aggregate for the
previous completed UTC half-day to an existing hourly fleet request. Compare
CPU seconds, endpoint battery points and MiB per observed hour along with the
observed seconds histogram. Battery needs at least one hour of eligible
intervals. Valid coverage is best effort; the phone keeps up to 128 intervals
from the last day. Labels follow the existing platform/channel/build bands.
The eight optional amounts add up to 1,248 possible bucket/count series per
instance, bringing the fleet ceiling to 8,906. The daily logical file-size
snapshot covers the application's documents, application support and cache
roots. Files outside these roots and the installed binary are outside its scope.

The separate opted-in chunk support report carries intervals on page zero only.
Screen visits may repeat an interval: deduplicate its stable, installation-keyed
interval_id across reports before comparing snapshots. Uploads retain only bounded
numeric fields and enumerated modes, network and lifecycle states. The storage
walk is budgeted to five seconds and 10,000 entries. Missing or incomplete sizes
are omitted. An incomplete scan can retry on a foreground wake after an hour.
A successful inventory has a separate delivery marker so a later hourly beacon
can include it even after the half-day CPU and memory summary was sent. Deploy the accepting backend schema before piloting a mobile build.

### Mobile recording resource release pilot

The mobile flag `mobile-resource-release-samples` selects accounts for release
measurements using the app's existing product analytics preference. An
analytics opt-out stops sampling. Before each send, the app refreshes the
authenticated flag and checks that the same analytics identity and consent are
still current. Samples contain recording CPU time, sampled resident memory,
unplugged battery change and transfer/WAL byte counts under that identity.

For the first iOS run, select up to five active accounts with the WAL journal on
and five with it off on the same instrumented build. Match device class and
recording mode. The flag alone does not enable fleet snapshots or support
reports. At most one release sample is attempted per observed process-hour.
Group `Mobile Recording Resource Sample` by `observation_build` and
`wal_journal_setting`. Compare on/off within each build and report people and
observed hours for each arm. Exclude mixed journal settings. Normalize CPU and
unplugged endpoint battery drop by the sum of durations with each metric
present. Report the higher sampled endpoint RSS per interval in MiB. A missing
reading supplies no coverage for its metric, and battery change covers the phone
as a whole. Use the existing
`Phone Battery Sample` app counters and iOS `MetricKit Daily Power` for
app-attributed measurements. Keep native BLE/sync changes common to both arms
and exclude MetricKit days spanning a journal switch. Older builds cannot supply
these release events.

### Windows auth storage starts

`POST /v1/telemetry/auth-storage-starts` adds one each time the main window
loads with the default auth storage. The request has no sign-in and its body is
`windows` or `other`; anything else is refused. Redis keeps one all-time total per
word. We store nothing about the sender. The limit of 10 requests an hour per address lives in
the memory of each process, as hashes under a key that is replaced every hour.

Read the total with `max by (platform) (max_over_time(omi_auth_storage_starts[30d]))`.
It counts loads of the main window, so a reload counts again. It does not count people or installs. A failed call is never repeated, and older
builds do not report, so zero does not mean nobody. Anyone can send the request, so
treat a sudden jump as unproven.
