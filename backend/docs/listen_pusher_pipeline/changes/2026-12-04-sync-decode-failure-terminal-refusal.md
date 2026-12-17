# Undecodable sync uploads get a terminal refusal

SCA-6694. Batch intake (`utils/batch_pipeline/intake.py`) used to answer a deterministic WAL decode
failure (`is_deterministic_decode_failure`) with the retryable `503 sync_batch_unavailable` and
`Retry-After: 30`, both on the first decode and on every decode-failure memo hit. The app treats 5xx
as transient and retries the oldest recording first, so one undecodable file held every later
recording on that phone indefinitely.

The same failure now answers `400 {"code": "audio_decode_failed", "detail": "Audio decode failed"}`
on the first decode and on memo hits. Shipped clients (including 1.0.573 and 1.0.603) treat a 400 as
a definitive refusal of that recording. They split a multi-file batch into single-file attempts,
mark only the bad WAL `uploadRejected` and keep its audio on the phone, then continue the drain.
Current clients retry a refused WAL once a day during its first week.

Unchanged: every non-decoder failure, and server-held audio decoded through a `decode=` adapter such
as cap-hold, keeps the 503. The memo key, its TTL and its write count stay the same. A decodable
prefix is still refused rather than salvaged. Both batch decoders' every-frame check is a custody
guarantee, because a 202 would let the phone drop the undecodable tail. Salvaging a prefix needs its
own custody review.

The log line is `event=batch_intake outcome=refused ... deterministic=yes` at WARNING. Non-decoder
failures keep `outcome=retry` at ERROR.

Kill switch: `SYNC_DECODE_FAILURE_TERMINAL_REFUSAL` (default on, read per call). Setting it to
`false` restores the 503 for both the first decode and memo hits, with no build.
