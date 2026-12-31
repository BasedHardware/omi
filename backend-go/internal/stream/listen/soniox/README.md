# Soniox replay for listend

DESIGN: Execute one ordered real-time provider stream offline. The loopback
listend harness connects this engine to a local WebSocket mock and a
demo Firestore emulator. Production installs no replay dependency. The pure engine yields the config without credentials, binary audio
and text controls. It consumes provider replies and emits provider callbacks.
Those callbacks still contain private timing evidence. They are unsafe to
store or deliver as client payloads.

## Policy and rollback

The optional section in a [version 2 snapshot](../../../adapters/listenbatch/README.md#deployment-policy)
is for the replay harness only. Omit it from deployed snapshots. Older
readers reject extra fields. Example section:

```json
{"soniox_replay":{"mode":"replay_only","percent":0,"language":"en"}}
```

Only explicit integer zero and `en` or `multi` are accepted. Omission
keeps existing batch policy unchanged. The harness passes the same pin
that decoded the section to every replay step. Replacing or expiring it
discards pending output. Nothing in this policy permits a vendor call.
Keep `LISTEND_DIRECT_PERCENT=0`. Reverting this PR removes replay support
without touching any serving path.

## Implicit state and tests

A single caller supplies ordered observations and time. One epoch retains
at most an odd PCM byte, one unfinished word, its language, speaker and up to
256 valid token intervals, the last write time, an outstanding checkpoint
and drain state. One step takes at most 32,000 PCM bytes or a 256 KiB JSON
response with up to 2,048 tokens. The supported profile is mono 16 kHz
PCM16, no pre-roll, default model, English or automatic detection.
Malformed or oversized replies terminate this replay. There is no automatic
redial or re-send. No provider-time range proves custody.

| Rule | Evidence |
| --- | --- |
| No paid profile, no hint for auto, no output after replacement or expiry | `TestSonioxReplayRequiresPinnedZero`, `TestSonioxZeroAndRevocation` |
| PCM alignment, keepalive, single checkpoint, final marker and drain | `TestSonioxWire` |
| Final fragments only, mixed languages, speakers, silence and spacing | `TestSonioxWords` |
| Limit evidence, preserve gaps and abstain on bad ranges | `TestSonioxBoundedEvidence` |
| Deliver the last committed suffix at most once on failure or EOF | `TestSonioxRefusalAndEOF` |
| Python config and wire, protected merge and client delta | `TestSonioxPythonDurableReplay` |

Run from `backend-go` with a prepared backend environment:

```sh
LISTEND_TEST_PYTHON="$PWD/../backend/.venv/bin/python" TEST_REDIS_REQUIRED=1 TEST_FIRESTORE_REQUIRED=1 \
  scripts/with-redis.sh scripts/with-firestore.sh go test -count=1 -run TestSoniox ./internal/stream/listen/soniox ./cmd/listend
```

The test-only bridge drives Python's real Soniox socket with an in-memory
peer. Python and the [native replay writer](../../../adapters/listenlive/README.md)
independently project accepted audio, allocate speakers, encrypt segments
and produce client deltas in isolated emulator rows.
It checks captured word ranges, a merge behind the tail, duplicate replay,
projection invalidation and refusal after record projection. Text updates
leave the lifecycle fingerprint and Redis epoch unchanged. A status-change
control checks the actual pre/post bump and pending set. Production
Firestore and Redis costs are zero. A future serving path still needs
live owner, spend, privacy and custody authority, clock reconciliation,
provider recovery, finalization and a production segment writer.

`TestSonioxReceiveBoundariesMatchPython` compares each response's callback
batches and checkpoint with the real Python receive loop. The stub transport
includes a truncated message mid-word, non-object tokens, invalid progress
clocks and Python whitespace boundaries. `TestLiveHandlerFinalDrain` checks
that the mock WebSocket still delivers and stores words after malformed JSON.
To record again, run
`../backend/.venv/bin/python cmd/listend/testdata/provider.py` from `backend-go`.
