# Session staging objects

The session adapter uses create-only, generation-pinned staging under
`batch-pipeline/<namespace>/session-staging/owners/<sha256(uid)>/<chunk>/`.
The authenticated owner scopes every read and delete. Account purge operates on
the owner prefix and conversation purge uses only the chunk keys selected by
session privacy. `TestStagingRemovesOnlyExactVersionInChunkPrefix` exercises
generation-specific cleanup with a local storage fixture.

`Stored` reads only metadata, and only the bucket's 404 for that exact generation
means the copy is gone (`TestStoredFindsOnlyTheExactGeneration`).

`Restage` is the one write that replaces a copy. A new upload that reopens a
failed chunk puts its audio over the generation the failed attempt left, and
only that one. A copy under a hold cannot be replaced and does not end with its age,
so it is reused, also when the hold came after the look-up and the bucket answers the
write with 403 or 412. `Open` reports a copy the bucket no longer has as `ErrCopyGone`. `TestRestageReplacesOnlyTheEndedCopy` covers the races.

`Renew` writes a copy onto its own name for another term of the bucket's age rule, and names the generation it replaced
in the metadata `renewed_from`. A crash before the caller records the new one leaves a row that names the old: `Renew`
and Python's saver then find it by that name (`TestRenewCopiesOnlyTheRecordedGeneration`).
