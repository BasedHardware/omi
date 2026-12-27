# Correlate a Listen expiry with a stored pack

Python Listen keeps the single `live_audio_hold outcome=expired` summary for alerts.
Each pack also gets a best-effort `outcome=pack_expired` line before cleanup. It reports
the channel, inclusive first and last sequence numbers and frame count. Sequence numbers
are local to one channel on one connection. A time or sequence match alone proves nothing.

* `route_hash` is SHA-256 of the hex route key (itself SHA-256 of the object path without
  the optional `.enc` suffix). It identifies the expected destination even on a refused write.
* `receipt_observed=1` means Listen got a receipt before expiry. `receipt_hash` is SHA-256
  of the UTF-8 string `route_hash:media_generation:manifest_generation`.
* Unavailable hashes and sequence bounds read `unknown`. A storage thread can outlive the
  deadline. A missing receipt alone cannot establish whether the original was saved.

Keep these hashes out of metric labels. This change adds no storage operations, flags,
client messages or retry rules. [Hold tests](../../../tests/unit/test_live_audio_hold.py)
check redaction, late writes, receipt identity and cleanup under logging failures.
