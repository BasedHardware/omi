# Packet-diff enforce and coverage-recovery canaries on backend-sync

SCA-9435 / #29267. ``audio_coverage_unproven`` 503s wall at ~17.7K / 10 min on
backend-sync because a strict-path WAL upload needs proven coverage before the
phone drops its copy, and the PCM check is a miss on fresh captures.

Three reversible flips land together on backend-sync (David 2026-12-21,
physics-only rollout per ruling R-20261215-01):

* ``RECORD_WAL_PACKET_DIFF_MODE=enforce`` at
  ``RECORD_WAL_PACKET_DIFF_PERCENT=10``. The read-only cryptographic SHA-256
  packet-hash diff runs ahead of the decoded-PCM check against the record's
  attested source slices; a ``matched`` verdict answers like proven coverage
  without decoding. Every other verdict (``check_failed``, ``timed_out``,
  ``skipped_busy``, ``not_attested``, ``unmatched``, ``partial`` and friends)
  falls through to the existing PCM check unchanged, so the blast radius is
  bounded to the 10% cohort and no new audio-loss path is introduced. When the
  intake lacks ``wal_duplicate_source_v1`` (0/1,496 prod intakes carry it),
  enforce now derives admitted slices at check time from the same
  AAD-authenticated ``OMIRECORD1`` manifests the shadow path uses, staying
  within the ``raw-live/`` slice set (``allow_chunk_windows=False``) so a
  ``chunk_window`` reference can never release unadmitted audio. Any
  uncommitted job, overlap-masked job, privacy-generation mismatch,
  tampered/non-manifest staged blob, or zero derived slices still fails closed
  as ``not_attested``, so the PCM check runs — audio the record trimmed,
  masked, or never admitted is never released. Rollback: ``shadow`` (observe
  only) or ``off``.

* ``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT=5``. After the bounded coverage wait
  expires without proven coverage, a 5% cohort receives the fenced exact-file
  WAL custody handoff, which only acknowledges the phone's copy once the
  server has stored the original. Zero audio-loss risk by construction. The
  ``coverage_recovery`` handoff path now runs the same envelope-v2 phase-2
  settle that lines 1037-1055 of ``live_upload.py`` already use for the
  normal handoff: when the record is closed, every unit is ``committed`` and
  ``envelope_allowed``, ``record_wal_handoff.settle`` releases the capacity
  reservation and answers the covered 200. Without this release the reserved
  quota would stay held until erasure and fill the owner/global pending caps.
  The originals stay durable either way, so a failed settlement only leaves
  the bundle held (contract B29). Rollback: ``0``.

* ``RECORD_WAL_HANDOFF_SETTLE_ENABLED=true`` on backend-sync only. The pin
  test (``tests/unit/test_record_wal_handoff_prod_pin.py``) now decouples the
  settle switch from the general ``RECORD_WAL_HANDOFF_ENABLED`` and ties it
  to ``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT > 0`` on the same host, which
  is the only admission path at this ramp. Rollback: ``false`` here keeps
  phase-1 custody; nothing already settled changes.

The broader ``RECORD_WAL_HANDOFF_ENABLED`` stays ``false`` on every upload
host; the per-cohort scoped recovery admission is the only grant path at
this ramp. David 2026-12-21 approved collapsing the extra ``shadow 100%``
stage into a direct reversible ``enforce 10%`` canary under ruling
R-20261215-01 (physics-only rollout): 741/2 h ``matched`` verdicts at 10%
shadow with 0% false positives, and the rollback (``shadow`` or ``off``) is
same-request.

## F4: memo-hit ``check_owner_authority`` no longer rejects 100% of recovery handoffs

Under ``bpp_owner_memo_enforce=100`` on backend-sync, ``tx.check_privacy``
certifies the conversation id earlier in the request, so
``assert_batch_write_allowed(..., snapshots=snapshots)`` returns a memo hit
with ``snapshots={}`` and ``check_owner_authority`` (``database/record_wal_handoff.py``)
read ``row={}`` and raised ``HandoffConflict('native owner context changed')``
on every recovery handoff. The memo-hit path now reads the missing
``users/{uid}`` and ``users/{uid}/conversations/{cid}`` documents inside the
same transaction before the field checks run. The memo already certified the
privacy generation and deletion tombstone for this ``(uid, cid)``; the extra
``tx.get`` calls only populate the row/user fields the admission checks need
(``record_lane_owner``, ``source``, ``client_device_id``, ``uses_custom_stt``,
``private_cloud_sync_enabled``, deletion/merge fields). A stale row would
abort the transaction at commit, so there is no new TOCTOU window.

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
