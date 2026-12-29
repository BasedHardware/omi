# Live transcript evidence (SCA-10345)

Python Listen counts socket exits from a recording at confirmed switches and final teardown. Reconnects count
separately. INFO logs (about 10% retained) give diagnostic snapshots keyed by 16 hex digits of SHA-256 of the
conversation ID. No text, user or device IDs. Use the counter for the share of socket exits with speech but no words.

```promql
sum(increase(omi_live_recording_transcript_outcome_total{outcome="speech_no_words"}[1d]))
/ sum(increase(omi_live_recording_transcript_outcome_total[1d]))
```

Committed words take precedence over unsaved segments at clear, then no audio and no live attachment.
Audio sums decoded PCM across channels. Speech counts positive gate audio excluding managed replay, or positive
32 ms batch windows. Multichannel and phone calls lack detection and cannot surface speech failures here.
Attached exits need 10 s of audio and 2 s of positive speech (vendor recovery default) for speech_no_words.
Short audio or scant positive speech is short. Missing scores, a gate that failed part-way and ambiguous switches are uncertain.
Held data or speech awaiting its first words for less than 12 s (Parakeet default) can affect both sides of a
switch. Later commits cannot update a retired snapshot. No storage, wire or Go change.
