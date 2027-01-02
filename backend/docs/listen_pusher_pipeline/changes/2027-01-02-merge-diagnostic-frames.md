# Manual merge keeps packets that decoded to zero samples

A private capture pack can contain an undecodable packet. Its diagnostic frame has no samples, but its timestamp can
overlap another frame. A pack holding only that packet can also have zero duration.

[Manual merge](../conversation-lifecycle.md#manual-merge-and-live-audio) now checks the pinned custody manifest when
the listing skips such a pack. Only frames with samples need time coverage from the same source. An overlap between
audio frames, a mismatch or missing audio still stops the merge. Matching times cannot prove identical sound, so
merge copies both verified versions to [set-aside storage](2026-12-26-merge-carries-hidden-raw.md) before deleting
either source. A failed copy keeps every source intact.

This ships with the backend, with no new flag or reader changes. Revert to restore the previous refusal.
The merge tests in `tests/unit/test_merge_carries_raw_audio.py` check both copies at the first deletion.
