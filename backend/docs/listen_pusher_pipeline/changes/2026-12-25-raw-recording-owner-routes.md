# Speaker edits and folders never show a raw recording

A raw v3 recording (`recording: true`) can still hold words the owner deleted. `assign_conversation_speaker` now
treats it as a missing conversation (404), as it does a conversation with a marker in `deleted_conversations`
(`database/speaker_assignment_access.py`).

One case stays open: the phone names speakers on the recording that is still `in_progress`, through
`segments/assign-bulk` and `assign-speaker/{id}`. That answer carries only the lines outside `deleted_spans` and the
capture's clock, and a deleted line is never used to teach a voice.

`GET /v1/folders/{id}/conversations` applies `is_visible_conversation` and the deletion markers. `limit` and `offset`
count visible rows, and `conversation_count` leaves out the same rows. A stored count changes the next time that
folder is refreshed (a move, a delete, a new conversation); there is no backfill.
