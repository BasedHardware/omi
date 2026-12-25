# Give a suspended finalization job a new dispatch budget after a day

A job whose five replay dispatches were never claimed was held until some
earlier task was accepted. If the queue had lost those tasks, nothing sent
another, and the due-marker sweep only made the job due again to be refused.
The conversation stayed in `processing`.

A hold that is one to seven days old now gets five new dispatches on its next
due pass, at most six times for one worker lease. The daily due-marker sweep
supplies that pass. Holds older than seven days stay held, so a deploy does not
release an old backlog. A dispatch that nobody claims makes no model call. See `../conversation-lifecycle.md` for the contract.
