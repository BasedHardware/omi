"""Finish an old upload whose last waiting pieces have no words in them, so that it can be undone.

Since 2026-11-24 a piece is closed as "no speech" when two independent recognizers both answer with nothing. Pieces
parked before that keep their upload unfinished for ever. This applies the same rule to them, one upload at a time,
but only with less than ``PHONE_KEEPS_SPEECH_SECONDS`` of measured speech: the phone keeps an upload with more.

Only the upload's own record moves from ``partial`` to ``completed``. No piece is recognized, merged or projected, so no
conversation, charge or notification can come out of it. The parked pieces stay parked. The completed record is what
keeps every recovery and redrive away from them, and ``reopen`` puts the record back as it was.

The sound of the whole upload is kept for ``SOUND_KEPT`` and then goes with the ordinary cleanup. Deleting the account,
the conversation or the recording erases it at once, as before.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Any

from google.cloud import firestore

from config.batch_pipeline_empty_asr import PHONE_KEEPS_SPEECH_SECONDS, two_empty_recognizers
from database.batch_pipeline_privacy_queries import segment_artifacts
from database.batch_pipeline_projection_finish import projection_finish_state_fields
from database.batch_pipeline_recovery_fence import NO_SPEECH_CLOSE, RecoveryFence
from database.batch_pipeline_shadow_hook import mirror_refresh
from database.batch_pipeline_store import FirestoreTransaction
from database.batch_pipeline_terminal_empty import EMPTY_FAILURE
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.legal_holds import assert_legal_hold_inactive_transaction
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from database.sync_ledger import (
    is_valid_completed_sync_content_result,
    is_valid_partial_sync_content_result,
    sync_content_ledger_ref,
)
from database.sync_ledger_ownership import BATCH_PARTIAL_STATUS
from utils.batch_pipeline.contracts import bound_vad_receipt, held_vad_census
from utils.batch_pipeline.held_terminal import OPERATOR_INTENTS
from utils.batch_pipeline.scheduler import owner_key

SOUND_KEPT = timedelta(days=30)
RECORDS_KEPT = timedelta(days=LEDGER_RETENTION_DAYS)
# A sound this close to its end is not promised back.
REOPEN_MARGIN = timedelta(days=1)
_DROP = firestore.DELETE_FIELD


def measured_speech(job: dict) -> float | None:
    """The most speech any measurement of this piece found. None unless every one of them is there."""
    receipt = job.get('worker_vad_receipt')
    recognizers = (job.get('recovery') or {}).get('recognizers') or {}
    measured = [
        held_vad_census(job),
        receipt['speech_samples'] / 16000 if receipt and bound_vad_receipt(job, receipt) else None,
        *(answer.get('vad_speech_seconds') for answer in recognizers.values()),
    ]
    known = [float(value) for value in measured if isinstance(value, (int, float)) and math.isfinite(value)]
    return max(known) if len(known) == len(measured) else None


def refusal(job: dict, now: float) -> str | None:
    """Why this piece may not be closed, or None."""
    try:
        return _refusal(job, now)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        return malformed(error)


def malformed(error: BaseException) -> str:
    """The kind is named because a mistake in this program looks the same as a broken row, but not the same every time."""
    return f'malformed_{type(error).__name__}'


def _refusal(job: dict, now: float) -> str | None:
    binding, recovery = job.get('projection_binding') or {}, job.get('recovery') or {}
    if (job.get('state'), job.get('recovery_state')) != ('quarantine_parked', 'parked'):
        return 'not_parked'
    if not all(value and isinstance(value, str) for value in (job.get('owner_id'), binding.get('content_id'))):
        return 'malformed'
    if binding.get('native_record') or binding.get('record_origin'):
        return 'server_recording'
    if (
        job.get('quarantine_reason') != 'worker_failed'
        or job.get('merge_pending') is not False
        or job.get('token')
        or job.get('lease_until', 0) > now
        or job.get('result')
        or any(job.get(key) for key in (*OPERATOR_INTENTS, 'source_alias', 'source_alias_of', 'shadow'))
    ):
        return 'in_use'
    if (
        recovery.get('failure') != EMPTY_FAILURE
        or not recovery.get('settled_at')
        or not two_empty_recognizers(recovery.get('recognizers'))
    ):
        return 'not_heard_twice'
    return _spoken(job)


def _spoken(job: dict) -> str | None:
    """The phone keeps its own copy of sound with this much speech and no words. No upload with such a piece is finished."""
    speech = measured_speech(job)
    if speech is None:
        return 'not_measured'
    return 'speech' if speech >= PHONE_KEEPS_SPEECH_SECONDS else None


def _settled(job: dict, entry: dict, uid: str) -> bool:
    """This sibling is already on its card, or has nothing to show."""
    if entry.get('owner_key') != owner_key(uid):
        return False
    return (
        job.get('state') == 'committed'
        and entry.get('projection_state') in {'ready', 'completed', 'quarantine_held'}
        and all((part or {}).get('state') == 'ready' for part in _receipts(entry))
    )


def _receipts(entry: dict) -> list:
    """The summary and every part: a held or deleted part can sit under a summary that says "ready"."""
    return [entry.get('projection') or {}, *(entry.get('projection_parts') or {}).values()]


def _deleted(entry: dict) -> bool:
    """Somebody deleted a talk of this sibling. The ordinary end counts it in its result; this one would not."""
    return any(part.get('disposition') == 'output_deleted' or part.get('privacy_reason') for part in _receipts(entry))


def _facts(job: dict, entry: dict) -> str:
    """What the upload's summary rests on for this sibling: its result, its card and any repair that is under way."""
    kept = {key: job.get(key) for key in ('state', 'result', *OPERATOR_INTENTS)}
    shown = {key: entry.get(key) for key in ('result', 'projection', 'projection_parts')}
    return hashlib.sha256(json.dumps([kept, shown], sort_keys=True, default=str).encode()).hexdigest()


def completed_result(partial: dict, closed: int, silent: int, erased: int, total: int) -> dict:
    """What the phone is told: the conversations it was already told about, and nothing left to wait for."""
    empty = partial.get('no_recoverable_speech_segments', 0) + closed
    result = {key: value for key, value in partial.items() if key != 'held_segments'}
    result.update(outcome='success', failed_segments=0, no_recoverable_speech_segments=empty)
    if silent and empty + silent == total:
        result['silent_segments'] = silent
    if erased:  # Else the archive's own record of this upload would call it whole.
        result['erased_segments'] = erased
    if result['total_segments'] > 1:
        result['archive_evidence_version'] = 1
    return result


class Malformed(Exception):
    """A row that cannot be read as one of ours. Nothing was written."""


class NoSpeechClose:
    def __init__(self, store: Any):
        self.store = store
        self.fence = RecoveryFence(store)

    def _ref(self, table: str, key: str) -> Any:
        return self.store.client.collection(f'{self.store.namespace}_{table}').document(key)

    def _run(self, body: Any, **options: Any) -> Any:
        client, touched = self.store.client, []

        def attempt(transaction: Any) -> Any:
            touched.clear()
            try:
                return body(FirestoreTransaction(client, self.store.namespace, transaction), transaction, touched)
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                raise Malformed from error  # Raised, so that the transaction is dropped whole.

        try:
            outcome = run_with_transaction_contention_retry(
                lambda: client.transaction(max_attempts=1, **options),
                firestore.transactional(attempt),
                operation_name='batch_no_speech_close',
            )
        except Malformed as error:
            return malformed(error.__cause__ or error)
        mirror_refresh(self.store.namespace, touched)
        return outcome

    def _sound(self, transaction: Any, ids: list[str]) -> list[Any]:
        client, namespace = self.store.client, self.store.namespace
        return [row for sid in ids for row in segment_artifacts(client, namespace, sid, transaction)]

    def ask(self, uid: str, content_id: str, now: float) -> int | str:
        """How many pieces ``close`` would close, or the reason why not. Writes nothing."""
        return self._close(uid, content_id, '', now, write=False)

    def close(self, uid: str, content_id: str, plan: str, now: float) -> str:
        """``closed``, ``already`` or, with nothing written, the reason why not."""
        return self._close(uid, content_id, plan, now, write=True)

    def _close(self, uid: str, content_id: str, plan: str, now: float, *, write: bool) -> Any:
        at = datetime.fromtimestamp(now, timezone.utc)

        def body(tx: FirestoreTransaction, transaction: Any, touched: list) -> Any:
            assert_legal_hold_inactive_transaction(transaction, self.store.client, uid=uid)
            ledger = tx.get('content', f'{uid}/{content_id}')
            partial, closed = ledger.get('result') or {}, ledger.get(NO_SPEECH_CLOSE) or {}
            if closed:
                return 'already' if closed.get('plan') == plan and ledger.get('status') == 'completed' else 'changed'
            if (
                ledger.get('status') != BATCH_PARTIAL_STATUS
                or not is_valid_partial_sync_content_result(partial)
                or partial.get('reason_code')
                or ledger.get('coalescing')
                or ledger.get('end_checkpoint')
            ):
                return 'upload_changed'
            job_id, ids = ledger['job_id'], ledger['batch_pipeline']['segment_ids']
            intake = tx.get('intakes', job_id)
            if (
                intake.get('owner_id') != uid
                or intake.get('content_id') != content_id
                or intake.get('owner_cancelled_at') is not None
                or intake.get('coalesce_group')
            ):
                return 'upload_changed'
            pieces, siblings, silent, erased = [], {}, 0, 0
            for sid in ids:
                job, entry = tx.get('jobs', sid), tx.get('results', sid)
                if entry.get('projection_state') == 'erased' and entry.get('owner_key') == owner_key(uid):
                    erased += 1
                    continue  # Nothing of it is left to keep or to show.
                if job.get('owner_id') != uid:
                    return 'upload_changed'
                if job.get('expires_at') or entry.get('expires_at'):
                    return 'has_an_end'  # ``reopen`` could not put it back.
                if not entry:
                    if why := refusal(job, now):
                        return why
                    # The live privacy, deletion and ownership checks of every recovery. They read the conversations of
                    # this piece; those of the pieces beside it are the ones the phone was told about.
                    _, binding = self.fence.checked(tx, sid)
                    told = {*partial['new_memories'], *partial['updated_memories']}
                    tx.check_privacy(uid, told, binding.privacy_generation)
                    pieces.append(sid)
                elif not _settled(job, entry, uid):
                    return 'sibling_waits'
                elif _deleted(entry):
                    return 'sibling_deleted'
                else:
                    outcome = (entry.get('result') or {}).get('outcome')
                    if outcome == 'no_recoverable_speech' and (why := _spoken(job)):
                        return why
                    siblings[sid] = {'state': entry['projection_state'], 'facts': _facts(job, entry)}
                    silent += outcome == 'silence'
            if len(pieces) != partial['held_segments']:
                return 'upload_changed'
            result = completed_result(partial, len(pieces), silent, erased, len(ids))
            if not is_valid_completed_sync_content_result(result):
                return 'upload_changed'
            sound = self._sound(transaction, ids)
            files = [row.to_dict() or {} for row in sound if _stays(row)]
            if not {row['segment_id'] for row in files if row.get('kind') == 'audio'}.issuperset(pieces):
                return 'sound_missing'
            if not write:
                return len(pieces)
            gone_after, forgotten_at = at + SOUND_KEPT, at + RECORDS_KEPT

            transaction.update(
                sync_content_ledger_ref(self.store.client, uid, content_id),
                {
                    'status': 'completed',
                    'result': result,
                    'completed_at': at,
                    'updated_at': at,
                    'expires_at': forgotten_at,
                    NO_SPEECH_CLOSE: {
                        'plan': plan,
                        'at': at,
                        'pieces': pieces,
                        'siblings': siblings,
                        'sound_until': gone_after,
                        'result': result,
                        'before': {
                            'result': partial,
                            'expires_at': ledger.get('expires_at'),
                            'updated_at': ledger.get('updated_at'),
                            'intake_expires_at': intake.get('expires_at'),
                        },
                    },
                },
            )
            transaction.update(self._ref('intakes', job_id), {'expires_at': forgotten_at})
            for sid in pieces:
                transaction.update(
                    self._ref('jobs', sid), {NO_SPEECH_CLOSE: {'plan': plan, 'at': at}, 'expires_at': forgotten_at}
                )
            for sid in siblings:
                transaction.update(self._ref('jobs', sid), {'expires_at': forgotten_at})
                transaction.update(
                    self._ref('results', sid),
                    {
                        'projection_state': 'completed',
                        'expires_at': forgotten_at,
                        **projection_finish_state_fields('completed', now),
                    },
                )
            for row in sound:
                if _stays(row):
                    transaction.update(row.reference, {'cleanup_after': gone_after})
                    touched.append(('artifacts', row.id))
            touched += [('intakes', job_id), *((table, sid) for sid in ids for table in ('jobs', 'results'))]
            return 'closed'

        return self._run(body) if write else self._run(body, read_only=True)

    def reopen(self, uid: str, content_id: str, plan: str, now: float) -> str:
        """``reopened`` or, with nothing written, the reason why not. The upload waits again, exactly as before."""
        at = datetime.fromtimestamp(now, timezone.utc)

        def body(tx: FirestoreTransaction, transaction: Any, touched: list) -> str:
            # The dates that are put back can be earlier, and the database deletes a record at its date, held or not.
            assert_legal_hold_inactive_transaction(transaction, self.store.client, uid=uid)
            ledger = tx.get('content', f'{uid}/{content_id}')
            closed = ledger.get(NO_SPEECH_CLOSE) or {}
            if closed.get('plan') != plan:
                return 'not_ours'
            if ledger.get('status') != 'completed' or ledger.get('result') != closed['result']:
                return 'upload_changed'
            if at >= closed['sound_until'] - REOPEN_MARGIN:
                return 'too_late'
            ids = ledger['batch_pipeline']['segment_ids']
            if not tx.get('intakes', ledger['job_id']):
                return 'upload_changed'
            for sid in closed['pieces']:
                job, _ = self.fence.checked(tx, sid, allow_no_speech_close=True)
                ours = (job.get(NO_SPEECH_CLOSE) or {}).get('plan') == plan
                if not ours or refusal(job, now) or tx.get('results', sid):
                    return 'upload_changed'  # It was heard again, or somebody works on it.
            siblings = {}
            for sid, was in closed['siblings'].items():
                entry = tx.get('results', sid)
                found = entry.get('projection_state')
                if found not in {'completed', 'erased', None}:
                    return 'upload_changed'
                if found == 'completed':  # What was erased meanwhile stays erased.
                    if _facts(tx.get('jobs', sid), entry) != was['facts']:
                        return 'upload_changed'  # The old summary would stand beside something newer.
                    siblings[sid] = was['state']
            sound = self._sound(transaction, ids)
            before = closed['before']

            transaction.update(
                sync_content_ledger_ref(self.store.client, uid, content_id),
                {
                    'status': BATCH_PARTIAL_STATUS,
                    'result': before['result'],
                    'completed_at': _DROP,
                    'updated_at': before['updated_at'] or _DROP,
                    NO_SPEECH_CLOSE: _DROP,
                    **_old_end(before['expires_at'], at),
                },
            )
            if end := _old_end(before['intake_expires_at'], at):
                transaction.update(self._ref('intakes', ledger['job_id']), end)
            for sid in closed['pieces']:
                transaction.update(self._ref('jobs', sid), {NO_SPEECH_CLOSE: _DROP, 'expires_at': _DROP})
            for sid, state in siblings.items():
                transaction.update(self._ref('jobs', sid), {'expires_at': _DROP})
                transaction.update(
                    self._ref('results', sid),
                    {'projection_state': state, 'expires_at': _DROP, **projection_finish_state_fields(state, now)},
                )
            for row in sound:
                kept = row.to_dict() or {}
                if kept.get('cleanup_after') == closed['sound_until'] and not kept.get('erasure_requested'):
                    transaction.update(row.reference, {'cleanup_after': _DROP})
                    touched.append(('artifacts', row.id))
            touched += [
                ('intakes', ledger['job_id']),
                *((table, sid) for sid in ids for table in ('jobs', 'results')),
            ]
            return 'reopened'

        return self._run(body)


def _old_end(end: datetime | None, at: datetime) -> dict:
    """The end date a record had before. One that has passed is not put back: the record would go at once."""
    if end and end <= at + REOPEN_MARGIN:
        return {}
    return {'expires_at': end or _DROP}


def _stays(row: Any) -> bool:
    """A stored file nobody has asked to erase and that has no end yet."""
    kept = row.to_dict() or {}
    return bool(
        kept.get('uri')
        and kept.get('kind') != 'voice_evidence'
        and not kept.get('erasure_requested')
        and not kept.get('cleanup_after')
    )
