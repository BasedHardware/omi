# Merges leave conversations with archived phone audio in place (SCA-9435)

Some phone audio is archived under a conversation's own id. If a merge moves that conversation, deleting the merged
one does not reach the archive. Two marks say a conversation holds such audio:

- `record_wal_original_v1` ([separate originals](2026-12-22-signed-phone-original.md)). Python refused these merges
  already. Go did not, in user merges, smart absorb (including its ancestors) or sync assignment. It does now.
- `record_wal_device_original_v1`, new. Nothing writes it yet. The next change saves uploads refused for a changed
  device id, and must not start before every service that merges has this one.

The new mark is separate because `has_retained_custody` also stops finishing, retry and repair paths, which a saved
copy must not do. Only merges and erasure read it (`holds_original`, `has_device_original`).

In sync assignment, a conversation with the new mark is never absorbed by another. The plan is made again without
it, so the incoming audio still lands. A retry already held by a marked conversation goes back to it, and other
conversations may still join it, because its id does not change. Go plans the same way (`keepDeviceOriginals`).

Erasing a conversation's audio clears both marks.
