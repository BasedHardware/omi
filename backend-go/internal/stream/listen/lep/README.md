# lep: the LEP1 codec

Encodes and decodes LEP1 AudioBatch messages and parses `edge_control`, exactly as
[`docs/contracts/listen-edge-v1.md`](../../../../docs/contracts/listen-edge-v1.md) says. The
contract's golden vectors are this package's tests, and the Python receiver loads the same
files. No I/O, no session state.

- `AppendBatch` writes into the caller's buffer and does not allocate when the buffer has room;
  `Size` says how much room. `BenchmarkAppendBatch` measures 40 ms of 16 kHz Opus.
- `Decode` returns frame slices that alias the message.
- Errors are `*FormatError` and `*ControlError`, each with a closed fault type whose names are
  the vectors' error classes. Neither carries bytes from the message.

| Rule | Test |
| --- | --- |
| Every valid vector decodes to its batch, and that batch (and the decoded one) encodes to the exact bytes; `Size` agrees | `TestEveryValidVectorDecodesToItsBatchAndEncodesToItsExactBytes` |
| Every invalid vector is refused with its error class, the first in the contract's validation order; every fault but the encoder-only `too_large` has a vector | `TestEveryInvalidVectorIsRefusedWithItsErrorClass` |
| Any strict prefix of a valid batch is `truncated` | `TestEveryPrefixOfAValidBatchIsRefusedAsTruncated` |
| The encoder refuses what the decoder refuses, plus lengths over their fields, and leaves the buffer unchanged | `TestTheEncoderRefusesWhatTheDecoderRefusesAndLeavesTheBufferAlone` |
| Encoding into a buffer with room allocates nothing | `TestAppendingIntoABufferWithRoomDoesNotAllocate` |
| The limits `rules` decides with are the wire's field limits | `TestTheRulesLimitsAreTheWireLimits` |
| Python text is an `edge_control` only when it is a JSON object whose decoded `type` (escapes included, keys case-sensitive) is `"edge_control"`; everything else is forwarded. v1 needs `version` 1, `coalesce_ms` 20–500 as an integer, `vad` as a boolean, optional `vad_from_sample` only with `vad`, no other field and no `null` | `TestEveryEdgeControlVectorIsClassifiedAndParsedAsTheContractSays`, `TestAnEdgeControlIsRecognisedByItsDecodedTypeNotItsBytes` |
| A refused `edge_control` is still consumed, never forwarded, and its error names no text from the message; a huge `coalesce_ms` cannot wrap into range | `TestARefusedEdgeControlIsNeverForwardedAndNamesNoMessageText` |
