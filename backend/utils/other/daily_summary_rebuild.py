"""Rebuild or erase the day summaries that name a conversation their owner deleted.

``database.daily_summary_rebuild_jobs`` says when a run starts. A run asks the model for each affected summary
again, from the conversations that still live, and replaces the text in place: same id, date, creation time and
sharing. When nothing of the day is left, the person has no right to generated summaries, the daily limit is
spent or every try failed, it erases the summary. A read hides the summary until then, as it always did.

A legal hold is checked in the step that writes, under ``legal_holds.background_erase_gate``: while a write is
possible no hold can be placed, and with a hold, or without an answer about one, nothing is written and the run
comes back later. Nothing is announced: no push, webhook, task or memory.

Contract: docs/listen_pusher_pipeline/changes/2026-12-25-day-summary-after-deletion.md.
"""

import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import database.conversations as conversations_db
import database.notifications as notification_db
from database import daily_summary_rebuild_jobs as jobs
from database import legal_holds, redis_db, rpc_deadline
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.conversation_batch_purge_jobs import HOLD_RECHECK_SECONDS
from database.conversation_markers import deleted_ids
from database.conversation_sources import summary_conversation_ids, visible_records
from models.daily_summary import DailySummaryResponse
from models.daily_summary_payload import DailySummaryPayload
from utils import funded_processing
from utils.conversations.factory import deserialize_conversations
from utils.conversations.relevance_content import exclude_from_derived
from utils.generated_compute import generated_compute_allowed
from utils.llm.background_flex import daily_recap_flex
from utils.llm.external_integrations import generate_comprehensive_daily_summary
from utils.memory.learned_today import memories_learned_payload
from utils.observability.daily_summary_rebuild_reasons import DailySummaryRebuildOutcome as Outcome
from utils.other import daily_summary_budget, recap_window
from utils.other.daily_summary_metrics import count_rebuild
from utils.other.notifications import (
    DAILY_SUMMARY_MAX_HISTORY_CHARS,
    conversation_has_summary_content,
    local_day_bounds_utc,
)

logger = logging.getLogger(__name__)

# When the try after this one may start. Without a next one the summary is erased, about 7 hours after the first.
RETRY_AFTER = (timedelta(minutes=10), timedelta(hours=1), timedelta(hours=6), timedelta(0))
MAX_TRIES = len(RETRY_AFTER)
# Summaries of one person that may be rebuilt in a day. The rest are erased.
MAX_REBUILDS_PER_DAY = 10
# No summary starts later in a run. The next run continues, because a finished one no longer names a removed id.
RUN_SECONDS = 240.0
HOLD_RECHECK = timedelta(seconds=HOLD_RECHECK_SECONDS)
UNREADABLE_RETRY = timedelta(minutes=10)
BUSY_RETRY = timedelta(minutes=1)
# A delete of the same person can hold the gate for a moment. Waiting here is cheaper than a second model call.
GATE_PAUSES = (2.0, 4.0, 8.0)
_BUSY = (legal_holds.DestructiveOperationInProgress, legal_holds.DestructiveGateTakeover)
_UNTOUCHABLE = (legal_holds.LegalHoldActive, legal_holds.LegalHoldAuthorityUnavailable, *_BUSY)
# What the stored summary keeps. No other field of it is copied, so none can carry old text over.
_KEPT = ('id', 'date', 'created_at', 'visibility', 'notification_delivery_completed', 'status', 'generated_at')


class RebuildFailed(Exception):
    """A try that ended without a usable summary. The message never holds an id or text."""


def run(job: str, generation: int) -> str:
    """Run one dispatched row for all of its owner's rows. Raises only errors without ids or text."""
    if not jobs.enabled():
        return 'switched_off'  # the row waits
    try:
        outcome, owner = jobs.claim(job, generation)
        if owner is None:
            return outcome
        if outcome == 'busy':
            owner.finish(BUSY_RETRY)
            return outcome
        return _run(owner)
    except Exception as error:  # noqa: BLE001 - a Firestore error names the document path
        raise RebuildFailed(type(error).__name__) from None


def _run(owner: jobs.OwnerRun) -> str:
    try:
        wait = _settle_all(owner)
    except legal_holds.LegalHoldActive:
        count_rebuild(Outcome.HELD)
        outcome, wait = 'held', HOLD_RECHECK
    except legal_holds.LegalHoldAuthorityUnavailable:
        count_rebuild(Outcome.UNREADABLE)
        outcome, wait = 'unreadable', UNREADABLE_RETRY
    except _BUSY:
        outcome, wait = 'busy', BUSY_RETRY
    except jobs.RunSuperseded:
        return 'superseded'
    except Exception as error:  # noqa: BLE001 - reading what is owed failed; nothing was decided
        logger.warning('daily summary rebuild unreadable exception_type=%s', type(error).__name__)
        count_rebuild(Outcome.UNREADABLE)
        outcome, wait = 'unreadable', UNREADABLE_RETRY
    else:
        outcome = 'done' if wait is None else 'again'
    owner.finish(wait)
    if outcome == 'done' and len(owner.members) > 1:
        count_rebuild(Outcome.DEBOUNCED, len(owner.members) - 1)
    return outcome


def _settle_all(owner: jobs.OwnerRun) -> timedelta | None:
    """Settle every summary that names a removed conversation. Returns when to come back, if anything is left."""
    if account_deletion_blocks_user_work(owner.uid):
        return HOLD_RECHECK  # the wipe erases the summaries and the tombstones, or the person comes back
    legal_holds.assert_account_deletion_permitted(owner.uid)
    removed = _removed(owner)
    if not removed:
        return None
    summaries = owner.summaries()
    for summary in summaries:
        if not removed.isdisjoint(summary.get('carry_conversation_ids') or ()):
            _under_gate(owner.uid, lambda: owner.drop_carried(summary['id'], removed))
            count_rebuild(Outcome.CARRY_DROPPED)
    affected = [summary for summary in summaries if jobs.names(summary, removed)]
    if not affected:
        count_rebuild(Outcome.NO_SUMMARY)
    started = time.monotonic()
    waits = []
    for summary in affected:
        if time.monotonic() - started > RUN_SECONDS:
            waits.append(timedelta(0))
            break
        waits.append(_settle(owner, summary['id'], removed, _replaced(owner, summary, summaries, removed)))
    return min((wait for wait in waits if wait is not None), default=None)


def _removed(owner: jobs.OwnerRun) -> set[str]:
    deleted, merged = owner.removed_ids()
    # A source that sync merged has no life of its own. One that has again is not what the owner deleted.
    living = (
        conversations_db.get_conversations_by_id(owner.uid, sorted(merged), include_discarded=True) if merged else ()
    )
    return deleted | (merged - {str(row['id']) for row in living})


def _replaced(owner: jobs.OwnerRun, summary: dict, summaries: list[dict], removed: set[str]) -> bool:
    """Whether the person already has another summary of that date, made after the deletion hid this one."""
    newer = [
        other
        for other in summaries
        if other['id'] != summary['id']
        and other.get('date') == summary.get('date')
        and other.get('status') in (None, 'generated')
        and (recap_window.parse_utc(other.get('created_at')) or owner.armed_at()) > owner.armed_at()
        and not jobs.names(other, removed)
    ]
    return bool(newer and visible_records(owner.uid, newer, client=owner.client, summaries=True))


def _settle(owner: jobs.OwnerRun, summary_id: str, removed: set[str], replaced: bool) -> timedelta | None:
    """Rebuild or erase one summary. Returns when to try again, or None once its old text is gone."""
    if replaced:
        return _erase(owner, summary_id, removed, Outcome.ERASED_REPLACED)
    entry = owner.tries.get(summary_id) or {'count': 0, 'after': None}
    wait = entry['after'] - datetime.now(timezone.utc) if entry['after'] else timedelta(0)
    if wait > timedelta(0):
        return wait
    if entry['count'] >= MAX_TRIES:
        return _erase(owner, summary_id, removed, Outcome.ERASED_FAILED)
    count = owner.start_try(summary_id, RETRY_AFTER[entry['count']])
    try:
        verdict, build = _rebuild(owner, summary_id, removed, first_try=count == 1)
        if build is None:
            return _erase(owner, summary_id, removed, verdict)
        settled = _under_gate(owner.uid, lambda: owner.settle(summary_id, removed, build))
    except _UNTOUCHABLE:
        owner.give_back_try(summary_id)
        raise
    except jobs.RunSuperseded:
        raise
    except Exception as error:  # noqa: BLE001 - whatever failed, the old text must not stay for it
        logger.warning('daily summary rebuild failed try=%d exception_type=%s', count, type(error).__name__)
        if count >= MAX_TRIES:
            return _erase(owner, summary_id, removed, Outcome.ERASED_FAILED)
        count_rebuild(Outcome.RETRY)
        return RETRY_AFTER[count - 1]
    if settled == 'stale':
        # Another deletion arrived during the model call. Its own row is due in the same time.
        owner.give_back_try(summary_id)
        return jobs.DEBOUNCE
    if settled == 'rebuilt':
        count_rebuild(Outcome.REBUILT)
    owner.tries.pop(summary_id, None)
    return None


def _erase(owner: jobs.OwnerRun, summary_id: str, removed: set[str], outcome: Outcome) -> None:
    if _under_gate(owner.uid, lambda: owner.settle(summary_id, removed)) == 'erased':
        count_rebuild(outcome)
        try:
            redis_db.remove_daily_summary_to_uid(summary_id)
        except Exception as error:  # noqa: BLE001 - a share link without its summary answers 404 anyway
            logger.warning('daily summary share link left behind exception_type=%s', type(error).__name__)
    owner.tries.pop(summary_id, None)


def _under_gate(uid: str, write: Callable[[], Any]) -> Any:
    """Run one write while no legal hold can be placed. Raises ``_UNTOUCHABLE`` before writing when it may not."""
    for pause in (*GATE_PAUSES, None):
        permitted = False
        try:
            with legal_holds.background_erase_gate(uid):
                legal_holds.assert_background_erase_permitted(uid)
                permitted = True
                deadline = rpc_deadline.now() + 2 * legal_holds.ERASE_RPC_SECONDS
                with legal_holds.background_erase_request(uid), rpc_deadline.rpc_deadline(deadline):
                    return write()
        except _BUSY:
            if pause is None:
                raise
            time.sleep(pause)
        except (legal_holds.LegalHoldActive, legal_holds.LegalHoldAuthorityUnavailable):
            raise
        except Exception as error:
            if permitted:
                raise
            raise legal_holds.LegalHoldAuthorityUnavailable(type(error).__name__) from None
    raise AssertionError('unreachable')


def _rebuild(
    owner: jobs.OwnerRun, summary_id: str, removed: set[str], *, first_try: bool
) -> tuple[Outcome, Callable[[dict[str, Any]], dict[str, Any]] | None]:
    """``(REBUILT, build)``, where ``build`` turns the stored row into its replacement, or why to erase."""
    uid = owner.uid
    summary = owner.summary(summary_id)
    if summary is None:
        return Outcome.ERASED_NOTHING_LEFT, None  # deleted meanwhile; the write finds nothing to do
    start, end, conversations = _living_inputs(uid, summary, removed)
    if not conversations:
        return Outcome.ERASED_NOTHING_LEFT, None
    if not _entitled(uid):
        return Outcome.ERASED_NO_ENTITLEMENT, None
    if first_try:
        allowed, _, _ = redis_db.check_rate_limit(uid, 'daily_summary_rebuild', MAX_REBUILDS_PER_DAY, 24 * 60 * 60)
        if not allowed:
            return Outcome.ERASED_OVER_LIMIT, None
    learned = memories_learned_payload(uid, conversations, start, end)
    with daily_recap_flex():
        fresh = generate_comprehensive_daily_summary(
            uid, conversations, str(summary['date']), start, end, memories_learned=learned
        )
    fresh = _without_deleted_tasks(owner, fresh)
    _require_usable(fresh)
    regenerated_at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()  # the format regenerate stores

    def build(current: dict[str, Any]) -> dict[str, Any]:
        kept = {key: current[key] for key in _KEPT if key in current}
        window = recap_window.stored_fields(current)
        if 'carry_conversation_ids' in window:
            window['carry_conversation_ids'] = [c for c in window['carry_conversation_ids'] or () if c not in removed]
        return {**fresh, 'regenerated_at': regenerated_at, **window, **kept, 'id': summary_id}

    return Outcome.REBUILT, build


def _living_inputs(uid: str, summary: dict, removed: set[str]) -> tuple[datetime, datetime, list[Any]]:
    """The conversations a regenerate of this summary would read, without the removed ones."""
    day = date.fromisoformat(str(summary['date']))
    start, end = recap_window.stored_range(summary) or local_day_bounds_utc(
        day, notification_db.get_user_time_zone(uid)
    )
    rows = recap_window.recorded_rows(uid, summary)
    if rows is None:
        rows = recap_window.read_started_between(uid, start, end)
    rows = [row for row in rows if recap_window.may_read(row) and row['id'] not in removed and not row.get('deleted')]
    conversations = [
        conversation
        for conversation in deserialize_conversations(rows)
        if not exclude_from_derived(uid, conversation, consumer='daily_summary')
    ]
    if not any(c.transcript_segments for c in conversations if not c.discarded):
        return start, end, []
    bounded = daily_summary_budget.select_conversations_within_budget(conversations, DAILY_SUMMARY_MAX_HISTORY_CHARS)
    kept = bounded.conversations
    if not any(conversation_has_summary_content(c) for c in kept if not c.discarded):
        return start, end, []
    return start, end, kept


def _entitled(uid: str) -> bool:
    """The daily job's own admission. An allowance that could not be read is a failed try, not a refusal."""
    if generated_compute_allowed(uid, 'daily_summary'):
        return True
    allowance = funded_processing.allowance(uid)
    if allowance.managed or allowance.reason == 'allowance_unavailable':
        raise RebuildFailed('allowance_unavailable')
    return False


def _without_deleted_tasks(owner: jobs.OwnerRun, fresh: dict[str, Any]) -> dict[str, Any]:
    """The generator lists every task made that day. A delete that kept its tasks leaves some of a deleted source."""
    tasks = fresh.get('action_items') or []
    sources = {task.get('source_conversation_id') for task in tasks} - {None, ''}
    gone = deleted_ids(owner.uid, sources, client=owner.client)
    kept = [task for task in tasks if task.get('source_conversation_id') not in gone]
    if len(kept) == len(tasks):
        return fresh
    stats = {**(fresh.get('stats') or {}), 'action_items_count': len(kept), 'action_items_created': len(kept)}
    return {**fresh, 'action_items': kept, 'stats': stats}


def _require_usable(fresh: dict[str, Any]) -> None:
    """Refuse an empty answer and the generator's stand-in for a reply it could not read."""
    sections = ('highlights', 'unresolved_questions', 'decisions_made', 'knowledge_nuggets')
    stand_in = fresh.get('headline') == DailySummaryPayload().headline and not any(fresh.get(key) for key in sections)
    if not summary_conversation_ids(fresh) or not fresh.get('overview') or stand_in:
        raise RebuildFailed('no_usable_summary')
    json.dumps(DailySummaryResponse.model_validate(fresh).model_dump(mode='json'), allow_nan=False)
