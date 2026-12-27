# Voice teaching on recordings

Owner and person teaching use the current transcript intervals and check the audio clock for each cut and search.
Workers check the source before each speech or embedding request, including retries. Both profile transactions
check the recording claims, cuts, blocks and relevant delete records before publishing. A changed recording or
unavailable read uses the existing job retry. A label spanning conversations teaches from the lines still present.

Voice prompts check the source before using cached evidence and before saving verification results. An unavailable
source read leaves the list eligible for another check. No new flag or wire change.

See [recording tests](../../../tests/integration/test_voice_recording_firestore.py),
[source tests](../../../tests/integration/test_voice_source_records_firestore.py) and
[worker tests](../../../tests/unit/test_voice_source_dispatch.py).
