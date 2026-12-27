# An upload of text never brings deleted words back

A Mac that could not finish a cloud recording sends the text it kept to `/v1/conversations/from-segments`. The route
refused a recording deleted under its own id. A conversation derived from a recording is deleted under the
conversation's id, and the recording only gets the deleted interval. So a recording that lost one of its conversations,
or all of them, was stored again in full as a new conversation. Words the owner had corrected came back uncorrected.

`database/recording_text_replay.py` now reads the recording that `client_session_id` names, follows it through every
merge that took its words along, and collects the times that were removed: deleted conversations, whether or not their
interval is written yet, and corrected ones. Corrections count from every writer (by hand, through the chat or the
review page) until their owner takes them back. Omi's own nightly respellings do not count. The passages of an upload
carry the recording's own times, counted from the server's start of it, so each one is either inside a removed interval
or not.

- **Nothing was removed.** The text is stored as before.
- **Some of it was removed.** The other passages are stored. A passage that crosses the edge of a removed interval
  can't be divided and is left out. The row says `external_data.from_segments_held_back`.
- **All of it was removed, or the audio was erased.** Nothing is stored.
- **Unclear.** The marks are damaged, or the recording absorbed others and nothing says where its own words began.
  Nothing is stored.

Unless the whole text is stored the answer is 422 with the code `recording_text_not_stored`. It is neither `completed`,
after which a client may drop its copy, nor `deleted`, after which it does: a passage that was left out can hold words
that are nowhere else. Released apps keep the text, and the Mac asks again about once an hour. A read that fails is the
retryable 503 `from_segments_text_unreadable`.

An account has 30 uploads an hour. A request that stored nothing and hears this answer gives its upload back to the hour
it came from (`utils/other/from_segments_uploader.py`), up to 300 times an hour. Otherwise thirty such recordings, each
sent again every hour, would keep every new one waiting.

The passages are checked again inside the transaction that creates the row, so a delete cannot slip in between. When one
does, the answer is the retryable 503 `from_segments_text_changed`. From then on the conversation is its owner's: it is
in the list while its notes are written, can be read and edited, and a delete or a correction of another card no longer
touches it. Only a delete of this conversation, or of the whole recording, removes it.

A row whose job never started isn't in the default list, but the phone asks for such rows and can edit them. A retry
goes on with the stored row. It never removes or replaces it, and never compares it with the text it brings.

- **Something was written to the row since it was stored**: a title, a word, a speaker, a folder, a star, a merge, a
  job. It is its owner's and stays as it is. No list of fields decides this. The database keeps when a row was created
  and last written. A row copied from another database has the time of the copy, so it counts as written to.
- **Nothing was written to it.** Words that were removed from the recording since are taken out of it. The transaction
  checks both things again. If either changed, the answer is the retryable 503 and the next attempt decides anew.
- **No word is left, or a legal hold covers the account.** No job starts, and the answer is 422.

A row that lost words this way is marked `external_data.from_segments_trimmed`. That was a write as well, so if even more
words are removed before its job starts, nothing tells whether its owner has used it. It stays as it is, with a 422.

`deleted` now stands only for a delete by the owner. A merge leaves a marker too, and its words live on. An upload that
a merge absorbed is answered `completed`, or 422 when passages were left out of it. A save that did not happen is no
longer answered `completed`: the request asks for a retry.

`omi_from_segments_text_checks_total` counts by outcome: `clear` for each text stored whole, and the answers `partial`,
`refused` and `unclear`, the last one by reason. An app that asks again is counted again. The log lines
`from_segments_text_partial`, `from_segments_text_refused` and `from_segments_text_unclear` carry a hash of the upload's
id (`upload=`), so different hashes are different recordings.

An upload whose recording is not on the server under that id is stored as before. No flag, no change for rows that
already exist. The realtime webhook of an on-device recording is still sent when its text is stored, so a delete a
moment later does not call it back.

[Route tests](../../../tests/unit/test_from_segments_durable_handoff.py) and
[tests on a real database](../../../tests/integration/test_recording_text_replay_emulator.py)
