# An upload of text never brings deleted words back

A Mac that could not finish a cloud recording sends the text it kept to `/v1/conversations/from-segments`. The route
refused a recording deleted under its own id. A conversation derived from a recording is deleted under the
conversation's id, and the recording only gets the deleted interval. So a recording that lost one of its conversations,
or all of them, was stored again in full as a new conversation. Words the owner had corrected came back uncorrected.

`database/recording_text_replay.py` now reads the recording that `client_session_id` names and follows it through merges.
It has three answers:

- **Clear.** The owner removed and corrected nothing here. After a merge only the recording's own part counts, so a cut
  in another part of the whole does not matter. The text is stored as before.
- **Refused.** Words were deleted or corrected, or the audio was erased. Corrections count from every writer (by hand,
  through the chat or the review page) until their owner takes them back. Omi's own nightly respellings do not count.
- **Unclear.** The marks are damaged, or a merge hides whose words were deleted.

Refused and unclear texts are not stored. The answer is 422 with the code `recording_text_not_stored`. It is neither
`completed`, after which a client may drop its copy, nor `deleted`, after which it does: the text can hold an ending that
is nowhere else. Released apps keep the text, and the Mac asks again about once an hour. A read that fails is the
retryable 503 `from_segments_text_unreadable`.

An account has 30 uploads an hour. A text refused before it was stored gives its upload back
(`utils/other/from_segments_uploader.py`), up to 300 an hour: otherwise thirty refused recordings, each sent again every
hour, would keep every new one waiting. A text that was stored first and taken back later uses its upload up, because
notes may have been written for it.

`deleted` now stands only for a delete by the owner. A merge leaves a marker too, and its words live on. An upload that
a merge absorbed is answered `completed`. An upload that the server took back under a legal hold keeps a marker with
`taken_back` and is refused again.

The check runs inside the transaction that creates the row, so a delete cannot slip in between. It runs again when a
retry resumes a stored upload, before inline notes are saved, in the job, and inside the transaction that shows the
conversation. An upload refused at that point is taken back: one transaction reads the row and the marks and hides it,
and only then is it erased. A conversation that was shown meanwhile stays, with every edit its owner made. When the job
gives up on a refused text, it closes the row hidden instead of visible.

A save that did not happen is no longer answered `completed`. The request asks for a retry, and the job runs again.

`omi_from_segments_text_checks_total` counts the answers by outcome (`clear`, `refused`, `unclear`), and the unclear ones
by reason. A refused recording is counted again at every attempt. The log lines `from_segments_text_refused` and
`from_segments_text_unclear` carry a hash of the upload's id (`upload=`), so different hashes are different recordings.
`from_segments_text_taken_back` carries the same hash and stands for a stored upload that the server removed, or closed
hidden, before anybody was shown it.

An upload whose recording is not on the server under that id is stored as before. No flag, no change for rows that
already exist. The realtime webhook of an on-device recording is still sent when its text is stored, so a delete a
moment later does not call it back.

[Route tests](../../../tests/unit/test_from_segments_durable_handoff.py) and
[race tests on a real database](../../../tests/integration/test_recording_text_replay_emulator.py)
