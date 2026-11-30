# Provider STT eligibility-to-start sample

Use this read-only sample after the eligibility timestamp change is serving and a fresh UTC window has elapsed. It reads provider job documents only, emits aggregate counts, and never prints row IDs, attempt tokens, or transcript data.

Run from `backend/` with credentials scoped to the intended Firestore project:

```bash
python -m scripts.batch_provider_stt_wait_sample \
  --project <firestore-project> \
  --stage prod \
  --since 2026-11-30T00:00:00Z \
  --until 2026-12-01T00:00:00Z \
  --page-size 100 \
  --max-pages 20
```

`--since` is inclusive and `--until` is exclusive. Each pass reads at most `page-size × max-pages` provider rows, plus a one-document lookahead to report truncation. Keep those bounds explicit and use a narrow window when checking coverage. A truncated pass is not a complete fleet estimate; repeat with a separate window or a larger reviewed cap and report each pass.

The output reports the UTC window, unique attempts whose `started_at` falls inside it, paired and missing counts, nearest-rank p95 wait, the longest paired wait, truncation, and counts by timestamp provenance. Attempts are deduplicated by their private token within each job. `provider_attempts[].eligible_at` is paired with that same attempt's `started_at`; a legacy current `provider_intent` is used only when it is not already represented in the attempt list. Historical attempts without a persisted eligibility time remain missing and are never backfilled.

Provenance values identify the writer boundary: `provider_admission` for fresh pending admission, `vendor_held_redrive` for a parked vendor unit released to pending, and `eligibility_observed` when a previously unstamped or funding-deferred row passes its current policy and health checks. Provider failover keeps the first eligibility time for the same active period. A new hold or funding/policy deferral clears the active clock; the next start records a new period. Report `paired_count / deduplicated_attempt_count` as coverage alongside p95.

Do not use the ordered-merge backlog release clock for this metric: that release acts on rows after transcription and cannot establish a pre-start eligibility boundary.
