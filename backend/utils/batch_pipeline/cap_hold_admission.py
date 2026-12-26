"""Cap-held audio re-enters through batch admission, not legacy transcription (contract (h); C11).

``cap_hold_recovery.recover_selected`` (driven by ``/v2/cap-hold-recovery/sweep``) calls
``admit_held`` under its row claim once legacy sync is draining or dark. The held source is decoded
to one WAV and admitted like an upload under a content id derived from the hold, so a retried sweep
finds its own batch ledger and never creates a second unit. Batch projection then owns the
conversation and usage; the hold row is handed off, never settled as legacy-transcribed. The hold
keeps its audio until ``handoff_projected`` reads the batch content as completed; only then is it
erased (``cap_hold_recovery.finish_handoff``, driven by the same sweep).

Paid exactly once: a hold that legacy recovery already started spending on (any piece receipt or
processed path) is not eligible; it finishes on the legacy path during ``draining``.

This module imports nothing from ``utils.sync.legacy_segment_core`` (C11 keeps the neutral helpers elsewhere).
"""

from dataclasses import dataclass, replace
import hashlib
import logging
from pathlib import Path
from typing import Any, Literal, Mapping

from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.capture_decode import UNIT_FRAMES, canonical_pcm
from utils.sync.capture_receipt_telemetry import MARKER_ATTR
from utils.sync.legacy_dark import LegacySyncMode

logger = logging.getLogger(__name__)

HeldOutcome = Literal['admitted', 'already_admitted', 'covered', 'privacy_blocked', 'deferred', 'waiting', 'retry']
# Sealing/staging live sources are not immutable yet; the recovery worker returns early for them too.
_UNSEALED = frozenset({'staging', 'sealing'})
# Terminal or legacy-owned states: never (re-)admitted.
_DONE = frozenset({'batch_admitted', 'completed', 'retained', 'purged'})
# Account-level or transient privacy fences apply to every hold for the owner; keep the owner parked
# rather than skipping through their entire backlog choice.
_OWNER_OR_TRANSIENT_PRIVACY_BRANCHES = frozenset(
    {
        'account_deleted',
        'account_missing',
        'data_protection_changed',
        'privacy_generation_changed',
        'recording_policy_changed',
        'privacy_epoch_frozen',
        'privacy_epoch_unavailable',
    }
)


@dataclass(frozen=True)
class HeldAdmission:
    outcome: HeldOutcome
    batch_job_id: str | None = None
    retry_owner: bool = False


def held_content_id(uid: str, hold_id: str) -> str:
    """Derived content id; never the legacy ledger row the hold already owns."""
    return hashlib.sha256(f'cap_hold_v1\0{uid}\0{hold_id}'.encode()).hexdigest()


def handoff_projected(uid: str, batch_job_id: str, *, store: Any = None) -> bool:
    """True once the hand-off's batch content is durably completed (every unit projected).

    Until then the hold keeps its audio: before projection the staged batch object is the only
    other copy, and the batch bucket may expire objects by age. A partial ledger (held units)
    is not completion. Read-only: never redrives, unlike ``intake.durable_status``.
    """
    from database.batch_pipeline_store import FirestoreStore
    from database.sync_ledger import is_valid_completed_sync_content_result
    from utils.sync.stage import current_stage

    store = store or FirestoreStore(f'batch_pipeline_{current_stage()}')

    def read(tx) -> bool:
        intake = tx.get('intakes', batch_job_id)
        if not intake or intake.get('owner_id') != uid:
            return False
        ledger = tx.get('content', f"{uid}/{intake['content_id']}") or {}
        return ledger.get('status') == 'completed' and is_valid_completed_sync_content_result(ledger.get('result'))

    return bool(store.run(read))


def eligible(row: Mapping[str, Any]) -> bool:
    """No legacy spend has started on this hold and its source is sealed."""
    return (
        not row.get('piece_receipts')
        and not row.get('processed_paths')
        and row.get('state') not in _UNSEALED
        and row.get('state') not in _DONE
    )


def enabled_for(row: Mapping[str, Any], mode: LegacySyncMode | None = None, *, uid: str | None = None) -> bool:
    """cap_hold_mode == 'batch_hold' (contract (c)) while legacy is draining or dark."""
    if mode is None:
        from utils.sync import legacy_dark

        mode = legacy_dark.current_mode(uid)
    return mode is not LegacySyncMode.ON and eligible(row)


def wav_units(path: str, capture_at: float, max_seconds: float):
    """One held WAV as bounded capture units, on the capture clock (as ``decode_units`` packs WAL)."""
    unit_frames = min(UNIT_FRAMES, int(max_seconds * RATE))
    if unit_frames < 1 or max_seconds > 7200:
        raise ValueError('invalid dedicated capture-unit ceiling')
    pcm = canonical_pcm(path)
    if not pcm:
        raise ValueError('empty held audio')
    step = unit_frames * 2
    for offset in range(0, len(pcm), step):
        yield audio_unit(capture_at + offset / (2 * RATE), pcm[offset : offset + step])


async def intake_closed(uid: str) -> bool:
    """Whether intake would refuse every held file of this owner now, asked before a release spends anything.

    False when the answer is not certain: admission decides then, and refuses what it cannot take.
    """
    from config import go_batch
    from config.batch_pipeline import python_intake_refused

    if not python_intake_refused():
        return False
    from utils.batch_pipeline import go_backfill, go_session_intake
    from utils.executors import db_executor, run_blocking
    from utils.sync import legacy_dark

    try:
        if await run_blocking(db_executor, legacy_dark.current_mode, uid) is LegacySyncMode.ON:
            return False
        pin = await go_session_intake.admission_pin(uid)
        route = go_batch.session_log_configured() and go_backfill.Backfill('').enabled(uid)
        return not pin.admits_go and not route
    except Exception as error:
        logger.warning('event=held_intake_check outcome=unknown exception_type=%s', type(error).__name__)
        return False


async def admit_held(uid: str, snapshot: Any, row: Mapping[str, Any]) -> HeldAdmission:
    """Admit one claimed hold into batch. The caller holds the hold-row lease."""
    from utils.batch_pipeline import intake
    from utils.executors import run_blocking, storage_executor
    from utils.sync import cap_hold
    from utils import backlog_release, funded_processing
    from utils.batch_pipeline.held_coverage import HeldDecoder
    from utils.batch_pipeline.go_backfill import Backfill
    from utils.batch_pipeline import go_session, held_live_gap

    if not eligible(row):
        raise ValueError('hold already has legacy spend or an unsealed source')
    hold_id = snapshot.id
    content_id = held_content_id(uid, hold_id)
    meta = await run_blocking(storage_executor, cap_hold.metadata, uid, dict(row))
    directory = await run_blocking(storage_executor, cap_hold.recovery_directory, uid)
    try:
        path = str(Path(directory.name) / 'held.wav')
        await run_blocking(storage_executor, cap_hold.read_audio, uid, dict(row), path)
        capture_at = float(meta['timestamp'])
        decoder = HeldDecoder(uid, path, capture_at, meta, legacy=wav_units)
        period = funded_processing.period_id()
        upload: dict[str, Any] = dict(
            backfill=Backfill(
                content_id, period, backlog_release.source.get() or '', accepted_at=row.get('created_at')
            ),
            uid=uid,
            job_id=content_id[:32],
            content_id=content_id,
            paths=[path],
            lane='backfill',
            # Age 0 is the normal backfill class (RECENT); unknown age is DEEP.
            recording_age_seconds=0 if backlog_release.normal_priority.get() else None,
            # Held audio never takes a cheaper-vendor route; a language GPUs cannot serve still may.
            vendor_table=False,
            release=backlog_release.source.get(),
            source=meta['source'],
            # The owner's processing choice funded this audio; it is not re-locked.
            should_lock=False,
            client_platform=meta.get('client_platform'),
            usage_period=period,
        )
        context = {'origin': 'cap_hold', 'recording_session_id': meta.get('recording_session_id')}
        target = meta.get('target_conversation_id')
        response = await intake.accept_upload(
            **upload,
            conversation_id=target,
            client_device_id=meta.get('client_device_id'),
            intake_context=context,
            decode=decoder,
        )
        if _live_lane_owns(response):
            file = held_live_gap.HeldFile(
                uid,
                target,
                content_id,
                path,
                capture_at - (meta.get('early_capture_offset') or 0.0),
                meta.get('channel'),
                meta['source'],
                meta.get('client_device_id'),
                hold_id,
            )
            on_go = _branch(response) == 'go_record_target'

            async def admit(decode, still_allowed):
                # No target, and a device name of its own: Go then starts a new conversation. Intake refuses the file
                # when the person deleted the live recording, and ``still_allowed`` asks once more right before it
                # is sent.
                answer = await intake.accept_upload(
                    **{**upload, 'backfill': replace(upload['backfill'], still_allowed=still_allowed)},
                    conversation_id=None,
                    client_device_id=held_live_gap.device_name(target),
                    intake_context={**context, 'capture_source_conversation_id': target},
                    decode=decode,
                    v3_required=True,
                )
                # The owner left the v3 builder since it was asked. Nothing was sent, so the file waits.
                return None if _branch(answer) == 'go_v3_closed' else answer

            taken = await held_live_gap.stand_alone(file, decoder, on_go, admit)
            response = taken or response
    finally:
        await run_blocking(storage_executor, directory.cleanup)
    if decoder.all_covered and response is not None and response.status_code == 200:
        return HeldAdmission('covered')
    job_id = intake.JOB_PREFIX + content_id[:32]
    code = _code(response)
    if response is not None and response.status_code == 202:
        actual = _body(response).get('job_id', job_id)
        if isinstance(actual, str) and go_session.is_handle(actual):
            return HeldAdmission('admitted', actual)
        if actual != job_id:
            return HeldAdmission('retry')
        return HeldAdmission('admitted', job_id)
    if code == 'sync_content_in_progress' and _body(response).get('job_id') == job_id:
        # Our own derived content, admitted by an earlier sweep whose status read was ambiguous.
        return HeldAdmission('already_admitted', job_id)
    if _live_lane_owns(response):
        # The live lane owns this hold's conversation for good, so neither engine ever takes the hold.
        try:
            logger.warning('event=cap_hold_admission outcome=deferred code=record_target')
        except Exception:
            pass
        return HeldAdmission('deferred')
    if code == 'sync_batch_privacy_blocked':
        branch = _branch(response)
        retry_owner = branch in _OWNER_OR_TRANSIENT_PRIVACY_BRANCHES
        try:
            logger.warning(
                'event=cap_hold_admission outcome=privacy_blocked branch=%s retry_owner=%s',
                branch or 'none',
                retry_owner,
            )
        except Exception:
            pass
        return HeldAdmission('privacy_blocked', retry_owner=retry_owner)
    if code == 'sync_batch_unavailable' and (branch := _branch(response)) in (
        'go_missing_target',
        'go_unsupported_target',
        'python_prior_content',
        'python_intake_refused',
    ):
        # Refused Python intake covers every hold the owner has, so the release waits for it.
        # The other codes belong to this hold alone, so the release moves on.
        outcome: HeldOutcome = 'waiting' if branch == 'python_intake_refused' else 'deferred'
        try:
            logger.warning('event=cap_hold_admission outcome=%s code=%s', outcome, branch)
        except Exception:
            pass
        return HeldAdmission(outcome)
    try:
        logger.warning('event=cap_hold_admission outcome=retry code=%s', code or 'none')
    except Exception:
        pass
    return HeldAdmission('retry')


def _live_lane_owns(response: Any) -> bool:
    return _code(response) == 'record_capture_pending' or _branch(response) == 'go_record_target'


def _branch(response: Any) -> str | None:
    marker = getattr(response, MARKER_ATTR, None)
    return marker[1] if isinstance(marker, tuple) and len(marker) > 1 and isinstance(marker[1], str) else None


def _body(response: Any) -> dict:
    import json

    try:
        body = json.loads(response.body)
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _code(response: Any) -> str | None:
    if response is None:
        return None
    code = _body(response).get('code')
    return code if isinstance(code, str) and len(code) <= 64 else None
