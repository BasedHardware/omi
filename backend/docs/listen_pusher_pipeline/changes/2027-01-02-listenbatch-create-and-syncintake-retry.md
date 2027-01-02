# Go: erase raced pack uploads in the same call, and reuse an interrupted phone retry's copy

These changes are in `backend-go` only. There is no flag, schema or payload change.

## Raced pack uploads (`listenbatch`)

After each upload `listend` checks for a deletion and erases the generation it just created.
One failed check, or one failed erase, left the audio behind: the socket ends with the pack, and a
reconnect writes to a new path. The erase also shared the check's two seconds, so a slow check
could use them up. The contract is in
[Original audio](../../../../backend-go/internal/adapters/listenbatch/README.md#original-audio).

- For an object this upload created, a failed check is read once more, with a new two-second limit.
- The erase has its own time limit and up to three attempts.
- If the erase answers 404, the purge was first. The result is the deletion, not a custody error.
- An earlier generation is never erased. If the authority stays unreadable, or every erase fails,
  the object is left to the account or conversation purge, as before.

## Interrupted phone retries (`syncintake`)

A [phone retry after a missing GPU upload](../../../../backend-go/internal/adapters/syncintake/README.md#phone-retry-after-a-missing-gpu-upload)
could stage its audio and stop before the commit and the cleanup. Every later retry then answered
503 until the staging bucket expired the copy after seven days.

A retry now reuses that copy if it reads back byte for byte and is at most an hour old or under a
hold. The bucket deletes copies by age, so an older one could disappear before the queued work
reads it. An older copy still answers 503 until the bucket expires it. Different bytes, or the
failed chunk's own generation, are also refused. A retry that fails later does not delete a copy
it only reused.

Tests: `TestSocketErasesUploadRacedByDeletion`, `TestSocketKeepsUploadAfterCheckBlip` and
`TestCreateBoundsItsRetries` in `listenbatch`, `TestRetryReusableNeedsRemainingLifetime` in
`batchobjects`, and `TestMissingRetryReusesInterruptedStage` in `cmd/apid`.
