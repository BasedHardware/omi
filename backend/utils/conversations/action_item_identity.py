"""Keep a conversation's task identity across the reprocess replace.

``process_conversation._write_action_items`` replaces every task a conversation wrote
before with the new extraction. It used to recreate all of them under fresh ids, which
dropped the ``exported`` marker that task-app delivery keys on, so every reprocess
(smart-merge survivor refresh, user reprocess, sync update, server recovery) offered
unchanged tasks to the user's Todoist/Asana/ClickUp/Google Tasks again.

Apple Reminders is deliberately NOT covered: a reprocess still gives an Apple-linked or pending
task a fresh id and pushes a second reminder, as before. Its client sync is
last-writer-wins on Omi ``updated_at`` vs the reminder's ``lastModifiedDate``
(``app/lib/services/integrations/apple_reminders_sync_service.dart:163-191``); the
replaced row has no ``updated_at`` edit history, so keeping the link would let the
extraction overwrite a title/due edit the user made in Reminders. A duplicate keeps
that edited copy; a kept link could silently lose it.

Identity rule. A new item is the same task as a prior row only when both belong to the
same conversation, the prior row is not Apple-linked, and their ``identity_key`` values
are equal and non-empty. The key is
an exact canonical form of the description: Unicode width/typography normalized,
ordinary text case-folded, zero-width space/BOM removed, sentence punctuation and
whitespace collapsed. Internal punctuation,
numeric signs and Unicode joiners are retained because they can change meaning. Numeric
compatibility symbols (e.g. exponents) and case in code-bearing descriptions are retained.
Nothing fuzzy: no embeddings, no similarity threshold, no cross-conversation lookup. Equal keys
pair one-to-one, so two identical tasks in one conversation keep two ids; a prior row
with the same due instant is preferred, then an exported row, then the oldest. A kept
row lends the new row its document id, its export marker (``CARRIED_FIELDS``) and what
the user did to it (``_user_state``); every other field is the new extraction. An
Apple-linked row that pairs the same way lends only what the user did, never its id. A
reworded task does not match and is delivered as new. A prior row nothing matches is
deleted, as before, and its copy in the task app is left alone, as before.

Ordering. When prior rows exist, delivery is queued only after the task vectors are
written, so an attempt that fails there queues nothing for its retry to repeat.
This is best-effort export: overlapping deliveries and an unconfirmed provider create
still need provider-side idempotency. First processing keeps today's order and arguments.

An unexpected planner exception falls back to the kill-switch plan (fresh ids, every
row delivered, today's order), so the planner can never cost a conversation its tasks.

"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from config.action_item_identity_key import identity_key
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.metrics import OMI_ACTION_ITEM_IDENTITY_TOTAL
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# The cloud export marker written by task delivery (utils/task_sync.py). Never carried from
# an Apple-linked row (_apple_linked).
CARRIED_FIELDS = ('exported', 'export_platform', 'export_date')

REUSED = 'reused_identity'
NEW = 'new'
SKIPPED_EXPORTED = 'skipped_already_exported'
DISABLED = 'disabled'
OUTCOMES = (REUSED, NEW, SKIPPED_EXPORTED, DISABLED)


def _instant(value: object) -> Optional[int]:
    """UTC microseconds for a datetime or ISO string; naive values are UTC, as on write."""
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    try:
        return round(value.timestamp() * 1_000_000)
    except (OverflowError, OSError, ValueError):
        return None


def _preference(row: Mapping[str, Any]) -> tuple[bool, bool, int, str]:
    created = _instant(row.get('created_at'))
    return (not row.get('exported'), created is None, created or 0, str(row.get('id')))


@dataclass(frozen=True)
class ReplacementPlan:
    """What the replace writes, under which ids, and which rows it delivers."""

    items: List[Dict[str, Any]]
    document_ids: Optional[List[Optional[str]]]
    outcomes: List[str]
    # Kept prior id -> whether that prior row had a client reminder armed.
    kept_reminders: Dict[str, bool]
    deliver_after_persist: bool

    @property
    def reused_ids(self) -> frozenset[str]:
        return frozenset(self.kept_reminders)

    def create_kwargs(self) -> Dict[str, Any]:
        return {} if self.document_ids is None else {'document_ids': self.document_ids}

    def deliverable(self, created_items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Created rows minus those the user's task app already holds and, on a replace, those already finished."""
        return [
            item
            for item, outcome in zip(created_items, self.outcomes)
            if outcome != SKIPPED_EXPORTED
            and not (self.deliver_after_persist and (item.get('status') or 'active') != 'active')
        ]

    def reconcile_kept_reminder(
        self, uid: str, task_id: str, action_item: Mapping[str, Any], reconcile: Callable[..., Any]
    ) -> bool:
        """Reschedule a kept id's reminder with one update message; True when ``task_id`` was kept.

        A kept id must not get the replaced-row cancel followed by a fresh schedule: FCM
        does not order the two, and a late cancel would silence the kept reminder. The
        update message cancels and reschedules on the client, in order.
        """
        if task_id not in self.kept_reminders:
            return False
        if action_item.get('due_at') or self.kept_reminders[task_id]:
            try:
                reconcile(
                    user_id=uid,
                    action_item_id=task_id,
                    description=action_item.get('description', ''),
                    completed=bool(action_item.get('completed')),
                    due_at=action_item.get('due_at'),
                    status=action_item.get('status'),
                    deleted=bool(action_item.get('deleted')),
                )
            except Exception as error:
                # The rows are already written; a reminder send must never cost the extraction.
                logger.error('event=action_item_identity stage=reminder exception_type=%s', type(error).__name__)
        return True


def _eligible(row: Mapping[str, Any], conversation_id: str) -> bool:
    """A prior row the identity rule may ever lend its id: this conversation's, id-bearing, not Apple-linked."""
    row_id = row.get('id')
    return (
        isinstance(row_id, str)
        and bool(row_id)
        and row.get('conversation_id') == conversation_id
        and not _apple_linked(row)
    )


def _apple_linked(row: Mapping[str, Any]) -> bool:
    """An Apple link or pending push whose delayed callback must not link a replacement row."""
    return (
        bool(row.get('apple_reminder_id'))
        or row.get('export_platform') == 'apple_reminders'
        or bool(row.get('sync_requested'))
    )


def _user_state(row: Mapping[str, Any]) -> Dict[str, Any]:
    """The fields of a prior row that a new extraction must not undo.

    Every update stamps ``updated_at``, so a row changed after its creation keeps its open or
    finished state and its due date (an export also stamps it; that row is kept too). The
    timestamps go along, or the next replace would take the row for an untouched one.
    """
    edited = _instant(row.get('updated_at')) != _instant(row.get('created_at'))
    completed = bool(row.get('completed'))
    status = row.get('status')
    if not status or (status == 'completed') != completed:
        status = 'completed' if completed else 'active'
    if not edited and status == 'active':
        return {}
    state = {'completed': completed, 'status': status, 'completed_at': row.get('completed_at')}
    if row.get('superseded_by') is not None:
        state['superseded_by'] = row['superseded_by']
    if edited:
        state.update({name: row.get(name) for name in ('due_at', 'due_confidence')})
        state.update({name: row[name] for name in ('created_at', 'updated_at') if row.get(name) is not None})
    return state


def _unchanged(items: Sequence[Dict[str, Any]]) -> ReplacementPlan:
    """The kill-switch plan: today's replace, fresh ids, every row delivered before the vectors."""
    return ReplacementPlan(list(items), None, [DISABLED] * len(items), {}, False)


def plan_replacement(
    conversation_id: str,
    items: Sequence[Dict[str, Any]],
    prior_rows: Sequence[Mapping[str, Any]],
    trigger: object = None,
) -> ReplacementPlan:
    """Pair the new extraction with this conversation's prior rows (see module docstring).

    Runs on every task write, first processing included, so it never raises: an
    unexpected error falls back to the kill-switch plan. ``trigger`` is only logged.
    """
    try:
        return _plan(conversation_id, items, prior_rows, trigger)
    except Exception as error:
        try:
            logger.error('event=action_item_identity outcome=planner_error cause=%s', type(error).__name__)
            record_fallback(
                component='other', from_mode='identity_preserve', to_mode='recreate', reason='other', outcome='degraded'
            )
        except Exception:
            pass
        return _unchanged(items)


def _plan(
    conversation_id: str,
    items: Sequence[Dict[str, Any]],
    prior_rows: Sequence[Mapping[str, Any]],
    trigger: object = None,
) -> ReplacementPlan:
    new_items = list(items)
    pools: Dict[str, List[Mapping[str, Any]]] = {}
    apple_pools: Dict[str, List[Mapping[str, Any]]] = {}
    for row in prior_rows:
        key = identity_key(row.get('description'))
        # Apple-linked rows keep today's fresh id + second push: the Reminders sync is
        # last-writer-wins on updated_at (apple_reminders_sync_service.dart:163-191), so a
        # kept link would let this extraction overwrite the user's edit made in Reminders.
        if key and _eligible(row, conversation_id):
            pools.setdefault(key, []).append(row)
        elif key and row.get('conversation_id') == conversation_id:
            apple_pools.setdefault(key, []).append(row)
    for pool in (*pools.values(), *apple_pools.values()):
        pool.sort(key=_preference)

    keys = [identity_key(item.get('description')) for item in new_items]
    matches: List[Optional[Mapping[str, Any]]] = [None] * len(new_items)
    for same_due_only in (True, False):
        for index, (item, key) in enumerate(zip(new_items, keys)):
            if not key or matches[index] is not None:
                continue
            pool = pools.get(key, [])
            for position, row in enumerate(pool):
                if not same_due_only or _instant(row.get('due_at')) == _instant(item.get('due_at')):
                    matches[index] = pool.pop(position)
                    break

    planned: List[Dict[str, Any]] = []
    document_ids: List[Optional[str]] = []
    outcomes: List[str] = []
    kept: Dict[str, bool] = {}
    for item, key, row in zip(new_items, keys, matches):
        if row is None:
            apple_pool = apple_pools.get(key)
            planned.append({**item, **_user_state(apple_pool.pop(0))} if apple_pool else item)
            document_ids.append(None)
            outcomes.append(NEW)
            continue
        row_id = str(row['id'])
        exported = {name: row[name] for name in CARRIED_FIELDS if row.get(name) is not None}
        planned.append({**item, **_user_state(row), **exported})
        document_ids.append(row_id)
        kept[row_id] = bool(row.get('due_at')) and not row.get('completed')
        outcomes.append(SKIPPED_EXPORTED if row.get('exported') else REUSED)
    plan = ReplacementPlan(planned, document_ids if kept else None, outcomes, kept, bool(prior_rows))
    return _emit(plan, len(prior_rows), trigger)


def _emit(plan: ReplacementPlan, prior_rows: int, trigger: object) -> ReplacementPlan:
    """One bounded metric per outcome and one log line per replace; never ids or task text."""
    counts = {outcome: plan.outcomes.count(outcome) for outcome in OUTCOMES}
    for outcome, count in counts.items():
        if count:
            try:
                OMI_ACTION_ITEM_IDENTITY_TOTAL.labels(outcome=outcome).inc(count)
            except Exception:
                pass
    try:
        logger.info(
            'event=action_item_identity reused_identity=%d new=%d skipped_already_exported=%d disabled=%d '
            'prior_rows=%d deliver_after_persist=%s trigger=%s',
            counts[REUSED],
            counts[NEW],
            counts[SKIPPED_EXPORTED],
            counts[DISABLED],
            prior_rows,
            plan.deliver_after_persist,
            trigger.value if isinstance(trigger, ProcessingTrigger) else 'unknown',
        )
    except Exception:
        pass
    return plan
