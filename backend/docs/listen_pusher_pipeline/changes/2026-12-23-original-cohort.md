# Restrict separate original retention to a fixed owner set

Refs #29267. The [rollover controls](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff)
default off. No deployment bindings change. The single-owner QA pins still work independently.

For backend-sync only, prepare one version-pinned Secret Manager value for
`RECORD_WAL_RETAIN_ORIGINAL_OWNER_SET` from the verified 468 affected owners.
For each exact UID hash the UTF-8 bytes of `record-wal-29267-v1:` followed by that UID with SHA-256.
Sort the 468 distinct lowercase hex digests ascending and join with LF without a trailing newline.
The result is 30,419 bytes. Keep inputs and output private. Never log them or put them in Git.
Pin the same reviewed version at every step. An absent, malformed, unsorted or duplicate set
disables both incident selections. The service cannot independently establish the source of the set.

Set `RECORD_WAL_RETAIN_ORIGINAL_PERCENT` for [signed files](2026-12-22-signed-phone-original.md)
and `RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_PERCENT` for [old unsigned files](2026-12-22-old-phone-original.md)
independently. Each accepts only 1, 10, 50 or 100, selecting the first 4, 46, 234 or 468 owners
respectively. Round down before applying per-file checks. Any other value selects zero.
Both require explicit packet enforcement at a valid positive percentage. Unsigned custody
also requires the unsigned replay key empty. Neither selection extends replay or Go routing.

Start each path on one QA device. Require two separate originals verified on readback, playable
before local cleanup, and a forced failure that keeps the local file. Advance one step at a time
only as verified saves rise without new errors, lost playback or duplicate processing.
If audio may be lost, stop immediately. Explicitly set the percentages to 0 and disable the
separate QA custody pins to stop new copies. Confirm the serving revisions. Existing accepted
receipts remain verifiable, playable and erasable. New reservations and publication recheck
the appropriate path's selection. Keep the existing privacy, device and session proofs.
