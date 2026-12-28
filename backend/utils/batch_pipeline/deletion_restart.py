"""Restart the units that a pending account deletion stopped, after its owner took the deletion back.

While a deletion is pending, the privacy fence ends the owner's waiting units (``privacy_blocked``, reason
``account_deleted``). A unit that waits for a vendor stays as it is, but the row that wakes it is closed, so nothing
moves it again. Both kinds go on here. The sound and every other field of the unit are untouched: its words land at
the time it was recorded.

What goes on is only what the deletion itself stopped. A unit stays closed when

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
from datetime import datetime, timezone
from typing import Any

from config.record_drain import capture_age_priority
from database import batch_pipeline_deletion_restart as restarts
from database._client import get_data_plane_firestore_client
from database.batch_engine_pin import read_pin
from database.batch_pipeline_allowance_hold import restore_retry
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
from utils.batch_pipeline.merge import _reserved_recording  # pyright: ignore[reportPrivateUsage]
from utils.batch_pipeline.provider_stt import ProviderSttStore
from utils.batch_pipeline.provider_stt_admission import (
    ELIGIBILITY_SOURCE_FIELD,
    ELIGIBILITY_SOURCE_REDRIVE,
    ELIGIBLE_AT_FIELD,
    PENDING,
)
from utils.batch_pipeline.scheduler import owner_key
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
GIVE_UP_SECONDS = 86400.0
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


def _undated(job: dict) -> bool:
    """Its time is when the server received it, not when it was recorded."""
    return job.get('capture_time_trust') == 'untrusted' or bool(job.get('capture_clock_reset'))


def _merges_here(owner: dict, job: dict) -> bool:
    """Whether the Python engine commits this unit. ``merge`` stops at the first one it does not."""
    pin = read_pin(owner)
    return pin.merges_python or (pin.permits_reserved_recording(owner) and _reserved_recording(job))


class OwnerRestart:
    """One account's restart in one stage. ``run`` is one bounded pass."""

    def __init__(self, client: Any, stage: str, *, store: Any, outbox: Any, facts: Any, clock=time.time):
        self.client, self.stage, self.clock = client, stage, clock
        self.store, self.outbox, self.facts = store, outbox, facts
        self.fence = RecoveryFence(store)

    def run(self, uid: str, deadline: float) -> Counter:
        tally: Counter = Counter()
        began, mark = self.clock(), restarts.read(self.client, uid, self.stage)
        if mark is None:
            return tally
        if not mark.cancelled:
            restarts.move(self.client, mark, self.stage, None)
            return tally
        cursor, due_at, since = None, None, mark.trying_since
        try:
            # Asked first as well: under a hold the sound files carry one too, and no unit gets as far as its write.
            if restarts.legal_hold(self.client, uid):
                raise LegalHold
            cursor = self._walk(mark, deadline, tally)
        except LegalHold:
            tally['legal_hold'] += 1
            cursor, due_at, since = mark.after, began + HOLD_SECONDS, None
        except DeletedAgain:
            tally['deleted_again'] += 1
            return tally  # The next pass takes the mark away, unless that deletion is taken back first.
        settled_at = mark.restored_at + SETTLE_SECONDS
        # A unit before the cursor may need another look: the list is walked once more from its start.
        again = mark.again or bool(tally['later'] or tally['other_engine']) or began < settled_at
        if tally['other_engine']:
            since = None
        if due_at is not None or cursor is not None:
            restarts.move(self.client, mark, self.stage, due_at or began, after=cursor, again=again, since=since)
            return tally
        # The day begins once every unit was looked at. A hold, another engine or a long list does not use it up.
        since = since or began
        if again and began < since + GIVE_UP_SECONDS:
            due_at = began + (HOLD_SECONDS if tally['other_engine'] else RETRY_SECONDS)
            restarts.move(self.client, mark, self.stage, settled_at if began < settled_at else due_at, since=since)
            return tally
        if tally['later']:
            logger.error('event=deletion_restart outcome=gave_up units=%d', tally['later'])
        restarts.move(self.client, mark, self.stage, None)
        return tally

    def put_off(self, uid: str) -> None:
        """A pass that failed as a whole comes again later, so it does not stand before the other accounts."""
        mark = restarts.read(self.client, uid, self.stage)
        if mark is not None:
            due_at, since = self.clock() + RETRY_SECONDS, mark.trying_since
            restarts.move(self.client, mark, self.stage, due_at, after=mark.after, again=mark.again, since=since)

    def _walk(self, mark: restarts.Mark, deadline: float, tally: Counter) -> tuple[str, float, str] | None:
        """Every stopped unit after the cursor. Returns where the time ran out, or None at the end."""
        key = owner_key(mark.uid)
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
        """Restart one unit, or say why not. None: the deletion did not stop it."""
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

    def _stopped(self, mark: restarts.Mark, job: dict, tx: Any = None) -> bool:
        """Whether the taken-back deletion is what stopped this unit."""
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
        if _undated(job):
            return 'undated'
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
                    and not _undated(other)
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
            intent = job.get('provider_intent') or {}
            # A call that was under way is settled by its own token first, so it is never paid twice.
            under_way = bool(intent.get('token')) and intent.get('settled_at') is None
            job.update(state='provider_running' if under_way else PENDING, merge_pending=True)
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
