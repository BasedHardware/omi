[Stamped playback reads](../audio-custody-and-playback.md#conversation-playback-artifact) log one line when a build
fails: `stamped playback source could not be read failed=2 of=9 pieces=3:not_found,7:timeout`.

- The number is the place of the stored object in time among those of this build, from 1, whatever was read first. A
  batch of several parts is one piece. At most 20 are named.
- The cause is one of a closed list: `not_found`, `generation_changed`, `timeout`, `storage_error` (any other answer of
  storage, or no connection), `checksum_mismatch`, `coverage_mismatch`, `decrypt_error`, `decode_error`,
  `identity_mismatch` (no committed route, or one to another capture), `switched_off` (raw reads are not admitted),
  `not_listed` (the listing has no object for the time) and `other`.
- A piece that another stored format could replace is not named. When every format fails, the last one tried counts.

The line holds no owner, conversation, path, bucket, time or exception text. The line it replaces held the path of the
piece; builds without stamped sources keep it. Two ends were silent before: a batch or a live capture that was
not found at the chosen version, and a live capture refused by its route. Storage calls, retries and the caller's
exception are unchanged. No flag or metric was added.

[Tests](../../../tests/unit/test_stamped_playback_source_log.py) cover each cause, the order with parallel reads, a
batch beside single parts, and that nothing private is logged.
