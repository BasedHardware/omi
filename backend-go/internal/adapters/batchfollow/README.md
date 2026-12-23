# Session summary outbox

`SessionOutbox` reuses the Python sync reprocessing row and named task
protocol. The session store owns the quiet interval and schedules one summary
per session. The Firestore transaction checks that the conversation still
exists and makes the wake idempotent by session and conversation.

`TestSessionSummaryEnqueuesOnce` verifies a repeated wake retains the same
outbox revision and due time.

A pending account deletion defers external Sync summaries for the existing
retry interval. Only a missing or deleted conversation retires the session
on this path. `TestSummaryDeletionFence` checks the capture kinds and
`TestExternalSummaryAfterCancelledDeletion` in workerd verifies that the
summary runs once after cancellation and the next upload is admitted.

`WakeV3` asks Python for a v3 builder pass on the same queue and handler (kind
`v3_wake`), named by session and revision. A session's own v3 row gets no
summary task, because the builder writes the card's notes.
`TestV3SourceIsWokenNotSummarized` covers both.
