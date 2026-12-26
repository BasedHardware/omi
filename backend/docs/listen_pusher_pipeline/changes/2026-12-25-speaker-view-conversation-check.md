# The speaker view uses the shared conversation check

`GET` and `PATCH /v1/conversations/{id}/recording-speakers` (`utils/recording_speakers.py`) now read
`users/{uid}/deleted_conversations/{id}` for the opened conversation and for the other conversations of the
[recording](../conversation-lifecycle.md), under the document id and the stored id, like the conversation list.

`assign_conversation_speaker` (`database/conversations.py`) reads the same marker inside its transaction
(`require_assignable`, now under both ids). That covers the routes for one segment, one speaker, several segments and a
rejected label, and a change that lands during a rename. They answer `404`; another conversation of the recording is
reported as `stale_speaker` with `coverage: partial`.

When the marker cannot be read, every route answers `503` with `Retry-After` (`utils/other/account_gate_app.py`). There
are two exceptions. The view returns the opened conversation alone with `coverage: partial` when only the others cannot
be checked. A rename that already wrote one conversation answers `200` and reports the rest as `save_failed`; before
its first write it answers `503`. Go (`speakerstailstore`, routes not mounted) checks the same markers but fails the
whole request in that case.

`GET /v1/speaker-tag-prompts/clip` reads the marker before it cuts the sound and again before it returns it. A
discarded conversation has no clip either.
