# Give a suspended finalization job a new dispatch budget after a day

A job whose five replay dispatches were never claimed was held until some
earlier task was accepted. If the queue had lost those tasks, nothing sent
another, and the due-marker sweep only made the job due again to be refused.
The conversation stayed in `processing`.

A hold older than 24 hours now gets five new dispatches on its next due pass.
The daily due-marker sweep supplies that pass, so jobs that are already held
recover too. See `../conversation-lifecycle.md` for the contract.
