# An upload's language comes from its speech, not from a quiet start

An unsampled upload classified as `multi` was probed on its first 30 seconds. When those are nearly silent the
probe answers `ja`, `nb` or similar. The whole unit then goes to the multilingual vendor, which writes invented lines
over the quiet part, and the answer sticks to the rest of the conversation.

Batch intake now probes the first 30 s of strict-VAD speech, as a sampled upload already does. The scan reads a minute
at a time and stops at 30 s of speech or at `SAMPLE_SCAN_SECONDS`.

- Less than 1 s of speech (`SPEECH_FLOOR_SECONDS`) names no language. The conversation's or the person's own language
  is used when Parakeet serves it. Otherwise the whole unit is probed as before, and that answer is not remembered for
  the conversation.
- An unsure answer about real speech still goes to the multilingual vendor: these are people known to speak a language
  Parakeet cannot serve.
- A failed speech check probes the whole unit as before and counts as a `sync_dispatch` fallback (`vad_failed`).

Only the language changes. The recording is stored, admitted and shown exactly as before, and nothing is closed as
silent by this. Uploads that inherit a language, and owners whose batch intake runs in Go, never reach this probe.
