# Per-recording live transcription evidence (SCA-10345)

Python Listen emits one INFO JSON message (`live_recording_transcript`) on each confirmed recording change and
when the socket leaves its last recording, including idle close, disconnect and Finish. A reconnect starts
a separate observation. The correlation key is the first 16 hex digits of SHA-256 of the conversation ID,
following the zero-transcript event. No text, user or device identifier is included.

Audio measures decoded PCM, summed across channels. Speech measures detector-positive audio before send
acceptance, excluding managed replay. A missing detector gives null. Batch uses positive 32 ms windows.
Words count whitespace-separated words in this socket's committed segments. Attachment means a live
transcriber was adopted during the recording. The last provider survives drain. Device-owned and batch
paths can have no attached live transcriber. Display-only previews do not write live words.
Buffered audio, ongoing speech or pending segments at a switch mark both sides uncertain. The event is
a snapshot and cannot include a later commit to an already retired row.

The counter `omi_live_recording_transcript_outcome_total` has 120 preinitialized combinations across
provider, platform and outcome. Uncertainty at rotation takes priority, then committed words, then
unattached sessions. Attached sessions without words require a detector reading to distinguish silence
from speech. No schema, alert, logging configuration, rollout flag or Go protocol change.

Production randomly drops about 90% of INFO lines. Use retained lines for shares and the counter for
totals. This example computes the fraction of all sampled exits classified as speech without words for
one complete UTC day. Change both bounds together.

```sh
gcloud logging read 'timestamp>="2026-12-25T00:00:00Z" AND timestamp<"2026-12-26T00:00:00Z" AND (textPayload:"live_recording_transcript" OR jsonPayload.message:"live_recording_transcript" OR jsonPayload.event="live_recording_transcript")' --project=based-hardware --format=json |
jq '[.[] | (.jsonPayload.event // null) as $e |
    (if $e then .jsonPayload else ((.jsonPayload.message // .textPayload) | sub("^[^{]*";"") | fromjson?) end)
    | select(.event=="live_recording_transcript") | .outcome] |
    if length>0 then (map(select(.=="speech_no_words"))|length)/length else null end'
```

Local coverage includes the live recovery matrix, the private-row size rollover fixture with synthetic
speech, and `tests/unit/test_recording_stt.py`.
