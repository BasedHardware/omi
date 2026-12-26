# Compare unbound phone uploads that carry recording metadata (SCA-10803)

Mobile sync can send a recording ID without a target conversation. It can also send frame claims
when the coverage ledger only observes the decode. Both used to disable sample comparison in
`backend-sync`, so regrouping the same files could send their audio to Go twice.

Go intake now compares these uploads on iOS and Android. Only identical PCM from a held, completed
chunk can count towards the [receipt](../../../../backend-go/internal/session/CONTRACT.md).
The phone's metadata alone proves nothing. When frame coverage serves the owner, it can change
the decoded audio, so uploads with frame claims still use that path alone. Targeted recordings,
recovery clocks and Python batch intake keep their previous rules.

Deploy `backend-sync` with the existing `BATCH_REPEAT_AUDIO_TRIM_ENABLED` default of on.
Turning it off stops new cuts and preserves receipt replay. Over a comparable two hours, check
fully contained chunks, failed and pending uploads, and the increase in
`omi_go_batch_repeat_audio_seconds_total{outcome="trimmed"}` divided by 60 for minutes.
The [admission tests](../../../tests/unit/test_go_session_repeats.py) exercise the decoder and
receipt replay with synthetic phone audio.
