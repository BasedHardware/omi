# Follow-up discovery starts at a random open row

Date: 2026-12-22

**Problem.** Finished uploads stayed `processing` because the follow-up that closes them was never attempted. A serving
process lives for about 320 discovered rows, so it never completes a pass, and each one started at a point uniform in
*time*. Commits are not uniform in time: 2026-12-15 holds 256k of about 1.2M open rows, where other days hold 6-30k.
Of sampled `persisted` rows, 92% committed on 11-28 had a logged attempt in 60 h, against 10% of those from 12-15.

**Change.** `seed_offset` starts at the commit time of a random open row instead. Same number of reads, no new index,
no flag. Existing stuck rows are reached by the ordinary attempt; nothing is rewritten.

**Limit.** A row whose attempt is refused still stays open. Most are the v3 custody refusal (SCA-9980).

**Rollback.** Revert the commit. `BATCH_PIPELINE_PROJECTION_FOLLOWUP_BACKOFF_SECONDS=0` also stops seeding, with
backoff. Contract: [follow-up desync](../../batch-pipeline-serving.md#follow-up-desync-2026-11-05).
