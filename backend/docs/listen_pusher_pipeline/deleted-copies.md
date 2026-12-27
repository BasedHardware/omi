# Another recording of a deleted conversation

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

A pendant can have two recordings of the same minutes: two connections at once, or a live one and its own copy that was
uploaded later. A deletion cuts only the recordings its conversation was built from. The next builder pass over the
other one made the conversation again. That happened with a recording that was stored before the deletion, and with an
upload that the Python engine placed after it.

The builder's loads (`utils/conversations/v3/deleted_copies.py`) compare the lines that no conversation shows yet with
the owner's deletion marks, and `outline.stretches` leaves out a line whose middle is in deleted time (5 s of clock
margin, when a line of the recording really lies in that time). Differences from
[late sound](sync-and-recovery.md#late-sound-of-a-deleted-conversation) in Go:

- Only time that is surely deleted counts. For a merged conversation or a legal hold the line is shown.
- The deletion must have cut a recording that is still on file, of the same device and `source` and with a trusted
  clock. A deletion leaves its mark before it cuts: until then the claim of the deleted conversation counts as the cut.
  A phone's own microphone shares the pendant's device id and can record something else. When any of this is unknown the
  line is shown. The device id is that of the app on the phone, so two pendants used with one phone count as one.
- A line that a conversation already shows stays there: its span is in the recording's `claims`. So conversations that
  came back earlier are not changed, and a repeated pass gives the same result.
- Two people can speak at once. A line said wholly during a line that stays, or up to a second outside it, stays too:
  its sound plays there. Of a line that is covered in part only the rest counts, so the claim never brings it back.
- A conversation that still exists keeps the time that it shows from other recordings of the same microphone, by their
  `claims`, and not its whole time: a conversation around deleted time would let the deleted words back in at the next
  pass. A legacy conversation, or one whose recordings or claims cannot be read, keeps all of its time. A recording
  that a conversation names without a line of it is claimed for the whole conversation, but not for the deleted time.
- A hidden line is left out before repeats between recordings are compared, so it never takes the same words away from a
  recording that is shown. The same holds for a line that the end of its term cut: that cut says nothing about the same
  words in another recording, and a finished conversation keeps what it shows of them.
- A recording that the deletion cut itself is compared without the margin: its own lines are cut already.
- A conversation around deleted time neither claims nor plays that time. It still opens with its title and notes:
  `media_disclosure.py` reads the hole as a pause when a recording of the conversation has the field `v3_hides_speech`,
  and so does Go's reader (`conversationviews/readmodel/disclosure`).
- What one pass has hidden stays hidden until an operator opens the deletion, also when a later pass cannot compare the
  recording or read what is stored about it, or the mark is gone or not named. It comes back only with a line that comes
  later, stays and covers it: what is left in one piece is then at most a second, or its middle is not in deleted time.
- `late-sound show` brings the speech back at the person's request for 26 days from the deletion, and never less than 14
  days from when it was hidden, as in Go. It opens the marks and plans the recordings of all their time again. It also
  writes on those recordings, so that they stay pending after a pass which had already read the marks, and the next pass
  shows the speech. `v3_hides_speech` is true while a recording has hidden lines. After that it stays, false, because a
  conversation made without them keeps the hole.
- Without that the sweep cuts the hidden time out of the recording (`database/conversations_v3_hidden_speech.py`), as
  its owner's own deletion would have: a `deleted_spans` entry named `hidden_speech_term`. Each part
  (`v3_hidden_spans`) has an end of its own (`until`), and `v3_hidden_until` is the first of them. The codes of the
  hidden lines (`v3_hidden_lines`) tell a new line, which gets a later end, from a known one. Time that a conversation
  shows by then is never cut: an older builder may have shown it since. A recording that shows no conversation is
  purged as after any deletion when its last part is cut. One from the move to v3 is only cut, and an undo of the move
  restores its old conversation as it was. One that shows others is only cut too, and goes with the last of them.
- No setting of the account ends a term early. The owner's own deletion of the last conversation of the recording, and
  the deletion of the account, wait for no term.
- The sweep cuts nothing while any of these holds, and looks again a day later. All of it is read in the transaction of
  the cut:
  - The account is under a legal hold, or waits for its deletion.
  - The account is on the operators' list of accounts that no timer erases, or that list was not sent in the last three
    days (`database/timed_erasure_keeps.py`, [the command](../runbooks/support-operator-cli.md#accounts-that-no-timer-erases)).
    Before the first list no timer erases anything.
  - A mark of one of those deletions is gone or not named, so nobody knows if it was opened. The speech is not shown.
  - The recording waits for a builder pass, its last one could not read what is hidden (`v3_hidden_unread`), or one of
    those deletions was opened. The sweep asks for a pass. A text that cannot be decoded any more is never cut.
  - The check failed. The recording then goes to the back of the queue, and three failures in a row end the phase.
- It also waits for Go, which can have hidden other words of that time later, or of this recording or one that was
  merged into it: after the cut and the purge nothing there can be brought back. The sweep asks workerd (`hidden-until`)
  and looks again an hour after the last of those words' time is over, but it waits three days at most.
- A recording that shows nothing is cut then, and erased only when none of its own sound still waits to be shown: in
  Go, in Batch, or in a cap hold that a release can still give to it (`database/batch_pipeline_waiting_sound.py`). The
  purge asks once more. What stops it then ends an erasure that has not begun, and puts off for a day one that has. The
  sweep looks every day until the recording is erased, also when a part of it waits, it is open or its purge failed.
- A data export treats a recording with hidden lines as one with a cut: it has the lines that conversations show, and
  no sound of that recording or of the conversations made from it. A live recording can be read, edited and taught as a
  voice only within the lines that a conversation shows.
- An operator's `rederive-live` leaves recordings with hidden lines or a term's cut, and their conversations, alone.
- Hidden speech gets no life of its own. When its owner deletes the last conversation that the recording shows, the whole
  recording is erased, hidden lines included, by the usual purge (which waits for a legal hold). The account's deletion
  takes it too. After that nothing can be shown again.

A recording with an untrusted clock, without a device or without a source is not compared. Nor is an account's move to
v3 (`load_derive`): it converts conversations that the person already sees. A second run keeps hidden what the builder
hid after the first. With 256 or more rows near a deletion the speech is not hidden. A stored row that cannot be read
hides nothing new and counts a fallback (`deleted_time_check`). A load costs one more query, three near a deletion, and
none when every line is shown. With 500 or more newer deletions each recording asks for its own time.
`omi_conversations_v3_deleted_copies_total` counts loaded recordings with deleted time, once per load.

`omi_conversations_v3_hidden_speech_ended_total` counts what the sweep did with each recording whose term was over, by
outcome. The terms leave four days for what puts them off. `omi_conversations_v3_hidden_speech_late_total` counts by
reason a look a day after the end of a part, also of a cut one that is not erased, or 27 days after the first part was
hidden (`v3_hidden_since`) when a later one keeps it. workerd has `omi_session_privacy_pending_age_seconds` with the kind
`hidden_term`, from day 27. The alert `omi-hidden-speech-term-late` reads both, failed reads of that age and the phase
`hidden_speech` of `omi_conversations_v3_sweep_steps_total`. A hold, a list or an account deletion does not fire it.

Rollout and rollback: a reader of an older revision does not know `v3_hides_speech`. It opens a conversation around
deleted time without title and notes, and exports the hidden lines, until it runs this code again. The stored title and
notes do not change. An older builder shows hidden speech again at the next pass over its recording, as before this
rule; back on this code, what a conversation then shows stays. It ends no term, but takes one that ended for a deletion
by the owner: it erases the recording if that shows nothing, and can leave the same words out of another recording.
