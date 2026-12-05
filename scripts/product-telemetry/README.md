# Product telemetry scorecard

The read-only `scripts/product-telemetry/scorecard.py` command turns normalized
JSONL events into a versioned scorecard, an experiment comparison, or an agent
evidence packet. It is designed for scheduled analysis jobs and synthetic
fixtures; it does not mutate PostHog, Firestore, feature flags, or production
traffic.

```bash
python3 scripts/product-telemetry/scorecard.py scorecard \
  --input contracts/product-telemetry/fixtures/regression.jsonl \
  --as-of 2026-09-22T00:00:00Z

python3 scripts/product-telemetry/scorecard.py experiment \
  --input contracts/product-telemetry/fixtures/experiment.jsonl \
  --experiment-id ui-v2 --as-of 2026-09-03T00:00:00Z

python3 scripts/product-telemetry/scorecard.py workflow \
  --input contracts/product-telemetry/fixtures/regression.jsonl \
  --baseline-build 1.0.0 --candidate-build 1.1.0 --output packet.json
```

The metric contract lives in
[`contracts/product-telemetry/metric-definitions.json`](../../contracts/product-telemetry/metric-definitions.json).
Event time drives cohorts and maturity. Duplicate event IDs are counted once
within the selected namespace/environment/build isolation boundary. Late
arrival counts are reported from `ingested_at`; they do not rewrite event-time
windows. Missing event time, user, outcome, or denominator produces
`insufficient_evidence`, never a confident zero.

The experiment reader accepts both the shared `experiment_assigned` /
`experiment_exposed` shape and the existing backend `Experiment Enrolled` /
`Experiment Exposed` names. Allocation diagnostics report assigned and exposed
counts separately. The analysis is exposure-conditioned: its denominator is
the mature, unambiguous `experiment_exposed` user set, with actual exposure
variant and exposure time required. Assignment conflicts, multi-variant users,
QA overrides, unexposed assignments, outcomes before exposure, and outcomes
outside the conversion window are excluded. Missing mature outcomes remain in
the denominator and produce `insufficient_evidence` plus an explicit success
rate bound. Allocation imbalance is a descriptive heuristic, not a statistical
SRM test. Product Journey Outcome/Product Value attribution additionally
requires `experiment_context_verified=true` and a registered `$feature/<key>`
variant.

PostHog can be used only with an explicit checked-in HogQL file and
`POSTHOG_HOST`, `POSTHOG_PROJECT_ID`, and `POSTHOG_PERSONAL_API_KEY` in the
environment, plus explicit `--since` and `--until` UTC bounds. The CLI renders
only those validated date placeholders and requires every query to use the
`LIMIT 50001` sentinel. It refuses redirects, non-HTTPS origins, embedded
credentials, nonnumeric project IDs, partial responses, `hasMore=true`, an
ambiguous missing completeness marker, or a response at the safety cap. Narrow
the time window or provide a complete local export when a response is rejected;
it never silently scores the first page. The adapters are in
[`contracts/product-telemetry/posthog/`](../../contracts/product-telemetry/posthog/).

Paid churn requires an owner-authorized start-of-window billing export. Convert
a local JSON/JSONL/CSV export with the read-only importer:

```bash
python3 scripts/product-telemetry/billing_snapshot.py \
  --input paid-users.csv --snapshot-id start-2026-09-01 \
  --snapshot-at 2026-09-01T00:00:00Z --output billing-snapshot.jsonl
```

The resulting `Billing Paid Population Snapshot` rows provide the churn
denominator. A snapshot has an independent billing scope by default. To join
it to a mobile export, the operator must declare the verified client cohort
values explicitly:

```bash
python3 scripts/product-telemetry/billing_snapshot.py \
  --input paid-users.csv --snapshot-id start-2026-09-01 \
  --snapshot-at 2026-09-01T00:00:00Z \
  --namespace com.friend.ios --environment production --app-build 1.0.0 \
  --output billing-snapshot.jsonl
cat posthog-billing.jsonl billing-snapshot.jsonl > billing-scorecard.jsonl
python3 scripts/product-telemetry/scorecard.py scorecard \
  --input billing-scorecard.jsonl --as-of 2026-09-30T00:00:00Z
```

For a separate billing run, use the bounded
[`billing-churn.hogql`](../../contracts/product-telemetry/posthog/billing-churn.hogql)
adapter and combine its export with the snapshot locally. Do not add an
unscoped snapshot to a mobile journey export: the scorecard returns
`mixed_cohort_scope` rather than inferring mobile affiliation from activity
during the churn window. `Billing Subscription Started` and `Billing
Subscription Churned` are emitted only after the signed Stripe webhook
resolves an existing Omi owner; a scheduled cancellation lifecycle event is
not churn, while an ended subscription remains churn even if Stripe's ended
reason is `cancellation_requested`. The lifecycle measurement is paid-plan **entitlement**, including trials under
the existing product authority, rather than cash/revenue. A payment-status update
that removes that entitlement is churn at that transition; a later deletion does
not count it again. Replacement-subscription reconciliation is excluded. No live
billing call is made by the importer or scorecard.

The scorecard also reports explicit telemetry-health, first-frame render, and
recording audio/transcript observation metrics. These describe observation
coverage only; no battery, native-hang, network-readiness, or usefulness claim
is inferred from them.

The workflow emits `product-evidence-packet.v1` with baseline/candidate
metrics, completeness, app builds, prompt versions, trace pointers, a proposed
investigation action, and a rollback condition. It never rolls out a change.
The seeded fixture demonstrates a candidate journey reliability regression and
the experiment fixture demonstrates an allocation imbalance while retaining
the exposure denominator. `experiment-corrected.jsonl` demonstrates a
corrected candidate compared with a holdout; pass `--experiment-id` to
`workflow` to attach that comparison to the evidence packet.

Billing lifecycle events are a best-effort projection, not a durable billing ledger.
They run immediately after the entitlement write and before cache followups, but
a crash between that write and emission can still omit a transition. Reconcile
against authorized billing snapshots/exports before using churn for automated
rollout decisions; missing events never prove retained payment.

## Conversation text latency

`scripts/product-telemetry/conversation_text_latency.py` is a second read-only
command. It answers "how long after the last speech did a conversation have
all its text, and when it missed five minutes, was that the device or the
server?" from rows the pipeline already stores. It reads times, states and
ids only (never transcript text, titles or audio), writes nothing to
Firestore, PostHog or feature flags, and prints aggregates only.

```bash
python3 scripts/product-telemetry/conversation_text_latency.py report \
  --project <gcp-project> --since 2026-12-02T00:00:00Z --until 2026-12-03T00:00:00Z \
  --bucket hour --accounts cohort=cohort-ids.txt \
  --output report.json --hogql report.hogql
```

It authenticates with `FIRESTORE_ACCESS_TOKEN`, or with
`gcloud auth print-access-token` (`--gcloud-configuration` names a gcloud
configuration).

**Population.** Conversations that Home lists and that ended by themselves:
`v3_derived`, `home_list_visible`, not `manual_end`, not discarded or deleted,
not `in_progress`, kind not `media`/`background`. They are placed in a window
by `finished_at` (the last speech). `--bucket` is `hour`, `day` or `total`;
`--day-offset-hours` moves the start of the day.

**Time.** Each conversation falls into one of `le_5m`, `5_30m`, `30m_2h`,
`gt_2h` or `not_complete` by when its text was complete, counted from the last
speech. "Complete" is the first instant its speech is covered by pieces whose
text has been written into the conversation
(`batch_pipeline_*_results.projection.persisted_at`). The same audio often
arrives twice, as short phone files and as one long live-session recording, so
a second copy that lands later does not move that instant. `not_complete`
means part of the speech had no text when the report was read: recent windows
are not settled, so the report states its read time.

**Audio age.** `fresh`: every piece that first brought a part of the
conversation reached the server within ten minutes of the end of its capture.
`old`: at least one arrived later. `no_batch_audio`: the conversation has no
batch piece (it was transcribed while streaming) and is timed by the row's own
`v3_speech_landed_at`. `all` is the three together.

**Cause of a miss.** The wait is split at the instant all the audio was on the
server. More than five minutes before it is a `device` miss, more than five
minutes after it a `server` miss, `both` when both hold; two shorter waits that
add up are charged to the longer one.

| Side | Cause | Meaning |
|---|---|---|
| device | `upload_queue` | while the last piece waited, the phone kept delivering other recent audio |
| device | `older_audio_first` | audio more than ten minutes old went up first |
| device | `phone_silent` | the phone delivered nothing during the wait |
| device | `piece_closed_late` | the phone file kept recording long after the last speech |
| device | `live_recording_closed_late` | the audio came only as a live-session recording, sent once it is sealed |
| server | `refused_<reason>` | the recogniser refused a piece and its speech has no text |
| server | `slow_queue_new_audio`, `fresh_queue_slow`, `slow_queue_late_audio` | the recognition queue, by the class the piece waited in |
| server | `outside_service_slow` | the piece went to the outside recogniser and that was slow |
| server | `waited_for_earlier_piece` | text was ready but waited for an earlier piece to be written first |
| server | `write_into_conversation` | writing ready text into the conversation |
| server | `waiting_for_recognition`, `text_not_written` | a piece still has no text at read time |

`--accounts NAME=FILE` (repeatable) adds a segment for a list of account ids,
one per line, next to `all`. `--hogql` writes a query over a literal table
(one line per window, segment, audio age and measure, as a percentage) that a
PostHog SQL insight can chart; the numbers are computed by this command, not
by PostHog.

**Limits.** A piece the recogniser found empty (`empty_asr`) is treated as
holding no speech. A conversation captured partly through a live session and
partly through phone files is judged by the phone-file part. Accounts that are
not on v3 conversations have no listed `v3_derived` rows and are not counted.
The per-account read uses the `owner_id` + `enqueued_at` index of the batch
job collection and the collection-group index (`created_at`, `id`) of
`conversations`.

The [Churn factors dashboard](readiness/README.md) builds on this reader. Its manifest covers conversation readiness, batch-stage timing, paid churn and diagnostic screen openings.
