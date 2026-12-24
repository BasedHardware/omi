# Follow-up discovery starts at a random open row

Date: 2026-12-22

**Problem.** Finished uploads stayed `processing` because the follow-up that closes them was never attempted. A serving
process lives for about 320 discovered rows, so it never completes a pass, and each one started at a point uniform in
*time*. Commits are not uniform in time: 2026-12-15 holds 256k of about 1.2M open rows, where other days hold 6-30k.
Of sampled `persisted` rows, 92% committed on 11-28 had a logged attempt in 60 h, against 10% of those from 12-15.

**Change.** `seed_offset` starts at the commit time of a random open row instead. Same number of reads, no new index,
no flag. Existing stuck rows are reached by the ordinary attempt; nothing is rewritten.

**Old text is not new content.** A late follow-up used to give a notes row parked by the 72 h age gate a fresh window, so
a week-old conversation got full processing. Now a follow-up whose text is itself past the gate (`content_at`) leaves
the row parked. Newer text reopens it with a full window, as before.

**A late close spends nothing from this month.** Speech received over 72 h before its upload closes is billed to its
capture month (`late_period`), whatever `BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED` says, and stays out of the live fair-use
windows. A month the owner chose to spend still pays. An upload that closes within 72 h is billed as before. A partial
records the segments it billed on time (`usage_committed_on_time_segments`), so the final close bills only the others.
For an older partial the paid ones are those written before its bill, if they add up to the seconds billed.

**Limit.** A row whose attempt is refused still stays open. Most are the v3 custody refusal (SCA-9980).

**Rollback.** Revert the commit. `BATCH_PIPELINE_PROJECTION_FOLLOWUP_BACKOFF_SECONDS=0` also stops seeding, with
backoff. Contract: [follow-up desync](../../batch-pipeline-serving.md#follow-up-desync-2026-11-05).
