# An upload of text never brings deleted words back

A Mac that could not finish a cloud recording sends the text it kept to `/v1/conversations/from-segments`. The route
refused a recording deleted under its own id. A conversation derived from a recording is deleted under the
conversation's id, and the recording only gets the deleted interval. So a recording that lost one of its conversations,
or all of them, was stored again in full as a new conversation.

Before it creates a row, the route now reads the recording that `client_session_id` names and follows it through
merges (`utils/conversations/deleted_upload.py`). If its owner deleted something from it, nothing is stored. The check is
the one `/finalize` makes: deleted intervals, a delete whose interval is not written yet, one held back by a legal hold,
and erased audio.

The answer is 200 with the id of the recording and `completed`. `deleted` would make the Mac erase its copy. Released
Macs repeat a 4xx every hour, without end. If the check cannot be read, the answer is the retryable 503
`from_segments_deleted_part_unreadable`.

An upload whose recording is not on the server under that id is stored as before. No flag, no change for rows that
already exist.

[Route tests](../../../tests/unit/test_from_segments_durable_handoff.py)
