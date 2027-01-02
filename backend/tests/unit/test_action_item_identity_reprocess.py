"""Reprocessing a conversation must not send its unchanged tasks to the user's task app again.

``_write_action_items`` rewrites a conversation's tasks on every reprocess (smart-merge
survivor refresh, user reprocess, sync update, server recovery). It once recreated them
under fresh ids, and the only duplicate guard is the ``exported`` marker looked up by id,
so every reprocess created the same tasks again in Todoist/Asana/Apple Reminders/...

These tests run the real writer and its real ``database`` functions on
an in-memory Firestore that evaluates the production filters and projection, and the
real ``utils.task_sync`` delivery with a fake task app. Nothing reaches a network.
"""

import asyncio
import logging
import os
from copy import deepcopy
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import pytest
from google.api_core.exceptions import NotFound
from google.cloud import firestore

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

import database.action_item_refresh as refresh_db
import database.action_items as action_items_db
import database.space_store as space_store
import database.vector_db as vector_db
from config.action_item_identity_key import identity_key
from utils import task_sync
from utils.conversations import action_item_identity, process_conversation, smart_merge
from utils.conversations.processing_trigger import PROCESSING_MODES, ProcessingTrigger

UID = 'uid-identity'
DUE = datetime(2026, 10, 9, 17, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- in-memory Firestore


class _Snapshot:
    def __init__(self, ref: '_Ref', data: Optional[Dict[str, Any]], fields: Optional[List[str]] = None):
        self.reference = ref
        self.id = ref.id
        self.exists = data is not None
        if data is not None and fields is not None:
            data = {name: data[name] for name in fields if name in data}
        self._data = dict(data) if data is not None else None
        self.create_time, self.update_time = ref._store.times.get(ref.path, (0, 0))

    def to_dict(self) -> Optional[Dict[str, Any]]:
        return dict(self._data) if self._data is not None else None


class _Ref:
    def __init__(self, store: 'TaskFirestore', path: str):
        self._store, self.path = store, path
        self.id = path.rsplit('/', 1)[-1]

    def collection(self, name: str) -> '_Query':
        return _Query(self._store, f'{self.path}/{name}')

    def get(self, field_paths=None, transaction=None) -> _Snapshot:
        self._store.events.append(('get', self.path, transaction is not None))
        return _Snapshot(self, self._store.docs.get(self.path))

    def set(self, data: Dict[str, Any]) -> None:
        self._store.events.append(('set', self.path, dict(data)))
        self._store.docs[self.path] = dict(data)
        self._store.touch(self.path, created=True)

    def update(self, patch: Dict[str, Any]) -> None:
        self._store.events.append(('update', self.path, dict(patch)))
        if self.path not in self._store.docs:
            raise NotFound(self.path)
        for key, value in patch.items():
            if value is firestore.DELETE_FIELD:
                self._store.docs[self.path].pop(key, None)
            else:
                self._store.docs[self.path][key] = value
        self._store.touch(self.path)

    def delete(self) -> None:
        self._store.events.append(('delete', self.path))
        self._store.docs.pop(self.path, None)


class _Query:
    def __init__(self, store: 'TaskFirestore', path: str, filters=(), fields=None, limit=None):
        self._store, self._path, self._filters, self._fields, self._limit = store, path, tuple(filters), fields, limit

    def _with(self, **changes) -> '_Query':
        state = {'filters': self._filters, 'fields': self._fields, 'limit': self._limit, **changes}
        return _Query(self._store, self._path, **state)

    def document(self, document_id: Optional[str] = None) -> _Ref:
        if document_id == '':
            raise ValueError('a Firestore document id must not be empty')
        return _Ref(self._store, f'{self._path}/{document_id or self._store.mint()}')

    def where(self, *, filter) -> '_Query':
        assert filter.op_string == '==', filter.op_string
        return self._with(filters=self._filters + ((filter.field_path, filter.value),))

    def select(self, fields) -> '_Query':
        return self._with(fields=list(fields))

    def limit(self, count: int) -> '_Query':
        return self._with(limit=count)

    def order_by(self, *args, **kwargs) -> '_Query':
        return self

    def stream(self, *args, **kwargs):
        self._store.events.append(('query', self._path, self._filters, self._fields, self._limit))
        prefix = f'{self._path}/'
        rows = []
        for path in sorted(self._store.docs):
            data = self._store.docs[path]
            if path.startswith(prefix) and '/' not in path[len(prefix) :]:
                if all(data.get(name) == value for name, value in self._filters):
                    rows.append(_Snapshot(_Ref(self._store, path), data, self._fields))
        return rows[: self._limit] if self._limit is not None else rows


class _Batch:
    """Batch and transaction: writes apply on commit (transactions apply immediately; no contention here)."""

    def __init__(self, immediate: bool, events: list):
        self._immediate, self._ops = immediate, []
        self._events = events

    def _apply(self, op: Callable[[], None]) -> None:
        op() if self._immediate else self._ops.append(op)

    def set(self, ref: _Ref, data: Dict[str, Any]) -> None:
        self._apply(lambda: ref.set(data))

    def update(self, ref: _Ref, patch: Dict[str, Any]) -> None:
        self._apply(lambda: ref.update(patch))

    def delete(self, ref: _Ref) -> None:
        self._apply(ref.delete)

    def commit(self) -> None:
        self._events.append(('commit', len(self._ops)))
        for op in self._ops:
            op()
        self._ops.clear()


class TaskFirestore:
    def __init__(self):
        self.docs: Dict[str, Dict[str, Any]] = {}
        self.times: Dict[str, tuple] = {}  # path -> (create_time, update_time)
        self.minted = 0
        self.events: List[tuple] = []

    def touch(self, path: str, created: bool = False) -> None:
        now = datetime.now(timezone.utc)
        self.times[path] = (now if created else self.times[path][0], now)

    def mint(self) -> str:
        self.minted += 1
        return f'auto-{self.minted:04d}'

    def collection(self, name: str) -> _Query:
        return _Query(self, name)

    def batch(self) -> _Batch:
        self.events.append(('batch',))
        return _Batch(immediate=False, events=self.events)

    def transaction(self, max_attempts: Optional[int] = None) -> _Batch:
        self.events.append(('transaction',))
        return _Batch(immediate=True, events=self.events)

    def get_all(self, refs, **kwargs):
        return [ref.get() for ref in refs]

    def tasks(self, conversation_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        prefix = f'users/{UID}/action_items/'
        return {
            path[len(prefix) :]: data
            for path, data in self.docs.items()
            if path.startswith(prefix) and (conversation_id is None or data.get('conversation_id') == conversation_id)
        }


# --------------------------------------------------------------------------- world


def _item(description, due_at=None):
    return SimpleNamespace(
        description=description, completed=False, created_at=None, updated_at=None, due_at=due_at, completed_at=None
    )


def _conversation(conversation_id, items):
    return SimpleNamespace(
        id=conversation_id, is_locked=False, source='omi', structured=SimpleNamespace(action_items=list(items))
    )


def _no_real_firestore(*args, **kwargs):
    raise AssertionError('hermetic test reached a real Firestore client')


class _NoNetworkClient:
    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class World:
    """Real writer + real task-store functions + real delivery, with every network seam faked."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.store = TaskFirestore()
        monkeypatch.setattr('database._client._firestore_client', self.store)
        self.default_app = 'todoist'
        self.deferred = False
        self.queue: List[Callable[[], None]] = []
        self.external: List[str] = []  # titles created in the user's cloud task app
        self.apple_pushes: List[List[str]] = []  # ids per Apple Reminders silent push
        self.vector_error: Optional[BaseException] = None
        self.events: List[tuple] = []  # ordered seam calls, for first-processing parity
        self.reminders: List[tuple] = []

        monkeypatch.setattr(action_items_db, 'db', self.store)
        monkeypatch.setattr(action_items_db, 'get_firestore_client', _no_real_firestore)
        monkeypatch.setattr(action_items_db.firestore, 'transactional', lambda fn: fn)
        for module in (refresh_db, space_store):
            monkeypatch.setattr(module, 'get_firestore_client', lambda: self.store)
        ids = SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=self.store.mint()))
        monkeypatch.setattr(refresh_db, 'uuid', ids)
        monkeypatch.setattr(action_items_db, 'bump_action_items_list_version', lambda uid: None)

        pc = process_conversation
        monkeypatch.setattr(
            pc.conversation_capture, 'canonical_conversation_fields', lambda *a, **k: {'source': 'conversation'}
        )
        monkeypatch.setattr(pc, 'emit_product_event', lambda **k: self.events.append(('event', k['event'])))
        monkeypatch.setattr(pc, 'delete_action_item_vectors_batch', lambda uid, ids: self.events.append(('unvec', ids)))
        monkeypatch.setattr(pc, 'upsert_action_item_vectors_batch', self._upsert_vectors)
        monkeypatch.setattr(pc, 'submit_with_context', self._submit)
        monkeypatch.setattr(pc, 'send_action_item_data_message', lambda **k: self.reminders.append(('schedule', k)))
        monkeypatch.setattr(pc, 'sync_action_item_reminder', lambda **k: self.reminders.append(('reconcile', k)))

        async def inline(executor, fn, *args, **kwargs):
            return fn(*args, **kwargs)

        async def create_task_internal(**kwargs):
            self.external.append(kwargs['title'])
            return {'success': True, 'external_task_id': f'ext-{len(self.external)}'}

        async def apple_push(user_id, action_items):
            self.apple_pushes.append([item['id'] for item in action_items])
            return True

        monkeypatch.setattr(task_sync, 'httpx', SimpleNamespace(AsyncClient=_NoNetworkClient))
        monkeypatch.setattr(task_sync, 'run_blocking', inline)
        monkeypatch.setattr('database.conversation_markers.deleted_ids', lambda *a, **k: set())
        monkeypatch.setattr(task_sync, 'create_task_internal', create_task_internal)
        monkeypatch.setattr(task_sync, 'send_apple_reminders_sync_push_async', apple_push)
        monkeypatch.setattr(task_sync.users_db, 'get_default_task_integration', lambda uid: self.default_app)
        monkeypatch.setattr(task_sync.users_db, 'get_task_integration', lambda uid, app: {'connected': True})

    def _upsert_vectors(self, uid, items):
        self.events.append(('vectors', [dict(item) for item in items]))
        if self.vector_error is not None:
            raise self.vector_error
        return len(items)

    def _submit(self, executor, fn, *args, **kwargs):
        self.events.append(('deliver_queued',))
        job = lambda: fn(*args, **kwargs)  # noqa: E731
        self.queue.append(job) if self.deferred else job()

    def drain(self) -> None:
        while self.queue:
            self.queue.pop(0)()

    def process(self, conversation_id, items) -> None:
        self.store.docs.setdefault(f'users/{UID}/conversations/{conversation_id}', {'id': conversation_id})
        self.store.times.setdefault(f'users/{UID}/conversations/{conversation_id}', (0, 0))
        process_conversation._save_action_items(UID, _conversation(conversation_id, items))

    def ids(self, conversation_id='conv-1') -> Dict[str, str]:
        return {data['description']: task_id for task_id, data in self.store.tasks(conversation_id).items()}

    def client_marks_apple_exported(self) -> None:
        """The iOS app's markExportedBatch callback, through the real backend writer."""
        updates = [
            {
                'id': task_id,
                'data': {'exported': True, 'export_platform': 'apple_reminders', 'apple_reminder_id': f'ek-{task_id}'},
            }
            for task_id, data in self.store.tasks().items()
            if data.get('sync_requested') and not data.get('exported')
        ]
        action_items_db.batch_sync_update_action_items(UID, updates)


@pytest.fixture(scope='module', autouse=True)
def _warm():
    # The CPU guard measures the call phase; pay one-time event-loop and unicode-table costs here.
    asyncio.run(asyncio.sleep(0))
    identity_key('Ｗａｒｍ ｕｐ’s')


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


BUDGET, VENUE, NOTES = 'Send the budget to Maria', 'Book the venue for Friday', 'Share the meeting notes'


# --------------------------------------------------------------------------- reprocess delivers once


def test_reprocessing_twice_creates_each_task_once_in_the_task_app(world):
    world.process('conv-1', [_item(BUDGET, DUE), _item(VENUE)])
    first_ids = world.ids()
    world.process('conv-1', [_item(BUDGET, DUE), _item(VENUE)])
    world.process('conv-1', [_item(BUDGET, DUE), _item(VENUE)])

    assert sorted(world.external) == sorted([BUDGET, VENUE])
    assert world.ids() == first_ids
    assert all(data.get('exported') is True for data in world.store.tasks('conv-1').values())


@pytest.mark.parametrize('rounds', [3, 8])
def test_n_reprocesses_with_llm_casing_and_punctuation_noise_still_deliver_once(world, rounds):
    variants = [BUDGET, BUDGET.upper() + '.', f'  {BUDGET.lower()}!  ', BUDGET.replace(' ', '  ') + '…']
    world.process('conv-1', [_item(BUDGET), _item(NOTES)])
    first_ids = sorted(world.ids().values())
    for round_number in range(rounds):
        world.process('conv-1', [_item(variants[round_number % len(variants)]), _item(NOTES)])

    assert sorted(world.external) == sorted([BUDGET, NOTES])
    assert sorted(world.ids().values()) == first_ids


@pytest.mark.parametrize('app', ['todoist', 'google_tasks', 'asana', 'clickup'])
def test_a_reprocess_keeps_the_link_to_the_task_in_the_app(world, app):
    """The export marker alone keeps the task from being sent again, so a lost link would never come back."""
    world.default_app = app
    world.process('conv-1', [_item(BUDGET)])
    [task_id] = world.store.tasks()
    # What a newer server keeps with the link, this one has to leave as it is.
    world.store.docs[f'users/{UID}/action_items/{task_id}']['external_seen'] = {'title': BUDGET, 'done': False}
    world.process('conv-1', [_item(BUDGET), _item(NOTES)])
    row = world.store.tasks()[task_id]
    assert (row['exported'], row['export_platform'], row['external_task_id']) == (True, app, 'ext-1')
    assert row['external_seen'] == {'title': BUDGET, 'done': False}


def test_already_exported_tasks_are_left_out_of_delivery_on_reprocess(world, monkeypatch):
    """The per-id guard would skip them too, but only after one read and one provider lookup each."""
    world.process('conv-1', [_item(BUDGET), _item(VENUE)])
    delivered: List[List[str]] = []
    real = process_conversation.auto_sync_action_items_batch

    async def recording(uid, items):
        delivered.append([item['description'] for item in items])
        return await real(uid, items)

    monkeypatch.setattr(process_conversation, 'auto_sync_action_items_batch', recording)
    world.process('conv-1', [_item(BUDGET), _item(VENUE), _item(NOTES)])

    assert delivered == [[NOTES]]
    assert world.external == [BUDGET, VENUE, NOTES]


def test_reworded_and_new_tasks_are_sent_and_exported_ones_stay(world):
    world.process('conv-1', [_item(BUDGET), _item(VENUE), _item(NOTES)])
    reworded_budget = 'Send the revised budget to Maria'
    world.process('conv-1', [_item(reworded_budget), _item(VENUE), _item('Order the projector')])

    # A materially different wording is a different task: it is delivered. VENUE is not.
    sent = [BUDGET, VENUE, NOTES, reworded_budget, 'Order the projector']
    assert world.external == sent
    # The task app may hold changes Omi has not seen, so a task it already has is never removed.
    assert sorted(world.ids()) == sorted(sent)


def test_without_a_task_app_the_dropped_tasks_are_deleted(world):
    world.default_app = None
    world.process('conv-1', [_item(BUDGET), _item(VENUE), _item(NOTES)])
    venue = world.ids()[VENUE]
    world.process('conv-1', [_item(VENUE), _item('Order the projector')])

    assert sorted(world.ids()) == sorted([VENUE, 'Order the projector'])
    assert world.ids()[VENUE] == venue


def test_a_reprocess_that_extracts_nothing_leaves_the_existing_tasks_alone(world):
    world.process('conv-1', [_item(BUDGET)])
    before = dict(world.store.tasks())
    world.process('conv-1', [])

    assert world.store.tasks() == before
    assert world.external == [BUDGET]


def test_a_task_in_another_conversation_never_lends_its_identity(world):
    world.process('conv-1', [_item(BUDGET)])
    world.process('conv-2', [_item(BUDGET)])
    world.process('conv-2', [_item(BUDGET)])

    # The same words in a different conversation are a separate task; each is delivered once.
    assert world.external == [BUDGET, BUDGET]
    assert world.ids('conv-1')[BUDGET] != world.ids('conv-2')[BUDGET]


# --------------------------------------------------------------------------- failure injection


def test_vector_failure_after_delivery_was_queued_then_retry_delivers_once(world):
    """Sol's proof scenario: delivery is queued, task-vector persistence fails, the job retries."""
    world.deferred = True
    world.vector_error = RuntimeError('external write fence unavailable')
    with pytest.raises(RuntimeError):
        world.process('conv-1', [_item(BUDGET), _item(VENUE)])
    assert len(world.queue) == 1  # first processing keeps today's order: queued before the vectors

    world.vector_error = None
    world.process('conv-1', [_item(BUDGET), _item(VENUE)])  # the retry, before the first delivery ran
    world.drain()

    assert sorted(world.external) == sorted([BUDGET, VENUE])


def test_reprocess_failure_before_the_vectors_queues_no_delivery_for_its_retry_to_repeat(world):
    """A new task's id is not exported yet, so a queued delivery plus the retry's would send it twice."""
    world.process('conv-1', [_item(BUDGET)])
    assert world.external == [BUDGET]

    world.deferred = True
    world.vector_error = RuntimeError('external write fence unavailable')
    with pytest.raises(RuntimeError):
        world.process('conv-1', [_item(BUDGET), _item(VENUE)])
    assert world.queue == []  # prior rows exist: delivery waits for persistence

    world.vector_error = None
    world.process('conv-1', [_item(BUDGET), _item(VENUE)])
    world.drain()

    assert world.external == [BUDGET, VENUE]


def test_real_vector_write_fence_failure_prevents_reprocess_delivery(world, monkeypatch):
    world.process('conv-1', [_item(BUDGET)])
    world.deferred = True
    monkeypatch.setattr(
        process_conversation, 'upsert_action_item_vectors_batch', vector_db.upsert_action_item_vectors_batch
    )
    monkeypatch.setattr(vector_db, 'owner_index', lambda raw, uid, **kwargs: raw)
    monkeypatch.setattr(vector_db, 'index', SimpleNamespace(upsert=lambda **kwargs: None))
    monkeypatch.setattr(vector_db, 'embeddings', SimpleNamespace(embed_documents=lambda texts: [[0.0] for _ in texts]))

    def failed_fence(*args, **kwargs):
        raise RuntimeError('synthetic external-write fence failure')

    monkeypatch.setattr(vector_db, 'external_write_fence', failed_fence)
    with pytest.raises(RuntimeError, match='synthetic external-write fence'):
        world.process('conv-1', [_item(BUDGET), _item(VENUE)])
    assert world.queue == []
    monkeypatch.setattr(vector_db, 'external_write_fence', lambda *a, **k: nullcontext())
    world.process('conv-1', [_item(BUDGET), _item(VENUE)])
    world.drain()
    assert world.external == [BUDGET, VENUE]


# --------------------------------------------------------------------------- smart merge refresh


def test_smart_merge_survivor_refresh_does_not_resend_exported_tasks(world, monkeypatch):
    world.process('survivor', [_item(BUDGET, DUE), _item(VENUE)])
    exported_ids = world.ids('survivor')
    assert sorted(world.external) == sorted([BUDGET, VENUE])

    row = {'id': 'survivor', 'smart_merge': {'role': 'survivor', 'revision': 2}}
    merged = _conversation('survivor', [_item(BUDGET, DUE), _item(VENUE), _item(NOTES)])
    merged.language = 'en'
    triggers = []

    def process_like_production(uid, language, conversation, *, trigger, persistence_observer, smart_merge_refresh):
        # process_conversation runs _save_action_items synchronously for every reprocess trigger.
        assert PROCESSING_MODES[trigger].reprocess
        triggers.append(trigger)
        process_conversation._save_action_items(uid, conversation)
        persistence_observer(True)
        return conversation

    monkeypatch.setattr(smart_merge.smart_merge_db, 'get_firestore_client', _no_real_firestore)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'claim_survivor_refresh', lambda *a, **k: 2)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'checkpoint_survivor_processing', lambda *a, **k: True)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'release_survivor_refresh', lambda *a, **k: None)
    monkeypatch.setattr(smart_merge.smart_merge_db, 'complete_survivor_refresh', lambda *a, **k: True)
    monkeypatch.setattr(smart_merge.conversations_db, 'get_conversation', lambda *a, **k: dict(row))
    monkeypatch.setattr(smart_merge, 'deserialize_conversation', lambda raw: merged)
    monkeypatch.setattr(smart_merge, 'process_conversation', process_like_production)
    monkeypatch.setattr(smart_merge, 'save_structured_vector', lambda uid, conversation: None)

    smart_merge.refresh_survivor(UID, 'survivor', owner='job-1')

    assert triggers == [ProcessingTrigger.SMART_MERGE]
    assert sorted(world.external) == sorted([BUDGET, VENUE, NOTES])  # only the new task went out
    assert {k: v for k, v in world.ids('survivor').items() if k != NOTES} == exported_ids


# --------------------------------------------------------------------------- Apple Reminders + reminders


@pytest.mark.parametrize('callback_arrived', [True, False])
def test_a_task_linked_to_apple_reminders_is_never_replaced_or_pushed_twice(world, callback_arrived):
    """Only the phone knows what the person changed in Reminders, so the row waits for its next sync."""
    world.default_app = 'apple_reminders'
    world.process('conv-1', [_item(BUDGET, DUE)])
    budget_id = world.ids()[BUDGET]
    if callback_arrived:
        world.client_marks_apple_exported()
    before = dict(world.store.tasks()[budget_id])
    world.process('conv-1', [_item(BUDGET, DUE + timedelta(days=1)), _item(VENUE)])

    assert world.store.tasks()[budget_id] == before
    assert world.apple_pushes == [[budget_id], [world.ids()[VENUE]]]
    assert not [k for kind, k in world.reminders if kind == 'reconcile']


def test_task_write_failure_still_escapes(world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('synthetic create failure')

    monkeypatch.setattr(action_items_db.FirestoreActionItems, 'create_batch', broken)
    with pytest.raises(RuntimeError, match='synthetic create failure'):
        world.process('conv-1', [_item(BUDGET)])
    assert not world.external


# --------------------------------------------------------------------------- the identity rule


@pytest.mark.parametrize(
    'left, right',
    [
        ('Send the budget', 'send the budget'),
        ('Send the budget.', 'Send the budget'),
        ('  Send   the\tbudget\n', 'Send the budget'),
        ("Don't forget Bob's file", 'Don’t forget Bob’s file'),
        ('Ｓｅｎｄ ｔｈｅ ｂｕｄｇｅｔ', 'Send the budget'),
        ('Send​ the budget', 'Send the budget'),
        ('Straße buchen', 'STRASSE buchen'),
        ('Call Bob, then email Ann', 'Call Bob then email Ann'),
    ],
)
def test_identity_key_ignores_case_whitespace_punctuation_and_unicode_form(left, right):
    assert identity_key(left) == identity_key(right) != ''


@pytest.mark.parametrize(
    'left, right',
    [
        ('Send the budget', 'Send the revised budget'),
        ('Send $5 to Bob', 'Send 5 to Bob'),
        ('Call Bob', 'Call Rob'),
        ('Email Ann', 'Email Ann today'),
        ('Do not approve the invoice', 'Do approve the invoice'),
        ('联系张三', '联系李四'),
        ('اتصل بعلي', 'اتصل بعمر'),
    ],
)
def test_identity_key_keeps_material_wording_differences(left, right):
    assert identity_key(left) != identity_key(right)


@pytest.mark.parametrize(
    'left, right',
    [
        ('Set offset -5', 'Set offset 5'),
        ('Transfer 1.5 units', 'Transfer 1/5 units'),
        ('Send 1,500 units', 'Send 1.500 units'),
        ('Use account A-B', 'Use account A B'),
        ('Email a.b@example.test', 'Email a/b@example.test'),
        ('Use code AbC', 'Use code abc'),
        ('Enter Ab12', 'Enter ab12'),
        ('Calculate x²', 'Calculate x2'),
        ('👩\u200d💻', '👩💻'),
        ('می\u200cروم', 'میروم'),
    ],
)
def test_material_symbols_never_borrow_an_exported_identity(world, left, right):
    world.process('conv-1', [_item(left)])
    first_id = world.ids()[left]
    world.process('conv-1', [_item(right)])
    assert world.ids()[right] != first_id
    assert world.external == [left, right]


def test_create_action_items_batch_reserves_given_ids_and_mints_the_rest(world):
    ids = action_items_db.create_action_items_batch(
        UID,
        [{'description': 'a', 'completed': False}, {'description': 'b', 'completed': False}],
        document_ids=['kept-id', None],
    )
    assert ids[0] == 'kept-id' and ids[1].startswith('auto-')
    assert world.store.tasks()['kept-id']['description'] == 'a'


def test_long_descriptions_are_not_truncated_for_identity():
    prefix = 'Synthetic detail ' * 600
    assert identity_key(prefix + 'alpha') != identity_key(prefix + 'beta')


# --------------------------------------------------------------------------- telemetry


def test_telemetry_is_bounded_and_carries_no_ids_or_text(world, monkeypatch, caplog):
    counted: Dict[str, float] = {}

    class _Counter:
        def labels(self, *, outcome):
            return SimpleNamespace(inc=lambda amount=1: counted.__setitem__(outcome, counted.get(outcome, 0) + amount))

    world.default_app = None
    world.process('conv-1', [_item('Call mom'), _item('Pay rent'), _item('Send the tax form')])
    ids = world.ids()
    action_items_db.update_action_item(UID, ids['Call mom'], {'completed': True})
    monkeypatch.setattr(action_item_identity, 'OMI_ACTION_ITEM_IDENTITY_TOTAL', _Counter())
    with caplog.at_level(logging.INFO, logger=action_item_identity.__name__):
        world.process('conv-1', [_item('Call mom'), _item('Pay rent'), _item('Buy milk')])

    assert counted == {'reused_identity': 1, 'new': 1, 'kept': 1, 'replaced': 1}
    messages = ' '.join(r.getMessage() for r in caplog.records if r.name == action_item_identity.__name__)
    assert 'event=action_item_identity' in messages
    assert not any(secret in messages for secret in (*ids, *ids.values(), 'Buy milk'))


@pytest.mark.parametrize(
    'trigger', [ProcessingTrigger.CAPTURE_END, ProcessingTrigger.SYNC_UPDATE, ProcessingTrigger.FIRST_OPEN]
)
def test_a_quiet_repair_makes_no_tasks_and_leaves_the_existing_ones(world, trigger):
    due = datetime.now(timezone.utc) + timedelta(days=1)
    world.process('conv-1', [_item(BUDGET, due)])
    before = deepcopy(world.store.docs)
    world.reminders.clear()
    world.external.clear()
    card = _conversation('conv-1', [_item(BUDGET, due + timedelta(days=1)), _item(VENUE, due)])
    card.v3_quiet_repair = True
    process_conversation._save_action_items(UID, card, [], trigger)
    world.drain()
    assert world.store.docs == before
    assert not world.external and not world.reminders and not world.apple_pushes
    # The notes still list what was said, dates included. The phone sets reminders from saved tasks only.
    assert [item.due_at for item in card.structured.action_items] == [due + timedelta(days=1), due]
