# Preserve audio after empty sync results

SCA-11601 adds an optional audio receipt to upload and job status. The phone retains unproved
audio for retry. Strict intake silence requires every committed unit to carry a zero-speech
measurement and silence result. The Android background journal remains off. See
[the wire contract](../sync-and-recovery.md#audio-disposition-on-upload-and-poll) and
[receipt tests](../../../tests/unit/test_audio_disposition.py).
