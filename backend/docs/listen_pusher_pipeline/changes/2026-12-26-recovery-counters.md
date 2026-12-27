# Recovery counters

For the previous hour, sum the per-process increases of
`omi_finalization_dead_letter_audio_handoffs_total`. Each increment represents one newly
committed native recording job on finalization exhaustion. An existing registration,
an abandoned transaction attempt and an ordinary capture close add nothing. Compare
the count with ready_chunk age. The count cannot establish how long a recording waited.

Group the increases of `omi_conversation_partial_erasure_total` by `outcome`.
The unit is an interrupted delete worker attempt. A single job can appear more than once.

- `done` means the worker recorded completion after erasure or found no tombstone.
- `held` means a hold or deletion fence prevented erasure.
- `retry` covers a busy gate, expired transaction or worker exception.

A missing job, stale generation or concurrent claim adds nothing. The counters contain
no identifiers. A missing series leaves the outcome unknown. Counters are best effort
and cannot establish that an individual recording was transferred or erased.
