# Playback index shadow timing and comparison (SCA-6569)

A [playback index check](../audio-custody-and-playback.md#read-time-playback-index-derivation)
shares eight seconds of discovery time across the card, up to four recordings,
and any publication retry. An open reads regional receipts in groups of at most
12 on a dedicated 12-worker pool. The reader verifies media generations, digests
and frame manifests before merging in receipt order. Uncovered media still needs
a decode proof. An incomplete inventory cannot authorize publication.

Keep `PLAYBACK_INDEX_READ_DERIVE=shadow` for a fresh 24 hours from rollout on
all readers. Use `omi_playback_index_derive_total{mode="shadow",scope=~"open|card"}`
for the denominator and the same filter with `outcome=~"partial|error"` for
failures. A card can report a deadline or a child failure. Inspect
`scope="recording"` separately for the child's reason. Warmups have their own
scope. Group all shadow `lost` outcomes by `reason`, including child recordings.
Invalid stored spans, changed source identity, empty derivation and changed
coverage all still count as lost.

Require zero unexplained losses, under 1% failures and p95 under two seconds
on `omi_playback_index_derive_seconds` before serving. Set the flag to `off`
to stop comparisons and retain marker repair.
