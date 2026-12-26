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

## Late words

Words that join an uploaded conversation after its notes were requested make a new
request for the new revision (`go_session_revision`). A replay of a revision never
does. `go_late` on the row tells Python how that rebuild differs from its own sync:

| Field | Meaning |
| --- | --- |
| `tasks` | `keep`: the earlier notes made tasks, so the rebuild changes none and adds none |
| `quiet` | The words landed over 24 hours after the conversation ended: no summary push, and no reminder for a time that has passed |
| `extra` | The notes were finished once already. Python runs at most `GO_LATE_NOTES_DAILY_LIMIT` of these per UTC day for all services |
| `version` | The row version that late words alone asked for. Python's `GO_LATE_NOTES_REBUILD_ENABLED` switch and daily limit apply only to that version |
| `waiting` | Written by Python: the run is over the daily limit and waits for the next day. Later words join it without a request |

Python must understand `go_late` before a worker writes it, so deploy Python first and
roll it back last. An older worker reads the newer rows as settled requests.

A discarded or locked conversation is left alone and logged as `go_batch_summary` with
cause `discarded` or `locked`. A 72-hour park opens for the new words as it does for
Python's own sync. A row that gave up on empty notes opens once for each budget that the
content write grants, at most twice. `TestLate*`, `TestOnlyFinishedNotesMakeAnExtraRun`,
`TestWordsJoinARunThatWaitsForTheNextDay`, `TestAgeGateReopensForNewWordsOnly` and
`TestEmptyNotesReopenOncePerGrantedBudget` cover these rules.
