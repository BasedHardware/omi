# Native Finish to durable transcript

SCA-6168 measures the explicit native server-batch Finish path used for the SCA-6139
Soniox capacity comparison. Enrollment occurs at the native server-batch handoff.
The original start is the recording's `v3_finish_requested.at`. End checkpoint
wait that happens before the server establishes that intent stays in the checkpoint's
own telemetry. The endpoint is Firestore's commit timestamp for the whole-record
projection ledger. Admission, vendor submission, provisional text, individual units,
partial and later repair publications, and the summary-ready milestone have their
own clocks.

The revision-scoped finalization job holds the receipt. Each full unit pins that
job and revision at admission. The completion transaction checks all sibling
bindings, the current seal, the published destination and the finalization job
before it can settle the receipt. A successful Soniox result supplies Soniox
provenance. Otherwise a GPU route supplies GPU provenance. More than one speech lane
or an unrecognized lane is tracked as `unsupported_lane`. The highest numeric
admitted priority of the speech-bearing units supplies the priority label. The
first settlement is immutable, including a terminal held partial. A rebuild that
upgrades a held partial leaves its first settlement intact.

## Aggregate readback

Use the production managed Prometheus datasource after telemetry ships. Sum all
canonical projection emitters. Use the same settled time window for both systems,
and leave time for metric ingestion. Run both quantiles over the same buckets.

```promql
histogram_quantile(0.50,
  sum by (lane, priority, le) (rate(omi_native_finish_to_durable_transcript_seconds_bucket{outcome="transcript"}[24h])))
histogram_quantile(0.95,
  sum by (lane, priority, le) (rate(omi_native_finish_to_durable_transcript_seconds_bucket{outcome="transcript"}[24h])))
sum by (lane, priority) (
  increase(omi_native_finish_to_durable_transcript_seconds_count{outcome="transcript"}[24h]))
sum by (outcome) (increase(omi_native_finish_transcript_settlements_total[24h]))
```

With read-only production credentials, run from `backend/` once the coverage index
is serving. The command issues Firestore COUNT queries and returns only totals.

```sh
python -m scripts.native_finish_transcript_coverage --project based-hardware \
  --start <inclusive-UTC-time> --end <exclusive-UTC-time>
```

Read pending and overdue pending, terminal failure, empty, missing intent stamp,
unsupported lane and missing priority alongside the histogram count. Pending is
an inventory on native handoffs, including a separate count for missing stamps.
Use the existing End checkpoint and intake monitors for failures before handoff
and when a Finish never reaches a seal. Rollout coverage starts with newly enrolled
handoffs and requires units admitted by the new writer. Older rows have no
enrollment; an in-flight handoff whose units came from an older writer can remain
pending. Use the deployed revision window when comparing SCA-6139 arms.

The committer emits only after acknowledged commit. A crash, a lost acknowledgement,
a failed metric call, or a process exit before scrape can leave a receipt without
a sample. Retries leave that receipt intact and emit nothing for it, including
after an ambiguous commit. Compare the durable `transcript` count with the sum
of histogram counts over a closed window. Scrape loss, staleness, extrapolation
and resets make this an aggregate discrepancy signal; sustained gaps after
allowing for scrape boundaries indicate missing samples. The receipt uses the
server write timestamp to assign an audit window. The histogram uses the commit
response timestamp, which can be later under contention. Keep the failed-stamp
and pending counts visible when comparing percentiles, which describe sampled
Finishes only.

## Provider-to-GPU fallback shadow evaluation

The offline evaluator uses a candidate deadline of 120 seconds from the same
Finish intent. That leaves three minutes of the five-minute pipeline budget.
It considers only sealed, full native Soniox units for GPU-supported languages.
Eligible triggers are provider queue/slot waits and vendor holds before a billable
attempt, or explicit unbilled 429/credit refusals after they settle. A successful
result wins. A running, timed-out or abandoned POST requires reconciliation; a
missing local artifact cannot certify the vendor rejected the billable request.
Exhausted attempt records, exhausted billable attempts and unavailable GPU
reservations all refuse the candidate.

The proposed GPU reservation key is the finalization job, Finish revision,
immutable unit ID and destination lane. Shadow takes no reservation. Activation
would need one durable compute reservation per key for the full unit, honoring
GPU admission and audio-hour caps, plus a transactional route change that
rechecks the current canonical content owner, privacy generation, seal, result
and attempt ledger. The vendor caps and Soniox reservation remain authoritative.
Unknown submission state retains its original reservation and blocks a second
spend until reconciliation resolves it.

The tested provider CAS preserves one token across duplicate delivery and lease
adoption, accepts a late success for the current token once and rejects a stale
settlement. A provider job stays outside the GPU scheduler ring in shadow.
A counterfactual state change through the real content-owner fence in the
simulator rejects a stale provider start and settlement. In the opposite order,
the running provider intent blocks that state change. The simulation does not
enqueue GPU work or reserve compute. The backend has no atomic provider-to-GPU
reservation and ownership transfer for this path, so end-to-end transfer and
spend guarantees remain unproven. Keep activation gated on separate approval and on an emulator
race in which the transfer and a late vendor result contend, with the losing
owner fenced and duplicate transfers consuming one compute reservation.
