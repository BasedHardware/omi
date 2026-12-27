# A merge keeps upload originals during the audio purge pause

While `CONVERSATIONS_V3_AUDIO_PURGE_PAUSED` is on, the cleanup of a merge leaves every upload original of its source
(`raw-sync/`, `raw-mobile-batch/`), not only the shared ones. Any value other than a clear no counts as on. Copying
audio to the merged conversation, the source's own files and holds do not change.

For a source with originals `database/kept_originals.py` writes the `shared` record that a delete writes for an original
it had to leave ([archive link cleanup](../sync-and-recovery.md#archive-link-cleanup)), and in `original_merged_into`
where the merge took the words. The record has no due time, so nothing erases by it. A record that is there already is
settled the same way: its clocks go. A resumed cleanup does this too for a source whose row is gone. A source that two
different merges took leads to itself, which says that nobody knows.

A record that cannot be written never stops the merge. `omi_sync_merge_originals_kept_total{record}` counts the
versions of originals as `written` or `failed`, and as `unlisted` the cleanups that could not list them. Look into any
`failed` or `unlisted` by hand: the log line `event=merge_original_kept` names the source.
