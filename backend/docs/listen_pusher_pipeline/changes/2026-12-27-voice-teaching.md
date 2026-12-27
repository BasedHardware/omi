# Voice teaching on recordings

Audio teaching for owners and people uses the current transcript intervals and checks the audio clock for each cut and search.
Workers check the source before each speech or embedding request, including retries. That check and both
profile transactions share one rule for the states that rule out teaching, such as deleted, discarded or locked. The transactions
check the recording claims, cuts, blocks and relevant delete records before publishing. The final claim can grow at its end during teaching.
Other boundary changes and unavailable reads use the existing job retry. A label spanning conversations teaches from the lines still present.

With vector enrolment enabled, person labels on recording rows stop before audio teaching. The person audio
path on those rows applies when vector enrolment is disabled or fails.

Voice prompts check the source before using cached evidence and before saving verification results. An unavailable
source read leaves the list eligible for another check. No new flag or wire change.

See [recording tests](../../../tests/integration/test_voice_recording_firestore.py),
[source tests](../../../tests/integration/test_voice_source_records_firestore.py) and
[worker tests](../../../tests/unit/test_voice_source_dispatch.py).
