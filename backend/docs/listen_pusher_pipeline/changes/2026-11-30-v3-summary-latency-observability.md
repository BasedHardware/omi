# V3 summary and speech-gap timing

The first-summary server clock starts at the later of End and the latest contributing recording's
transcript commit. The builder copies the existing `v3_speech_landed_at` stamps onto the derived row
during projection. Rows without that clock are omitted. Manual End uses the owner cut or Finish request
stamp when present and falls back to the last speech timestamp. An automatic End uses last speech.
The first successful summary commit emits the sample before memory extraction. Its receipt distinguishes
notes from an outline with an overview and prevents retry samples. Backfills and rewrites are excluded.

The done-shown clock ends at the first committed done tile with a summary, including early display and
on-open notes. The early write keeps a receipt on the same document so a retry after a derived-effects
failure cannot count it again. This measures server state available to clients. The wait counter classifies
the outcome of the requested stage. A summary wait that runs out with an outline is counted as a timeout
and retains its original response header.

The existing end-to-summary and Finish-to-visible histograms keep their existing samples and labels.
Companions split those samples by the `fast_end_feedback` arm. The batch admission-to-text companion
uses the effective lease priority, including the downgraded class. It carries only the priority to avoid
multiplying arrival and rollout combinations. The fast-finish skip counter adds native manual stop and
manual-end-marker disabled reasons.

The builder records positive internal speech gaps at the final window's first committed lock, plus the
maximum gap per group, with zero for no gap. Overlapping speech forms one interval and known reconnect
holes are discounted when continuity is enabled. For a 120 s threshold, subtract the max histogram
`le="119.999999"` bucket from its count to find the groups that would split. Use the analogous
cutoffs for 180 and 240 s. Apply the same subtraction to the per-gap histogram to count extra cuts.
These estimates use internal gaps in groups the background builder settled under the current policy.

The sync Cloud Run keep-list names the new v3 families explicitly. The shared profile already keeps
`omi_.*`, and the sync and projection pump profiles keep `omi_batch_pipeline_.*`. Backend-listen's bulk
scrape keeps the families outside its fast filter. No extra Firestore read or write request is needed
for the new fields.

See the [listen pipeline contract](../../listen_pusher_pipeline.mdx).

## Rollout and flag state

Always on: there is no flag. Every observation runs after its commit inside `safe_metric`, so a metric
failure never affects the write. The arm label reads the existing `fast_end_feedback` reliability experiment;
it does not change that experiment's state. The settled speech-gap observation runs once per stretch, in the
pass where every planned window is locked and a stored row was still open; replays and late appends to a
settled stretch observe nothing. Rollback is reverting this change; the two receipt booleans left on rows are
inert without it.

## Evidence

The 2026-11-30 production investigation (read-only `ro-prod` aggregates) found `end_to_summary{end="auto"}`
p50 ≈ 33 min dominated by late-arriving audio, no arm-labelled latency metric, and no way to size the 300 s
silence gap. Tests: `test_summary_persistence.py`, `test_conversations_v3_review.py`,
`test_conversations_v3_live_passes.py` (reconcile-level gap observation), `test_conversations_v3_created_delivery.py`,
`test_reliability_experiment_fast_end_feedback.py`, `test_batch_capture_to_text_latency.py`, and the scrape
contracts `test_attach_cloud_run_gmp_sidecar.py` and `test_serving_podmonitoring_chart.py`.
