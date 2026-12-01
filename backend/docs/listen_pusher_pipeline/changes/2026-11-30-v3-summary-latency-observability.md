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
