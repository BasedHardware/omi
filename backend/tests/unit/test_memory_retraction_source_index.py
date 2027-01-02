"""Historical source index: retraction skips the legacy scan only when no live row can name the donor."""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import AlreadyExists, FailedPrecondition
from google.cloud import firestore
from google.cloud.firestore_v1.transforms import Increment

from database import conversation_sources, memories
from database.conversation_markers import ConversationMarkersUnavailable
from database import memory_source_index as msi
from utils.memory import memory_service as service_mod
from database import owner_data_registry
from database.legal_holds import LegalHoldActive, LegalHoldAuthorityUnavailable
from tests.unit.fixtures.canonical_memory_fakes import _FakeTransaction

UID = 'index-owner'
INDEX_PATH = ('users', UID, 'memory_state', msi.DOC)


@pytest.fixture(autouse=True)
def _no_declared_root_stores(monkeypatch):
    # The fakes here model users/{uid} only; test_owner_data_registry_emulator covers the declared stores.
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: ())


class _Snapshot:
    def __init__(self, data, update_time):
        self.exists = data is not None
        self._data = data
        self.update_time = update_time

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _Ref:
    def __init__(self, db, path):
        self.db = db
        self.path = path

    def collection(self, name):
        return _Collection(self.db, self.path + (name,))

    def get(self, *args, **kwargs):
        self.db.reads.append(self.path)
        return _Snapshot(self.db.docs.get(self.path), self.db.update_times.get(self.path))

    def _commit(self, data):
        if self.db.fail_writes_to == self.path:
            raise RuntimeError('index datastore unavailable')
        self.db.clock += 1
        self.db.docs[self.path] = data
        self.db.update_times[self.path] = self.db.clock

    def set(self, data, merge=False):
        writers = data.get('writers')
        if self.db.fail_release and isinstance(writers, Increment) and writers.value < 0:
            raise RuntimeError('release lost')
        current = dict(self.db.docs.get(self.path) or {}) if merge else {}
        for key, value in data.items():
            current[key] = current.get(key, 0) + value.value if isinstance(value, Increment) else value
        self._commit(current)

    def update(self, data, option=None):
        if self.path not in self.db.docs:
            raise memories.FirestoreNotFound('missing')
        if option is not None and option.last_update_time != self.db.update_times.get(self.path):
            raise FailedPrecondition('stale')
        merged = {**self.db.docs[self.path], **data}
        self._commit({key: value for key, value in merged.items() if value is not firestore.DELETE_FIELD})

    def create(self, data):
        if self.path in self.db.docs:
            raise AlreadyExists('exists')
        self._commit(dict(data))

    def delete(self):
        self.db.clock += 1
        self.db.docs.pop(self.path, None)


class _Collection:
    def __init__(self, db, path):
        self.db = db
        self.path = path

    def document(self, name):
        return _Ref(self.db, self.path + (name,))


class _Transaction(_FakeTransaction):
    def _begin(self, retry_id=None):
        super()._begin(retry_id)
        self.updates = []

    def update(self, ref, data):
        self.updates.append((ref, data))

    def _commit(self):
        super()._commit()
        for ref, data in self.updates:
            ref.update(data)


class _Db:
    def __init__(self):
        self.docs = {}
        self.update_times = {}
        self.reads = []
        self.clock = 0
        self.fail_writes_to = None
        self.fail_release = False

    def collection(self, name):
        return _Collection(self, (name,))

    def transaction(self):
        return _Transaction(self)

    @staticmethod
    def get_all(refs, **_kwargs):
        snapshots = [ref.get() for ref in refs]
        for ref, snapshot in zip(refs, snapshots):
            snapshot.id = ref.path[-1]
        return snapshots

    @staticmethod
    def write_option(*, last_update_time):
        return SimpleNamespace(last_update_time=last_update_time)


def _record(memory_id, conversation_id=None, evidence=(), **fields):
    memory = {
        'category': 'interesting',
        'edited': False,
        'manually_added': False,
        'user_review': None,
        'invalid_at': None,
        **fields,
    }
    return SimpleNamespace(
        memory=SimpleNamespace(
            id=memory_id,
            conversation_id=conversation_id,
            evidence=[SimpleNamespace(source_type=kind, source_id=source) for kind, source in evidence],
            **memory,
        )
    )


class _History:
    def __init__(self, records):
        self.records = records
        self.scans = 0
        self.during_scan = None

    def all_live(self, uid, *, include_inactive=False):
        assert uid == UID
        # The index must describe pages read after its epoch: never a memo replay.
        assert memories._historical_scan_memo.get() is None
        self.scans += 1
        if self.during_scan is not None:
            self.during_scan()
        return [
            record
            for record in self.records
            if include_inactive or (record.memory.user_review is not False and record.memory.invalid_at is None)
        ]


@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv(msi.ENV, raising=False)
    db = _Db()
    for row_id in ('legacy-1', 'legacy-2', 'legacy-3'):
        db.docs[('users', UID, 'memories', row_id)] = {'id': row_id}
    history = _History(
        [
            _record('legacy-1', 'conv-old'),
            _record('legacy-2', None, [('conversation', 'conv-evidence'), ('chat', 'chat-1')]),
            _record('legacy-3', None),
        ]
    )
    service = service_mod.MemoryService(db_client=db)
    service.history = history
    return SimpleNamespace(db=db, history=history, service=service)


def _ids(world, conversation_id):
    return msi.retraction_historical_ids(
        UID,
        conversation_id,
        scan=lambda: world.history.all_live(UID, include_inactive=True),
        fresh_pages=memories.historical_scan_memo_suspended,
        firestore_client=world.db,
    )


def _events(event, outcome):
    return msi.EVENTS.labels(event=event, outcome=outcome)._value.get()


def _scan_events():
    return Counter(
        {
            (sample.labels['event'], sample.labels['outcome']): sample.value
            for family in msi.EVENTS.collect()
            for sample in family.samples
            if sample.name.endswith('_total') and sample.labels['event'] in ('retraction_scan', 'unindexed_reason')
        }
    )


def _unindexed(reason, count=1):
    return {('retraction_scan', 'scanned_unindexed'): count, ('unindexed_reason', reason): count}


def test_first_retraction_scans_and_indexes_then_fresh_donors_skip_the_scan(world):
    before = _scan_events()

    assert _ids(world, 'donor-1') == []
    assert world.history.scans == 1
    stored = world.db.docs[INDEX_PATH]
    assert stored['row_epoch'] == stored['epoch'] == 0
    assert stored['key_count'] == 2
    # Content-free: short hashes only, never the conversation ids themselves.
    assert 'conv-old' not in stored['row_keys'] and 'chat-1' not in stored['row_keys']

    for donor in ('donor-2', 'donor-3', 'donor-4'):
        assert _ids(world, donor) == []
    assert world.history.scans == 1
    assert world.db.reads == [INDEX_PATH] * 4
    assert msi.read(UID, firestore_client=world.db).excludes('donor-5')
    assert _scan_events() - before == {**_unindexed('missing_index'), ('retraction_scan', 'skipped'): 3}


def test_donor_named_by_live_rows_is_still_scanned_and_matched(world):
    _ids(world, 'donor-1')
    before = _scan_events()

    assert _ids(world, 'conv-old') == ['legacy-1']
    assert _ids(world, 'conv-evidence') == ['legacy-2']
    # Non-conversation evidence never matches, so it is not indexed either.
    assert _ids(world, 'chat-1') == []
    assert world.history.scans == 3
    assert _scan_events() - before == {('retraction_scan', 'scanned_match'): 2, ('retraction_scan', 'skipped'): 1}


@pytest.fixture
def erased(world, monkeypatch):
    """Ids of the rows a retraction erased, and the suppressions it wrote first."""
    cleaned = []
    overrides = []
    monkeypatch.setattr(service_mod, 'retract_conversation_sourced_memories', lambda *a, **k: None)
    monkeypatch.setattr(service_mod, '_purge_required_canonical_projections', lambda *a, **k: None)
    monkeypatch.setattr(service_mod, 'purge_stale_review_conflicts_for_memories', lambda *a, **k: None)
    monkeypatch.setattr(service_mod, 'read_canonical_memory_item', lambda *a, **k: None)
    monkeypatch.setattr(service_mod, '_delete_historical_privacy_overrides', lambda *a, **k: None)
    monkeypatch.setattr(
        service_mod.HistoricalMemoryAdapter, 'cleanup', staticmethod(lambda uid, mid, **k: cleaned.append(mid))
    )
    monkeypatch.setattr(
        world.service, '_write_historical_overrides', lambda uid, ids, status: overrides.append(list(ids))
    )
    return SimpleNamespace(ids=cleaned, overrides=overrides)


def test_retraction_still_cleans_up_rows_of_an_indexed_donor(world, erased):
    world.service.retract_conversation_memories(UID, 'fresh-donor', claim_destructive_gate=False)
    world.service.retract_conversation_memories(UID, 'conv-old', claim_destructive_gate=False)

    assert world.history.scans == 2  # the fresh donor built the index; the named donor still scanned
    assert erased.ids == ['legacy-1']
    assert erased.overrides == [['legacy-1']]


ENDED = datetime(2026, 9, 1, tzinfo=timezone.utc)
INACTIVE = pytest.mark.parametrize('state', [{'user_review': False}, {'invalid_at': ENDED}], ids=['rejected', 'ended'])


@pytest.fixture
def deleted_conversations(monkeypatch):
    deleted = {'conv-old'}
    monkeypatch.setattr(service_mod, 'deletions_carried_out', lambda uid, ids, *, client: deleted & ids)
    return deleted


@INACTIVE
def test_an_inactive_row_is_erased_with_the_last_conversation_behind_it(world, erased, deleted_conversations, state):
    world.service._invalidate_prompt_cache = MagicMock()
    both = [('conversation', 'conv-old'), ('conversation', 'conv-other')]
    world.history.records = [
        _record('only-here', 'conv-old', **state),
        _record('only-in-evidence', None, [('conversation', 'conv-old'), ('chat', 'chat-1')], **state),
        _record('also-elsewhere', 'conv-old', both, **state),
        _record('unrelated', 'conv-other', **state),
    ]

    world.service.retract_conversation_memories(UID, 'conv-old', cascade_sources=frozenset({'conv-old'}))
    assert erased.ids == ['only-here', 'only-in-evidence']
    world.service._invalidate_prompt_cache.assert_called_once_with(UID)

    # Its owner deletes the other conversation too, so nothing holds the shared row any more.
    world.history.records = world.history.records[2:]
    deleted_conversations.add('conv-other')
    world.service.retract_conversation_memories(UID, 'conv-other', cascade_sources=frozenset({'conv-other'}))
    assert erased.ids[2:] == ['also-elsewhere', 'unrelated']


@INACTIVE
def test_cascade_covers_the_whole_recording_but_preserves_other_sources(world, erased, state):
    world.history.records = [
        _record('only-fragment', 'fragment', **state),
        _record('both', 'whole', [('conversation', 'fragment')], **state),
        _record('fragments', 'fragment', [('conversation', 'second')], **state),
        _record('shared', 'fragment', [('conversation', 'elsewhere')], **state),
        _record('own', 'fragment', edited=True, **state),
        _record('live', 'fragment'),
    ]
    world.db.docs[('users', UID, 'conversations', 'elsewhere')] = {'deleted': False}
    world.service.retract_conversation_memories(
        UID, 'whole', cascade_sources=frozenset({'whole', 'fragment', 'second'})
    )
    assert erased.ids == ['only-fragment', 'both', 'fragments']


@INACTIVE
def test_only_a_fragment_is_indexed_and_non_cascading_cleanup_preserves_it(world, erased, state):
    world.history.records = [_record('from-fragment', None, [('conversation', 'fragment')], **state)]
    world.service.retract_conversation_memories(UID, 'fragment', claim_destructive_gate=False)
    assert erased.ids == []
    assert msi.read(UID, firestore_client=world.db).excludes('whole')
    before = _scan_events()
    world.service.retract_conversation_memories(UID, 'whole', cascade_sources=frozenset({'whole', 'fragment'}))
    assert _scan_events() - before == {('retraction_scan', 'scanned_match'): 1}
    assert erased.ids == ['from-fragment']


@INACTIVE
@pytest.mark.parametrize('joined', [False, True])
@pytest.mark.parametrize('order', [('first', 'second'), ('second', 'first')])
def test_overlapping_developer_cascades_finish_one_at_a_time(world, erased, state, joined, order):
    first = 'fragment' if joined else 'first'
    world.history.records = [
        _record('shared', first, [('conversation', 'second')], **state),
        _record('shared-parent', first, [('conversation', 'first'), ('conversation', 'second')], **state),
    ]
    # Both intents committed. The first gate or audio phase could still fail on either request.
    for key in order:
        world.db.docs[('users', UID, 'conversations', key)] = {'deleted': False}
        world.db.docs[('users', UID, 'deleted_conversations', key)] = {}
    if joined:
        world.db.docs[('users', UID, 'conversations', first)] = {'deleted': True, 'sync_merged_into': 'first'}
    for key in order:
        sources = frozenset({key, first}) if key == 'first' else frozenset({key})
        world.service.retract_inactive_conversation_memories(UID, key, sources)
        assert erased.ids == ([] if key == order[0] else ['shared', 'shared-parent'])
        for source in sources:
            world.db.docs.pop(('users', UID, 'conversations', source))
            world.db.docs[('users', UID, 'deleted_conversations', source)] = {}


def test_a_deletion_counts_only_once_it_is_carried_out(world):
    records = {
        'deleted': {},
        'joined-another': {'sync_merged_into': 'deleted'},
        'on-hold': {'legal_hold_deferred': True},
        'merge-donor': {'kept_by_merge': True},
        'still-live': {},
        'held-cascade': {'legal_hold_deferred': True},
        'redirect': {},
        'marked-deleted': {},
    }
    for key, record in records.items():
        world.db.docs[('users', UID, 'deleted_conversations', key)] = record
    world.db.docs[('users', UID, 'conversations', 'still-live')] = {'deleted': False}
    world.db.docs[('users', UID, 'conversations', 'marked-deleted')] = {'deleted': True}
    world.db.docs[('users', UID, 'conversations', 'redirect')] = {'deleted': True, 'sync_merged_into': 'still-live'}
    ids = {*records, 'no-record', '..', 'not/an-id'}

    assert conversation_sources.deletions_carried_out(UID, ids, client=world.db) == {'deleted', 'marked-deleted'}

    world.db.get_all = MagicMock(side_effect=RuntimeError('datastore unavailable'))
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.deletions_carried_out(UID, ids, client=world.db)


@INACTIVE
def test_a_merge_leaves_inactive_rows_alone(world, erased, deleted_conversations, monkeypatch, state):
    monkeypatch.setattr(memories, 'detach_conversation', MagicMock(side_effect=AssertionError('detached')))
    world.history.records = [
        _record('live', 'conv-old'),
        _record('inactive', 'conv-old', **state),
        _record('edited', 'conv-old', edited=True, **state),
    ]

    world.service.retract_conversation_memories(UID, 'conv-old', claim_destructive_gate=False)

    assert erased.ids == ['live']


@INACTIVE
@pytest.mark.parametrize('own', ['edited', 'manually_added'])
def test_the_persons_own_words_stay_on_an_inactive_row(world, erased, deleted_conversations, monkeypatch, state, own):
    path = ('users', UID, 'memories', 'legacy-1')
    original = {'id': 'legacy-1', 'content': 'I live in Brooklyn', 'conversation_id': 'conv-old', own: True, **state}
    world.db.docs[path] = original.copy()
    world.history.records = [_record('legacy-1', 'conv-old', **{own: True}, **state)]
    detach = MagicMock(side_effect=AssertionError('detached'))
    monkeypatch.setattr(memories, 'detach_conversation', detach)
    world.service.retract_conversation_memories(UID, 'conv-old', cascade_sources=frozenset({'conv-old'}))
    detach.assert_not_called()
    assert erased.ids == erased.overrides == []
    assert world.db.docs[path] == original


def test_only_a_persons_delete_includes_inactive_rows_when_deciding_to_skip(monkeypatch):
    from utils.memory import retraction_scope as scope

    service = MagicMock()
    service.history.iter_all_live.side_effect = lambda uid, *, include_inactive: (
        [_record('inactive', 'conv-old', user_review=False)] if include_inactive else []
    )
    monkeypatch.setattr(scope, 'canonical_intake_is_fenced', lambda: True)
    monkeypatch.setattr(scope, 'canonical_commit_epoch', lambda *a, **kw: ('stable',))
    monkeypatch.setattr(scope, 'fetch_authoritative_product_memory_items_for_source', lambda *a, **kw: [])
    assert not scope.retraction_can_be_skipped(
        UID, 'conv-old', memory_service=service, db_client=None, cascade_sources=frozenset({'conv-old'})
    )
    assert not scope.retraction_can_be_skipped(
        UID, 'whole', memory_service=service, db_client=None, cascade_sources=frozenset({'whole', 'conv-old'})
    )
    assert scope.retraction_can_be_skipped(UID, 'conv-old', memory_service=service, db_client=None)


@INACTIVE
def test_no_inactive_row_is_erased_while_its_other_sources_are_unknown(world, erased, monkeypatch, state):
    def unavailable(*_args, **_kwargs):
        raise ConversationMarkersUnavailable('Conversation visibility unavailable')

    monkeypatch.setattr(service_mod, 'deletions_carried_out', unavailable)
    world.history.records = [_record('inactive', 'conv-old', [('conversation', 'other')], **state)]

    with pytest.raises(service_mod.MemoryBackingStoreUnavailable):
        world.service.retract_conversation_memories(UID, 'conv-old', cascade_sources=frozenset({'conv-old'}))
    assert erased.ids == erased.overrides == []


@INACTIVE
def test_a_legal_hold_keeps_inactive_rows(world, erased, deleted_conversations, state):
    world.db.docs[('legal_holds', UID)] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
    world.history.records = [_record('inactive', 'conv-old', **state)]

    with pytest.raises(LegalHoldActive):
        world.service.retract_conversation_memories(UID, 'conv-old', cascade_sources=frozenset({'conv-old'}))
    assert erased.ids == erased.overrides == []


@INACTIVE
def test_an_index_that_left_out_inactive_rows_is_not_trusted(world, state):
    before = _scan_events()
    world.history.records.append(_record('inactive', 'conv-inactive', **state))
    world.db.docs[INDEX_PATH] = {'epoch': 3, 'indexed_epoch': 3, 'keys': msi.source_key('conv-old'), 'writers': 0}

    assert _ids(world, 'conv-inactive') == ['inactive']
    assert _scan_events() - before == _unindexed('missing_index')
    stored = world.db.docs[INDEX_PATH]
    assert 'keys' not in stored and msi.source_key('conv-inactive') in stored['row_keys'].split(',')
    assert _ids(world, 'donor-1') == []
    assert world.history.scans == 1


def test_an_owner_cascade_cannot_use_the_ungated_merge_path(world, erased):
    with pytest.raises(ValueError, match='gate'):
        world.service.retract_conversation_memories(
            UID, 'conv-old', claim_destructive_gate=False, cascade_sources=frozenset({'conv-old'})
        )
    assert not erased.ids and not erased.overrides


@INACTIVE
def test_read_legacy_links_before_normalizing_the_api_payload(world, erased, state):
    base = {'uid': UID, 'content': 'x', 'category': 'interesting', 'created_at': ENDED, 'updated_at': ENDED, **state}
    rows = [
        {'id': 'old-link', 'memory_id': 'conv-old'},
        {'id': 'evidence-only', 'evidence': [{'conversation_id': 'conv-old'}]},
        {'id': 'another', 'conversation_id': 'conv-old', 'evidence': [{'conversation_id': 'live'}]},
        {'id': 'unresolved', 'conversation_id': 'conv-old', 'evidence': [{'conversation_id': 'conversations/other'}]},
        {'id': 'typed', 'category': 'manual', 'conversation_id': 'conv-old'},
        {'id': 'alias', 'conversation_id': 'conv-old', 'memory_id': 'alias'},
    ]
    slots = service_mod.HistoricalMemoryAdapter().adapt_scan_payloads(
        UID,
        [{**base, **row} for row in rows],
        [(ENDED, row['id']) for row in rows],
        device_scope_request=None,
        include_inactive=True,
    )
    world.history.records = [record for record, _ in slots]
    assert all(world.history.records)
    assert world.history.records[0].memory.memory_id == 'old-link'
    assert _ids(world, 'unused') == []
    assert not msi.read(UID, firestore_client=world.db).excludes('live')
    world.service.retract_conversation_memories(UID, 'conv-old', cascade_sources=frozenset({'conv-old'}))
    assert erased.ids == ['old-link', 'evidence-only', 'alias']


def test_unreadable_encrypted_evidence_refuses_the_destructive_scan():
    raw = {
        'id': 'row',
        'conversation_id': 'c',
        'data_protection_level': 'enhanced',
        'user_review': False,
        'evidence': 'unreadable ciphertext',
    }
    with pytest.raises(service_mod.MemoryBackingStoreUnavailable):
        service_mod.HistoricalMemoryAdapter().adapt_scan_payloads(
            UID, [raw], [(ENDED, 'row')], device_scope_request=None, include_inactive=True
        )


@pytest.mark.parametrize('status', ['hidden', 'superseded'])
def test_an_inactive_canonical_copy_keeps_its_projections(world, erased, monkeypatch, status):
    world.history.records = [_record('copy', 'conv-old', user_review=False)]

    def read(uid, key, *, db_client, include_inactive=False):
        assert key == 'copy' and include_inactive
        return SimpleNamespace(status=status)

    monkeypatch.setattr(service_mod, 'read_canonical_memory_item', read)
    purge = MagicMock()
    monkeypatch.setattr(service_mod, '_purge_required_canonical_projections', purge)
    world.service.retract_conversation_memories(UID, 'conv-old', cascade_sources=frozenset({'conv-old'}))
    assert erased.ids == ['copy'] and erased.overrides == []
    purge.assert_not_called()


def test_empty_owner_does_not_start_source_reads(world):
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.deletions_carried_out('', {'conv-old'}, client=world.db)
    assert not world.db.reads


@pytest.mark.parametrize('hold,refusal', [(True, LegalHoldActive), (False, LegalHoldAuthorityUnavailable)])
def test_historical_delete_verifies_authority_inside_its_transaction(world, hold, refusal):
    ref = world.db.collection('users').document(UID).collection('memories').document('legacy-1')
    if hold:
        world.db.docs[('legal_holds', UID)] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
    with pytest.raises(refusal):
        memories._delete_memory_transaction(world.db.transaction(), world.db, ref, UID, 'lost')
    assert ref.get().exists


def test_only_an_explicit_scan_returns_inactive_rows():
    at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    base = {'uid': UID, 'content': 'x', 'category': 'interesting', 'created_at': at, 'updated_at': at}
    rows = [
        {**base, 'id': 'live'},
        {**base, 'id': 'rejected', 'user_review': False},
        {**base, 'id': 'ended', 'invalid_at': ENDED},
    ]

    def scan(**options):
        slots = service_mod.HistoricalMemoryAdapter().adapt_scan_payloads(
            UID, [dict(row) for row in rows], [(at, row['id']) for row in rows], device_scope_request=None, **options
        )
        return [record.memory for record, _cursor in slots if record is not None]

    assert [memory.id for memory in scan()] == ['live']
    assert [(m.id, m.user_review, m.invalid_at) for m in scan(include_inactive=True)] == [
        ('live', None, None),
        ('rejected', False, None),
        ('ended', None, ENDED),
    ]


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sidecar.yaml', 'cloud_run_gmp_backend_sync.yaml'])
def test_normal_and_deferred_deletion_export_one_aggregate_counter(profile):
    from scripts.check_prometheus_gmp_keep import kept, profile_rules

    rules = profile_rules((Path(__file__).resolve().parents[2] / 'deploy' / profile).read_text())
    metric = memories.MEMORY_KEPT_ON_CONVERSATION_DELETION_TOTAL
    (total,) = [s for family in metric.collect() for s in family.samples if s.name.endswith('_total')]
    assert total.labels == {}
    assert kept(rules, total.name)


def test_detaching_a_kept_row_removes_the_conversation_and_what_was_extracted_from_it(world):
    kept = memories.MEMORY_KEPT_ON_CONVERSATION_DELETION_TOTAL
    before = kept._value.get()
    path = ('users', UID, 'memories', 'legacy-1')
    world.db.docs[path] = {
        'id': 'legacy-1',
        'content': 'I live in Brooklyn',
        'edited': True,
        'conversation_id': 'conv-old',
        'memory_id': 'conv-old',
        'headline': 'Lives in Boston',
        'arguments': {'city': 'Boston'},
        'capture_device_ids': ['pendant-1'],
        'evidence': [
            {'evidence_id': 'ev-1', 'source_type': 'conversation', 'source_id': 'conv-old'},
            {'evidence_id': 'ev-2', 'source_type': 'conversation', 'source_id': 'conv-other'},
        ],
    }

    memories.detach_conversation(UID, 'legacy-1', 'conv-old', gate_token=None, firestore_client=world.db)
    memories.detach_conversation(UID, 'legacy-1', 'conv-old', gate_token=None, firestore_client=world.db)
    assert kept._value.get() == before + 1

    row = world.db.docs[path]
    assert row['content'] == 'I live in Brooklyn'
    assert row['capture_device_ids'] == ['pendant-1']  # the other conversation still backs the row
    assert [entry['evidence_id'] for entry in row['evidence']] == ['ev-2']
    assert 'conv-old' not in str(row) and 'Boston' not in str(row)


def test_detaching_a_kept_row_leaves_its_link_to_another_conversation(world):
    path = ('users', UID, 'memories', 'legacy-1')
    world.db.docs[path] = {
        'id': 'legacy-1',
        'conversation_id': 'conv-other',
        'capture_device_ids': ['pendant-1'],
        'evidence': [{'evidence_id': 'ev-1', 'source_type': 'conversation', 'source_id': 'conv-old'}],
    }

    memories.detach_conversation(UID, 'legacy-1', 'conv-old', gate_token=None, firestore_client=world.db)

    assert world.db.docs[path]['conversation_id'] == 'conv-other'
    assert world.db.docs[path]['evidence'] == []
    assert world.db.docs[path]['capture_device_ids'] == []


@pytest.mark.parametrize(
    'gate_token, hold, refusal', [('lost', False, LegalHoldAuthorityUnavailable), (None, True, LegalHoldActive)]
)
def test_detaching_without_authority_writes_nothing(world, gate_token, hold, refusal):
    kept = memories.MEMORY_KEPT_ON_CONVERSATION_DELETION_TOTAL
    before = kept._value.get()
    path = ('users', UID, 'memories', 'legacy-1')
    world.db.docs[path] = {'id': 'legacy-1', 'conversation_id': 'conv-old'}
    if hold:
        world.db.docs[('legal_holds', UID)] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}

    with pytest.raises(refusal):
        memories.detach_conversation(UID, 'legacy-1', 'conv-old', gate_token=gate_token, firestore_client=world.db)

    assert world.db.docs[path]['conversation_id'] == 'conv-old'
    assert kept._value.get() == before


def test_detaching_a_kept_encrypted_row_keeps_it_encrypted(world):
    path = ('users', UID, 'memories', 'legacy-1')
    plain = {
        'id': 'legacy-1',
        'content': 'I live in Brooklyn',
        'conversation_id': 'conv-old',
        'data_protection_level': 'enhanced',
        'evidence': [
            {'evidence_id': 'ev-1', 'source_type': 'conversation', 'source_id': 'conv-old'},
            {'evidence_id': 'ev-2', 'source_type': 'conversation', 'source_id': 'conv-other'},
        ],
    }
    world.db.docs[path] = memories._encrypt_memory_data(plain, UID)

    memories.detach_conversation(UID, 'legacy-1', 'conv-old', gate_token=None, firestore_client=world.db)

    row = world.db.docs[path]
    assert 'Brooklyn' not in str(row) and 'conv-other' not in str(row)
    read = memories._prepare_memory_for_read(dict(row), UID)
    assert read['content'] == 'I live in Brooklyn'
    assert [entry['source_id'] for entry in read['evidence']] == ['conv-other']


def test_a_write_that_can_add_a_source_invalidates_the_index(world):
    _ids(world, 'donor-1')
    world.history.records.append(_record('legacy-4', 'conv-new'))
    world.db.docs[('users', UID, 'memories', 'legacy-4')] = {'id': 'legacy-4'}

    # A real decorated writer bumps the epoch before and after its write.
    memories.change_memory_visibility(UID, 'legacy-4', 'private', firestore_client=world.db)
    assert world.db.docs[INDEX_PATH]['epoch'] == 2

    before = _scan_events()
    assert _ids(world, 'conv-new') == ['legacy-4']
    assert _scan_events() - before == _unindexed('epoch_mismatch')
    assert world.history.scans == 2
    assert world.db.docs[INDEX_PATH]['row_epoch'] == 2
    assert _ids(world, 'donor-2') == []
    assert world.history.scans == 2


def test_deletes_keep_the_index_valid_because_they_only_shrink_it(world):
    _ids(world, 'donor-1')
    memories.delete_memory(UID, 'legacy-1', firestore_client=world.db)

    assert world.db.docs[INDEX_PATH]['epoch'] == 0
    assert _ids(world, 'donor-2') == []
    assert world.history.scans == 1


def test_failed_pre_write_bump_aborts_the_write(world):
    world.db.fail_writes_to = INDEX_PATH
    with pytest.raises(RuntimeError):
        memories.change_memory_visibility(UID, 'legacy-1', 'private', firestore_client=world.db)
    assert 'visibility' not in world.db.docs[('users', UID, 'memories', 'legacy-1')]


def test_write_during_the_scan_prevents_storing_a_stale_index(world):
    _ids(world, 'donor-1')
    msi.bump(UID, world.db, 0)  # stale existing index
    raced = _events('build', 'raced')
    world.history.during_scan = lambda: msi.bump(UID, world.db, 0)

    assert _ids(world, 'donor-2') == []
    assert _events('build', 'raced') - raced == 1
    world.history.during_scan = None
    assert _ids(world, 'donor-3') == []
    assert world.history.scans == 3  # the raced build was never trusted


def test_first_build_loses_to_a_writer_that_created_the_document(world):
    before = _scan_events()
    raced = _events('build', 'raced')
    world.history.during_scan = lambda: msi.bump(UID, world.db, 0)

    assert _ids(world, 'donor-1') == []
    assert _events('build', 'raced') - raced == 1
    assert 'row_keys' not in world.db.docs[INDEX_PATH]
    world.history.during_scan = None
    assert _ids(world, 'donor-2') == []
    assert _scan_events() - before == _unindexed('missing_index', count=2)


def test_kill_switch_scans_every_time_without_touching_the_index(world, monkeypatch):
    before = _scan_events()
    monkeypatch.setenv(msi.ENV, 'off')
    for donor in ('donor-1', 'donor-2'):
        assert _ids(world, donor) == []
    assert world.history.scans == 2
    assert INDEX_PATH not in world.db.docs
    assert INDEX_PATH not in world.db.reads
    assert _scan_events() - before == {('retraction_scan', 'scanned_disabled'): 2}


def test_unreadable_index_falls_back_to_the_scan(world, monkeypatch):
    before = _scan_events()

    def broken(*_args, **_kwargs):
        raise RuntimeError('index unavailable')

    monkeypatch.setattr(msi, 'read', broken)
    assert _ids(world, 'conv-old') == ['legacy-1']
    assert world.history.scans == 1
    assert _scan_events() - before == {('retraction_scan', 'scanned_read_failed'): 1}


def test_unfinished_scan_does_not_count_a_reason(world):
    before = _scan_events()
    world.history.during_scan = MagicMock(side_effect=RuntimeError('scan failed'))
    with pytest.raises(RuntimeError, match='scan failed'):
        _ids(world, 'conv-old')
    assert _scan_events() == before
    assert INDEX_PATH not in world.db.docs


def test_completed_scan_counts_its_reason_even_when_build_fails(world):
    before = _scan_events()
    world.db.fail_writes_to = INDEX_PATH
    assert _ids(world, 'conv-old') == ['legacy-1']
    assert INDEX_PATH not in world.db.docs
    assert _scan_events() - before == _unindexed('missing_index')


@pytest.mark.parametrize(
    'fields, rebuilt',
    [
        ({'writers': True}, False),
        ({'writers': 'invalid'}, False),
        ({'writers': -1}, True),
        ({'row_keys': []}, True),
        ({'row_epoch': None}, True),
        ({'epoch': 'invalid'}, True),
    ],
)
def test_malformed_index_is_not_reported_as_a_writer_or_epoch_mismatch(world, fields, rebuilt):
    before = _scan_events()
    world.db.docs[INDEX_PATH] = {'epoch': 2, 'row_epoch': 1, 'row_keys': '', 'writers': 0, **fields}
    assert _ids(world, 'conv-old') == ['legacy-1']
    assert _scan_events() - before == _unindexed('malformed')
    assert ('built_at' in world.db.docs[INDEX_PATH]) is rebuilt


def test_oversized_index_is_not_stored(world, monkeypatch):
    monkeypatch.setattr(msi, 'MAX_KEYS', 1)
    _ids(world, 'donor-1')
    assert INDEX_PATH not in world.db.docs
    _ids(world, 'donor-2')
    assert world.history.scans == 2


def test_scan_during_an_in_flight_writer_is_never_stored(world):
    before = _scan_events()
    writer_active = _events('build', 'writer_active')
    msi.bump(UID, world.db, 1)  # a writer claimed and is mid-write

    assert _ids(world, 'donor-1') == []
    assert _events('build', 'writer_active') - writer_active == 1
    assert _scan_events() - before == _unindexed('writer_active')
    assert 'row_keys' not in world.db.docs[INDEX_PATH]


def test_lost_writer_release_keeps_the_owner_on_the_full_scan(world):
    _ids(world, 'donor-1')
    world.db.fail_release = True
    memories.change_memory_visibility(UID, 'legacy-1', 'private', firestore_client=world.db)
    world.db.fail_release = False
    assert world.db.docs[INDEX_PATH]['writers'] == 1

    # No build may claim the post-write state: a lost release and a write still
    # in flight look the same, so the counter is never reset by a reader.
    before = _scan_events()
    for donor in ('donor-2', 'donor-3', 'donor-4'):
        assert _ids(world, donor) == []
    assert world.history.scans == 4
    assert _scan_events() - before == _unindexed('writer_active', count=3)
    assert world.db.docs[INDEX_PATH]['writers'] == 1

    # Deleting the document is the operator recovery; the next scan rebuilds.
    del world.db.docs[INDEX_PATH]
    _ids(world, 'donor-5')
    assert _ids(world, 'donor-6') == []
    assert world.history.scans == 5


def test_subject_reassignment_holds_the_fence(monkeypatch):
    from database import entities

    bumps = []
    monkeypatch.setattr(entities.kg_db, 'db', MagicMock())
    monkeypatch.setattr(msi, 'bump', lambda uid, _client, writers: bumps.append(writers))
    monkeypatch.setattr(entities.memory_ledger, 'append_commit', lambda *a, **k: bumps.append('commit') or 'ok')

    assert entities.reassign_fact_subject(UID, 'fact-1', None, 'person:p1') == 'ok'
    assert bumps == [1, 'commit', -1]


def test_account_wipe_drops_a_late_index_document(monkeypatch):
    from database import batch_pipeline_purge, user_data_deletion

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, '_creator_drafts', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'reviewed_app_ids_by_uid', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: MagicMock())
    monkeypatch.setattr(user_data_deletion, 'read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    deleted = []
    user_ref = SimpleNamespace(
        get=lambda: SimpleNamespace(exists=False),
        collections=lambda: [],
        collection=lambda name: SimpleNamespace(
            document=lambda doc: SimpleNamespace(delete=lambda: deleted.append((name, doc))),
            list_documents=lambda: iter(()),
        ),
    )
    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda uid: user_ref))
    retirements = []
    monkeypatch.setattr(
        user_data_deletion,
        'purge_finalization_jobs',
        lambda uid, client: retirements.append((uid, client)),
    )
    user_data_deletion.purge_user_subtree(UID, client, lambda *a, **k: None)
    assert retirements == [(UID, client)]
    assert ('memory_state', msi.DOC) in deleted
    assert ('memory_state', user_data_deletion.RELEASED_MEMORY_CHANGE_HEAD) in deleted


@pytest.mark.parametrize('root_exists', [False, True])
def test_account_wipe_erases_head_recreated_after_state_collection(monkeypatch, root_exists):
    from database import batch_pipeline_purge, user_data_deletion

    # The fake records the erasure order. The default-on root deletion
    # transaction is exercised by the real Firestore writer suite.
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)
    monkeypatch.setattr(user_data_deletion, '_creator_owned_apps', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, '_creator_drafts', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'reviewed_app_ids_by_uid', lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: MagicMock())
    monkeypatch.setattr(user_data_deletion, 'read_preserved_plugin_app_ids', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    memory_head = ('memory_state', user_data_deletion.RELEASED_MEMORY_CHANGE_HEAD)
    list_heads = (('list_serving_versions', 'conversations'), ('list_serving_versions', 'action_items'))
    rows = {memory_head, *list_heads}
    events = []

    def delete_document(collection, document):
        path = (collection, document)
        events.append(path)
        rows.discard(path)

    user_ref = SimpleNamespace(
        get=lambda: SimpleNamespace(exists=root_exists),
        collections=lambda: [
            SimpleNamespace(id='memory_state'),
            SimpleNamespace(id='list_serving_versions'),
            SimpleNamespace(id='memories'),
            SimpleNamespace(id='conversations'),
        ],
        collection=lambda name: SimpleNamespace(
            id=name,
            document=lambda doc: SimpleNamespace(delete=lambda: delete_document(name, doc)),
            list_documents=lambda: iter(()),
        ),
        delete=lambda: events.append('root'),
    )

    def erase(sub, **kwargs):
        events.append(sub.id)
        if sub.id in {'memory_state', 'list_serving_versions'}:
            rows.difference_update({path for path in rows if path[0] == sub.id})
        elif sub.id == 'memories':
            rows.add(memory_head)
        elif sub.id == 'conversations':
            rows.update(list_heads)

    client = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda uid: user_ref))
    retirements = []
    monkeypatch.setattr(
        user_data_deletion,
        'purge_finalization_jobs',
        lambda uid, client: retirements.append((uid, client)),
    )
    assert user_data_deletion.purge_user_subtree(UID, client, erase)['status'] == 'ok'
    assert retirements == [(UID, client)]
    assert not rows
    assert events == [
        'memory_state',
        'list_serving_versions',
        'memories',
        'conversations',
        'recording_facts',
        ('memory_state', msi.DOC),
        memory_head,
        *list_heads,
        ('people_meta', 'generation'),
    ] + (['root'] if root_exists else [])


def test_scan_inside_a_memo_scope_reads_fresh_pages(world, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"historical_scan_memo":100}')
    with memories.historical_scan_memo_scope(UID):
        assert memories._historical_scan_memo.get() is not None
        assert _ids(world, 'donor-1') == []
        assert memories._historical_scan_memo.get() is not None
    assert world.history.scans == 1
