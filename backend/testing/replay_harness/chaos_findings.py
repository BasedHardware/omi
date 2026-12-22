"""Named, minimized losses found by ``virtual_pendant_chaos``.

``operations`` is a shrunk run. ``corrected`` names the ``Rules`` flag that saves
the audio, or is None when only more storage or a server policy could. A
citation is a path and a verbatim line, so a pointer follows the code when it
moves and disappears when the code it describes is gone.
"""

from dataclasses import dataclass
from pathlib import Path

from testing.replay_harness.virtual_pendant_chaos import DELETED, STRANDED, Violation

ROOT = Path(__file__).resolve().parents[3]
FIRMWARE = 'omi/firmware/omi/src/'
APP = 'app/lib/services/'


@dataclass(frozen=True)
class Finding:
    id: str
    title: str
    violation: Violation
    operations: tuple
    corrected: str | None
    citations: tuple  # (path, verbatim line)


def locate(path, line):
    """``path:line`` for the cited code, or None when it no longer exists."""
    source = ROOT / path
    if source.is_file():
        for number, text in enumerate(source.read_text().splitlines(), 1):
            if text.strip() == line:
                return f'{path}:{number}'
    return None


PAIRED = (('connect', 'ok', False), ('disconnect',))  # Leaves a pendant that has had its clock set once.
READ_FAILURE = (
    FIRMWARE + 'lib/core/storage.c',
    'transfer_end_status = storage_status_from_error(ret, STORAGE_NOT_READY);',
)
STOP_AT_FAILURE = (APP + 'wals/ring_storage_sync.dart', 'if (after == null || after <= next) break;')
OVERWRITE = (
    FIRMWARE + 'sd_card.c',
    'uint64_t overwritten_end_seq = current_batch_base_seq - next.capacity_packets + RAW_PACKETS_PER_BATCH;',
)
RETIRE = (APP + 'wals/wal.dart', 'status = WalStatus.outsideRecoveryWindow;')

FINDINGS = (
    Finding(
        'VP-01',
        'live audio has no pendant copy after one failed custody opt-in',
        Violation(DELETED, 'live_without_ring_copy'),
        (('connect', 'command_lost', True), ('speak', 1)),
        'subscribe_only_when_granted',
        (
            (APP + 'devices/connectors/omi_connection.dart', '_optInAttempted = true;'),
            (APP + 'devices/connectors/omi_connection.dart', 'await _enableLiveCustody();'),
            (FIRMWARE + 'lib/core/transport.c', '} else if (!sent) {'),
        ),
    ),
    Finding(
        'VP-02a',
        'one unreadable batch strands every record behind it',
        Violation(STRANDED, 'unreadable_batch'),
        (*PAIRED, ('speak', 5), ('corrupt', 0, True)),
        'skip_unreadable_batch',
        (
            (FIRMWARE + 'sd_card.c', 'LOG_ERR("invalid batch header for seq %llu", (unsigned long long) seq);'),
            READ_FAILURE,
            STOP_AT_FAILURE,
        ),
    ),
    Finding(
        'VP-02b',
        'recording on overwrites the readable audio stranded behind an unreadable batch',
        Violation(DELETED, 'unreadable_batch'),
        (*PAIRED, ('speak', 5), ('corrupt', 0, True), ('connect', 'ok', False), ('ring_sync', 'ok'), ('speak', 24)),
        'skip_unreadable_batch',
        (READ_FAILURE, STOP_AT_FAILURE, OVERWRITE),
    ),
    Finding(
        'VP-03a',
        'one record that cannot be unpacked strands every record behind it',
        Violation(STRANDED, 'malformed_record'),
        (*PAIRED, ('speak', 5), ('corrupt', 0, False)),
        'keep_malformed_record',
        ((APP + 'wals/ring_storage_sync.dart', 'malformedSeq = seq;'), STOP_AT_FAILURE),
    ),
    Finding(
        'VP-03b',
        'recording on overwrites the audio stranded behind that record',
        Violation(DELETED, 'malformed_record'),
        (*PAIRED, ('speak', 5), ('corrupt', 0, False), ('connect', 'ok', False), ('ring_sync', 'ok'), ('speak', 24)),
        'keep_malformed_record',
        ((APP + 'wals/ring_storage_sync.dart', 'malformedSeq = seq;'), STOP_AT_FAILURE, OVERWRITE),
    ),
    Finding(
        'VP-04',
        'a too-old answer also retires recent recordings whose clock is unknown',
        Violation(STRANDED, 'unknown_clock_swept'),
        (
            *PAIRED,
            ('speak', 1),
            ('wait', 61),
            ('phone_clock', None),
            ('connect', 'ok', True),
            ('speak', 1),
            ('ring_sync', 'ok'),
        ),
        'sweep_only_known_clocks',
        (
            (APP + 'wals/local_wal_sync.dart', 'w.timerStart <= provenTooOld &&'),
            (APP + 'wals/ring_storage_sync.dart', 'chunkTimerStart = 0;'),
            RETIRE,
        ),
    ),
    Finding(
        'VP-05',
        'audio recorded while the phone clock was months behind is never offered again',
        Violation(STRANDED, 'phone_clock_behind'),
        (('phone_clock', -90), *PAIRED, ('speak', 1)),
        'retry_too_old_after_clock_fix',
        (RETIRE, ('backend/routers/sync.py', "'code': 'backfill_lookback_exceeded',")),
    ),
    Finding(
        'VP-06a',
        'words lost in a short socket gap are never repaired once the transcript covers the file',
        Violation(STRANDED, 'transcript_gap'),
        (
            ('connect', 'ok', False),
            ('speak', 4),
            ('ring_sync', 'ok'),
            ('socket_state', False),
            ('speak', 1),
            ('save_transcript',),
        ),
        'transcript_never_releases',
        (
            (APP + 'wals/wal_policy.dart', 'const walTranscriptPauseToleranceSeconds = 30;'),
            (APP + 'wals/capture_committed_custody.dart', 'wal.audioEvidence ??= WalAudioEvidence.transcriptOnly;'),
        ),
    ),
    Finding(
        'VP-06b',
        'low disk then deletes the only copy of those words',
        Violation(DELETED, 'transcript_gap'),
        (
            ('connect', 'ok', False),
            ('speak', 4),
            ('ring_sync', 'ok'),
            ('socket_state', False),
            ('speak', 1),
            ('save_transcript',),
            ('retain', True),
        ),
        'transcript_never_releases',
        (
            (
                APP + 'wals/local_audio_retention.dart',
                'static int _pressureRank(Wal wal) => wal.releasedByTranscriptOnly',
            ),
            (APP + 'wals/capture_committed_custody.dart', 'wal.audioEvidence ??= WalAudioEvidence.transcriptOnly;'),
        ),
    ),
    Finding(
        'VP-07',
        'a held assignment keeps accepted audio out of Home until an operator redrives it',
        Violation(STRANDED, 'held_assignment'),
        (
            *PAIRED,
            ('speak', 1),
            ('connect', 'ok', False),
            ('ring_sync', 'ok'),
            ('upload', 'ok'),
            ('work', 'held'),
        ),
        'redrive_held_assignment',
        (
            (
                'backend/utils/batch_pipeline/held_terminal.py',
                'def assignment_held_without_recovery(job: dict, entry: dict) -> bool:',
            ),
            (
                'backend/utils/batch_pipeline/projection.py',
                'def _quarantine_payload_contract(self, item, binding, policy, error, *, session=None):',
            ),
        ),
    ),
    Finding(
        'VP-08',
        'a handback receipt conflict answers 503 to every upload the owner makes',
        Violation(STRANDED, 'handback_conflict'),
        (*PAIRED, ('handback', 'conflict'), ('speak', 1)),
        'settle_handback_conflict',
        (
            (
                'backend/database/batch_engine_pin.py',
                "raise GoCustodyConflict('upload already has conflicting durable custody')",
            ),
            (
                'backend/utils/batch_pipeline/go_session_intake.py',
                "raise GoAdmissionUnavailable('Go Batch custody conflict') from error",
            ),
        ),
    ),
    Finding(
        'VP-09',
        'a pendant that never had its clock set discards what it records',
        Violation(DELETED, 'before_first_time_sync'),
        (('speak', 1),),
        'store_before_first_sync',
        (
            (
                FIRMWARE + 'sd_card.c',
                'if (!omi_should_write_ring_record(rtc_valid, utc_s, app_settings_get_ever_synced_time())) {',
            ),
        ),
    ),
    Finding(
        'VP-10',
        'a stalled card overflows the write queue and INFO does not count the loss',
        Violation(DELETED, 'card_queue_full'),
        (('card', False), ('speak', 9)),
        None,
        (
            (FIRMWARE + 'sd_card.c', 'if (k_msgq_put(&sd_msgq, &req, K_NO_WAIT) != 0) {'),
            (FIRMWARE + 'lib/core/transport.c', 'atomic_inc(&omi_live_persist_records_dropped);'),
        ),
    ),
    Finding(
        'VP-11',
        'a full ring overwrites its oldest unread audio',
        Violation(DELETED, 'ring_overwrite'),
        (*PAIRED, ('speak', 25)),
        None,
        (OVERWRITE,),
    ),
    Finding(
        'VP-12',
        'audio older than the server window is refused for good',
        Violation(STRANDED, 'server_lookback'),
        (*PAIRED, ('speak', 1), ('wait', 61)),
        None,
        (('backend/routers/sync.py', "'code': 'backfill_lookback_exceeded',"), RETIRE),
    ),
)
