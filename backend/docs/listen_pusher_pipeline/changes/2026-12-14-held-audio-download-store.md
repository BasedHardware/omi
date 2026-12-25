# Held-audio downloads use the batch store

Held-audio downloads now use the same batch store to look up a held segment and configure artifact access. The artifact factory previously received the namespace string and failed before the download could look up the segment.

The fix ships with the next backend release. A regression test checks the store passed to the artifact factory and verifies that the download returns the held WAV bytes.

See [offline speech continuity](../sync-and-recovery.md#offline-speech-continuity) for the replay contract.
