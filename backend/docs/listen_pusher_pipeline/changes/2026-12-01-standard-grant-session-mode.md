# Standard phone files follow the listen connection mode

With `one_capture_transport` enabled, listen checks the current connection mode before it grants or
renews the Standard cohort lease. A live connection gets no grant, including when a previous inventory
check is cached. Preview admission keeps its existing checks.

On a participating phone, opening the transcript keeps eligible batch audio in the pendant journal.
A live connection streams even if an older server also grants phone files. The main live transcript
supplies the display. A batch connection can use the foreground live-words overlay. The phone waits
for the connected socket's mode before starting that overlay. Offline capture keeps its display path.

The app still requires `end_open_conversation` on the same account. Existing custody exceptions,
upload retries, grant expiry and the file-length setting apply. No rollout settings change.
For an internal trial, check recorded words across screen changes, reconnect and End, and compare
fresh `audio_bytes_differ` waits, duplicate audio and latency to stored text against control.

[Admission contract](../../listen_pusher_pipeline.mdx#mobile-standard-batch-admission-default-off).
Regression coverage is in `test_reliability_experiment_one_capture_transport.py`,
`one_capture_transport_test.dart` and `live_words_coordinator_test.dart`.
