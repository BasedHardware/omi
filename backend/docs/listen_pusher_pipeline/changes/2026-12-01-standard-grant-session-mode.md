# Standard phone files follow the listen connection mode

> Historical experiment results. The current client only suppresses frames appended to the granted
> file journal. It streams on refusal or while awaiting the server's answer.
> [Current routing and recovery](2026-12-03-one-transport-only-on-uploading-phones.md).

> **Key since 2026-12-03: `one_capture_transport_v2`.** This note keeps the name the experiment had when it
> was written. The key `one_capture_transport` is retired and its flag store rule must stay inactive; see
> [one transport only on uploading phones](2026-12-03-one-transport-only-on-uploading-phones.md).

With `one_capture_transport` enabled, listen checks the current connection mode before it grants or
renews the Standard cohort lease. A live connection gets no grant, including when a previous inventory
check is cached. Preview admission keeps its existing checks.

On a participating phone, opening the transcript keeps eligible batch audio in the pendant journal.
A live connection streams even if an older server also grants phone files. The main live transcript
supplies the display. A batch connection can use the foreground live-words overlay. The phone waits
for the connected socket's mode before starting that overlay. Offline capture keeps its display path.

The app still requires `end_open_conversation` on the same account. Existing custody exceptions,
upload retries, grant expiry and the file-length setting apply. No rollout settings change.
Physical-device trials on this revision are pending. Before widening, use a real pendant with both
Android and iPhone. Check recorded words across screen open and close, reconnect and End. Compare
fresh `audio_bytes_differ` waits, duplicate audio and latency to stored text against control.

[Admission contract](../../listen_pusher_pipeline.mdx#mobile-standard-batch-admission-default-off).
Regression coverage is in `test_reliability_experiment_one_capture_transport.py`,
`one_capture_transport_test.dart` and `live_words_coordinator_test.dart`.
