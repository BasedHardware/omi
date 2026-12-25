"""Keep tasks Omi created in Todoist and Google Tasks in step with the app they live in.

The outside app is the winner. For each of title, due date and done, a pass compares both sides with
what they held when they last agreed: changed outside, or on both sides, Omi takes the outside
value; changed only in Omi, it is written outside once. The new agreement is stored only after the
write is confirmed, so a failure is tried again and a settled change is never sent back.

A webhook, an edit in Omi or the schedule only makes a connection due. The pass itself reads the
current state, so duplicate, late or reordered signals cannot apply anything twice.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo

import httpx

import database.action_items as action_items_db
import database.notifications as notifications_db
import database.task_app_sync as sync_db
from config.task_app_sync import task_app_sync_enabled
from database.vector_db import delete_action_item_vector, upsert_action_item_vector
from utils.async_tasks import gather_safe
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.notifications import sync_action_item_reminder
from utils.observability.delivery import record_task_app_failure
from utils.observability.reasons import TaskAppFailureReason
from utils.task_app_compare import FIELDS, decide, link_state, local_date, omi_values, taken_fields
from utils.task_app_feeds import TASK_APPS, AppTask, Change, Row, TaskApp, TaskAppCallFailed
from utils.task_intelligence.candidate_service import provider_dispatch_blocked_by_account_deletion

logger = logging.getLogger(__name__)

MAX_CONNECTIONS = 500
CONCURRENCY = 10
BUDGET_SECONDS = 240.0
# Below the ten-minute lease, so two passes never write for one connection.
CONNECTION_SECONDS = 200.0

ACTIVE_EVERY = timedelta(hours=1)
QUIET_EVERY = timedelta(hours=6)
ACTIVE_FOR = timedelta(days=7)
_RETRY_FIRST = timedelta(minutes=10)
_RETRY_MOST = timedelta(hours=24)
_OVERLAP = timedelta(minutes=1)


# --- One connection --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Sent:
    """What both sides hold once the app confirms a write."""

    row: Row
    app: dict[str, Any]
    omi: dict[str, Any]


class _Pass:
    def __init__(self, uid: str, app: TaskApp, pending_deletes: list[Row]):
        self.uid = uid
        self.app = app
        self.pending_deletes = pending_deletes
        self.deletes_done: list[Row] = []
        self.sending: dict[Change, _Sent] = {}
        self.changed = False

    async def _db(self, function: Any, *args: Any, **kwargs: Any) -> Any:
        return await run_blocking(db_executor, function, *args, **kwargs)

    async def run(self, since: Optional[datetime]) -> None:
        linked: list[list[Row]] = []

        async def load_linked() -> list[Row]:
            if not linked:
                linked.append(await self._db(sync_db.linked_tasks, self.uid, self.app.key))
            return linked[0]

        # The whole feed is read before anything is compared.
        tasks = {task.id: task for task in await self.app.read(load_linked)}
        if self.app.full or since is None:
            rows = await load_linked()
        else:
            rows = await self._db(sync_db.linked_tasks_by_external_id, self.uid, self.app.key, sorted(tasks))
            rows = rows + await self._db(sync_db.linked_tasks_changed_since, self.uid, self.app.key, since)
        rows = list({row['id']: row for row in rows}.values())
        await self._follow_moves(rows, tasks)
        for row in rows:
            task = tasks.get(row['external_task_id'])
            state = task.state() if task is not None else row.get('external_app_state')
            if not state:
                if self.app.full:
                    # Not shown by the app: finished long ago, out of reach or deleted before Omi looked.
                    record_task_app_failure(self.app.key, TaskAppFailureReason.NOT_FOUND)
                continue
            await self._settle(row, state, list_id=task.list_id if task is not None else None)
        changes = list(self.sending) + self._deletions(tasks)
        if changes:
            self.changed = True
            await self.app.write(changes, self._written)

    async def _follow_moves(self, rows: list[Row], tasks: dict[str, AppTask]) -> None:
        """Some apps report a move to another list as a deletion here and a new task there."""
        for row in rows:
            task = tasks.get(row['external_task_id'])
            if task is None or not task.deleted:
                continue
            title = (row.get('external_app_state') or {}).get('title') or row.get('description') or ''
            moved = await self.app.find_moved(task, title)
            if moved is None:
                continue
            owners = await self._db(sync_db.linked_tasks_by_external_id, self.uid, self.app.key, [moved.id])
            if any(owner['id'] != row['id'] for owner in owners):
                continue
            link = {'external_task_id': moved.id, 'external_list_id': moved.list_id}
            await self._db(sync_db.record_link_state, self.uid, row['id'], link)
            row.update(link)
            tasks[moved.id] = moved

    async def _settle(self, row: Row, state: dict[str, Any], *, list_id: Optional[str]) -> None:
        before, agreed = row.get('external_app_state'), row.get('external_omi_state') or {}
        links = {} if list_id is None or list_id == row.get('external_list_id') else {'external_list_id': list_id}
        if row.get('is_locked'):
            # A locked task is not changed; the outside values wait for the unlock.
            waiting = set(agreed.get('take', ()))
            if not state.get('deleted'):
                waiting |= decide(row, state, self.app.zone).take
            if state != before:
                await self._remember(row, {**links, **link_state(state, {**agreed, 'take': sorted(waiting)})})
            return
        if state.get('deleted'):
            await self._delete_in_omi(row)
            return
        decision = decide(row, state, self.app.zone)
        omi = omi_values(row)
        settled = {name: omi[name] for name in FIELDS if name not in decision.send}
        # A field still to be sent keeps its old agreement until the app confirms it.
        settled.update({name: agreed[name] for name in decision.send if name in agreed})
        if decision.take:
            update = taken_fields(row, state, decision.take, self.app.zone)
            taken = omi_values({**row, 'due': None, **update} if 'due_at' in update else {**row, **update})
            settled.update({name: taken[name] for name in decision.take})
            self.changed = True
            if not await self._db(
                action_items_db.update_action_item,
                self.uid,
                row['id'],
                {**update, **links, **link_state(state, settled)},
            ):
                return
            row = {**row, **update}
            await self._after_update(row, update)
        elif links or state != before or settled != agreed:
            await self._remember(row, {**links, **link_state(state, settled)})
        if decision.send:
            sent = {name: omi[name] for name in decision.send}
            outside = dict(sent)
            if outside.get('due') and len(state.get('due') or '') <= 10:
                # The app holds a plain date, so it gets one.
                outside['due'] = local_date(outside['due'], self.app.zone)
            change = Change(
                external_id=row['external_task_id'],
                list_id=list_id or row.get('external_list_id'),
                fields=outside,
                ticked_at=str(row.get('completed_at') or ''),
            )
            self.sending[change] = _Sent(row, {**state, **outside}, {**settled, **sent})

    async def _written(self, change: Change, refused: Optional[TaskAppFailureReason]) -> None:
        if change.delete:
            if refused not in (None, TaskAppFailureReason.NOT_FOUND):
                record_task_app_failure(self.app.key, refused)
            self.deletes_done.extend(entry for entry in self.pending_deletes if entry['id'] == change.external_id)
            return
        if refused is not None:
            # Omi keeps what the person typed; the next edit is tried again.
            record_task_app_failure(self.app.key, refused)
            return
        sent = self.sending[change]
        # The feed will report this write back; it then matches and is not taken for a change.
        await self._remember(sent.row, link_state(sent.app, sent.omi))

    async def _remember(self, row: Row, state: Mapping[str, Any]) -> None:
        await self._db(sync_db.record_link_state, self.uid, row['id'], state)

    async def _delete_in_omi(self, row: Row) -> None:
        self.changed = True
        if not await self._db(action_items_db.delete_action_item, self.uid, row['id'], delete_outside=False):
            return
        await self._effect(delete_action_item_vector, self.uid, row['id'])
        await self._remind({**row, 'completed': True, 'due_at': None})

    async def _after_update(self, row: Row, update: Mapping[str, Any]) -> None:
        if 'description' in update:
            await self._effect(upsert_action_item_vector, self.uid, row['id'], update['description'])
        await self._remind(row)

    async def _remind(self, row: Row) -> None:
        """Set or cancel the phone's reminder; a finished or deleted task has none."""
        await self._effect(
            sync_action_item_reminder,
            user_id=self.uid,
            action_item_id=row['id'],
            description=row.get('description', ''),
            completed=bool(row.get('completed')),
            due_at=row.get('due_at'),
            status='completed' if row.get('completed') else 'active',
        )

    async def _effect(self, function: Any, *args: Any, **kwargs: Any) -> None:
        # The task itself is already saved; search and reminders must not undo that or stop the pass.
        try:
            await run_blocking(postprocess_executor, function, *args, **kwargs)
        except Exception as error:
            logger.warning('event=task_app_sync stage=effect error_type=%s', type(error).__name__)

    def _deletions(self, tasks: Mapping[str, AppTask]) -> list[Change]:
        """Tasks the person deleted in Omi, unless the outside copy is gone or was changed since."""
        changes = {}
        for entry in self.pending_deletes:
            task = tasks.get(entry['id'])
            if task is not None and (task.deleted or (entry.get('seen') and task.state() != entry['seen'])):
                self.deletes_done.append(entry)
                continue
            list_id = (task.list_id if task is not None else None) or entry.get('list_id')
            changes[entry['id']] = Change(external_id=entry['id'], list_id=list_id, delete=True)
        return list(changes.values())


async def _sync_connection(uid: str, app_key: str) -> str:
    now = datetime.now(timezone.utc)
    if await run_blocking(db_executor, provider_dispatch_blocked_by_account_deletion, uid):
        return 'blocked'
    claimed = await run_blocking(db_executor, sync_db.claim, uid, app_key, now)
    if claimed is None:
        return 'not_due'
    fields: dict[str, Any] = {}
    deletes_done: list[Row] = []
    outcome, next_at = 'failed', now + _RETRY_FIRST
    try:
        if not claimed.get('connected'):
            # Nothing is asked of the app until the person signs in again.
            outcome, next_at = 'signed_out', now + QUIET_EVERY
        else:
            zone = ZoneInfo(await run_blocking(db_executor, notifications_db.resolve_user_timezone, uid))
            async with httpx.AsyncClient(timeout=15.0) as client:
                app = TASK_APPS[app_key](uid, claimed, client=client, zone=zone, now=now)
                current = _Pass(uid, app, list(claimed.get('pull_deletes') or []))
                deletes_done = current.deletes_done
                since = claimed.get('pull_since')
                await asyncio.wait_for(current.run(since - _OVERLAP if since else None), timeout=CONNECTION_SECONDS)
            active_at = now if current.changed or app.full else claimed.get('pull_active_at')
            recent = active_at is not None and now - active_at < ACTIVE_FOR
            outcome, next_at = 'synced', now + (ACTIVE_EVERY if recent else QUIET_EVERY)
            fields = {
                **app.connection_fields,
                'pull': app.position,
                'pull_since': now,
                'pull_active_at': active_at,
                'pull_failures': 0,
            }
    except TaskAppCallFailed as error:
        failures, wait = _backoff(claimed, error.retry_after)
        fields, next_at = {'pull_failures': failures}, now + wait
        record_task_app_failure(app_key, error.reason)
    except Exception as error:
        failures, wait = _backoff(claimed, 0.0)
        fields, next_at = {'pull_failures': failures}, now + wait
        record_task_app_failure(app_key, TaskAppFailureReason.INTERNAL)
        logger.error('event=task_app_sync stage=pass app=%s error_type=%s', app_key, type(error).__name__)
    await run_blocking(
        db_executor,
        sync_db.finish,
        uid,
        app_key,
        claimed,
        next_at=next_at,
        fields=fields,
        deletes_done=deletes_done,
    )
    return outcome


def _backoff(claimed: Mapping[str, Any], retry_after: float) -> tuple[int, timedelta]:
    failures = int(claimed.get('pull_failures') or 0) + 1
    wait = min(_RETRY_MOST, _RETRY_FIRST * 2 ** min(failures - 1, 10))
    return failures, max(wait, min(_RETRY_MOST, timedelta(seconds=retry_after)))


async def sync_due_connections() -> dict[str, int]:
    """One scheduled run over the connections that are due, oldest first."""
    counts: dict[str, int] = {}
    if not task_app_sync_enabled():
        return counts
    started = time.monotonic()
    due = await run_blocking(db_executor, sync_db.list_due, datetime.now(timezone.utc), limit=MAX_CONNECTIONS)

    async def one(uid: str, app_key: str) -> None:
        # Started late, a pass could outlive the request; it stays due for the next run.
        outcome = 'postponed'
        if time.monotonic() - started < BUDGET_SECONDS:
            outcome = await _sync_connection(uid, app_key)
        counts[outcome] = counts.get(outcome, 0) + 1

    await gather_safe(*(one(uid, app_key) for uid, app_key in due), label='task_app_sync', max_concurrency=CONCURRENCY)
    return counts


# --- Signals ---------------------------------------------------------------------------------


def note_todoist_event(event: Mapping[str, Any]) -> int:
    """A Todoist webhook: make the connection due when the event is about a task Omi created."""
    data = event.get('event_data')
    user_id = event.get('user_id')
    if not task_app_sync_enabled() or not str(event.get('event_name')).startswith('item:'):
        return 0
    if not user_id or not isinstance(data, dict) or not data.get('id'):
        return 0
    noted = 0
    for uid in sync_db.find_people('todoist', str(user_id)):
        if sync_db.linked_tasks_by_external_id(uid, 'todoist', [str(data['id'])]):
            noted += sync_db.request_pull(uid, 'todoist')
    return noted
