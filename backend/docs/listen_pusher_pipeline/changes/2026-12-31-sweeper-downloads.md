## Hourly record seal downloads (SCA-11858)

Retired with the record seal sweeper by SCA-11601 PR-8b. The text below is historical.

The [record seal sweeper](../record-seal-and-scheduling.md) can spend its planning budget
waiting for serial object reads, even with only four candidates. The worker image enables
up to four concurrent version-pinned downloads per authorized walk, each at most 12 MiB
by listed size. The prechecked tail is still read once. Decoding, overlap checks, proof order
and the transaction stay serial. Manual repairs and other consumers keep serial downloads.

After the batch worker rollout, compare the final summary's consumed payload counts
(`plan_chunks`, `plan_bytes`) and `plan_walk_ms` with the phase timings, including on
budget exhaustion. Verify six consecutive hourly Jobs complete in under 180 seconds each.
