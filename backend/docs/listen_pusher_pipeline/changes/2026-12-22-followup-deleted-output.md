# Follow-up settles a deleted output

The synchronous projector settles a persisted receipt whose output conversation was
deleted (`settle_deleted_output`) before it bridges, stores audio or asks for notes.
The asynchronous follow-up did not, so such a row failed every attempt with
`SyncAssignmentSuperseded` or a `conversation_deleted` privacy refusal and stayed
`persisted`. The follow-up now asks the same settlement when a step refuses for one
of those reasons. Without a deletion marker the refusal and retry are unchanged.
No added reads on the success path; no new flag.
