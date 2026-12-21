# Packet-diff enforce and coverage-recovery canaries on backend-sync

SCA-9435 / #29267. ``audio_coverage_unproven`` 503s wall at ~17.7K / 10 min on
backend-sync because a strict-path WAL upload needs proven coverage before the
phone drops its copy, and the PCM check is a miss on fresh captures.

Two reversible flips land together on backend-sync (David 2026-12-21, physics-only
rollout per ruling R-20261215-01):

* ``RECORD_WAL_PACKET_DIFF_MODE=enforce`` at
  ``RECORD_WAL_PACKET_DIFF_PERCENT=10``. The read-only cryptographic SHA-256
  packet-hash diff runs ahead of the decoded-PCM check against the record's
  attested source slices; a ``matched`` verdict answers like proven coverage
  without decoding. Every other verdict (``check_failed``, ``timed_out``,
  ``skipped_busy``, ``not_attested``, ``unmatched``, ``partial`` and friends)
  falls through to the existing PCM check unchanged, so the blast radius is
  bounded to the 10% cohort and no new audio-loss path is introduced. Rollback:
  ``shadow`` (observe only) or ``off``.

* ``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT=5``. After the bounded coverage wait
  expires without proven coverage, a 5% cohort receives the fenced exact-file
  WAL custody handoff, which only acknowledges the phone's copy once the
  server has stored the original. Zero audio-loss risk by construction.
  Rollback: ``0``.

The broader ``RECORD_WAL_HANDOFF_ENABLED`` stays ``false`` on every upload
host; the per-cohort scoped admission is the only grant path at this ramp.

## Precise observability for the shadow residue

Previously every ValueError raised by ``validate_frames`` or the Opus
manifest reader was logged under the single reason ``frame_table``, so the
~1,330 / 2 h ``check_failed`` share of shadow verdicts could not be
attributed to a specific rule. ``_CHECK_FAILED_REASONS`` now carries eight
distinct static labels — ``frame_table_shape``, ``frame_field``,
``frame_overlap``, ``frame_gap_marker``, ``packet_proof``,
``packet_offset``, ``frame_duration`` and ``pcm_byte_length`` — all still
static and PII-free, so the enforced cohort's shadow residue names which
check is firing without widening what the logger emits. Fixing each named
residue is the follow-up once a day of enforcement data lands.
