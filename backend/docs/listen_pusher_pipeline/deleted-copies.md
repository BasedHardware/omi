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
  came back earlier are not changed, and a repeated pass gives the same result. One exception: a hidden line inside the
  time of a line that stays is shown from the next pass on, because that claim covers it too.
- A conversation that still exists keeps the time that it shows from other recordings of the same microphone, by their
  `claims`, and not its whole time: a conversation around deleted time would let the deleted words back in at the next
  pass. A legacy conversation, or one whose recordings or claims cannot be read, keeps all of its time. A recording
  that a conversation names without a line of it is claimed for the whole conversation, but not for the deleted time.
- A hidden line is left out before repeats between recordings are compared, so it never takes the same words away from
  a recording that is shown.
- A recording that the deletion cut itself is compared without the margin: its own lines are cut already.
- A conversation around deleted time neither claims nor plays that time. It still opens with its title and notes:
  `media_disclosure.py` reads the hole as a pause when a recording of the conversation has the field `v3_hides_speech`,
  and so does Go's reader (`conversationviews/readmodel/disclosure`).
- `late-sound show` brings the speech back at the person's request: it opens the marks and plans the recordings of all
  their time again. A separate policy sets how long it is kept. `v3_hides_speech` is true while a recording has hidden lines. After that it stays, false, because a
  conversation made without them keeps the hole.
- A data export treats a recording with hidden lines as one with a cut: it has the lines that conversations show, and
  no sound of that recording or of the conversations made from it. A live recording can be read, edited and taught as a
  voice only within the lines that a conversation shows.
- An operator's re-derive (`load_live_rederive`) leaves a recording with hidden lines, and its conversations, alone.
- Hidden speech gets no life of its own. When its owner deletes the last conversation that the recording shows, the whole
  recording is erased, hidden lines included, by the usual purge (which waits for a legal hold). The account's deletion
  takes it too. After that nothing can be shown again.

A recording with an untrusted clock, without a device or without a source is not compared. An account's move to v3
(`load_derive`) is not compared either: it converts conversations that the person already sees. A second run of it
keeps hidden what the builder hid after the first one. With 256 or more rows near a deletion the speech is shown. A
stored row that cannot be read leaves the speech shown and counts a fallback (`deleted_time_check`). A load costs one
more query, usually an empty one, and none when every line is shown; a recording close to a deletion costs one more for
its rows, and a second one when a conversation there has a recording from outside that time. With 500 or more newer
deletions each recording asks for its own time. `omi_conversations_v3_deleted_copies_total` counts loaded recordings
with deleted time, once per load.

Rollout and rollback: a reader of an older revision does not know `v3_hides_speech`. It opens a conversation around
deleted time without title and notes, and exports the hidden lines, until it runs this code again. The stored title and
notes do not change. An older builder shows hidden speech again at the next pass over its recording, as before this
rule; back on this code, what a conversation then shows stays. The erasure with the last conversation is the same in
both.
