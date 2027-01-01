# Playback shadow card retries and discovery timing

A [card check](../audio-custody-and-playback.md#read-time-playback-index-derivation)
used to succeed when a claimed recording failed comparison. A child loss now
counts once as a recording loss and makes the parent partial with reason
`child_lost`, so the card uses the short retry cooldown. A deadline that
prevents completion also leaves the parent partial.

Shadow overlaps two read-only recording checks at a time within the original
eight seconds and four-recording limit. Two dedicated sibling workers share
the existing leaf I/O pool. Saturation falls back to serial checks. Serve
still processes children serially to preserve write and wake order. Its
latency must be checked separately before widening traffic. The same owner,
claim, generation, manifest, decode and publication checks still apply.

Use `omi_playback_index_stage_seconds` by stage and result to distinguish
owner reads, encoded listing, raw inventory, raw proof and projection.
Failed stages contribute timing samples. Overlapping durations do not add
up to card latency. Group partial attempts by reason to distinguish frame,
manifest, metadata and decode failures. Unknown validation errors retain
`validation`. Labels never contain exception text or object identifiers.

Break down `omi_playback_index_mismatch_total` by scope, reason and shape.
Missing or replaced timestamp keys, retimed keys with unchanged spans and
changed spans all fail coverage. A generation change can fail source identity
even with identical spans or new keys. These are comparison failures, not
proof of deleted audio. The fixtures in `test_playback_index_read_derive.py`
exercise both levels with real fingerprints.

Keep shadow until Release reviews a fresh 24 hours after rollout. Require zero
unexplained losses across scopes, less than 1% partials plus errors on opens
and cards, and p95 below two seconds. Check eligible detail and sync audio
requests when a service has no attempts. General traffic alone cannot prove
comparison coverage. Explicit off retains marker repair.
