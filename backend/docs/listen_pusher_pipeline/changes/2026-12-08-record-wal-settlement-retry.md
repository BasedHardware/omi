# 2026-12-08 WAL settlement retries and proof gating (SCA-5807)

- A closed record's uncovered upload gets the existing coverage-pending 503 so
  the phone retries. The exact originals and capacity reservation survive
  retries. A definitive envelope miss is memoized by upload and record units.
  Fresh coverage can settle the same bundle and release capacity once.
- Positioned uploads outside the active duplicate settlement cohort skip the
  manifest inventory. Both `opus_fs320` and capture-clock-epoch filenames
  reach strict coverage when they fall outside the handoff's structured header.
- A valid shadow epoch blocks a concurrent nonzero duplicate percent until
  the four-hour window ends. After that, the regular owner cohort applies and
  still requires the verified source fence. The shadow continues to close
  admission two seconds before the window ends.

Production environment values stay as configured. Release owns any activation.
Read back settlement outcomes, pending files and bytes, capacity refusals,
duplicate proof GCS requests and sync 503s by reason during a separately approved
rollout.

[Native record WAL custody handoff contract](../record-seal-and-scheduling.md#native-record-wal-custody-handoff-phase-2-settlement)
