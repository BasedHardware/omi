# End an audio resend when the account turns sync off between parts

If account sync turns off or its consent version changes between two parts of a piece, the
[phone resend](2026-12-25-audio-resend.md) stops before the next write. The saver checks the
owner again and removes the generations it just wrote. The refused window leaves the phone's
list with `not_needed`. A legal hold keeps the first part and the window for a later attempt.
Changes to the recording itself remain retryable.

The `audio_resend` flag and rollout are unchanged. The multipart cases in
`tests/unit/test_audio_resend.py` check the writes, retained objects and remaining windows.
