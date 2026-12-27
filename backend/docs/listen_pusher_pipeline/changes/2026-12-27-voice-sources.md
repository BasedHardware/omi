# Voice samples follow conversation sources

A new delete that includes voice samples records `voice_sources` and `voice_scope` at creation. The eraser then checks the
[voice profile](../speakers.md) contributions from the conversation and its recordings. Other claims,
living conversations and settings enrolment keep their samples. A hold retains the samples until release.
The scoped erasure job retries `voice_pending` after other cleanup, keeping tasks on partial deletes. Deploy erasers before writers.
No flag or client change. See the [Firestore cases](../../../tests/integration/test_voice_delete_sources_firestore.py).
