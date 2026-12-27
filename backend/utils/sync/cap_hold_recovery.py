"""Bounded held-audio recovery from the existing locked-content request path.

The async coordinator borrows leaf workers. Audio stays held until transcription,
content persistence and idempotent usage settlement succeed, including silence.
"""

from contextvars import ContextVar
from functools import partial
import logging
import os
import threading
import time

from typing import Any, Awaitable, Callable

from google.cloud import firestore
from prometheus_client import Counter

from config.cap_recovery_pacing import BURST_SECONDS as PACING_BURST_SECONDS, limits as pacing_limits
from config.rate_card import recording_units_per_hour
from config.stt_cap_dispatch import recovery_admission_enabled as enabled, any_recovery_admission_enabled, hold_lane
from database import legal_holds, users as users_db
from database import sync_cap_holds, sync_cap_recovery, cap_recovery_pacing
from utils.stt.allowance_session import Operation, track
from utils.analytics import record_usage
from utils.executors import run_blocking, db_executor, sync_executor, storage_executor
from utils.stt_cap_dispatch import sync_allowed
from utils.fair_use import get_hard_restriction_status, is_daily_audio_ceiling_exceeded
from utils.stt.pre_recorded import get_prerecorded_service
from utils import funded_processing
from utils.batch_pipeline import cap_hold_admission, go_backfill, go_session
from utils.sync import cap_hold, cap_hold_reservations, cap_recovery_plan, cap_work_budget
from utils.sync.cap_hold_erasure import cleanup_due, erase as _erase
from utils.observability.held_content import UNDATED_RETENTION, record_recovery, record_pacing, record_deferred_erasure
from utils.observability.reasons import HeldRecoverySkipOutcome
from utils.observability.stt_cap_dispatch import record_reconciliation
from utils.sync.cap_recovery_audio import prepare as prepare_audio
from utils.sync.held_coverage import piece_state, covered_receipt
from utils.sync.held_piece_split import delegate, attempt_floor
from utils.sync.cap_recovery_receipts import settled_empty as _settled_empty
from models.geolocation import Geolocation
from utils.sync.legacy_segment_core import (
    process_segment,
    build_person_embeddings_cache,
    finalize_recovered_sync_segment,
)
from models.conversation import ConversationSource

logger = logging.getLogger(__name__)
SOURCE_CLEANUP = Counter('omi_held_content_source_cleanup', 'Settled held source cleanup decisions', ['outcome'])
for _outcome in ('erased', 'retained_no_copy', 'retained_unknown'):
    SOURCE_CLEANUP.labels(_outcome)
RECONCILIATION_COOLDOWN_SECONDS = 1800
_backlog_runner: Callable[[str], Awaitable[bool | None]] | None = None


class HeldAdmissionDeferred(RuntimeError):
    """Admission refused this hold (``waiting``: every hold, until intake reopens); keep audio held."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def register_backlog_runner(runner: Callable[[str], Awaitable[bool | None]]) -> None:
    global _backlog_runner
    _backlog_runner = runner


def _stored(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _stored(item) for key, item in value.items()}
    if isinstance(value, (set, tuple, list)):
        return [_stored(item) for item in value]
    return value


def _response(receipts: dict) -> dict:
    response: dict[str, Any] = {'new_memories': set(), 'updated_memories': set()}
    for receipt in receipts.values():
        for key, value in receipt.get('response', {}).items():
            if key in {'new_memories', 'updated_memories', '_fenced_conversation_ids'}:
                response.setdefault(key, set()).update(value)
            elif isinstance(value, dict):
                response.setdefault(key, {}).update(value)
    return response


async def _save(uid: str, snapshot: Any, row: dict, updates: dict) -> bool:
    saved = await run_blocking(db_executor, cap_hold.checkpoint, uid, snapshot.reference, row['lease_token'], updates)
    if saved:
        row.update(updates)
    return saved


def _new_dispatch_allowed(uid: str, lane: str, backfill: bool = False) -> bool:
    """Rechecked before every new provider request, so a lapse between pieces stops spend."""
    if (
        not enabled(uid, lane)
        or not funded_processing.paid_owner(uid)
        or not sync_allowed(uid, lane=lane, backfill=backfill)
    ):
        return False
    restricted, _ = get_hard_restriction_status(uid)
    return not restricted and not is_daily_audio_ceiling_exceeded(uid)


async def _recover_row(uid: str, snapshot: Any, row: dict[str, Any]) -> bool:
    if not any_recovery_admission_enabled(uid):
        return False
    if row.get('finalized'):
        return True
    meta = await run_blocking(storage_executor, cap_hold.metadata, uid, row)
    lane = hold_lane(meta)
    if lane is None or not enabled(uid, lane):
        return False
    if meta.get('content_id'):
        status = await run_blocking(db_executor, sync_cap_holds.recovery_status, uid, meta['content_id'], snapshot.id)
        if status in {'completed', 'settled'}:
            return await _save(uid, snapshot, row, {'finalized': True, 'ledger_already_settled': True})
        if status != 'ready':
            return False
    if not row.get('piece_receipts') and not await run_blocking(
        db_executor, _new_dispatch_allowed, uid, lane, meta.get('sync_lane') == 'backfill'
    ):
        return False
    prefs = await run_blocking(db_executor, users_db.get_user_transcription_preferences, uid) or {}
    private = await run_blocking(db_executor, users_db.get_user_private_cloud_sync_enabled, uid)
    protection = await run_blocking(db_executor, users_db.get_data_protection_level, uid) if private else None
    try:
        embeddings = await run_blocking(db_executor, build_person_embeddings_cache, uid)
    except Exception as error:
        logger.warning(
            'event=stt_cap_recovery outcome=speaker_context_unavailable exception_type=%s', type(error).__name__
        )
        embeddings = {}
    geolocation = Geolocation.model_validate(meta['geolocation']) if meta.get('geolocation') else None
    directory = await run_blocking(storage_executor, cap_hold.recovery_directory, uid)
    receipts: dict[str, dict[str, Any]] = dict(row.get('piece_receipts') or {})

    async def save_receipt(name: str, receipt: dict[str, Any] | None) -> bool:
        updated = dict(receipts)
        if receipt is None:
            updated.pop(name, None)
        else:
            updated[name] = receipt
        if not await _save(uid, snapshot, row, {'piece_receipts': updated}):
            return False
        receipts.clear()
        receipts.update(updated)
        return True

    record_recovery('attempt')
    try:
        try:
            plan, local_paths, contexts = await cap_recovery_plan.ensure_plan(
                uid, snapshot, row, meta, directory, prepare_audio, _save
            )
        except cap_recovery_plan.PlanFenced:
            return False
        processed = set(row.get('processed_paths') or [])
        pending = False
        for name in sorted(set(plan) | set(receipts)):
            scope = Operation(
                uid,
                'sync',
                operation=f'cap-hold:{snapshot.id}:{name}',
                seconds=(plan.get(name) or receipts.get(name) or {}).get('seconds'),
            )
            async with track(scope, close=True):
                if cap_work_budget.exhausted():
                    pending = True
                    break
                if not await run_blocking(
                    db_executor, cap_hold.renew, uid, snapshot.reference, row['lease_token'], time.time()
                ):
                    return False
                if name in processed:
                    continue
                receipt: dict[str, Any] | None = receipts.get(name)
                if receipt and receipt.get('state') == 'failed_reconciliation':
                    continue
                attempt = max(
                    attempt_floor(plan.get(name, {})),
                    (receipt or {}).get('attempt', 1) if (receipt or {}).get('provider_result') else 1,
                )
                settled = _settled_empty(receipt)
                if settled is not None:
                    # Crash between the result checkpoint and the receipt save.
                    if not await save_receipt(name, settled):
                        return False
                    record_reconciliation('settled_empty', snapshot.id, name)
                    receipt = settled
                elif receipt and receipt.get('state') == 'dispatched' and not receipt.get('provider_result'):
                    if 'dispatched_at' not in receipt:
                        receipt = {
                            **receipt,
                            'attempt': receipt.get('attempt', 1),
                            'dispatched_at': row.get('created_at', time.time()),
                        }
                        if not await save_receipt(name, receipt):
                            return False
                    if time.time() - receipt['dispatched_at'] < RECONCILIATION_COOLDOWN_SECONDS:
                        pending = True
                        continue
                    proof = await run_blocking(db_executor, sync_cap_recovery.ingested_piece, uid, snapshot.id, name)
                    if proof:
                        receipt = {**proof, 'reconciled_ingested': True}
                        if not await save_receipt(name, receipt):
                            return False
                        record_reconciliation('reconciled_ingested', snapshot.id, name)
                    elif receipt.get('attempt', 1) >= 2 or name not in plan:
                        if not await save_receipt(
                            name, {**receipt, 'state': 'failed_reconciliation', 'has_content': False}
                        ):
                            return False
                        record_reconciliation('failed', snapshot.id, name)
                        continue
                    else:
                        attempt = 2
                if receipt is None or receipt.get('state') == 'dispatched':
                    cached_result = (receipt or {}).get('provider_result')
                    if not cached_result and not await run_blocking(
                        db_executor, _new_dispatch_allowed, uid, lane, meta.get('sync_lane') == 'backfill'
                    ):
                        pending = True
                        continue
                    previous = receipt
                    try:
                        segment_path, context = await cap_recovery_plan.stage_piece(
                            uid, name, plan[name], directory, local_paths, contexts
                        )
                        coverage_state = (
                            await run_blocking(db_executor, piece_state, uid, segment_path, meta, context)
                            if not cached_result
                            else None
                        )
                        if coverage_state is not None and coverage_state.state == 'partial':
                            piece = (name, segment_path, context, coverage_state, attempt)
                            if not await delegate(uid, snapshot, row, piece, plan, receipts, processed, save=_save):
                                return False
                            pending = True
                            continue
                        if coverage_state is not None:
                            if not await save_receipt(name, covered_receipt(previous)):
                                return False
                            processed.add(name)
                            if not await _save(uid, snapshot, row, {'processed_paths': sorted(processed)}):
                                return False
                            continue
                        language = prefs.get('language') or ''
                        service = (
                            ((receipt or {})['provider'], None, (receipt or {})['model'])
                            if cached_result
                            else get_prerecorded_service(
                                language if prefs.get('single_language_mode') and language else 'multi'
                            )
                        )
                    except Exception as error:
                        logger.warning(
                            'event=stt_cap_recovery outcome=prepare_deferred hold_id=%s piece=%r exception_type=%s',
                            snapshot.id,
                            name,
                            type(error).__name__,
                        )
                        pending = True
                        continue
                    if not cached_result:
                        pacing = await run_blocking(db_executor, cap_recovery_pacing.reserve, plan[name]['seconds'])
                        now = time.time()
                        if pacing.outcome != 'granted':
                            since = row.get('pacing_deferred_since') or now
                            if not await _save(
                                uid,
                                snapshot,
                                row,
                                {
                                    'next_attempt_at': now + pacing.retry_after,
                                    'pacing_deferred_since': since,
                                    'pacing_reason': pacing.reason,
                                },
                            ):
                                return False
                            record_pacing(pacing.outcome, plan[name]['seconds'], now - since)
                            pending = True
                            break
                        record_pacing('granted', plan[name]['seconds'])
                        if row.get('pacing_deferred_since') and not await _save(
                            uid, snapshot, row, {'pacing_deferred_since': 0, 'pacing_reason': '', 'next_attempt_at': 0}
                        ):
                            return False
                    intent: dict[str, Any] = {
                        **({'provider_result': cached_result} if cached_result else {}),
                        'state': 'dispatched',
                        'provider': service[0],
                        'model': service[2],
                        'funding': 'omi',
                        'attempt': attempt,
                        'dispatched_at': time.time(),
                        'seconds': plan[name]['seconds'],
                        'usage_metadata': {'funding': 'omi', 'provider': service[0], 'source': 'sync_v2'},
                    }
                    if not await save_receipt(name, intent):
                        return False
                    response = {'new_memories': set(), 'updated_memories': set()}
                    errors, outcome = [], {'provider_called': False}
                    checkpoint = {
                        'hold_id': snapshot.id,
                        'piece': name,
                        'lease_token': row['lease_token'],
                        'attempt': attempt,
                        'receipt': intent,
                        **(
                            {'capture_partition': f"live:{snapshot.id}:channel:{meta.get('channel', 0)}"}
                            if meta.get('origin') == 'live'
                            else {}
                        ),
                    }
                    try:
                        ok = await run_blocking(
                            sync_executor,
                            process_segment,
                            segment_path,
                            uid,
                            response,
                            threading.Lock(),
                            errors,
                            ConversationSource(meta['source']),
                            False,
                            prefs,
                            embeddings,
                            private_cloud_sync_enabled=bool(private),
                            data_protection_level=protection,
                            client_device_id=meta.get('client_device_id'),
                            client_platform=meta.get('client_platform'),
                            target_conversation_id=context.get('target_conversation_id'),
                            geolocation=geolocation,
                            source_position_map=context.get('source_position_map'),
                            **(
                                {'recording_session_id': context['recording_session_id']}
                                if context.get('recording_session_id')
                                else {}
                            ),
                            lineage_binding=context.get('lineage_binding'),
                            early_capture_offset=context.get('early_capture_offset', 0.0),
                            sync_lane=meta.get('sync_lane', 'fresh'),
                            cap_recovery=True,
                            cap_dispatch_lane=lane,
                            deferred_outcome=outcome,
                            cap_recovery_service=service,
                            cap_recovery_checkpoint=checkpoint,
                        )
                    except Exception as error:
                        ok = False
                        errors.append(type(error).__name__)
                        logger.warning(
                            'event=stt_cap_recovery outcome=processing_deferred hold_id=%s piece=%r exception_type=%s',
                            snapshot.id,
                            name,
                            type(error).__name__,
                        )
                    if not outcome['provider_called']:
                        if not await save_receipt(name, previous):
                            return False
                        record_reconciliation('cleared_noncall', snapshot.id, name)
                        pending = True
                        continue
                    if attempt == 2:
                        record_reconciliation('redispatched', snapshot.id, name)
                    if errors or outcome.get('cap_held') or outcome.get('recovery_ambiguous'):
                        refreshed = await run_blocking(db_executor, snapshot.reference.get)
                        persisted = (refreshed.to_dict() or {}).get('piece_receipts') or {}
                        receipts.update(persisted)
                        row['piece_receipts'] = dict(receipts)
                        receipt = _settled_empty(receipts.get(name))
                        if receipt is None:
                            pending = True
                            continue
                        if not await save_receipt(name, receipt):
                            return False
                        record_reconciliation('settled_empty', snapshot.id, name)
                    else:
                        receipt = {
                            **{k: v for k, v in intent.items() if k != 'provider_result'},
                            'state': 'transcribed',
                            'response': _stored(response),
                            'seconds': intent['seconds'] if ok else 0,
                            'has_content': bool(ok),
                            **({'playback_unsaved': True} if checkpoint.get('playback_unsaved') else {}),
                        }
                        if not await save_receipt(name, receipt):
                            return False
                if receipt['has_content']:
                    seconds = int(receipt['seconds'])
                    await run_blocking(
                        db_executor,
                        record_usage,
                        uid,
                        transcription_seconds=seconds,
                        speech_seconds=seconds,
                        idempotency_key=f'cap-hold-{snapshot.id}-{name}',
                        usage_metadata=receipt.get(
                            'usage_metadata', {'funding': 'omi', 'provider': 'unknown', 'source': 'sync_v2'}
                        ),
                    )
                    if seconds == 0:
                        await run_blocking(db_executor, scope.billed, 0)
                else:
                    await run_blocking(db_executor, scope.billed, 0)
                processed.add(name)
                if not await _save(uid, snapshot, row, {'processed_paths': sorted(processed)}):
                    return False
        # Finalize completed siblings even while another piece is cooling down.
        finalized = set(row.get('finalized_paths') or [])
        ready = {name: receipts[name] for name in processed - finalized if name in receipts}
        if ready:
            await run_blocking(sync_executor, finalize_recovered_sync_segment, uid, _response(ready), bool(private))
            finalized.update(ready)
            if not await _save(uid, snapshot, row, {'finalized_paths': sorted(finalized)}):
                return False
        if pending:
            return False
        failed = any(r.get('state') == 'failed_reconciliation' for r in receipts.values())
        retained = failed or any(r.get('reconciled_ingested') or r.get('playback_unsaved') for r in receipts.values())
        saved = await _save(
            uid,
            snapshot,
            row,
            {
                'finalized': True,
                'recovery_response': _stored(_response(receipts)),
                'failed_reconciliation': failed,
                'retain_audio': retained,
            },
        )
        if saved:
            record_recovery('completed')
        return saved
    finally:
        await run_blocking(storage_executor, directory.cleanup)


def storage_disabled(uid: str) -> bool:
    return _storage_disabled(uid)


def _retention_enabled() -> bool:
    value = os.getenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'false')
    if value not in ('true', 'false'):
        logger.warning('event=cap_hold_retention outcome=invalid_setting')
    return value == 'true'


def _storage_disabled(uid: str) -> bool:
    owner = cap_hold.get_firestore_client().collection('users').document(uid)
    data = owner.get(field_paths=['private_cloud_sync_enabled'], timeout=2, retry=None).to_dict() or {}
    return data.get('private_cloud_sync_enabled') is False


def _copy_confirmed(row: dict, receipt: dict) -> bool | None:
    # Only the terminal receipt matched to this owner, content and handle reaches here.
    # Projection, speech duration and a saved subset are insufficient.
    if row.get('text_coverage') or receipt.get('remaining_audio_saved') is False:
        return False
    parts = receipt.get('audio_parts')
    if (
        (row.get('batch_job_id') or '').startswith('bp_go_')
        and row.get('whole_audio_job') == row.get('batch_job_id') == receipt.get('job_id')
        and receipt.get('projected') is True
        and receipt.get('remaining_audio_saved') is True
        and not row.get('source_slice')
        and receipt.get('cancelled') is False
        and type(receipt.get('purged_count')) is int
        and receipt['purged_count'] == 0
        and type(receipt.get('segments')) is int
        and type(row.get('whole_audio_segments')) is int
        and row['whole_audio_segments'] == receipt['segments']
        and isinstance(parts, dict)
        and parts
        and len(parts) == receipt['segments']
        and all(isinstance(key, str) and len(key) == 64 and value == 'saved' for key, value in parts.items())
        and go_session.upload_handle(sorted(parts)) == row.get('batch_job_id')
    ):
        return True
    return None


class StatusBudget:
    """Reserve before submitting work so concurrent owners cannot overspend the same second."""

    def __init__(self):
        self._lock = threading.Lock()
        self._remaining = 10.0

    def reserve(self):
        with self._lock:
            if self._remaining < 1:
                return 0.0
            self._remaining -= 1
            return 1.0

    def refund(self, unused: float) -> None:
        if unused > 0:
            with self._lock:
                self._remaining += unused


status_budget: ContextVar[StatusBudget | None] = ContextVar('cap_hold_status_budget', default=None)


def _optional_status(uid: str, job: str) -> dict[str, Any] | None:
    budget = status_budget.get()
    wait = budget.reserve() if budget else 1.0
    if not wait:
        return None
    started = time.monotonic()
    lookup = None
    try:
        lookup = sync_executor.submit(go_session.status, uid, job, timeout=wait)
        return lookup.result(timeout=max(0.0, wait - (time.monotonic() - started)))
    except TimeoutError:
        # A timed-out future may still occupy its worker.
        budget = None
        raise
    finally:
        if budget:
            budget.refund(wait - (time.monotonic() - started))
        if lookup is not None:
            lookup.cancel()


def retained_links(uid: str, row: dict, receipt: dict) -> dict:
    # Capture identity and time stay in the original encrypted metadata. A target
    # can differ from the final conversations. Never infer the latter from time.
    job = row.get('batch_job_id') or ''
    try:
        if job.startswith('bp_go_'):
            if not go_session.is_handle(job) or type(receipt.get('segments')) is not int:
                return {}
            status = _optional_status(uid, job) or {}
            if (
                status.get('job_id') != job
                or status.get('status') != 'completed'
                or type(status.get('total_segments')) is not int
                or status['total_segments'] != receipt['segments']
            ):
                return {}
            result = status['result']
            # Go contributes at most one destination per chunk and deduplicates
            # its lists. Only a distinct destination per segment proves full coverage.
            segments = receipt['segments']
            complete = (
                row.get('whole_audio_job') == job == receipt.get('job_id')
                and type(row.get('whole_audio_segments')) is int
                and row['whole_audio_segments'] == segments
                and receipt.get('projected') is True
                and receipt.get('cancelled') is False
                and not any(row.get(k) for k in ('text_coverage', 'source_slice', 'audio_parts'))
                and type(status.get('total_segments')) is int
                and all(
                    type(obj.get(key)) is int and obj[key] == expected
                    for obj, key, expected in (
                        (status, 'successful_segments', segments),
                        (status, 'processed_segments', segments),
                        (status, 'failed_segments', 0),
                        (result, 'failed_segments', 0),
                        (result, 'total_segments', segments),
                    )
                )
                and result.get('errors') == []
                and isinstance(result.get('new_memories'), list)
                and isinstance(result.get('updated_memories'), list)
            )
        else:
            complete = False
            result = receipt if job else row.get('recovery_response') or {}
        new, updated = result.get('new_memories', []), result.get('updated_memories', [])
        if not isinstance(new, list) or not isinstance(updated, list):
            return {}
        ids = sorted(set(new + updated))
        if (
            complete
            and len(ids) == len(new + updated) < receipt['segments'] <= 128
            and all(isinstance(key, str) and 0 < len(key) <= 128 for key in ids)
        ):
            # Go compacts shared destinations and emits no ID for silence.
            # A final response can identify candidates without proving coverage.
            return {
                'retained_conversation_ids': ids,
                'retained_segments': receipt['segments'],
                'retained_links_complete': False,
                'retained_link_non_unique': True,
            }
        if ids and len(ids) <= 128 and all(isinstance(key, str) and 0 < len(key) <= 128 for key in ids):
            total = result.get('total_segments')
            if (
                type(total) is not int
                or not 0 < total <= 128
                or (job.startswith('bp_go_') and total != receipt['segments'])
            ):
                return {'retained_conversation_ids': ids}
            return {
                'retained_conversation_ids': ids,
                'retained_segments': total,
                'retained_links_complete': complete and len(ids) == len(new + updated) == total,
            }
    except Exception:
        logger.warning('event=cap_hold_retention outcome=link_unknown')
    return {}


def _retain_source(uid: str, snapshot: Any, row: dict, receipt: dict, reason: str) -> None:
    # Settlement can race a purge, another sweep or owner cancellation.
    links = retained_links(uid, row, receipt)
    job = row.get('batch_job_id')
    if (
        links.get('retained_links_complete') is not True
        and not links.get('retained_link_non_unique')
        and isinstance(job, str)
        and go_session.is_handle(job)
        and job == row.get('whole_audio_job') == receipt.get('job_id')
        and type(receipt.get('segments')) is int
        and type(row.get('whole_audio_segments')) is int
        and 0 < receipt['segments'] == row['whole_audio_segments'] <= 128
        and receipt.get('projected') is True
        and receipt.get('cancelled') is False
        and not any(row.get(k) for k in ('text_coverage', 'source_slice', 'audio_parts'))
    ):
        # Persist the verified binding even if this pass could not ask for status.
        links.update(
            retained_link_pending=True,
            retained_link_attempts=0,
            retained_link_receipt={k: receipt[k] for k in ('job_id', 'segments', 'projected', 'cancelled')},
        )
    # Serialize the decision with the compatible rollback reader. Keep the
    # optional RPC outside the gate and compare the manifest again inside it.
    with legal_holds.background_erase_gate(uid):
        _park_source(snapshot, row, reason, links)


def _park_source(snapshot: Any, row: dict, reason: str, links: dict) -> None:
    fresh = snapshot.reference.get(timeout=5, retry=None)
    current = fresh.to_dict() or {}
    if any(
        current.get(k) != row.get(k)
        for k in (
            'state',
            'audio_path',
            'audio_generation',
            'batch_job_id',
            'whole_audio_job',
            'whole_audio_segments',
            'source_slice',
            'text_coverage',
            'audio_parts',
        )
    ):
        return
    if current.get('state') != 'batch_admitted' and not cleanup_due(current):
        return
    snapshot.reference.update(
        {
            'state': 'retained',
            'retain_audio': True,
            'cleanup_pending': False,
            'retention_reason': reason,
            'retained_at': firestore.SERVER_TIMESTAMP,
            'retained_links_complete': False,
            # Firestore order_by excludes absent fields before applying LIST_LIMIT.
            'listed_at': firestore.DELETE_FIELD,
            **links,
            'next_attempt_at': cap_hold.RETAINED_NEXT_ATTEMPT_AT,
        },
        option=firestore.LastUpdateOption(fresh.update_time),
    )
    SOURCE_CLEANUP.labels(reason).inc()


def _erase_after_processing(uid: str, snapshot: Any, row: dict, receipt: dict | None = None) -> bool:
    # Shared by immediate recovery, batch settlement and pre-existing cleanup obligations.
    try:
        try:
            saved = _copy_confirmed(row, receipt or {})
        except Exception:
            saved = None
        if _retention_enabled() and saved is not True:
            try:
                disabled = _storage_disabled(uid)
            except Exception:
                disabled, saved = False, None
            if not disabled:
                _retain_source(
                    uid, snapshot, row, receipt or {}, 'retained_no_copy' if saved is False else 'retained_unknown'
                )
                return False
        _erase(uid, snapshot, row)
        SOURCE_CLEANUP.labels('erased').inc()
    except Exception as error:
        record_deferred_erasure()
        logger.warning('event=cap_hold_erasure outcome=deferred exception_type=%s', type(error).__name__)
        return False
    return True


def _settle_and_erase(uid: str, snapshot: Any, row: dict) -> None:
    fresh = snapshot.reference.get(timeout=5, retry=None)
    current = fresh.to_dict() or {}
    if current.get('state') != 'completed' or any(
        current.get(k) != row.get(k) for k in ('audio_path', 'audio_generation', 'batch_job_id')
    ):
        return
    row = current
    failed = row.get('failed_reconciliation')
    if not failed and not row.get('settled'):
        meta = cap_hold.metadata(uid, row)
        if meta.get('content_id') and not row.get('ledger_already_settled'):
            if not sync_cap_holds.settle_hold(
                uid,
                meta['content_id'],
                snapshot.id,
                row.get('recovery_response') or {},
                len(row.get('piece_receipts') or {}),
            ):
                raise RuntimeError('hold content ledger ownership changed')
    # A stale completion cannot re-arm cleanup or replace a terminal decision.
    if failed or row.get('retain_audio'):
        update: dict[str, Any] = {'state': 'retained', 'next_attempt_at': cap_hold.RETAINED_NEXT_ATTEMPT_AT}
        if not failed:
            update.update(settled=True, cleanup_pending=False)
        # Preserve any known legacy destinations as evidence only. A partial
        # receipt can never authorize automatic erasure of the whole source.
        if not row.get('batch_job_id'):
            update.update(retained_links(uid, row, {}))
        update['retained_links_complete'] = False
        snapshot.reference.update(update, option=firestore.LastUpdateOption(fresh.update_time))
        UNDATED_RETENTION.labels('failed_reconciliation' if failed else 'retain_audio').inc()
        return
    if not row.get('settled'):
        update = {'settled': True, 'cleanup_pending': True}
        snapshot.reference.update(update, option=firestore.LastUpdateOption(fresh.update_time))
        row.update(update)
    _erase_after_processing(uid, snapshot, row)


async def _scope(uid: str, row: dict) -> tuple[str | None, HeldRecoverySkipOutcome | None]:
    """(original dispatch lane, None) when in recovery scope, else (None, why it is not).

    Recovery scope = execution admission plus main's optional recovery cohort (#22991),
    for an owner on an active paid plan. Free holds stay held on every lane."""
    if not any_recovery_admission_enabled(uid):
        return None, HeldRecoverySkipOutcome.OUT_OF_SCOPE
    if not await run_blocking(db_executor, funded_processing.paid_owner, uid):
        return None, HeldRecoverySkipOutcome.NOT_PAID
    meta = await run_blocking(storage_executor, cap_hold.metadata, uid, row)
    lane = hold_lane(meta)
    if lane is None:
        return None, HeldRecoverySkipOutcome.UNKNOWN_ORIGIN
    return (lane, None) if enabled(uid, lane) else (None, HeldRecoverySkipOutcome.OUT_OF_SCOPE)


async def _selected_lane(uid: str, row: dict) -> str | None:
    """The hold's original dispatch lane when this owner and lane are in recovery scope, else None."""
    return (await _scope(uid, row))[0]


async def recovery_skip(uid: str, row: dict) -> HeldRecoverySkipOutcome | None:
    """Why this hold is out of recovery scope, or None when it is selected."""
    if cap_hold.retained_after_processing(row):
        return None
    return (await _scope(uid, row))[1]


async def selected_for_recovery(uid: str, row: dict) -> bool:
    return await recovery_skip(uid, row) is None


async def _handoff_paced(uid: str, snapshot: Any, row: dict) -> bool:
    """The legacy recovery pacing budget, spent once per batch hand-off attempt.

    Draining moves held recovery from ``_recover_row`` (paced per piece) to batch admission, which
    had no pacing at all. A whole hold is charged at most one full bucket: a hold larger than the
    burst would otherwise be refused as oversized on every sweep and never recover.
    """
    seconds = cap_hold.remaining_seconds(row)
    if seconds <= 0:
        return True  # nothing left to transcribe; reserve() would refuse a zero cost on every sweep
    try:
        cost = min(seconds, pacing_limits().audio_per_second * PACING_BURST_SECONDS)
    except (ValueError, TypeError):
        cost = seconds  # invalid capacity env: reserve() refuses it and the hold stays held
    pacing = await run_blocking(db_executor, cap_recovery_pacing.reserve, cost)
    now = time.time()
    if pacing.outcome != 'granted':
        since = row.get('pacing_deferred_since') or now
        if await _save(
            uid,
            snapshot,
            row,
            {
                'next_attempt_at': now + pacing.retry_after,
                'pacing_deferred_since': since,
                'pacing_reason': pacing.reason,
            },
        ):
            record_pacing(pacing.outcome, cost, now - since)
        return False
    record_pacing('granted', cost)
    if row.get('pacing_deferred_since'):
        return await _save(uid, snapshot, row, {'pacing_deferred_since': 0, 'pacing_reason': '', 'next_attempt_at': 0})
    return True


async def finish_handoff(uid: str, snapshot: Any, row: dict[str, Any] | None = None) -> bool:
    """Release the reservation on projection and check audio separately before cleanup.

    Until then this hold is the only copy outside the staged batch object, which the batch
    bucket may expire by age. Unprojected or unreadable: keep the audio and let a later sweep
    retry. Erasing twice is harmless (missing objects are skipped; the row is deleted or purged).
    """

    current: dict[str, Any] = row if row is not None else (snapshot.to_dict() or {})
    if cleanup_due(current):
        return await run_blocking(storage_executor, _erase_after_processing, uid, snapshot, current)
    job_id = current.get('batch_job_id')
    if current.get('state') != 'batch_admitted' or not job_id:
        return False
    receipt = None
    try:
        if job_id.startswith('bp_go_'):
            if current.get('go_retain_audio') and current.get('go_usage_job') == job_id:
                # Delivery survives expiry of the original terminal receipt.
                receipt = {'seconds': current['go_usage_seconds'], 'projected': False}
            else:
                content = cap_hold_admission.held_content_id(uid, snapshot.id)
                receipt = await run_blocking(storage_executor, go_backfill.terminal_hold, uid, content, job_id)
            if not receipt:
                return False
            if not await run_blocking(db_executor, cap_hold_reservations.settle_go, uid, snapshot, job_id, receipt):
                return False
            if receipt.get('failed') is True or receipt['projected'] is False:
                return False  # Terminal retained audio, reservation already released.
        else:
            receipt = await run_blocking(db_executor, cap_hold_admission.projected_result, uid, job_id)
            if receipt is None:
                return False
    except Exception as error:
        logger.warning('event=cap_hold_handoff outcome=status_deferred exception_type=%s', type(error).__name__)
        return False
    if not job_id.startswith('bp_go_'):
        await run_blocking(db_executor, cap_hold_reservations.release_projected, uid, snapshot.id, job_id)
    return await run_blocking(storage_executor, _erase_after_processing, uid, snapshot, current, receipt)


async def recover_selected(uid: str, snapshot: Any) -> bool:
    """One explicitly selected manifest, retaining existing claim/receipt fences."""
    row = snapshot.to_dict() or {}
    if row.get('state') == 'retained':
        return cap_hold.retained_after_processing(row)
    lane = await _selected_lane(uid, row)
    if lane is None:
        return False
    if row.get('state') == 'completed':
        await run_blocking(storage_executor, _settle_and_erase, uid, snapshot, row)
        return True
    if row.get('state') == 'batch_admitted':
        # Batch owns this handoff. Never re-admit or bill it through legacy recovery.
        await finish_handoff(uid, snapshot, row)
        return True
    row = await run_blocking(db_executor, cap_hold.claim, uid, snapshot.reference, time.time())
    if row is None:
        return False
    try:
        if await run_blocking(db_executor, cap_hold_admission.enabled_for, row, uid=uid):
            # The batch hand-off re-admits through intake with lane='backfill', so
            # the backfill day cap is evaluated there; this pre-check keeps the
            # existing lane/allowance contract.
            if not await run_blocking(db_executor, _new_dispatch_allowed, uid, lane):
                return False
            if not await _handoff_paced(uid, snapshot, row):
                return False
            admitted = await cap_hold_admission.admit_held(uid, snapshot, row)
            if admitted.outcome == 'covered':
                if not await _save(
                    uid,
                    snapshot,
                    row,
                    {'state': 'completed', 'finalized': True, 'recovery_response': {}, 'text_coverage': True},
                ):
                    return False
                await run_blocking(storage_executor, _settle_and_erase, uid, snapshot, row)
                return True
            if admitted.outcome in ('privacy_blocked', 'deferred', 'waiting') and not admitted.retry_owner:
                # Hold stays held (never erased), lease releases in finally, and the backlog
                # worker advances past this item instead of deadlocking the owner's queue, or tries
                # it again later when intake takes no held audio at all.
                raise HeldAdmissionDeferred(admitted.outcome)
            if admitted.outcome not in ('admitted', 'already_admitted'):
                return False
            await run_blocking(
                db_executor,
                partial(
                    cap_hold_reservations.reserve,
                    uid,
                    snapshot.id,
                    units=cap_hold.remaining_seconds(row) * float(recording_units_per_hour('batch')) / 3600,
                    period=funded_processing.period_id(),
                    batch_job_id=admitted.batch_job_id or '',
                ),
            )
            handoff: dict[str, Any] = {'state': 'batch_admitted', 'batch_job_id': admitted.batch_job_id}
            if admitted.whole_audio:
                handoff['whole_audio_job'] = admitted.batch_job_id
                handoff['whole_audio_segments'] = admitted.whole_segments
            if not await _save(uid, snapshot, row, handoff):
                return False
            # finish_handoff settles the batch and checks audio custody independently.
            return True
        from utils import backlog_release

        if backlog_release.source.get() is not None:
            # An automatic release never falls back to legacy STT, outside the idle gate and the
            # vendor table. Its worker rereads the hold and passes over legacy-started audio.
            return False
        if not await _recover_row(uid, snapshot, row):
            return False
        if not await _save(uid, snapshot, row, {'state': 'completed'}):
            return False
        await run_blocking(storage_executor, _settle_and_erase, uid, snapshot, row)
        return True
    finally:
        await run_blocking(db_executor, cap_hold.release, uid, snapshot.reference, row['lease_token'])


async def recover(uid: str) -> None:
    # Legacy request/reset/resume hooks may wake an approved run, but never
    # create consent. Worker is imported lazily to avoid pipeline import cycles.
    if any_recovery_admission_enabled(uid) and _backlog_runner is not None:
        await _backlog_runner(uid)
