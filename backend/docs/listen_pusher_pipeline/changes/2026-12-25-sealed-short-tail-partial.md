# Transcribe a sealed recording whose saved audio ends early

Admission refuses a sealed recording when its stored audio stops before its
finish time, and retries every 15 minutes. If the missing piece never arrived,
that never ended: the audio already on the server was never transcribed.
Repair could finish such a recording as partial, but only when it was unsealed.

After three refusals of the same unchanged tail, repair now finishes a sealed
recording as partial under the existing age, producer, privacy and payer
checks. A Go claim still wins. Recordings that finished more than seven days
ago stay as they are, so a deploy releases no old backlog. The cost is one
transcription of the stored audio for each such recording. Late audio continues through the partial path.
`RECORD_AUDIO_PARTIAL_ENABLED=false` still stops all of this.

A sealed recording refused for its object count is unchanged and still waits.

Contract: [record seal and scheduling](../record-seal-and-scheduling.md).
Tests: `tests/unit/test_record_pending_repair.py`, `tests/unit/test_record_partial.py`.
