# Go: erase uncommitted pack uploads on retry, and reuse an interrupted phone retry's copy

These changes are in `backend-go` only. There is no flag, schema or payload change.

## Uncommitted pack uploads (`listenbatch`)

After each upload `listend` checks for a deletion and erases the generation it just created.
If that check or the erase failed, the error lost track of the generation. A retry of the same pack
found the object already stored, took it for an earlier one and left it after the deletion.

- The archive now remembers each generation it created until a deletion check clears it. A retry
  that finds a deletion erases that exact generation.
- A generation that a check has cleared is never erased here. A cancelled account deletion or an
  in-flight legal-hold gate keeps it. A check that cannot be read still erases nothing.
- If the erase answers 404, the purge was first. The result is the deletion, not a custody error.

The record lives in the archive's memory, one per socket. Today the session ends the socket when a pack
fails, and a reconnect uses a new capture root and so a new path. An object left at that point still
depends on the account or conversation purge.

## Interrupted phone retries (`syncintake`)

A [phone retry after a missing GPU upload](../../../../backend-go/internal/adapters/syncintake/README.md#phone-retry-after-a-missing-gpu-upload)
could stage its audio and stop before the commit and the cleanup. Every later retry then answered
503 until the staging bucket expired the copy after seven days.

A retry now reuses that copy if it reads back byte for byte. Different bytes, or the failed
chunk's own generation, are still refused. A retry that fails later does not delete a copy it
only reused.

Tests: `TestRetryErasesUncommittedGeneration` and `TestPurgedGenerationCountsAsErased` in
`listenbatch`, and `TestMissingRetryReusesInterruptedStage` in `cmd/apid`.
