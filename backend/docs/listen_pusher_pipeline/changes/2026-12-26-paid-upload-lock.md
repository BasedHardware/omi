# An old lock no longer locks words saved for a paying owner

An upload keeps the paywall lock it got when it arrived. Its audio can wait for weeks. If the owner starts to pay
meanwhile, the purchase opens the conversations saved by then, but the words saved later were still locked, and a
locked conversation gets no summary.

Both writers now read the owner's plan when they save the words of a locked upload, by the rule that already opens a
locked conversation when its owner reads it (`utils/conversations/paid_lock_recovery.py`):

- Python batch projection: `utils/batch_pipeline/paid_upload_lock.py`.
- Go sessions: `backend-go/internal/adapters/batchconv/session_paid_lock.go`, in the transaction that saves the words.

| Owner when the words are saved | Lock |
| --- | --- |
| Paid plan running, also in a trial | opens |
| Cancelled, paid period still running | opens |
| Payment overdue but the plan is kept (grace) | opens |
| Plus with hours left this month | opens |
| Plus without hours left | stays |
| Billing paused in Stripe while the subscription stays active (`pause_collection`) | opens until the stored period ends |
| Refunded without ending the plan | opens until the stored period ends |
| Refunded and ended, Stripe status `paused`, failed payment without grace, period over: Free or inactive | stays |
| A plan given only by a promotion | Python opens, Go keeps the lock |
| Plan or usage unreadable | stays, asked again (below) |

A failed read is tried again before the words are saved: Go's outbox repeats the flush, and Python's chain head waits up
to 15 minutes. After that, and for a plan that does not parse, the words are saved locked. The next words of a Go upload
ask again, and so does every read of the conversation.

Speech that opens also joins and opens a neighbouring part of the same recording that an older upload left locked. A row
with `processing_deferred` is left alone. Upload identity (`chunk_identity`) still uses the lock the upload arrived with.

It books no minutes and releases no audio: privacy blocks, storage off, deletion and held audio are decided before these
words exist. A lock on a live recording is not changed here. There is no switch. To undo it, revert the change.
