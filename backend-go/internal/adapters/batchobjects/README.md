# Session staging objects

The session adapter uses create-only, generation-pinned staging under
`batch-pipeline/<namespace>/session-staging/owners/<sha256(uid)>/<chunk>/`.
The authenticated owner scopes every read and delete. Account purge operates on
the owner prefix and conversation purge uses only the chunk keys selected by
session privacy. `TestStagingRemovesOnlyExactVersionInChunkPrefix` exercises
generation-specific cleanup with a local storage fixture.

`Stored` reads only metadata, and only the bucket's 404 for that exact generation
means the copy is gone (`TestStoredFindsOnlyTheExactGeneration`).

`Restage` and `Renew` are the only writes that replace a copy. A new upload that reopens a
failed chunk puts its audio over the generation the failed attempt left, and
only that one. A copy under a hold cannot be replaced and does not end with its age,
so it is reused, also when the hold came after the look-up and the bucket answers the
write with 403 or 412. `Open` reports a copy the bucket no longer has as `ErrCopyGone`. `TestRestageReplacesOnlyTheEndedCopy` covers the races.

`Duplicate` copies the audio of words that a deletion hid under another name, and keeps a copy that is there
(`TestDuplicateGivesTheAudioAnotherName`). `Renew` copies it onto its own name, which gives the copy a new age. It
replaces only the generation it was told of. A copy under a hold stays as it is (`TestRenewGivesTheCopyANewAge`).
