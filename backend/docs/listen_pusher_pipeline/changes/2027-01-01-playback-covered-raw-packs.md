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

When a comparison would report a coverage or source identity loss, a second
bounded listing checks whether the saved list was only superseded. The new list
must hold all the saved time, and every saved fingerprint must still resolve
against the stored packs and chunks, generations included. The outcome is then
`grew` with reason `superseded`, which serve may publish like other growth. A
replaced generation, a missing original or any missing time stays `lost`.

Keep `PLAYBACK_INDEX_READ_DERIVE=shadow` until a fresh 24 hours pass the
[existing gate](2026-12-31-playback-index-shadow.md). Broken packs whose audio is
not encoded still count as `partial` with reason `validation`. `off` restores markers.
