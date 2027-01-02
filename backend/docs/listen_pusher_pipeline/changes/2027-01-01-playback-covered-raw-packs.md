# Playback index checks read only the raw audio they need (SCA-6569)

The first 24-hour window of the
[playback index shadow](../audio-custody-and-playback.md#read-time-playback-index-derivation)
failed its serve gate on errors, latency and unexplained losses. Three causes:

- **Errors.** Discovery validated every raw pack strictly, so one pack with an
  unplaceable frame table failed the whole recording, even when encoded chunks
  already held all of its audio. The saved list skips such a pack.
- **Latency.** Each committed regional pack cost a media metadata read, a
  manifest metadata read and a manifest download, covered or not. Long
  recordings spent the shared eight seconds on manifests that were then discarded.
- **Losses.** A list saved before encoding names raw packs. Encoding hides those
  packs and cuts the same audio differently, so the comparison reported a
  coverage or source identity loss although no audio had gone.

`list_packs(covered=...)` now leaves out a pack once its media metadata shows
that measured chunks hold every sample of its capture interval. It does so
before reading the manifest. Chunks without a span prove nothing. A pack with
any uncovered sample is still validated and decoded in full, and still fails the
check when broken. The marker repair job shares this proof. Each regional pack
still costs one metadata read.

In shadow, a second bounded listing labels a coverage or source identity loss
`superseded_unproven` when the new list holds all the saved time and every saved
fingerprint still resolves against the stored packs and chunks, generations
included. The outcome stays `lost`, and serve neither runs this check nor
publishes the new list. Matching time does not prove matching sound: an ordinary
sync write can replace a same-key chunk with different audio while the raw pack
stays stored. A failed check keeps the first reason.

Serving these lists needs proof that ties the encoded chunks to the saved raw
source. Until then serve keeps the saved list and leaves a repair marker, as for
any loss.

Keep `PLAYBACK_INDEX_READ_DERIVE=shadow` until a fresh 24 hours pass the
[existing gate](2026-12-31-playback-index-shadow.md). Broken packs whose audio is
not encoded still count as `partial` with reason `validation`. `off` restores markers.
