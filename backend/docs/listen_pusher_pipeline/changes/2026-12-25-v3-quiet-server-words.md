# Cards of the server's own late words are saved quietly

The server keeps the sound of a live talk itself. When it transcribes that sound days late, the words land now and the
card builder announced an old talk as a new one: to the person's apps and webhooks, and with tasks.

A card now takes the quiet repair mark (`v3_quiet_repair`) when a builder pass sends it to its notes, or shows it on
Home for the first time, more than a day after the last sound the server stored (`server_batch_audio_end`, or the end
of the recording where that is not kept). All its other words must also have been ready for over a day. Notes and
memories are written as usual. The rule is in `utils/conversations/v3/quiet_server.py`.

It also holds when the server left out a part it could not read, or found the rest in a later run
(`record_audio_partial`), and for a finished card such a run opens again. A repair of the server's own recording that
takes over a day therefore ends in a quiet card.

A finished card that takes the mark this way keeps its notes and tasks. It leaves the daily recap and the open loops.

Everything else is as before: a recording the phone uploads by itself, sound a phone returned to a lost recording
(`retry_proof_sha256`, `record_retry_partial`) or handed over from its own log, a recording that is still open, a failed
card the person opens, and a history backfill.

A phone upload can join the server's recording. While its words are the newest, the card is ordinary. Once a later run
of the server ends (`record_audio_partial.applied_at`), it is the server that is late again. A run over the whole
recording leaves no such time, so a recording with an upload stays ordinary after it. The uploaded sound can start such
a run itself. If that run ends before the builder's next pass, the card is quiet although the phone just brought the
words.

Files the server accepted and held until their release follow the same rule in any recording, also one from a phone.
Their day starts when the server accepted the file, or when its sound ended if that is later. Python sends the first
time with the held file (`hold_accepted_at`). Go Batch writes it (`v3_held_audio_accepted_at`) and the time the words
landed (`v3_released_words_landed_at`) together with the words. The accepted time is never older than the words the
recording already had, so fresh words from a phone keep the card ordinary. If a phone brings words after that, the card
is ordinary too. Go writes the same for an upload it parked for more than a day, such as until its owner paid.

The 72-hour tier is as before. An upload with its own row whose recording started over 72 hours ago gets
`processing_tier=historical`, and its card owes no notes, memories or push until the person opens it.

Python sends `hold_accepted_at` in the capture header, so a workerd that does not know it accepts the file
and its card is ordinary. Python and Go can deploy or roll back in any order.

A held file that Python batch transcribes itself follows the same rule. Intake keeps the time on the file's jobs
(`held_accepted_at`), and projection writes the same two fields together with the words. Intake and the projection host
can deploy in any order: until both have it, such a card is ordinary. So are held files taken in before that.

Any other upload that Python batch kept for over a day counts from its arrival (the job's `enqueued_at`), as in Go. It
waited in the queue, or was parked until its owner had allowance again. Uploads that wait already are covered too.

A conversation outside v3 has no recording and no builder, so assignment writes the mark when Python adds the words of
a held file to it. The server accepted the file, the talk ended and the conversation it joins was last saved, all over
a day ago. A conversation saved within the day may still owe its own tasks, so it stays ordinary. So does one that owes
them for longer: a status other than `completed`, `processing_deferred`, `deferred`, `summary_retryable`, an open
`sync_processing_hold`, no summary yet, or tasks a finishing job has yet to save. Later words of any other upload take
the mark off, also when Go Batch adds them.

Desktop uploads into an existing server recording follow both rules. When the server merges two such conversations, or
the bridge folds one into a live conversation, the words that join decide in the same way, and two quiet ones stay
quiet. These quiet conversations get their text, notes and memories, but no new tasks, app results, webhooks or pushes.
Tasks they had stay. If the person regenerates the notes, it is an ordinary conversation again.

Such a conversation has no memory stage, so the pass that writes the notes extracts the memories, as it does for an
ordinary one: none when the conversation is hidden or was deleted meanwhile. A finishing job runs that after its claim.
If the job is retried after the notes were stored, it makes the memories then, and still no tasks and no app results.

Not covered, so ordinary:

- Desktop uploads into an existing server recording in v3, also held ones. Their card may still be announced.
- Pendant journal audio that waits before the journal worker hands it over. Nothing on it says when the server had the
  last of it. Once handed over, it counts like any other upload.
- Conversations outside v3 whose words Go Batch adds, also from a held file, or whose upload waited here without being
  held.

With `RECORD_TOKEN_LEASE_MODE` or `RECORD_GAP_FILL` on, a phone can also add sound to a closed recording, and nothing on
the row says when. Both are off. Before one is turned on, that sound needs a time of its own that this rule reads.

Deploy Go Batch with `announceNewWords` (`session_quiet.go`) and every Python host with `announce_new_words`
(`quiet_server.py`) before the change that marks conversations outside v3. Otherwise fresh words that such a host adds
to a marked one arrive without tasks. A rollback of the marking alone leaves both in place.

Deploy it after the rule for cards of a stuck builder (`quiet_late.py`): that change writes `applied_at` and keeps a
quiet card from being announced when the person regenerates it.

There is no switch. To undo it, revert the change. Cards already marked stay quiet.
