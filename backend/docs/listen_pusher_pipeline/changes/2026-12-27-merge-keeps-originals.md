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

## What a delete still owes

An original waits while a link of it is `waiting`, `ready` or `unresolved`, however old. While the pause is on, the later
look of an owner's delete erases nothing and asks again. Such a delete stays owed. When the owner deletes a conversation
that merges had put words into, the records of its sources get `original_owed_at`. Nothing erases by it.
`omi_sync_originals_owed_records{why}` and `omi_sync_originals_owed_oldest_seconds{why}` show both: `waiting` for the
first two, or `held` while a legal hold is on, and `merged` for the last. A record can be in two of them. During the
pause the age is shown only here: the overdue alert then counts late answers alone. `omi_sync_merge_originals_kept_total{record="uncounted"}` counts deletes that could not
write the mark. An original that another conversation needs as well can be among `merged`.
