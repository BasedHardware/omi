# Virtual pendant findings, 2026-12-22

**The pendant's release rule held.** In 100,000 seeded interleavings of the custody model, the pendant never freed audio
the phone had not stored. Killed apps, dropped links, lost, repeated and reordered acks, duplicate marks and a changed
ring id did not break it.

**Audio is still lost or stranded in 12 other ways.** Three are limits of storage or server policy. For the other nine,
one changed rule in the model saves the audio. With all nine changed, only the three limits remain.

These are results from a hand-written model, checked by reading the cited code. None was reproduced on a pendant or a
phone, and the run counts below measure this fault mix, not how often users hit it. VP-07 and VP-08 are the exceptions:
the new `worker` and `projection` stages reproduce both on the real backend code against the Firestore emulator.

## Fix first

| ID | What happens | Where | Rule that saves the audio in the model |
|---|---|---|---|
| VP-02 | One ring batch the card cannot return stops every read at that point. The phone retries the same position forever. Good audio behind it is stranded, then overwritten as recording continues. | `sd_card.c:711`, `storage.c:835`, `ring_storage_sync.dart:1166` | Release only the unreadable batch, then read on |
| VP-03 | Same result from one record whose packed lengths do not decode. | `ring_storage_sync.dart:1717`, `ring_storage_sync.dart:1166` | Store the raw record on the phone, then read on |
| VP-01 | The app asks for a pendant copy once per connection. If that request fails, or the ring info read before it fails, it subscribes to live audio anyway. The pendant then keeps no copy. An app kill, or a link that delivers nothing, loses the audio. | `omi_connection.dart:363`, `omi_connection.dart:364`, `omi_connection.dart:528`, `transport.c:2172` | Subscribe only once the copy is granted, so audio goes to the ring until then |
| VP-04 | When the server calls one file too old, the phone retires every waiting file with an equal or earlier start time. Files with an unknown time are stored with 0, so today's audio is retired too. The server would have accepted them. | `local_wal_sync.dart:5448`, `ring_storage_sync.dart:1460`, `lanes.py:119` | Sweep only files with a known time, and never batch the two kinds together |

VP-02 also stops live release for the whole connection. The pendant sends no live marks until the backlog is read, so
new audio the phone already holds fills the ring and overwrites the backlog.

VP-04 needs a phone clock before 2024 and one truly old file, so it should be rare. It is the smallest fix.

## Decide or schedule

| ID | What happens | Where |
|---|---|---|
| VP-05 | A phone clock set more than 60 days back stamps new audio as too old. The refusal is final, even after the clock is corrected. | `wal.dart:1191`, `routers/sync.py:1086` |
| VP-06 | A saved transcript that covers a file, with up to 30 seconds missing, stops its upload. Words lost in that gap are never repaired. The phone keeps the file: since #29806, retention deletes audio only with proof that the server holds it, even on low disk. Applies while `custody_durable_audio_release` is off. | `wal_policy.dart:412`, `capture_committed_custody.dart:344`, `wal.dart:961`, `local_audio_retention.dart:115` |
| VP-07 | A result that can never be assigned is held. Nothing automatic moves it, so accepted audio never reaches Home. | `held_terminal.py:55`, `projection.py:1371` |
| VP-08 | An owner is moving back from Go to Python, and both hold a receipt for one upload. Every later upload from that owner gets 503. SCA-7612 already counts this as `durable_receipt_conflict`. | `batch_engine_pin.py:268`, `go_session_intake.py:390` |
| VP-09 | A pendant that has never had its clock set drops what it records. Nothing counts it. | `sd_card.c:1272` |

## Limits, not protocol bugs

| ID | Limit | Where |
|---|---|---|
| VP-10 | A stalled card fills the 100-record write queue, and later records are dropped. The app never learns: ring info does not include this counter. | `sd_card.c:2390`, `transport.c:2010` |
| VP-11 | A full ring overwrites its oldest unread audio. This is the v1 contract's stated policy. | `sd_card.c:1018` |
| VP-12 | The server refuses audio older than its window. The phone keeps the file. | `routers/sync.py:1086` |

## How often each appeared

100,000 runs, 3.7 million tokens, 24 seconds on an M5 Max. Rerun 2026-12-23 with the #29806 retention rule.

| Loss | Runs | Loss | Runs |
|---|---:|---|---:|
| VP-11 overwritten | 38,814 | VP-01 deleted | 1,296 |
| VP-09 deleted | 13,785 | VP-03 deleted | 355 |
| VP-10 deleted | 9,926 | VP-02 deleted | 318 |
| VP-08 stranded | 6,096 | VP-07 stranded | 311 |
| VP-02 stranded | 3,898 | VP-06 stranded | 142 |
| VP-03 stranded | 3,711 | VP-04 stranded | 104 |
| VP-12 stranded | 2,478 | VP-05 stranded | 1,864 |

## Why the result can be trusted, and where it cannot

- Three deliberately broken rules (release on a mark, ignore the ring id, delete files still uploading) are each caught.
- The model's live-mark and advance rules match the shipping `custody.c`, compiled and compared on random input.
- Each reproduction fails if any one step is removed.
- Not modelled: pendant power loss and card remounts, fragmented live packets, firmware before 3.0.23, native locked-phone
  parking, batch recording mode, Watch and phone microphone capture, sign-out, and pre-pairing skips.
- Words the live socket delivered count as safe at once, so the counts for VP-01 and VP-06 are low.
- The ring is scaled to 24 records and its batches to 4.
