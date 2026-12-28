# Session staging objects

The session adapter uses create-only, generation-pinned staging under
`batch-pipeline/<namespace>/session-staging/owners/<sha256(uid)>/<chunk>/`.
The authenticated owner scopes every read and delete. Account purge operates on
the owner prefix and conversation purge uses only the chunk keys selected by
session privacy. `TestStagingRemovesOnlyExactVersionInChunkPrefix` exercises
generation-specific cleanup with a local storage fixture.

`session-waiting/` beside `session-staging/` has the same layout and is for audio that
waits. The bucket has no age rule for it, and this adapter does not write there.
`SessionRoots` names both. `RemoveStaged` empties both and reports "gone" only when
both are, so a purge stays open and tries again after a failure in either one
(`TestErasureIsDoneOnlyWhenBothFoldersAreClean`).

`Stored` reads only metadata, and only the bucket's 404 for that exact generation
means the copy is gone (`TestStoredFindsOnlyTheExactGeneration`).

`Restage` is the one write that replaces a copy. A new upload that reopens a
failed chunk puts its audio over the generation the failed attempt left, and
only that one. A copy under a hold cannot be replaced and does not end with its age,
so it is reused, also when the hold came after the look-up and the bucket answers the
write with 403 or 412. `Open` reports a copy the bucket no longer has as `ErrCopyGone`. `TestRestageReplacesOnlyTheEndedCopy` covers the races.
