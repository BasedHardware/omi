# The speaker view uses the shared conversation check

`GET` and `PATCH /v1/conversations/{id}/recording-speakers` (`utils/recording_speakers.py`) now read
`users/{uid}/deleted_conversations/{id}` for the opened conversation and for the other conversations of the
[recording](../conversation-lifecycle.md), under the document id and the stored id, like the conversation list.

`assign_conversation_speaker` (`database/conversations.py`) reads the same marker inside its transaction. That covers
the routes for one segment, one speaker, several segments and a rejected label, and a change that lands during a
rename. They answer `404`; another conversation of the recording is reported as `stale_speaker` with
`coverage: partial`. The cost is one read per edited conversation, two when the ids differ.

When the marker cannot be read, the view of the opened conversation answers `503`. For the other conversations Python
returns the opened one alone with `coverage: partial`. Go (`speakerstailstore`, routes not mounted) checks the same
markers but fails the whole request in that case.
