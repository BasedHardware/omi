# Compare workerd's Record reader with Python in place (SCA-11601 PR-5)

Off: `GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED` stays `false` in every manifest. The same switch now also
accepts `shadow:N` (N from 1 to 100), which compares N% of recordings. Only the exact value `true` opens the live route,
so one setting can never do both. Set it on `backend-integration`; any other value is off.

An operator laptop cannot read the audio buckets or decrypt enhanced recordings. `backend-integration`, which runs
Record admission, and `workerd` can do both. For a sampled sealed recording whose audio Python has already proven,
`utils/batch_pipeline/record_parity_shadow.py` asks workerd for the existing read-only prepare and compares the reply
with Python's own units. It runs after admission has its units, in a background task, one at a time per process.
Admission never waits for it and never sees its errors.

- Only `prepare: true` is ever sent. It writes nothing to Postgres or GCS and calls no vendor. The module has no
  commit, claim or custody write.
- The probe can outlive a deletion, so it reads the live Firestore authority (deletion marker, account, privacy
  generation, tombstone, conversation) before prepare and before every object it reads again. workerd checks the same
  rows before it opens an object and every second while it reads. A refusal ends the comparison as `fenced`; no answer
  ends it as an error. Each check is five reads, so a `shadow:N` read budget must count one per object.
- workerd checks Python's `inventory_digest` itself and now tags a different listing `record_inventory` (still `503`).
  An older workerd sends no tag, and such recordings count as `go_refused`.
- Each `chunk_key` binds the SHA-256 of a 30-minute WAV. The probe rebuilds the key from Python's samples at Go's
  start, so equal keys prove equal samples, length and cuts. Start times are compared apart from the samples.
- `omi_batch_pipeline_record_parity_shadow_total{outcome,protection,bucket}` counts results.
  `omi_batch_pipeline_record_parity_shadow_prepare_seconds{protection,bucket}` times prepares that got a read slot.
  `long` is 30 minutes or more. Neither logs nor metrics name an account, recording or object.

| Outcome | Meaning |
| --- | --- |
| `match` | Same samples, and starts within half a sample |
| `clock_rounding` | Equal once Python uses `v2_start` instead of the millisecond object name |
| `inventory_mismatch` | workerd listed other objects or generations |
| `pcm_mismatch` | Different samples, or Go accepted a hole |
| `go_busy`, `go_timeout` | No read slot, or over the 25 s limit |
| `go_refused` | workerd declined, for example at any uncovered frame; the live route would leave it to Python |
| `fenced` | The recording was deleted, or its privacy changed, before the comparison finished |
| `error` | No answer from workerd, or the probe's own read failed. Says nothing about parity |
