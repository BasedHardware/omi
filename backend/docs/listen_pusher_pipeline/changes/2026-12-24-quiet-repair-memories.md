# Memories for quietly repaired conversations

SCA-10783. A conversation repaired with `v3_quiet_repair` now gets its memories. Nothing is sent, as before.

- `settle_processing` arms `v3_memory_pending` for the content it settled when the row is a quiet repair and its notes
  were written. This covers every pass that settles notes, the automatic summary retry included.
- `service._process` then wakes the memory stage. A lost wake, and a pass that settles outside the builder, waits for
  the stage's sweep.
- `policy.memory_eligible` no longer refuses a quiet repair.
- `MEMORY_BACKFILL_AGE` is 3 days, not 7. This applies to every conversation: a memory from one more than 3 days old
  carries the day it was said.

Rollback: revert. Repaired conversations are then left without memories again.
