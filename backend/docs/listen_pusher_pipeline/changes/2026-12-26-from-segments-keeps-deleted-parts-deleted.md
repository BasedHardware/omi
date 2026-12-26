# An upload of text never brings deleted words back

A Mac that could not finish a cloud recording sends the text it kept to `/v1/conversations/from-segments`. The route
refused a recording deleted under its own id. A conversation derived from a recording is deleted under the
conversation's id, and the recording only gets the deleted interval. So a recording that lost one of its conversations,
or all of them, was stored again in full as a new conversation. Words the owner had corrected came back uncorrected.

`database/recording_text_replay.py` now reads the recording that `client_session_id` names and follows it through merges.
It has three answers:

- **Clear.** The owner removed and corrected nothing here. After a merge only the recording's own part counts, so a cut
  in another part of the whole does not matter. The text is stored as before.
- **Refused.** Words were deleted or corrected, or the audio was erased. Nothing is stored. The answer is 200 with the
  id of the recording and `completed`. `deleted` would make the Mac erase its copy.
- **Unclear.** The marks are damaged, or a merge hides whose words were deleted. Nothing is stored and nothing is called
  saved. The answer is the retryable 503 `from_segments_text_unclear`, or `from_segments_text_unreadable` when the read
  fails.

The check runs inside the transaction that creates the row, so a delete cannot slip in between. It runs again when a
retry resumes a stored upload, before inline notes are saved, in the job, and inside the transaction that shows the
conversation. An upload refused at that point is taken back. Once shown, the conversation belongs to its owner, who can
delete it like any other.

`omi_from_segments_text_checks_total` counts the answers by outcome, and the unclear ones by reason.

An upload whose recording is not on the server under that id is stored as before. No flag, no change for rows that
already exist.

[Route tests](../../../tests/unit/test_from_segments_durable_handoff.py) and
[race tests on a real database](../../../tests/integration/test_recording_text_replay_emulator.py)
