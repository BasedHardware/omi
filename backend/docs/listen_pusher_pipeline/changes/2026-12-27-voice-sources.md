# Voice samples follow conversation sources

A new person-initiated cascade records `voice_sources` at creation. The eraser then checks the
[voice profile](../speakers.md) contributions from the conversation and its recordings. Other claims,
living conversations and settings enrolment keep their samples. A hold retains the samples until release.
The erasure job retries undecided sources after other cleanup. Deploy erasers before writers.
No flag or client change. See the [Firestore cases](../../../tests/integration/test_voice_delete_sources_firestore.py).
