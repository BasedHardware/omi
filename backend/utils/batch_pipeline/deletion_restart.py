"""Restart the units that a pending account deletion stopped, after its owner took the deletion back.

While a deletion is pending, the privacy fence ends the owner's waiting units (``privacy_blocked``, reason
``account_deleted``). A unit that waits for a vendor stays as it is, but the row that wakes it is closed, so nothing
moves it again. Both kinds go on here. The sound and every other field of the unit are untouched: its words land at
the time it was recorded.

What goes on is a unit that the deletion ended, and a vendor unit that nothing wakes any more: its row was closed at
the privacy fence, or is gone. A closed row does not say which privacy check closed it, so such a unit goes on whatever
did, if every check passes now. A unit stays closed when

- the owner deleted its conversation or some of its time by hand, before or after, or that cannot be ruled out,
- it has a result, or its sound is already in another recording or another unit of the same source and device,
- nothing says when it was recorded: then neither of these two can be ruled out,
- the full privacy check refuses it now: the row then names the true reason.

A legal hold stops the pass and it looks again an hour later. So does a unit that only the Python engine merges, while
its account is with the other engine. A later account deletion ends the restart: taking that one back asks for a
restart of its own.

The restore writes a mark in its own transaction and starts the first pass. The deletion reconciler finishes what a
crash, an error or the pass limits left, until the whole list was walked. Every unit is judged on fresh reads and
written in its own transaction, so two passes at once restart it once.
"""

import logging
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from config.record_drain import capture_age_priority
from database import batch_pipeline_deletion_restart as restarts
from database._client import get_data_plane_firestore_client
from database.batch_engine_pin import read_pin
from database.batch_pipeline_allowance_hold import restore_retry
from database.batch_pipeline_policy import is_reserved_recording
from database.batch_pipeline_privacy import STRUCTURAL_REASONS, BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_recovery import PROVIDER_STATES
from database.batch_pipeline_recovery_fence import RecoveryFence, RetainedCapture
from database.batch_pipeline_shadow_hook import shadow_from_env
from database.batch_pipeline_store import FirestoreStore
from database.outbox import OutboxKind, outbox_for
from utils.batch_pipeline.backlog_release_checks import (
    MAX_DELETIONS_READ,
    LiveFacts,
    already_recorded,
    deleted,
    repeats,
    same_device,
)
from utils.batch_pipeline.contracts import MAX_CAPTURE_DURATION_SECONDS
from utils.batch_pipeline.provider_stt import ABANDON_SECONDS, ProviderSttStore
from utils.batch_pipeline.provider_stt_admission import (
    ELIGIBILITY_SOURCE_FIELD,
    ELIGIBILITY_SOURCE_REDRIVE,
    ELIGIBLE_AT_FIELD,
    PENDING,
)
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.capture import chunk_identity
from utils.sync.stage import InvalidSyncStage, current_stage

logger = logging.getLogger(__name__)

CLOSED = 'privacy_blocked'
STATES = (CLOSED, *sorted(PROVIDER_STATES))
PAGE = 100
OWNERS_PER_PASS = 20
PASS_SECONDS = 45.0
# A vendor unit's row is closed a moment after its owner was checked, so one check may still land after the restore.
SETTLE_SECONDS = 120.0
RETRY_SECONDS = 900.0
HOLD_SECONDS = 3600.0
# A day of whole walks, RETRY_SECONDS apart. Only a finished walk counts: a failed pass or a stopped reconciler doesn't.
WALKS = 96
# Until the clamp was live, a file whose time the phone had only guessed was not marked as such. 1 Dec 2026, 00:00 UTC.
GUESSES_MARKED_SINCE = 1796083200.0
# Other units of this owner in the time of one unit. A full page cannot show that its sound is not in one of them.
NEIGHBOURS = 1_000
# Units in these states give their sound no words.
WORDLESS = frozenset(
    {CLOSED, 'erased', 'dead', 'partial_retired', 'provider_superseded', 'quarantine_parked'},
)
# These say nothing final about the unit: a protection change under way, a link that may be repaired, a missing read.
PASSING = STRUCTURAL_REASONS | {
    BatchPrivacyReason.ACCOUNT_MISSING,
    BatchPrivacyReason.DATA_PROTECTION_CHANGED,
    BatchPrivacyReason.RESULT_LEASE_LOST,
    BatchPrivacyReason.UNKNOWN,
}


class LegalHold(Exception):
    """The owner is under a legal hold: nothing of theirs is touched."""


class DeletedAgain(Exception):
    """A new deletion of the account is pending or running."""


def _received(job: dict) -> bool:
    """The row says that its time is when the server received it, not when it was recorded."""
    return job.get('capture_time_trust') == 'untrusted' or bool(job.get('capture_clock_reset'))


def _undated(job: dict) -> bool:
    """Whether nothing says when it was recorded."""
    if _received(job):
        return True
    binding = job.get('projection_binding') or {}
    if 'capture_clock_reset' in job or binding.get('native_record'):
        return False
    # A row from before that field. Intake names a unit's anchor after the time in the file, so the name of the stored
    # time is the same only if that is the time in the file.
    if (job.get('enqueued_at') or 0.0) < GUESSES_MARKED_SINCE:
        return True
    source, device = binding.get('source', 'omi'), binding.get('client_device_id')
    named = chunk_identity(job['owner_id'], source, device, binding.get('is_locked', False), job['capture_at'])
    return job.get('conversation_id') != named


def _call_under_way(job: dict) -> bool:
    intent = job.get('provider_intent') or {}
    return bool(intent.get('token')) and intent.get('settled_at') is None


def _call_awaited(job: dict, now: float) -> bool:
    """Whether the vendor stage still waits for the call. Later it gives the call up and sends the sound again."""
    intent = job.get('provider_intent') or {}
    return _call_under_way(job) and now - (intent.get('sent_at') or intent['started_at']) <= ABANDON_SECONDS


def _merges_here(owner: dict, job: dict) -> bool:
    """Whether the Python engine commits this unit. ``merge`` stops at the first one it does not."""
    pin = read_pin(owner)
    return pin.merges_python or (pin.permits_reserved_recording(owner) and is_reserved_recording(job))


class OwnerRestart:
    """One account's restart in one stage. ``run`` is one bounded pass."""

    def __init__(self, client: Any, stage: str, *, store: Any, outbox: Any, facts: Any, clock: Any = None):
        self.client, self.stage, self.clock = client, stage, clock or time.time
        self.store, self.outbox, self.facts = store, outbox, facts
        self.fence = RecoveryFence(store)
        self.owner: dict | None = None  # Read once in each pass; a unit's own write reads it again.

    def run(self, uid: str, deadline: float) -> Counter:
        tally: Counter = Counter()
        began, mark = self.clock(), restarts.read(self.client, uid, self.stage)
        if mark is None:
            return tally
        if not mark.cancelled:
            restarts.move(self.client, mark, self.stage, None)
            return tally
        cursor, due_at = None, None
        try:
            # Asked first as well: under a hold the sound files carry one too, and no unit gets as far as its write.
            if restarts.legal_hold(self.client, uid):
                raise LegalHold
            cursor = self._walk(mark, deadline, tally)
        except LegalHold:
            tally['legal_hold'] += 1
            cursor, due_at = mark.after, began + HOLD_SECONDS
        except DeletedAgain:
            tally['deleted_again'] += 1
            return tally  # The next pass takes the mark away, unless that deletion is taken back first.
        settled_at = mark.restored_at + SETTLE_SECONDS
        # A unit before the cursor may need another look: the list is walked once more from its start.
        waits = mark.waits or bool(tally['other_engine'])
        again = mark.again or waits or bool(tally['later']) or began < settled_at
        if due_at is not None or cursor is not None:
            place = replace(mark, after=cursor, again=again, waits=waits)
            restarts.move(self.client, place, self.stage, due_at or began)
            return tally
        walks = mark.walks + 1
        if again and (waits or walks < WALKS):
            due_at = settled_at if began < settled_at else began + (HOLD_SECONDS if waits else RETRY_SECONDS)
            start = replace(mark, after=None, again=False, waits=False, walks=mark.walks if waits else walks)
            restarts.move(self.client, start, self.stage, due_at)
            return tally
        if again:
            logger.error('event=deletion_restart outcome=gave_up')
        restarts.move(self.client, mark, self.stage, None)
        return tally

    def put_off(self, uid: str) -> None:
        """A pass that failed as a whole comes again later, so it does not stand before the other accounts."""
        mark = restarts.read(self.client, uid, self.stage)
        if mark is not None:
            restarts.move(self.client, mark, self.stage, self.clock() + RETRY_SECONDS)

    def _walk(self, mark: restarts.Mark, deadline: float, tally: Counter) -> tuple[str, float, str] | None:
        """Every stopped unit after the cursor. Returns where the time ran out, or None at the end."""
        key = owner_key(mark.uid)
        self.owner = None
        state, after = STATES[0], None
        if mark.after:
            state, after = mark.after[0], (mark.after[1], mark.after[2])
        for state in STATES[STATES.index(state) :]:
            while True:
                page = restarts.units_in_state(self.client, self.store.namespace, key, state, PAGE, after=after)
                for job in page:
                    if self.clock() >= deadline:
                        return (state, after[0], after[1]) if after else (state, 0.0, '')
                    after = (job['capture_at'], job['segment_id'])
                    outcome = self._unit(mark, job)
                    if outcome is not None:
                        tally[outcome] += 1
                if len(page) < PAGE:
                    break
            after = None
        return None

    def _unit(self, mark: restarts.Mark, job: dict) -> str | None:
        """Restart one unit, or say why not. None: it is not one of the stopped ones."""
        try:
            return self._judge(mark, job)
        except (LegalHold, DeletedAgain):
            raise
        except Exception as error:
            logger.warning('event=deletion_restart outcome=unit_error exception_type=%s', type(error).__name__)
            return 'later'

    def _judge(self, mark: restarts.Mark, job: dict) -> str | None:
        segment_id = job['segment_id']
        if not self._stopped(mark, job):
            return None
        try:
            refusal = 'undated' if _undated(job) else None
            if refusal is None:
                if job['state'] == CLOSED and not _merges_here(self._owner(job['owner_key']), job):
                    return 'other_engine'  # Asked first: such a unit may wait for long, and the rest costs its reads.
                refusal = self._refusal(job)
            if refusal == 'later':
                return 'later'
            wake: list[str] = []
            outcome = self.store.run(lambda tx: self._write(tx, mark, segment_id, refusal, wake))
        except BatchPrivacyBlocked as error:
            if error.reason == BatchPrivacyReason.ACCOUNT_DELETED:
                raise DeletedAgain from error
            if error.reason in PASSING:
                return 'later'
            if not restarts.state_refusal(self.client, self.store.namespace, segment_id, error.reason):
                self.store.quarantine_fenced(segment_id, self.clock())
            return error.reason.value
        except RetainedCapture:
            return 'retained'
        except ProjectionBlocked:
            # The upload has its words, or another run owns it. Only a unit still waiting for a vendor needs an end.
            ProviderSttStore(self.store).supersede(segment_id, self.clock())
            return 'superseded'
        for token in wake:
            try:
                self.outbox.wake(segment_id, token)
            except Exception:
                pass  # The row is open; the outbox sweep wakes it.
        return outcome

    def _owner(self, key: str) -> dict:
        if self.owner is None:
            self.owner = self.store.run(lambda tx: tx.get('owners', key))
        return self.owner or {}

    def _stopped(self, mark: restarts.Mark, job: dict, tx: Any = None) -> bool:
        """Whether the taken-back deletion ended this unit. A vendor unit: whether nothing wakes it any more."""
        if job.get('result') or job.get('audio_erased_at') or job.get('owner_cancelled_at'):
            return False
        if job.get('state') == CLOSED:
            reason, at = job.get('privacy_blocked_reason'), job.get('privacy_blocked_at')
            # A row from before the fence named its reason: the account's deletion is the first thing it checks, so
            # every unit it ended between the request and the restore was ended by that.
            unnamed = reason is None and at is not None and mark.intent_at <= at <= mark.restored_at
            return reason == restarts.STOPPED or unnamed
        if job.get('state') not in PROVIDER_STATES or not job.get('merge_pending'):
            return False
        row = restarts.vendor_row(self.client, self.store.namespace, job['segment_id'], tx)
        return row is None or (row.get('state') == 'closed' and row.get('closed_reason') == CLOSED)

    def _refusal(self, job: dict) -> str | None:
        """What only reads outside the transaction can say, moments before it."""
        uid, end = job['owner_id'], job['capture_at'] + job['duration_seconds']
        by_hand = self.facts.deleted_time(job)
        if by_hand is not None:
            return 'later' if by_hand == 'privacy' else by_hand
        sound = self.facts.input_refusal(job.get('audio_uri') or '')
        if sound is not None:
            return 'later' if sound == 'hold' else sound
        if already_recorded(self.facts, uid, job) or self._in_another_unit(job, end):
            return 'recorded'
        # Last: a delete writes its marker before the recording goes, so one of the two reads sees it.
        return 'deletion' if deleted(self.facts.deletions(uid, MAX_DELETIONS_READ), job) else None

    def _in_another_unit(self, job: dict, end: float) -> bool:
        """The phone sent this sound again, or a pass over the recording planned it anew."""
        binding, spans = job.get('projection_binding') or {}, []
        for merge_pending in (True, False):
            rows = restarts.units_captured_between(
                self.client,
                self.store.namespace,
                job['owner_key'],
                merge_pending,
                job['capture_at'] - MAX_CAPTURE_DURATION_SECONDS,
                end,
                NEIGHBOURS,
            )
            if len(rows) >= NEIGHBOURS:
                return True
            for other in rows:
                theirs = other.get('projection_binding') or {}
                if (
                    other.get('state') not in WORDLESS
                    and not _received(other)
                    and theirs.get('content_id') != binding.get('content_id')  # Pieces of one upload never overlap.
                    and same_device(binding, theirs)
                ):
                    spans.append((other['capture_at'], other['capture_at'] + other['duration_seconds']))
        return repeats(job['capture_at'], end, spans)

    def _write(self, tx: Any, mark: restarts.Mark, segment_id: str, refusal: str | None, wake: list[str]) -> str | None:
        job, now = tx.get('jobs', segment_id), self.clock()
        if not self._stopped(mark, job, tx):
            return None
        if restarts.legal_hold(self.client, mark.uid, tx):
            raise LegalHold
        self.fence.checked(tx, segment_id)
        if refusal == 'undated' and job['state'] != CLOSED and _call_awaited(job, now):
            refusal = None  # The call is paid for and brings its words with or without this pass.
        if tx.get('results', segment_id):
            refusal = refusal or 'recorded'
        closed = job['state'] == CLOSED
        owner = tx.get('owners', job['owner_key'])
        if closed and not refusal and not _merges_here(owner, job):
            return 'other_engine'  # Back in the merge, it would hold up the recordings that still commit here.
        if refusal:
            if closed:
                return refusal
            # A vendor unit nobody wakes would hold the owner's later sound behind it. It ends as the others did.
            job.update(state=CLOSED, token='', lease_until=0.0, merge_pending=False)
            job.update(privacy_blocked_at=now, privacy_blocked_reason=restarts.STOPPED)
        else:
            job.pop('privacy_blocked_at', None)
            job.pop('privacy_blocked_reason', None)
            if (job.get('stt_route') or {}).get('stt_route') == 'provider':
                self._to_vendor(tx, job, now, wake)
            else:
                self._to_queue(job, now)
        tx.put('jobs', segment_id, job)
        # The merge reads its head again: an earlier recording may be waiting now, or no longer.
        owner['revision'] = owner.get('revision', 0) + 1
        tx.put('owners', job['owner_key'], owner)
        return refusal or 'restarted'

    def _to_vendor(self, tx: Any, job: dict, now: float, wake: list[str]) -> None:
        if job['state'] == CLOSED:
            # A call without an outcome is settled by its own token first, or given up as after any other interruption.
            job.update(state='provider_running' if _call_under_way(job) else PENDING, merge_pending=True)
        if job['state'] == PENDING:
            job[ELIGIBLE_AT_FIELD], job[ELIGIBILITY_SOURCE_FIELD] = now, ELIGIBILITY_SOURCE_REDRIVE
        segment_id = job['segment_id']
        opened = self.outbox.enqueue(segment_id, job['owner_id'], {'segment_id': segment_id}, now, tx=tx, now=now)
        if opened.wake_token:
            wake.append(opened.wake_token)

    @staticmethod
    def _to_queue(job: dict, now: float) -> None:
        restore_retry(job, now)
        # The wait for the owner's decision is not a retry that lasts.
        job.pop('retry_started_at', None)
        if (job.get('compute_decision') or {}).get('outcome') == 'held':
            job['compute_decision'] = {'outcome': 'unattempted'}  # The allowance is judged as it is now.
        aged = int(capture_age_priority(now - job['capture_at'] - job['duration_seconds']))
        if aged > job['priority']:
            job.setdefault('admitted_priority', job['priority'])
            job['priority'] = aged


def _stage() -> str | None:
    try:
        stage = current_stage()
    except InvalidSyncStage:
        return None  # Logged there.
    return stage if stage in restarts.STAGES else None


def _put_off(owner: OwnerRestart, uid: str) -> None:
    try:
        owner.put_off(uid)
    except Exception as error:
        logger.error('event=deletion_restart outcome=put_off_failed exception_type=%s', type(error).__name__)


def _restart(uids: list[str], client: Any, stage: str) -> None:
    owner = OwnerRestart(
        client,
        stage,
        store=shadow_from_env(FirestoreStore(f'batch_pipeline_{stage}')),
        outbox=outbox_for(OutboxKind.PROVIDER_STT),
        facts=LiveFacts(firestore_client=client),
    )
    deadline = time.time() + PASS_SECONDS
    for uid in uids:
        if time.time() >= deadline:
            return  # The others are due before the one that used up this pass.
        try:
            tally = owner.run(uid, deadline)
        except Exception as error:
            logger.error('event=deletion_restart outcome=error exception_type=%s', type(error).__name__)
            _put_off(owner, uid)
            continue
        if tally:
            counts = ' '.join(f'{outcome}={count}' for outcome, count in sorted(tally.items()))
            logger.info('event=deletion_restart outcome=pass %s', counts)


def restart_owner(uid: str) -> None:
    """The first pass, right after the restore."""
    stage = _stage()
    if stage is not None:
        _restart([uid], get_data_plane_firestore_client(), stage)


def restart_due() -> None:
    """The reconciler's pass: what a first pass did not finish."""
    stage = _stage()
    if stage is None:
        return
    client = get_data_plane_firestore_client()
    uids = restarts.due_owners(client, stage, datetime.now(timezone.utc), OWNERS_PER_PASS)
    if uids:
        _restart(uids, client, stage)
