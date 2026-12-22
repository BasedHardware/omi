# Go `cmd/pushd` slice 2: live mode, owner fence and private-cloud custody writer

Stacked on the shadow slice (`2026-12-10-pushd-shadow-slice.md`, PR #27948). No traffic, deploy
or Python change: `prod-omi-pusher` is untouched and pushd still starts only in shadow mode.

## What changed

- **`PUSHD_MODE=shadow|live`** (shadow is the default). Live wires real adapters into the ports
  and refuses to start while any port has none, naming each one. Today the missing ports are the
  developer settings (Redis), the four realtime delivery sinks, finalization and speaker learning.
  Shadow mode never calls a live adapter, so a shadow pod cannot deliver a webhook or write audio.
- **Owner settings and deletion fence** (`internal/adapters/pushdowner`): `private_cloud_sync_enabled`
  and `data_protection_level` from `users/{uid}`, read once per socket behind `account_deletions/{uid}`
  in one read-only fenced transaction (`docstore.FencedRead`). The pre-write fence adds the
  legal-hold deletion gate and the conversation tombstone, read afresh before and after each object.
  An owner being deleted is closed 1008 before any dispatch; an unreadable authority fails closed.
- **Custody window writer** (`internal/adapters/pushdcustody`): the unrouted, unframed path of
  `audio_outbox.commit_pcm_window`. One immutable `raw-live/` media object and one content-addressed
  `audio-outbox/` manifest per window, create-only, sealed with the owner's key when `enhanced`
  (`crypt.SealAudioChunk`, the `encrypt_audio_chunk` format). A tombstone that appears during an
  upload erases exactly that generation and issues no receipt.
- **Opcode `203`** (`audio_custody` ACK) is built byte for byte, with `repr` floats and `None`
  fields, but no session sends it yet.

Byte parity is checked against vectors generated from the real Python functions
(`backend-go/internal/pushd/testdata/custody/generate.py`): the `203` frame, the window name,
capture and provenance metadata, manifest bytes, float `repr`, hour floor division and the
encrypted chunk.

## Deliberate differences and gates

- `integrationfanout` is not used for realtime delivery: it delivers finalized conversation
  revisions with durable receipts. Realtime transcript and audio-bytes delivery needs its own
  adapters (slice 3).
- pushd keeps custody PCM16 and never transcodes to FLAC, as Python does whenever its optional
  encoder is off or busy. The regional raw-live route, framed packs and the live-privacy lease are
  not ported; the writer produces what Python produces with them off.
- Firestore reads per custody window are about 10 against Python's ~8 before its negative caches.
  Measure against the read budget before any live ramp.
- Still needed before live private-cloud sessions: the session engine's window buffering, PCM
  admission budget, `203` send, record barrier, record-close v2 (`204`/`206`) and projection queue.
