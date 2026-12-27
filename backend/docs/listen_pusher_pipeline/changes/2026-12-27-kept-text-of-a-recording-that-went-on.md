# Kept text is checked against every conversation of its recording

After a silence or some reconnects the live socket goes on in a new conversation, under an id the server makes. The
client keeps the id it started with. An upload to `/v1/conversations/from-segments` names only that one, so nothing told
the server that the owner had deleted or corrected words in a later conversation, and the text was stored whole.

Those conversations already carry `external_data.recording_origin_id`, the client's id. The check now looks them up,
when the passages are chosen and again in the transaction that stores them. A deletion mark carries the same field, so
a conversation deleted as a whole is found too. An older mark doesn't have it; then only the last conversation is found,
through `recording_sessions/{id}.live_continuation`.

- **Under the client's own id** each passage is judged by its time, as
  [before](2026-12-26-from-segments-keeps-deleted-parts-deleted.md).
- **In a later conversation** nothing tells where a removed interval lies in this text, because it began at another
  moment. If anything was removed there, nothing is stored and the answer is the same 422 `recording_text_not_stored`.
  The client keeps its text.

Not found: a recording that went on before 2026-09-30, when the field was introduced, unless it is the last one.

A passage whose times are not usable is never taken for an untouched one.

[Route tests](../../../tests/unit/test_from_segments_durable_handoff.py) and
[tests on a real database](../../../tests/integration/test_recording_text_replay_emulator.py)
