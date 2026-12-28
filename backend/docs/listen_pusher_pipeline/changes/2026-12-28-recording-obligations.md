# Independent recording obligations

The [recovery sweep](../sync-and-recovery.md#recording-release) checks the first owner mark for every
cut before claiming a recording and its source obligations in one commit. Each source waits for its
own claims, listings and open merges. The recording and its sources preserve shared upload originals.
See `tests/integration/test_recording_release_queue.py`.
