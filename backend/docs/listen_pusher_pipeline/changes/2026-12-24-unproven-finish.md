# SCA-10932 · Finish a recording whose close or live-session record never came

A phone upload can hold all of a recording's audio while the recording lacks its close mark or its
`listen_batch_producer` record. The finalizer used to fail it. It now waits at most 10 minutes, closes the
live window in the same transaction as a missing first window, and finishes with the saved words.

`omi_record_live_audio_missing_total` counts these too. The log line `event=server_batch_finalization` carries
`outcome=unproven_live_audio` instead of `missing_first_window`. Live audio that lands during the wait still wins.

Retry ignores a missing close once the session's `lease_expires_at` is more than a day old.
