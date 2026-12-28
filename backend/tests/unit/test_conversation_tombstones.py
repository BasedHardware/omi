"""Execute deletion entrypoints against a content-free Firestore fake.

The router graph is import-heavy; compile its actual function body with isolated
collaborators rather than importing network clients or asserting source strings.
"""

import ast
import asyncio
from datetime import datetime, timedelta, timezone
from contextlib import ExitStack, nullcontext
from itertools import islice
import os
from pathlib import Path
from types import SimpleNamespace, MethodType
from unittest.mock import MagicMock, AsyncMock

from fastapi import HTTPException, Response
from starlette.datastructures import Headers
import pytest

from database.conversation_merge_policy import source_has_merge_receipt
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from database import conversation_tombstones as tombstones
from database import owner_data_registry, user_data_deletion
from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked, StoragePrefixPurgeError
from database.legal_holds import (
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
)
from google.api_core.exceptions import Aborted, AlreadyExists, GoogleAPICallError, InvalidArgument, RetryError
from google.cloud.firestore_v1 import DELETE_FIELD
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from testing.import_isolation import stub_modules, AutoMockModule
from utils.client_device import delete_was_tapped
from utils.log_sanitizer import sanitize

ROOT = Path(__file__).resolve().parents[2]


class Store:
    def __init__(self):
        self.rows = {}
        self.full = False  # the conversation row is at the document size ceiling

    def collection(self, name):
        return Ref(self, name)

    def collection_group(self, name):
        if name != 'reviews':
            raise NotImplementedError(name)
        return NoReviews()

    def document(self, path):
        return Ref(self, path)

    def batch(self):
        return Batch()

    def get_all(self, refs, *, field_paths):
        return (ref.get(field_paths=field_paths) for ref in refs)


class NoReviews:
    """This store never holds a marketplace review."""

    def where(self, *, filter):
        assert filter.field_path == '__name__'
        return self

    def select(self, fields):
        assert fields == []
        return self

    def stream(self):
        return iter(())


class Transaction:
    def __init__(self, store):
        self.store = store

    def create(self, ref, data):
        ref.create(data)

    def set(self, ref, data, merge=False):
        if merge:
            self.store.rows.setdefault(ref.path, {}).update(data)
        else:
            self.store.rows[ref.path] = data

    def update(self, ref, data):
        row = {**self.store.rows[ref.path], **data}
        if self.store.full and 'deleted' in data and DELETE_FIELD not in data.values():
            raise InvalidArgument('The document exceeds the maximum allowed size of 1,048,576 bytes.')
        self.store.rows[ref.path] = {key: value for key, value in row.items() if value is not DELETE_FIELD}


class Batch:
    def __init__(self):
        self.writes = []

    def __getattr__(self, write):  # delete, create, update or set
        return lambda ref, *data: self.writes.append((getattr(ref, write), data))

    def commit(self):
        for write, data in self.writes:
            write(*data)


class Ref:
    def __init__(self, store, path):
        self.store, self.path = store, path
        self.id = path.rsplit('/', 1)[-1]

    def collection(self, name):
        return Ref(self.store, f'{self.path}/{name}')

    document = collection

    def get(self, transaction=None, field_paths=None):
        data = self.store.rows.get(self.path)
        return SimpleNamespace(reference=self, exists=data is not None, to_dict=lambda: data)

    def create(self, data):
        if self.path in self.store.rows:
            raise AlreadyExists('exists')
        self.store.rows[self.path] = data

    def update(self, data):
        self.store.rows[self.path].update(data)

    def set(self, data):
        self.store.rows[self.path] = data

    def delete(self):
        self.store.rows.pop(self.path, None)

    def collections(self):
        prefix = self.path + '/'
        names = {p[len(prefix) :].split('/')[0] for p in self.store.rows if p.startswith(prefix)}
        return [self.collection(n) for n in names]

    def where(self, *, filter):
        assert filter.field_path in {'uid', 'keyed_notes_owner', 'receipt_owner_key'}
        assert filter.op_string == '=='
        return EqualityQuery(self, filter.field_path, filter.value)

    def list_documents(self, *, page_size=None):
        # Firestore lists child references even when only their subcollections survive.
        prefix = self.path + '/'
        document_ids = {path[len(prefix) :].split('/', 1)[0] for path in self.store.rows if path.startswith(prefix)}
        return (self.document(document_id) for document_id in sorted(document_ids))


class EqualityQuery:
    def __init__(self, collection, field, value):
        self.collection = collection
        self.field = field
        self.value = value

    def select(self, fields):
        assert fields == []
        return self

    def limit(self, size):
        self.size = size
        return self

    def stream(self):
        matches = (
            ref
            for ref in self.collection.list_documents()
            if self.collection.store.rows.get(ref.path, {}).get(self.field) == self.value
        )
        for ref in islice(matches, self.size):
            yield SimpleNamespace(reference=ref)


def function(path, name, namespace):
    if path == 'routers/conversations.py' and name == 'delete_conversation':
        namespace['GoogleAPICallError'] = GoogleAPICallError
        namespace['Headers'] = Headers
        namespace['RetryError'] = RetryError
        namespace['Response'] = Response
        namespace['nullcontext'] = nullcontext
        namespace['ExitStack'] = ExitStack
        namespace.setdefault('accepts_conversation_deletes', lambda: False)
        namespace.setdefault('delete_was_tapped', delete_was_tapped)
        namespace.setdefault('source_has_merge_receipt', source_has_merge_receipt)
        namespace.setdefault('settle_interrupted_delete', lambda *args: None)
        namespace.setdefault('destructive_operation_gate', lambda *args, **kwargs: nullcontext())
        namespace.setdefault('CONVERSATION_DELETE_GATE_WAIT_SECONDS', 0.0)
        namespace.setdefault('deferred_batch_purges', lambda uid: nullcontext())
        namespace.setdefault('_legal_hold_defers_delete', lambda uid: False)
        namespace.setdefault('db_client_module', SimpleNamespace(db=None))
        namespace.setdefault('os', os)
        namespace.setdefault('sanitize', sanitize)
        namespace.setdefault('DestructiveGateTakeover', DestructiveGateTakeover)
        namespace.setdefault('DestructiveOperationInProgress', DestructiveOperationInProgress)
        namespace.setdefault('LegalHoldActive', LegalHoldActive)
        namespace.setdefault('LegalHoldAuthorityUnavailable', LegalHoldAuthorityUnavailable)
        function(path, '_delete_observed_conversation', namespace)
        function(path, '_delete_privacy_audio_after_response', namespace)
        function(path, '_delete_conversation_under_gate', namespace)
    node = next(
        n
        for n in ast.walk(ast.parse((ROOT / path).read_text()))
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    node.decorator_list = []
    node.returns = None
    node.args.defaults = []
    for arg in node.args.args + node.args.kwonlyargs:
        arg.annotation = None
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), namespace)
    return namespace[name]


@pytest.fixture
def store(monkeypatch):
    store = Store()
    monkeypatch.setattr(tombstones, 'db', store)
    monkeypatch.setattr(tombstones, '_in_transaction', lambda _client, body: body(Transaction(store)))
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', MagicMock())
    store.rows['users/u/conversations/c'] = {
        'created_at': 'original-time',
        'started_at': 'original-start',
        'external_data': {'from_segments_client_session_id': 'session', 'calendar_event': 'private'},
        'transcript_segments': [{'text': 'private'}],
        'structured': {'title': 'private'},
    }
    # The route's notification collaborator is outside this storage/delete contract.
    with stub_modules({'utils.notifications': AutoMockModule('utils.notifications')}):
        yield store


def test_tombstone_contains_only_identity_and_point_lookup_is_owner_scoped(store):
    tombstones.record_deletion('u', 'c')
    row = store.rows['users/u/deleted_conversations/c']
    times = {'deleted_at', 'created_at', 'started_at'}
    fields = {'conversation_id', 'client_session_id', 'erases_voice_samples', 'delete_scope', 'recording_claimants'}
    assert set(row) == fields | times
    assert row['recording_claimants'] == []
    assert row['started_at'] == 'original-start'
    assert row['client_session_id'] == 'session'
    assert tombstones.is_deleted('u', 'c')
    assert not tombstones.is_deleted('other-user', 'c')


@pytest.mark.parametrize('expected_exists', [False, True])
@pytest.mark.parametrize('deferred', [False, True])
def test_recorded_delete_hides_the_row_before_any_later_step(store, monkeypatch, deferred, expected_exists):
    monkeypatch.setattr('database.session_audio_purge_jobs.covered_by_delete', lambda *args: [])
    monkeypatch.setattr('database.session_audio_purge_jobs.schedule', lambda *args: None)
    monkeypatch.setattr(
        'database.from_segments_chunks.purge_chunks', MagicMock(side_effect=RuntimeError('stopped here'))
    )
    with tombstones.defer_batch_purges('u') if deferred else nullcontext():
        with pytest.raises(RuntimeError, match='stopped here'):
            tombstones.record_deletion('u', 'c', expected_exists=expected_exists)
    assert tombstones.is_deleted('u', 'c')
    row = store.rows['users/u/conversations/c']
    assert row['deleted'] is True
    assert row['transcript_segments'] == [{'text': 'private'}]


@pytest.mark.parametrize(
    'seconds, bucket',
    [(0, 'R'), (60, 'R'), (60.000001, 'O'), (-0.000001, 'U'), (None, 'U')],
)
def test_owner_delete_uses_server_revision_age(seconds, bucket):
    read = datetime(2026, 1, 1, tzinfo=timezone.utc)
    written = read - timedelta(seconds=seconds) if seconds is not None else None
    counter = tombstones.metrics.OWNER_DELETE_AGE
    before = {key: counter.labels(key)._value.get() for key in 'ROU'}
    tombstones.metrics.observe_owner_delete_age(SimpleNamespace(read_time=read, update_time=written))
    assert {key: counter.labels(key)._value.get() - before[key] for key in before} == {
        key: int(key == bucket) for key in before
    }


@pytest.mark.parametrize(
    'row, kwargs',
    [
        ({}, {}),  # a cascade removing a donor
        ({}, {'kept_by_merge': True}),
        ({'deleted': True}, {'owner_tap': True}),
        ({'transcript_corrections_moved_to': 'target'}, {'owner_tap': True}),
        ({'sync_merged_into': 'target'}, {'owner_tap': True}),
        (None, {'owner_tap': True}),
    ],
)
def test_cleanup_merge_and_already_hidden_rows_are_not_owner_deletes(store, row, kwargs, monkeypatch):
    if row is None:
        del store.rows['users/u/conversations/c']
    else:
        store.rows['users/u/conversations/c'].update(row)
    observe = MagicMock()
    monkeypatch.setattr(tombstones.metrics, 'observe_owner_delete_age', observe)
    tombstones.record_deletion('u', 'c', **kwargs)
    assert tombstones.is_deleted('u', 'c')
    observe.assert_not_called()


def test_a_failed_counter_never_interrupts_cleanup(store, monkeypatch, caplog):
    failed = MagicMock(side_effect=RuntimeError('private'))
    monkeypatch.setattr(tombstones.metrics.OWNER_DELETE_AGE, 'labels', failed)
    tombstones.record_deletion('u', 'c', owner_tap=True)
    failed.assert_called_once_with('U')
    assert 'private' not in caplog.text
    assert tombstones.is_deleted('u', 'c') and store.rows['users/u/conversations/c']['deleted']


def test_recorded_delete_of_a_missing_row_adds_no_row(store):
    del store.rows['users/u/conversations/c']
    tombstones.record_deletion('u', 'c')
    assert tombstones.is_deleted('u', 'c')
    assert 'users/u/conversations/c' not in store.rows


@pytest.mark.parametrize('segments', [[{'text': 'private'}], {'format': 'multipart', 'parts': ['p1']}])
def test_recorded_delete_hides_a_row_at_the_size_ceiling(store, segments):
    store.full = True
    store.rows['users/u/conversations/c']['transcript_segments'] = segments
    tombstones.record_deletion('u', 'c')
    row = store.rows['users/u/conversations/c']
    assert row['deleted'] is True and 'structured' not in row
    assert row.get('transcript_segments') == (segments if isinstance(segments, dict) else None)


SCOPES = list(tombstones.DeleteScope)


@pytest.mark.parametrize('first', [None, *SCOPES])
@pytest.mark.parametrize('second', [None, *SCOPES])
def test_a_repeated_delete_never_narrows_its_scope(store, first, second):
    def said():
        return store.rows['users/u/deleted_conversations/c'].get('delete_scope')

    order = [None, tombstones.DeleteScope.CONVERSATION, tombstones.DeleteScope.WITH_MEMORIES, SCOPES[0]]
    value = {None: 'not_by_person', **{scope: scope.value for scope in SCOPES}}
    tombstones.record_deletion('u', 'c', owes=first)
    assert said() == value[first]
    tombstones.record_deletion('u', 'c', owes=second)
    assert said() == value[max(first, second, key=order.index)]


@pytest.mark.parametrize('scope', [None, *SCOPES])
def test_a_record_without_a_scope_can_only_get_the_widest(store, scope):
    tombstones.record_deletion('u', 'c')
    del store.rows['users/u/deleted_conversations/c']['delete_scope']
    tombstones.record_deletion('u', 'c', owes=scope)
    said = store.rows['users/u/deleted_conversations/c'].get('delete_scope')
    assert said == ('everything' if scope is tombstones.DeleteScope.EVERYTHING else None)


@pytest.mark.parametrize('with_row', [True, False])
def test_only_a_delete_that_a_person_started_covers_the_voice_samples_and_a_retry_never_undoes_it(store, with_row):
    if not with_row:
        del store.rows['users/u/conversations/c']
    tombstones.record_deletion('u', 'c')
    marker = store.rows['users/u/deleted_conversations/c']
    first = dict(marker)
    assert not tombstones.erases_voice_samples('u', 'c') and tombstones.left_voice_samples('u', 'c')
    tombstones.record_deletion('u', 'c', voice_samples_too=True)
    tombstones.record_deletion('u', 'c')
    marker = store.rows['users/u/deleted_conversations/c']
    assert marker == {**first, 'erases_voice_samples': True}
    assert tombstones.erases_voice_samples('u', 'c') and tombstones.erases_voice_samples('u', 'gone', 'c')
    assert not tombstones.erases_voice_samples('u', 'gone') and not tombstones.erases_voice_samples('other-user', 'c')
    assert not tombstones.left_voice_samples('u', 'c') and not tombstones.left_voice_samples('u', 'gone')
    assert tombstones.erases_voice_samples('u', 'gone') is None
    store.rows['users/u/deleted_conversations/left'] = {'erases_voice_samples': False}
    assert tombstones.erases_voice_samples('u', 'left', 'c') and tombstones.erases_voice_samples('u', 'c', 'left')
    marker['erases_voice_samples'] = 'yes'
    assert tombstones.erases_voice_samples('u', 'c') is None


def test_the_marker_of_a_merged_source_says_nothing_about_voice_samples(store):
    tombstones.record_deletion('u', 'c', voice_samples_too=None)
    assert 'erases_voice_samples' not in store.rows['users/u/deleted_conversations/c']
    assert not tombstones.left_voice_samples('u', 'c') and not tombstones.erases_voice_samples('u', 'c')


@pytest.mark.parametrize('in_transaction, go', [(True, False), (False, False), (False, True)])
@pytest.mark.parametrize('voices_too', [True, False])
def test_a_delete_of_a_source_that_a_merge_took_over_says_nothing_about_voice_samples(
    store, in_transaction, go, voices_too
):
    """The developer API and scripts write this marker without asking the merge."""
    store.rows['users/u/conversations/c'].update(
        transcript_corrections_moved_to='merged', sync_batch_session_id='session' if go else None
    )
    for _ in range(2):  # The first writes the marker, a repeat finds it.
        tombstones.record_deletion('u', 'c', expected_exists=in_transaction, voice_samples_too=voices_too)
        assert 'erases_voice_samples' not in store.rows['users/u/deleted_conversations/c']


@pytest.mark.parametrize('expected_exists', [True, False])
@pytest.mark.parametrize('donors', ['not-a-list', [None], [''], ['parts/wrong'], ['..']])
def test_invalid_joined_sources_refused_before_writing_a_marker(store, expected_exists, donors):
    store.rows['users/u/conversations/c']['sync_merged_from'] = donors
    with pytest.raises(tombstones.ConversationDeleteTargetChanged):
        tombstones.record_deletion('u', 'c', expected_exists=expected_exists)
    assert 'users/u/deleted_conversations/c' not in store.rows


def test_merge_donor_is_distinguishable_from_an_owner_deletion_on_retry(store):
    tombstones.record_deletion('u', 'c', kept_by_merge=True)
    tombstones.record_deletion('u', 'c')
    assert store.rows['users/u/deleted_conversations/c']['kept_by_merge'] is True


def test_non_cascade_delete_purges_prompt_evidence_and_primary_audio_after_intent(store):
    calls = []

    def purge(uid, cid):
        calls.append(('prompt', tombstones.is_deleted(uid, cid)))

    def purge_audio(uid, cid, *, source_ids=None, owner_delete=False, keep_shared_originals=False):
        calls.append(('audio', tombstones.is_deleted(uid, cid), list(source_ids or [])))

    def hard_delete(uid, cid):
        calls.append(('parent', tombstones.is_deleted(uid, cid)))
        store.rows.pop(f'users/{uid}/conversations/{cid}')

    namespace = {
        'logger': MagicMock(),
        'conversation_tombstones': tombstones,
        'delete_owner_prompt_embedding_cache': purge,
        'delete_conversation_screen_frames': MagicMock(),
        'delete_conversation_and_frame_evidence': hard_delete,
        'delete_privacy_conversation_audio': purge_audio,
        'released_audio_purge_paused': lambda: True,
        'delete_vector': MagicMock(),
        'delete_transcript_chunk_vectors': MagicMock(),
        'cancel_unsourced_reminders': MagicMock(),
        'record_product_event': MagicMock(),
        'conversations_db': SimpleNamespace(
            get_conversation_raw_snapshot=lambda uid, cid, **kw: store.rows.get(f'users/{uid}/conversations/{cid}')
        ),
        'HTTPException': HTTPException,
    }
    delete = function('routers/conversations.py', 'delete_conversation', namespace)
    # The handler returns no body: the route is 204 No Content, the contract the
    # released mobile client gates on (test_conversation_delete_wire_contract.py).
    assert delete('c', MagicMock(), False, None, 'u').status_code == 204
    assert calls == [('prompt', True), ('audio', True, []), ('parent', True)]


def test_delete_that_loses_the_row_to_backfill_undo_returns_conflict(store):
    def read_before_undo(uid, cid, **_kwargs):
        row = store.rows.pop(f'users/{uid}/conversations/{cid}', None)
        return {'id': cid} if row is not None else None

    namespace = {
        'logger': MagicMock(),
        'conversation_tombstones': tombstones,
        'conversations_db': SimpleNamespace(get_conversation_raw_snapshot=read_before_undo),
        'HTTPException': HTTPException,
        'delete_owner_prompt_embedding_cache': MagicMock(),
        'delete_conversation_screen_frames': MagicMock(),
        'delete_conversation_and_frame_evidence': MagicMock(),
        'delete_privacy_conversation_audio': MagicMock(),
        'released_audio_purge_paused': lambda: True,
        'delete_vector': MagicMock(),
        'delete_transcript_chunk_vectors': MagicMock(),
        'record_product_event': MagicMock(),
    }
    delete = function('routers/conversations.py', 'delete_conversation', namespace)
    with pytest.raises(HTTPException) as error:
        delete('c', MagicMock(), False, None, 'u')
    assert error.value.status_code == 409
    assert 'users/u/deleted_conversations/c' not in store.rows


def test_delete_aborts_with_conflict_when_concurrent_merge_absorbs_row_before_intent(store):
    def read_before_merge(uid, cid, **_kwargs):
        row = store.rows.get(f'users/{uid}/conversations/{cid}')
        if row is not None:
            row['sync_merged_into'] = 'survivor'
        return {'id': cid} if row is not None else None

    audio = MagicMock()
    namespace = {
        'logger': MagicMock(),
        'conversation_tombstones': tombstones,
        'conversations_db': SimpleNamespace(get_conversation_raw_snapshot=read_before_merge),
        'HTTPException': HTTPException,
        'delete_owner_prompt_embedding_cache': MagicMock(),
        'delete_conversation_screen_frames': MagicMock(),
        'delete_conversation_and_frame_evidence': MagicMock(),
        'delete_privacy_conversation_audio': audio,
        'released_audio_purge_paused': lambda: True,
        'delete_vector': MagicMock(),
        'delete_transcript_chunk_vectors': MagicMock(),
        'record_product_event': MagicMock(),
    }
    delete = function('routers/conversations.py', 'delete_conversation', namespace)
    with pytest.raises(HTTPException) as error:
        delete('c', MagicMock(), False, None, 'u')
    assert error.value.status_code == 409
    assert 'users/u/deleted_conversations/c' not in store.rows
    audio.assert_not_called()


@pytest.mark.parametrize('failure', ['retraction', 'cleanup', None])
def test_user_delete_records_intent_before_retraction_and_cleanup(store, failure):
    class Conflict(Exception):
        pass

    store.rows['users/u/conversations/c']['sync_merged_from'] = ['donor']

    def retract(*args, cascade_sources):
        assert cascade_sources == {'c', 'donor'}
        assert tombstones.is_deleted('u', 'c')
        if failure == 'retraction':
            raise Conflict()

    def cleanup(*args):
        assert tombstones.is_deleted('u', 'c')
        if failure == 'cleanup':
            raise RuntimeError('cleanup failed')

    def hard_delete(*args):
        assert tombstones.is_deleted('u', 'c')
        store.rows.pop('users/u/conversations/c')

    namespace = {
        'logger': MagicMock(),
        'conversation_tombstones': tombstones,
        'db_client_module': SimpleNamespace(db=store),
        'conversations_db': SimpleNamespace(
            get_conversation_raw_snapshot=lambda *args, **kwargs: {'sync_merged_from': ['donor']}
        ),
        'object_lake': SimpleNamespace(LakeFetchError=type('LakeFetchError', (Exception,), {})),
        'os': SimpleNamespace(getenv=lambda *args: 'canonical'),
        'MemoryService': lambda **kw: SimpleNamespace(retract_conversation_memories=retract),
        'retraction_can_be_skipped': lambda *a, **kw: False,
        'ConversationReplacementConflictError': Conflict,
        'Aborted': Aborted,
        'InvalidArgument': InvalidArgument,
        'DestructiveGateTakeover': DestructiveGateTakeover,
        'DestructiveOperationInProgress': DestructiveOperationInProgress,
        'LegalHoldActive': LegalHoldActive,
        'LegalHoldAuthorityUnavailable': LegalHoldAuthorityUnavailable,
        'HTTPException': HTTPException,
        'delete_conversation_screen_frames': cleanup,
        'delete_conversation_and_frame_evidence': hard_delete,
        'action_items_db': MagicMock(get_action_items_by_conversation=MagicMock(return_value=[])),
        'cancel_unsourced_reminders': MagicMock(),
        'delete_privacy_conversation_audio': MagicMock(),
        'released_audio_purge_paused': lambda: True,
        'delete_owner_prompt_embedding_cache': MagicMock(),
        'delete_vector': MagicMock(),
        'delete_transcript_chunk_vectors': MagicMock(),
        'record_product_event': MagicMock(),
    }
    delete = function('routers/conversations.py', 'delete_conversation', namespace)
    if failure:
        with pytest.raises(HTTPException if failure == 'retraction' else RuntimeError):
            delete('c', MagicMock(), True, None, 'u')
        assert 'users/u/conversations/c' in store.rows
    else:
        tasks = MagicMock()
        assert delete('c', tasks, True, None, 'u').status_code == 204
        tasks.add_task.assert_called_once_with(
            namespace['_delete_privacy_audio_after_response'], 'u', 'c', source_ids=['donor']
        )
        assert 'users/u/conversations/c' not in store.rows
    assert tombstones.is_deleted('u', 'c')


@pytest.mark.parametrize(
    ('error', 'outcome', 'reason'),
    [
        (
            StoragePrefixPurgeError('owner storage list failed in sync: insufficientPermissions'),
            'failed',
            'insufficientPermissions',
        ),
        (
            StoragePrefixPurgeBlocked({('sync', 'chunks/u/c/clip', 1): 'objectUnderActiveHold'}),
            'blocked',
            'objectUnderActiveHold',
        ),
    ],
)
def test_background_audio_purge_reports_provider_outcome_once(error, outcome, reason):
    purge = MagicMock(side_effect=error)
    logger = MagicMock()
    namespace = {
        'delete_privacy_conversation_audio': purge,
        'released_audio_purge_paused': lambda: True,
        'LegalHoldActive': LegalHoldActive,
        'logger': logger,
        'sanitize': sanitize,
    }
    background_purge = function('routers/conversations.py', '_delete_privacy_audio_after_response', namespace)

    background_purge('u', 'c', source_ids=['donor'])

    purge.assert_called_once_with('u', 'c', source_ids=['donor'], owner_delete=True, keep_shared_originals=True)
    logger.error.assert_called_once()
    assert logger.error.call_args.args[3] == outcome
    assert reason in logger.error.call_args.args[4]
    logger.warning.assert_not_called()
    logger.exception.assert_not_called()


def background_purge_with_error(error):
    obligations = MagicMock()
    logger = MagicMock()
    namespace = {
        'delete_privacy_conversation_audio': MagicMock(side_effect=error),
        'released_audio_purge_paused': lambda: True,
        'conversation_tombstones': obligations,
        'DestructiveOperationInProgress': DestructiveOperationInProgress,
        'DestructiveGateTakeover': DestructiveGateTakeover,
        'LegalHoldActive': LegalHoldActive,
        'LegalHoldAuthorityUnavailable': LegalHoldAuthorityUnavailable,
        'logger': logger,
    }
    background_purge = function('routers/conversations.py', '_delete_privacy_audio_after_response', namespace)
    return background_purge, obligations, logger


@pytest.mark.parametrize('error', [ValueError('invalid bucket'), InvalidArgument('invalid object')])
def test_background_audio_purge_propagates_unrelated_errors(error):
    background_purge, obligations, logger = background_purge_with_error(error)

    with pytest.raises(type(error), match='invalid'):
        background_purge('u', 'c', source_ids=['donor'])

    obligations.defer_audio_erasure.assert_not_called()
    logger.info.assert_not_called()


@pytest.mark.parametrize('revision', ['owed', None])
@pytest.mark.parametrize(
    'error',
    [
        DestructiveOperationInProgress(),
        DestructiveGateTakeover(),
        LegalHoldAuthorityUnavailable(),
        Aborted('contention'),
        ValueError('Failed to commit transaction in 5 attempts.'),
    ],
)
def test_background_audio_purge_defers_busy_gate(error, revision):
    background_purge, obligations, logger = background_purge_with_error(error)

    background_purge('u', 'c', source_ids=['donor'], owed_revision=revision)

    obligations.settle_audio_purge.assert_not_called()
    if revision is None:
        obligations.defer_audio_erasure.assert_called_once_with('u', 'c', source_ids=['donor'])
    else:
        obligations.defer_audio_erasure.assert_not_called()
    logger.info.assert_called_once_with('event=conversation_audio_purge outcome=gate_busy')


@pytest.mark.parametrize('root_exists', [True, False])
def test_account_wipe_erases_kept_person_memories_and_tombstones_even_without_root(store, monkeypatch, root_exists):
    from database._client import delete_collection_recursive

    tombstones.record_deletion('u', 'c')
    store.rows['users/u/deleted_conversations/c']['open_at_delete'] = [
        {'recording_id': 'r', 'end': None, 'reason': 'unreadable'}
    ]
    monkeypatch.setattr(user_data_deletion, 'account_authority_writer_enabled', lambda: False)
    if root_exists:
        store.rows['users/u'] = {'id': 'u'}
    # A conversation delete already detached these memories. A full wipe has no such exception.
    store.rows['users/u/memories/typed'] = {'manually_added': True, 'content': 'my note'}
    store.rows['users/u/memories/changed'] = {'edited': True, 'content': 'my correction'}
    store.rows['users/u/memory_items/edited'] = {'status': 'active', 'promotion': {'person_edited': True}}
    store.rows['users/u/memory_items/typed'] = {'status': 'active', 'user_asserted': True}
    store.rows['users/u/memory_evidence/own'] = {'source_type': 'explicit_user_correction'}
    other_memory = 'users/other/memory_items/edited'
    store.rows[other_memory] = {'user_asserted': True}
    data_plane = Store()
    store.rows['users/u/conversations/c/pipeline_ledger/live_archive_repair'] = {'payload': b'private'}
    store.rows['users/u/fcm_tokens/ios_device'] = {'token': 't', 'created_at': datetime.now(timezone.utc)}
    data_plane.rows['rollout_cohorts/u'] = {'cohorts': {'dev': {'batch-pipeline': True}}}
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, '_creator_drafts', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: data_plane)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: ())  # this fake selects ids only
    data_plane.rows['llm_gateway_attempts/own'] = {'keyed_notes_owner': 'u'}
    data_plane.rows['llm_gateway_attempts/other'] = {'keyed_notes_owner': 'other'}
    job_path = 'conversation_finalization_jobs'
    store.rows[f'{job_path}/ordinary'] = {'uid': 'u', 'conversation_id': 'c', 'status': 'pending'}
    store.rows[f'{job_path}/quiet'] = {'uid': 'u', 'kind': 'listen_quiet_check'}
    store.rows[f'{job_path}/merge'] = {'uid': 'u', 'kind': 'conversation_merge'}
    other_job = f'{job_path}/other'
    store.rows[other_job] = {'uid': 'other', 'conversation_id': 'c'}

    wipe = function(
        'database/users.py',
        'delete_user_data',
        {
            'db': store,
            'account_authority_writer_enabled': lambda: True,
            'get_data_plane_firestore_client': lambda: store,
            'logger': MagicMock(),
            'delete_collection_recursive': delete_collection_recursive,
        },
    )
    assert wipe('u')['status'] == 'ok'
    assert data_plane.rows == {'llm_gateway_attempts/other': {'keyed_notes_owner': 'other'}}
    assert store.rows == {other_job: {'uid': 'other', 'conversation_id': 'c'}, other_memory: {'user_asserted': True}}
    assert not tombstones.is_deleted('u', 'c')


def test_account_job_purge_logs_only_counts_and_revision_after_multiple_batches(store, monkeypatch, caplog):
    monkeypatch.setenv('K_REVISION', 'backend-test')
    caplog.set_level('INFO', logger=user_data_deletion.__name__)
    collection = store.collection('conversation_finalization_jobs')
    for index in range(451):
        collection.document(f'job-{index:03}').create({'uid': 'u'})

    user_data_deletion.purge_finalization_jobs('u', store)

    assert caplog.messages == ['account_erasure_finalization_jobs_purged deleted=451 remaining=0 revision=backend-test']


def test_account_job_purge_retries_after_a_later_batch_failure(store, monkeypatch, caplog):
    monkeypatch.setenv('K_REVISION', 'backend-test')
    caplog.set_level('INFO', logger=user_data_deletion.__name__)
    collection = store.collection('conversation_finalization_jobs')
    for index in range(451):
        collection.document(f'job-{index:03}').create({'uid': 'u'})

    failing_batch = Batch()

    def fail():
        raise RuntimeError('synthetic batch failure')

    monkeypatch.setattr(failing_batch, 'commit', fail)
    batches = iter((Batch(), failing_batch))
    with monkeypatch.context() as patch:
        patch.setattr(store, 'batch', lambda: next(batches))
        with pytest.raises(RuntimeError, match='synthetic batch failure'):
            user_data_deletion.purge_finalization_jobs('u', store)

    assert [ref.id for ref in collection.list_documents()] == ['job-450']
    assert caplog.messages == []
    user_data_deletion.purge_finalization_jobs('u', store)
    assert list(collection.list_documents()) == []
    user_data_deletion.purge_finalization_jobs('u', store)
    assert caplog.messages == [
        'account_erasure_finalization_jobs_purged deleted=1 remaining=0 revision=backend-test',
        'account_erasure_finalization_jobs_purged deleted=0 remaining=0 revision=backend-test',
    ]


def test_live_client_chosen_deleted_id_is_closed_before_bootstrap_and_registration(store):
    tombstones.record_deletion('u', 'c')
    calls = []

    async def call(fn, *args):
        calls.append(fn)
        return fn(*args)

    websocket = SimpleNamespace(close=AsyncMock())
    host = SimpleNamespace(
        request=SimpleNamespace(uid='u', websocket=websocket),
        client_conversation_id='c',
        persistence=SimpleNamespace(call=call),
        _bootstrap=AsyncMock(),
    )
    register = MagicMock()
    namespace = {
        'conversation_tombstones': tombstones,
        'register_listen_session': register,
        'listen_reconnect_budget': SimpleNamespace(admit=lambda *args: (True, 0)),
    }
    admit = function('routers/listen/runtime.py', '_admit', namespace)
    host._admit = MethodType(admit, host)
    run = function('routers/listen/runtime.py', '_run', namespace)
    asyncio.run(run(host))
    websocket.close.assert_awaited_once_with(code=1008, reason='Conversation was deleted')
    host._bootstrap.assert_not_awaited()
    register.assert_not_called()
    assert calls == [tombstones.is_deleted]


def test_developer_delete_purges_prompt_evidence_audio_screen_frames_and_vectors(store):
    """#22997: the Developer API delete must not leave audio, photos, screen frames,
    and vectors behind the way a raw ``delete_conversation_with_sync_sources``
    call does."""
    storage = AutoMockModule('utils.other.storage')
    screen_frames = AutoMockModule('utils.screen_frames.store')
    frame_evidence = AutoMockModule('services.conversation_frame_evidence')
    legal_holds = AutoMockModule('database.legal_holds')
    batch_purge = AutoMockModule('utils.conversations.deletion_batch_purge')

    legal_holds.DestructiveGateTakeover = DestructiveGateTakeover
    legal_holds.DestructiveOperationInProgress = DestructiveOperationInProgress
    legal_holds.LegalHoldActive = LegalHoldActive
    legal_holds.LegalHoldAuthorityUnavailable = LegalHoldAuthorityUnavailable
    legal_holds.destructive_operation_gate = lambda *a, **k: nullcontext()
    batch_purge.deferred_batch_purges = lambda uid: nullcontext()
    calls = []
    storage.delete_owner_prompt_embedding_cache = MagicMock(side_effect=lambda *a: calls.append('prompt'))
    storage.delete_privacy_conversation_audio = MagicMock(side_effect=lambda *a, **k: calls.append('audio'))
    screen_frames.delete_conversation_screen_frames = MagicMock(side_effect=lambda *a: calls.append('frames'))
    frame_evidence.delete_conversation_and_frame_evidence = MagicMock(side_effect=lambda *a: calls.append('parent'))
    vector_db = SimpleNamespace(delete_vector=MagicMock(), delete_transcript_chunk_vectors=MagicMock())

    reminders = MagicMock()
    delete = function(
        'routers/developer.py',
        'delete_conversation_endpoint',
        {
            'conversation_tombstones': tombstones,
            'HTTPException': HTTPException,
            'is_pre_pairing_quarantined': is_pre_pairing_quarantined,
            'logger': MagicMock(),
            'conversations_db': SimpleNamespace(get_conversation=lambda *a: {'id': 'c', 'sync_merged_from': ['donor']}),
            'released_audio_purge_paused': lambda: True,
            'vector_db': vector_db,
            'cancel_unsourced_reminders': reminders,
        },
    )
    with stub_modules(
        {
            'database.legal_holds': legal_holds,
            'utils.conversations.deletion_batch_purge': batch_purge,
            'utils.other.storage': storage,
            'utils.screen_frames.store': screen_frames,
            'services.conversation_frame_evidence': frame_evidence,
        }
    ):
        result = delete('c', False, 'u')

    assert result == {"success": True}
    assert calls == ['prompt', 'audio', 'frames', 'parent']
    storage.delete_owner_prompt_embedding_cache.assert_called_once_with('u', 'c')
    storage.delete_privacy_conversation_audio.assert_called_once_with(
        'u', 'c', source_ids=['donor'], owner_delete=True, keep_shared_originals=True
    )
    screen_frames.delete_conversation_screen_frames.assert_called_once_with('u', 'c')
    reminders.assert_called_once_with('u', 'c')
    frame_evidence.delete_conversation_and_frame_evidence.assert_called_once_with('u', 'c')
    vector_db.delete_vector.assert_called_once_with('u', 'c')
    vector_db.delete_transcript_chunk_vectors.assert_called_once_with('u', 'c')


def test_developer_delete_commits_tombstone_before_cleanup_failure(store, monkeypatch):
    storage = AutoMockModule('utils.other.storage')
    screen_frames = AutoMockModule('utils.screen_frames.store')
    frame_evidence = AutoMockModule('services.conversation_frame_evidence')
    legal_holds = AutoMockModule('database.legal_holds')
    batch_purge = AutoMockModule('utils.conversations.deletion_batch_purge')

    legal_holds.DestructiveGateTakeover = DestructiveGateTakeover
    legal_holds.DestructiveOperationInProgress = DestructiveOperationInProgress
    legal_holds.LegalHoldActive = LegalHoldActive
    legal_holds.LegalHoldAuthorityUnavailable = LegalHoldAuthorityUnavailable
    legal_holds.destructive_operation_gate = lambda *a, **k: nullcontext()
    batch_purge.deferred_batch_purges = lambda uid: nullcontext()

    def fail(*args):
        assert tombstones.is_deleted('u', 'c')
        raise RuntimeError('cleanup failed')

    storage.delete_owner_prompt_embedding_cache = fail
    delete = function(
        'routers/developer.py',
        'delete_conversation_endpoint',
        {
            'conversation_tombstones': tombstones,
            'HTTPException': HTTPException,
            'is_pre_pairing_quarantined': is_pre_pairing_quarantined,
            'logger': MagicMock(),
            'conversations_db': SimpleNamespace(get_conversation=lambda *a: {'id': 'c'}),
            'vector_db': SimpleNamespace(delete_vector=MagicMock(), delete_transcript_chunk_vectors=MagicMock()),
        },
    )
    with stub_modules(
        {
            'database.legal_holds': legal_holds,
            'utils.conversations.deletion_batch_purge': batch_purge,
            'utils.other.storage': storage,
            'utils.screen_frames.store': screen_frames,
            'services.conversation_frame_evidence': frame_evidence,
        }
    ):
        with pytest.raises(RuntimeError, match='cleanup failed'):
            delete('c', False, 'u')
    assert tombstones.is_deleted('u', 'c')


def test_repeated_delete_after_hard_cleanup_preserves_original_metadata(store):
    tombstones.record_deletion('u', 'c')
    original = dict(store.rows['users/u/deleted_conversations/c'])
    store.rows.pop('users/u/conversations/c')
    tombstones.record_deletion('u', 'c')
    assert store.rows['users/u/deleted_conversations/c'] == original


@pytest.mark.parametrize('parent_exists', [True, False])
def test_deletion_purges_all_staged_chunks_after_durable_intent_even_without_parent(store, parent_exists):
    if not parent_exists:
        store.rows.pop('users/u/conversations/c')
    for index in (0, 17, 127):
        store.rows[f'users/u/from_segments_chunks/c-{index:03d}'] = {'payload': 'encrypted'}
    store.rows['users/u/from_segments_chunks/another-000'] = {'payload': 'encrypted'}
    tombstones.record_deletion('u', 'c')
    assert tombstones.is_deleted('u', 'c')
    assert not any(path.startswith('users/u/from_segments_chunks/c-') for path in store.rows)
    assert 'users/u/from_segments_chunks/another-000' in store.rows


def test_staging_cleanup_failure_leaves_deletion_intent_durable_and_retryable(store, monkeypatch):
    from database import from_segments_chunks

    calls = []

    def fail(owner, cid, **kwargs):
        calls.append(tombstones.is_deleted(owner, cid))
        raise RuntimeError('synthetic storage failure')

    monkeypatch.setattr(from_segments_chunks, 'purge_chunks', fail)
    with pytest.raises(RuntimeError, match='synthetic storage failure'):
        tombstones.record_deletion('u', 'c')
    assert calls == [True]
    assert tombstones.is_deleted('u', 'c')


def test_the_record_transaction_reads_before_it_writes_what_it_owes(monkeypatch):
    from database import conversation_batch_purge_jobs as purge_jobs

    database = StrictFirestore({('users', 'u', 'conversations', 'c'): {'sync_merged_from': ['donor']}})
    monkeypatch.setattr(tombstones, 'db', database)
    monkeypatch.setattr('database.from_segments_chunks.purge_chunks', lambda *args, **kwargs: None)
    monkeypatch.setattr(
        'utils.conversations.deletion_batch_purge.is_conversation_batch_purge_dispatch_configured', lambda: True
    )
    scope = tombstones.DeleteScope.WITH_MEMORIES
    with tombstones.defer_batch_purges('u'):
        tombstones.record_deletion('u', 'c', expected_exists=True, owes=scope)
    key = (purge_jobs.PARTIAL_ERASURE_COLLECTION, purge_jobs.erasure_job_id('u', 'c'))
    assert database.rows[key]['audio_source_ids'] == ['donor'] and database.rows[key]['retract_memories'] is True
    assert database.rows[('users', 'u', 'deleted_conversations', 'c')]['unresolved_source_ids'] == ['donor']
    assert tombstones.settle_partial_erasure('u', 'c', scope=scope) is True
    assert key not in database.rows


@pytest.mark.parametrize('path', ['record', 'accept'])
@pytest.mark.parametrize(
    'state', ['old_marker', 'old_hidden', 'orphaned', 'reused', 'wrong_owner', 'redirect', 'missing_version']
)
def test_only_a_matching_owner_receipt_can_explain_a_changed_revision(monkeypatch, path, state):
    cid = 'primary'
    row = ('users', 'u', 'conversations', cid)
    mark = ('users', 'u', tombstones.COLLECTION, cid)
    revision = datetime(2026, 12, 26, 14, 15, 16, 123456, tzinfo=timezone.utc)
    condition = tombstones.DeleteCondition(revision, True, True)
    rows = {row: {'id': cid, 'updated_at': revision}}
    if state != 'missing_version':  # StrictFirestore point snapshots lack update_time.
        monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', revision, raising=False)
        if state in ('old_hidden', 'orphaned', 'wrong_owner', 'redirect'):
            rows[row]['deleted'] = True
        if state == 'old_marker':
            rows.pop(row)
        if state != 'orphaned':
            marker = ('users', 'other', tombstones.COLLECTION, cid) if state == 'wrong_owner' else mark
            rows[marker] = {'conversation_id': cid}
            if not state.startswith('old'):
                rows[marker]['owner_delete'] = condition.receipt()
        if state == 'redirect':
            rows[row]['sync_merged_into'] = 'elsewhere'
    database = StrictFirestore(rows)
    monkeypatch.setattr(tombstones, 'db', database)
    failure = (
        tombstones.ConversationRevisionUnavailable
        if state == 'missing_version'
        else tombstones.ConversationRevisionChanged
    )
    with pytest.raises(failure), tombstones.defer_batch_purges('u'):
        if path == 'record':
            tombstones.record_deletion(
                'u', cid, owes=tombstones.DeleteScope.EVERYTHING, condition=condition, voice_samples_too=True
            )
        else:
            tombstones.accept_deletion(
                'u',
                cid,
                firestore_client=database,
                legal_hold_deferred=True,
                condition=condition,
                voice_samples_too=True,
            )
    assert database.rows == rows


def test_conditional_interrupted_delete_without_a_runner_resumes_only_its_original_scope(monkeypatch):
    cid = 'primary'
    row = ('users', 'u', 'conversations', cid)
    mark = ('users', 'u', tombstones.COLLECTION, cid)
    revision = datetime(2026, 12, 26, 14, 15, 16, 123456, tzinfo=timezone.utc)
    condition = tombstones.DeleteCondition(revision, False, False)
    database = StrictFirestore(
        {
            row: {'deleted': True},
            mark: {'conversation_id': cid, 'owner_delete': condition.receipt(), tombstones.ERASES_VOICE_SAMPLES: False},
        }
    )
    monkeypatch.setattr(tombstones, 'db', database)
    monkeypatch.setattr('database.from_segments_chunks.purge_chunks', lambda *a, **kw: None)
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda *a, **kw: None)
    with pytest.raises(tombstones.ConversationRevisionChanged):
        tombstones.record_deletion(
            'u',
            cid,
            condition=tombstones.DeleteCondition(revision, True, False),
            owes=tombstones.DeleteScope.EVERYTHING,
        )
    assert tombstones.record_deletion('u', cid, condition=condition, owes=tombstones.DeleteScope.CONVERSATION) == {cid}
    assert database.rows[mark]['owner_delete'] == condition.receipt()
