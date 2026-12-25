# Stage 3 parked empty ASR recovery

The production overlay now matches the live limit of 150 units per UTC hour for
[parked empty ASR recovery](../../runbooks/batch-language-recovery.md#parked-non-language-empty_asr-units)
on `backend-integration`. On Dec 23 a rolling hour reached 288 unparks, above
the safety threshold of 280. The eligible owners and the code default are unchanged.
