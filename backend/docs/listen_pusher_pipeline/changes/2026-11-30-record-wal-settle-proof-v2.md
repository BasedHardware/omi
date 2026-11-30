# 2026-11-30: WAL settle proof v2, store-first ordering and read-only shadow (SCA-5807)

## What changed

- **Proof `record_envelope_v2`** replaces the level-only envelope check (`record_envelope_v1`, never active in
  production). The level rule now compares the phone copy and the record hop by hop (80% of a window's loud 10 ms
  hops heard, final partial window included). A new shape rule requires every 500 ms sliding block with speech to
  correlate with the record's 10-band log-mel pattern (band means removed) at 0.5 or more. A unit under 250 ms with
  speech, or whose speech is too sparse for any shape block, holds (`speech_too_short_to_prove`). New outcomes: `record_audio_differs`, `speech_too_short_to_prove`.
  Settled rows carry `settlement: record_envelope_v2`.
- **Store first (contract B29).** On a ready record (closed, every unit committed), phase 1 commits the exact
  originals before the upload is decoded. A decode or check failure after that leaves the originals held and their
  obligations pending (202 `processing`); the phone's retry replays the same receipt and settles.
- **Read budget.** Decode, features and record reads for one upload share 256 MiB, 8 objects and 30 s of wall
  clock (10 s for the shadow); running out is `check_failed` (held). Record features are computed 60 s at a time instead of holding a whole unit as floats.
- **Shadow.** New `RECORD_WAL_SETTLE_SHADOW_PERCENT` (default 0; 1/10/50/100; backend-sync only) runs the v2 proof
  read-only on strict-path 503s for ready records and counts `omi_record_wal_settle_shadow_total{v1,v2}`,
  `omi_record_wal_settle_shadow_fetch_bytes_total` and `omi_record_wal_settle_shadow_seconds_total`. Percent 0
  performs no fetch or decode; one shadow per process at a time (a busy slot counts
  `omi_record_wal_settle_shadow_skipped_total`).

Contract: [phase 2: settlement](../../listen_pusher_pipeline.mdx#native-record-wal-custody-handoff-phase-2-settlement).

## Why

The SCA-3748 custody review (2026-11-30) found that the v1 level rule passes sustained unrelated audio at the same
moment and dropped the final partial window. Calibration on public LibriSpeech pairs through real Opus
(`backend/testing/record_wal_settle_calibration.py`, counts only):

| Class | n | v2 covered | v1 covered |
| --- | ---: | ---: | ---: |
| true (same audio, Opus 12/24 kbps, gain and offset jitter) | 88 | 88 | 88 |
| true, unit ending in a 60-150 ms tail | 88 | 88 | 88 |
| true, unit that is only a 60-150 ms tail | 29 | 0 (held) | 29 |
| other speaker at the same moment (same-gender pairs included) | 162 | 0 | 33 |
| three-talker babble | 44 | 0 | 13 |
| steady noise at the same level | 44 | 0 | 44 |
| one second of the record replaced by another talker | 44 | 1 | 34 |
| final 60-150 ms replaced by another talker | 44 | 42 | 42 |
| unit that is only a short tail, replaced | 29 | 0 | 29 |

The v1 check also missed real speech: comparing a window's RMS with the record's median 10 ms level rejects
windows with onsets or pauses, so it rarely covered speech at all.

Known limit: a 60-150 ms tail replaced at the very end of a unit whose preceding audio matches is diluted in the
last 500 ms block and passes. Shorter blocks could not separate true from replaced tails in calibration.

## Cost

Per settle attempt or sampled shadow: the decode of the upload (already done by the strict path), one fetch of each
overlapping record unit within the budget, and about one FFT per 10 ms of record audio. No new Firestore reads: the
record's jobs are already loaded. The shadow's bytes and seconds are metered.

## Rollout, metrics, rollback

Production keeps both handoff switches off. Activation of envelope settlement waits on phase 2b (durable recovery of
uncovered audio, goal-owner ruling 2026-11-30), written SCA-3748 custody sign-off, the physical iPhone test and Release.
Release may set the shadow cohort before that: 1% for 24 h, then 10%, watching shadow fetch bytes and seconds,
backend-sync latency and memory. Rollback: `RECORD_WAL_SETTLE_SHADOW_PERCENT=0`.
