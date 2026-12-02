# An End with no stored text gets its conversation at once

Reliability experiment `end_open_conversation`. It acts only on an End that carries live words, which a
phone sends and the server accepts under `live_words_cascade` (with `vendor_recognizer_on_opened_app`). Off,
nothing below runs.

## Before

A conversation row is built from stored transcript lines only. An End pressed while the speech is still on
the phone or in transcription stores its End and answers `X-Omi-End-Accepted: pending`. The conversation, its
title and its summary appear when stored text lands, so they are as late as transcription is. The stage
queues do not help: nothing is queued until a conversation exists.

## Now

- The End request keeps, with the stored End, the row attributes of the listening session's recording that a
  conversation is built with (language, source, protection level, private cloud sync, custom STT, lock). No
  content. `utils/conversations/v3/end_record.note_recording`, field `end_recording` on the cut.
- The builder pass that End wakes reads the Ends of the last ten minutes that carry both live words and those
  attributes (one range read per live pass of an admitted account). For an End that no conversation holds
  speech for (none carries its instant, none is still open before it, none overlaps the time of its words)
  it adds one row to the pass's own commit: a user-ended conversation with the End instant
  (`v3_manual_cut_at`), the time range of the live words, no transcript, its summary owed, and
  `v3_end_record: true`. Fewer than five live words write nothing. The id is derived from the owner and the
  End instant, and an id that is stored or tombstoned is never written again.
- The summary stage is unchanged. It already adds an End's live words to the notes prompt and already keeps
  a user-ended conversation whatever its transcript holds, so the notes are written from the live words
  alone. With `stage_queues` that summary runs in the End's own task on the user queue.
- Stored text that lands later for the time before that End joins the same conversation. The ownership rule
  of `end_open_conversation` (an ended row owns unclaimed speech after its last line and before its End) is
  extended for a row with `v3_end_record`: it has no line yet, so its reach starts at its own start.
- The first stored words to land clear `v3_end_record` and owe one more summary pass, not counted as the
  row's one late rewrite, so notes, memories and tasks rest on the stored transcript. Until then the row
  owes no conversation-created delivery (`policy.created_eligible`).
- The app sends only the live provider's words in `live_tail`, never the phone's own recogniser's (app half
  of `live_words_cascade`, whose End request carries the words).

Not changed: no word is written to a transcript or a recording row; the trust exception stays the one
`live_words_cascade` already states (phone-supplied words reach the notes prompt of the conversation their
End closed). A record whose stored text never lands stays a conversation with notes and no transcript.

## Readback

Log lines `event=v3_end_record outcome=planned|skipped reason=...` (counts only). Pipeline lab scenarios
`end_before_stored_text_live_words` (on) and `end_before_stored_text_waits` (the same story, off).

## Rollback

Deactivate the `end_open_conversation` rule for the account (or `live_words_cascade`: without live words
no record is written). Rows already written are ordinary user-ended
conversations and keep working: stored text still joins them through the `end_open_conversation` rule once
they hold a line, and a row that never got one stays as it is.
