"""Flatten absorb under a real Firestore SDK transaction with mocked RPCs.

The mocked transport applies commits to the world's strict store and can inject
a real competing transaction (the production absorb or the production sync
assignment) plus ``Aborted`` before the first commit, so the SDK's own retry
path re-runs the callback against the changed rows — the fixture models RPC
ordering, never server-side contention resolution. No credentials or network.
All text is synthetic.
"""

from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import Aborted
from google.cloud import firestore
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import BatchGetDocumentsResponse, CommitResponse, Document

from config import conversation_smart_merge as config
from database import conversations as conversations_db
from database import smart_merge as smart_merge_db
from tests.unit.test_conversation_smart_merge import UID, World
from tests.unit.fixtures.offline_firestore_sdk import OfflineFirestoreClient
from tests.unit.test_conversation_smart_merge_flatten import _seed_index, _sync_chunk
from utils.sync import bridge
from utils.sync.assignment import assign_in_transaction


def _setup_pair(world):
    world.add('p', 0, 10)
    world.add('n', 15, 10)
    for gid in ('g1', 'g2'):
        world.add(gid, 5, 5)
        world.raw(gid).update(
            {
                'deleted': True,
                'discarded': True,
                'sync_merged_into': 'n',
                'sync_content_revision': 3,
            }
        )
    world.raw('n')['sync_merged_from'] = ['g1', 'g2']
    world.raw('n')['sync_content_revision'] = 7
    world.raw('p')['sync_content_revision'] = 2


@pytest.fixture
def sdk_world(monkeypatch):
    monkeypatch.setenv(config.SMART_MERGE_MODE_ENV, 'off')
    monkeypatch.delenv(config.SMART_MERGE_AUDIT_ENV, raising=False)
    monkeypatch.delenv(config.SMART_MERGE_FLATTEN_ENV, raising=False)
    world = World(monkeypatch)
    _setup_pair(world)
    client = OfflineFirestoreClient(project='synthetic-flatten-sdk-test')
    api = MagicMock()
    client._firestore_api_internal = api
    monkeypatch.setattr(smart_merge_db, 'get_firestore_client', lambda: client)
    committed, rollbacks = [], []
    state = SimpleNamespace(compete=None, aborted=False, abort_on=None)

    def _absorb_writes(writes):
        return any(
            write.update.name.endswith('/conversations/n') and 'deleted' in write.update.fields for write in writes
        )

    def begin(**kwargs):
        return SimpleNamespace(transaction=f'txn-{api.begin_transaction.call_count}'.encode())

    def batch_get(*, request, **kwargs):
        out = []
        for name in request['documents']:
            path = tuple(name.split('/documents/', 1)[1].split('/'))
            row = world.store.rows.get(path)
            out.append(
                BatchGetDocumentsResponse(missing=name)
                if row is None
                else BatchGetDocumentsResponse(found=Document(name=name, fields=_helpers.encode_dict(row)))
            )
        return iter(out)

    def commit(*, request, **kwargs):
        abort_on = state.abort_on or _absorb_writes
        if state.compete is not None and abort_on(request['writes']) and not state.aborted:
            state.aborted = True
            state.compete()
            raise Aborted('synthetic conflict before commit')
        committed.append(request)
        for write in request['writes']:
            path = tuple(write.update.name.split('/documents/', 1)[1].split('/'))
            data = _helpers.decode_dict(write.update.fields, client)
            if write.update_mask.field_paths:
                world.store.rows.setdefault(path, {}).update(data)
            else:
                world.store.rows[path] = data
        return CommitResponse(commit_time=datetime.now(timezone.utc))

    api.begin_transaction.side_effect = begin
    api.batch_get_documents.side_effect = batch_get
    api.commit.side_effect = commit
    api.rollback.side_effect = lambda *, request, **kw: rollbacks.append(request['transaction'])
    return SimpleNamespace(world=world, client=client, api=api, state=state, committed=committed, rollbacks=rollbacks)


def _chunk(cid, start_min, minutes=2):
    return _sync_chunk(cid, start_min, minutes=minutes)


def _sdk_assign(test, incoming, *, target_id=None):
    """The production sync intake inside a real SDK transaction (mocked RPCs)."""
    client, world = test.client, test.world
    transaction = client.transaction()

    @firestore.transactional
    def attempt(txn):
        return assign_in_transaction(
            txn,
            client.collection('users').document(UID),
            incoming,
            candidate_id=None,
            target_id=target_id,
            decode=lambda raw: world.get(UID, raw['id']),
            encode=lambda row: conversations_db.encode_conversation_for_write(UID, row, 'enhanced'),
            invalidate=lambda payload: None,
        )

    return attempt(transaction)


def _path(cid):
    return ('users', UID, 'conversations', cid)


def _committed_writes(test):
    return [write for request in test.committed for write in request['writes']]


def _visible(world):
    return sorted(
        key[-1] for key, row in world.store.rows.items() if key[:3] == _path('x')[:3] and not row.get('deleted')
    )


def test_sync_commit_aborted_by_real_absorb_retries_into_survivor(sdk_world):
    """A sync commit racing a real smart absorb retries onto the survivor.

    The first sync attempt reads n as its live target; the real absorb then
    commits the n->p flatten (n and g1/g2 repointed) before the sync commit is
    Aborted. The SDK retry re-reads, follows the one-hop redirect, and appends
    to p — no write from the first attempt is ever committed.
    """
    test = sdk_world
    world = test.world
    test.state.abort_on = lambda writes: any(
        write.update.name.endswith('/conversations/n') and 'deleted' not in write.update.fields for write in writes
    )
    test.state.compete = lambda: world.finish('n')
    start_ids = {seg['id'] for cid in ('p', 'n') for seg in world.transcript(cid)}

    result, created, _ = _sdk_assign(test, _chunk('wal-race', 26), target_id='n')

    assert test.state.aborted
    assert test.api.begin_transaction.call_count >= 2
    assert result['id'] == 'p' and not created
    assert _visible(world) == ['p']
    for cid in ('n', 'g1', 'g2'):
        assert world.raw(cid)['sync_merged_into'] == 'p'
    assert world.raw('n')['smart_merge']['role'] == 'donor'
    audits = [key for key in world.store.rows if key[:3] == ('users', UID, 'smart_merge_audit')]
    assert [key[-1] for key in audits] == ['n']
    ids = [segment['id'] for segment in world.transcript('p')]
    expected = start_ids | {'wal-race-seg'}
    assert set(ids) == expected
    assert len(ids) == len(expected)


@pytest.mark.parametrize('deleted', ['n', 'p'])
def test_absorb_commit_aborted_by_a_delete_reads_the_deletion_record_again(sdk_world, deleted):
    """Both deletion records are read under the absorb transaction, so a delete racing its commit wins the retry."""
    test = sdk_world
    world = test.world
    record = ('users', UID, 'deleted_conversations', deleted)
    test.state.compete = lambda: world.store.rows.update({record: {'conversation_id': deleted}})
    before = {cid: world.transcript(cid) for cid in ('p', 'n')}

    assert world.finish('n') is False

    assert test.state.aborted
    names = [
        (request['transaction'], name)
        for call in test.api.batch_get_documents.call_args_list
        for request in [call.kwargs['request']]
        for name in request['documents']
        if '/deleted_conversations/' in name
    ]
    # The offer also checks the flattened parts. The commit must independently fence all four.
    reads = [(txn, name.rsplit('/', 1)[1]) for txn, name in names]
    assert {cid for txn, cid in reads if txn} == {'n', 'p', 'g1', 'g2'}
    assert all(txn for txn, cid in reads if cid in {'n', 'p'})
    assert len({txn for txn, cid in reads if cid == deleted}) == 2
    assert not any('deleted' in write.update.fields for write in _committed_writes(test))
    assert {cid: world.transcript(cid) for cid in ('p', 'n')} == before
    assert _visible(world) == ['n', 'p']


def test_absorb_commit_aborted_by_real_sync_rejects_then_converges(sdk_world):
    """A real sync append landing mid-absorb fences the stale plan, then replay converges.

    The competing assignment is the production ``assign_in_transaction``: it
    appends a WAL chunk to n and bumps ``sync_content_revision`` before the
    absorb commit is Aborted. The retried attempt re-reads n at the new
    revision, rejects with ``flatten_content_changed``, and commits nothing; a
    fresh finish re-plans against the post-append state and merges once, so the
    survivor carries every segment id — including the racing chunk — exactly once.
    """
    test = sdk_world
    world = test.world
    test.state.compete = lambda: _sdk_assign(test, _chunk('wal-race-2', 20), target_id='n')
    start_ids = {seg['id'] for cid in ('p', 'n') for seg in world.transcript(cid)}

    assert world.finish('n') is False
    assert test.state.aborted
    donor_writes = [w for w in _committed_writes(test) if w.update.name.endswith('/conversations/n')]
    assert not any('deleted' in w.update.fields for w in donor_writes)
    assert not world.raw('n').get('smart_merge')
    assert not world.raw('n').get('deleted')

    assert world.finish('n') is True
    assert _visible(world) == ['p']
    for cid in ('n', 'g1', 'g2'):
        assert world.raw(cid)['sync_merged_into'] == 'p'
    absorb_writes = [
        w
        for w in _committed_writes(test)
        if w.update.name.endswith('/conversations/n') and 'deleted' in w.update.fields
    ]
    assert len(absorb_writes) == 1
    audits = [key for key in world.store.rows if key[:3] == ('users', UID, 'smart_merge_audit')]
    assert [key[-1] for key in audits] == ['n']
    ids = [segment['id'] for segment in world.transcript('p')]
    expected = start_ids | {'wal-race-2-seg'}
    assert set(ids) == expected
    assert len(ids) == len(expected)


@pytest.fixture
def sdk_bridge_world(sdk_world, monkeypatch):
    test = sdk_world
    world = test.world
    world.add('d', 21, 2, sync_content_revision=1, structured={})
    _seed_index(world, 'd')
    for cid in ('p', 'n', 'd'):
        world.raw(cid)['private_cloud_sync_enabled'] = True
    test.start_ids = {seg['id'] for cid in ('p', 'n', 'd') for seg in world.transcript(cid)}
    monkeypatch.setattr(bridge, 'retract_sync_bridge_source', world.retract)
    monkeypatch.setattr(
        bridge, 'copy_sync_bridge_audio', lambda uid, source, target: world.copied.append((source, target))
    )
    return test


def test_sync_bridge_absorb_aborted_by_smart_merge_retries_one_hop(sdk_bridge_world):
    test = sdk_bridge_world
    world = test.world
    test.state.abort_on = lambda writes: any(
        write.update.name.endswith('/conversations/n') and 'deleted' not in write.update.fields for write in writes
    )
    test.state.compete = lambda: world.finish('n')

    result, created, _ = _sdk_assign(test, _chunk('wal-bridge-race', 21), target_id='n')

    assert test.state.aborted
    assert test.api.begin_transaction.call_count >= 2
    assert result['id'] == 'p' and not created
    assert _visible(world) == ['p']
    for cid in ('n', 'g1', 'g2', 'd'):
        assert world.raw(cid)['sync_merged_into'] == 'p'
    assert sorted(world.get(UID, 'p')['sync_merged_from']) == ['d', 'g1', 'g2', 'n']
    ids = [segment['id'] for segment in world.transcript('p')]
    expected = test.start_ids | {'wal-bridge-race-seg'}
    assert set(ids) == expected
    assert len(ids) == len(expected)
    audits = [key for key in world.store.rows if key[:3] == ('users', UID, 'smart_merge_audit')]
    assert [key[-1] for key in audits] == ['n']

    bridge.finish_sync_bridges(UID, 'p')
    pairs = set(world.copied)
    assert pairs == {('n', 'p'), ('g1', 'p'), ('g2', 'p'), ('d', 'p')}
    assert len(world.copied) == len(pairs)
    bridge.finish_sync_bridges(UID, 'p')
    assert set(world.copied) == pairs
    assert len(world.copied) == len(pairs)


def test_smart_merge_aborted_by_sync_bridge_absorb_converges(sdk_bridge_world):
    test = sdk_bridge_world
    world = test.world

    def competing_absorb_and_drain():
        _sdk_assign(test, _chunk('wal-bridge-race-2', 21), target_id='n')
        bridge.finish_sync_bridges(UID, 'n')

    test.state.compete = competing_absorb_and_drain

    assert world.finish('n') is False
    assert test.state.aborted
    donor_writes = [w for w in _committed_writes(test) if w.update.name.endswith('/conversations/n')]
    assert not any('deleted' in w.update.fields for w in donor_writes)

    assert world.finish('n') is True
    assert _visible(world) == ['p']
    for cid in ('n', 'g1', 'g2', 'd'):
        assert world.raw(cid)['sync_merged_into'] == 'p'
    assert sorted(world.get(UID, 'p')['sync_merged_from']) == ['d', 'g1', 'g2', 'n']
    ids = [segment['id'] for segment in world.transcript('p')]
    expected = test.start_ids | {'wal-bridge-race-2-seg'}
    assert set(ids) == expected
    assert len(ids) == len(expected)
    audits = [key for key in world.store.rows if key[:3] == ('users', UID, 'smart_merge_audit')]
    assert [key[-1] for key in audits] == ['n']
    absorb_writes = [
        w
        for w in _committed_writes(test)
        if w.update.name.endswith('/conversations/n') and 'deleted' in w.update.fields
    ]
    assert len(absorb_writes) == 1

    bridge.finish_sync_bridges(UID, 'p')
    bridge.finish_sync_bridges(UID, 'p')
    pairs = world.copied
    assert len(pairs) == len(set(pairs))
    assert {source for source, target in pairs if target == 'p'} == {'n', 'g1', 'g2', 'd'}
    assert {source for source, target in pairs if target == 'n'} == {'g1', 'g2', 'd'}


def test_admitted_bridge_observation_only_after_smart_absorb_commit(sdk_world, monkeypatch, caplog):
    test = sdk_world
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_ENABLED', 'true')
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', UID)
    monkeypatch.setenv('SYNC_LINEAGE_LIVE_DEDUPE_ENABLED', 'true')
    test.world.raw('p')['sync_live_target'] = True

    def aborted_attempt():
        assert not [r for r in caplog.records if 'stage=bridge' in r.message]

    test.state.compete = aborted_attempt
    with caplog.at_level(logging.INFO):
        assert test.world.finish('n') is True
    assert test.state.aborted
    lines = [r.message for r in caplog.records if 'stage=bridge' in r.message]
    assert len(lines) == 1 and 'operation=smart_absorb' in lines[0]
    assert 'outcome=bridge_clear' in lines[0]
    with caplog.at_level(logging.INFO):
        test.world.finish('n')
    assert len([r for r in caplog.records if 'stage=bridge' in r.message]) == 1


def test_admitted_bridge_observation_only_after_assignment_commit(sdk_bridge_world, monkeypatch, caplog):
    test = sdk_bridge_world
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_ENABLED', 'true')
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', UID)
    monkeypatch.setenv('SYNC_LINEAGE_LIVE_DEDUPE_ENABLED', 'true')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'off')
    test.world.raw('n')['sync_live_target'] = True
    monkeypatch.setattr(conversations_db, 'find_sync_live_overlap_candidates', lambda *a, **kw: ())
    monkeypatch.setattr(conversations_db, 'index_sync_assignment', lambda *a, **kw: None)
    test.state.abort_on = lambda writes: any(write.update.name.endswith('/conversations/d') for write in writes)

    def aborted_attempt():
        assert not [r for r in caplog.records if 'stage=bridge' in r.message]

    test.state.compete = aborted_attempt
    with caplog.at_level(logging.INFO):
        row, _, _ = conversations_db.assign_sync_conversation(
            UID, _chunk('later', 23), target_id='n', firestore_client=test.client
        )
    assert test.state.aborted
    assert '_sync_lineage_bridge' not in row
    lines = [r.message for r in caplog.records if 'stage=bridge' in r.message]
    assert len(lines) == 1 and 'operation=assignment' in lines[0]
    assert 'outcome=bridge_clear' in lines[0]


@pytest.mark.parametrize('prepared', [False, True])
def test_sync_commit_skips_only_a_home_receipt_its_transaction_read_as_dirty(sdk_world, prepared):
    """The real SDK transaction id carries the hint from the transactional read to the Commit boundary."""
    from uuid import uuid4

    from database.batch_privacy_write_fence import augment_commit

    test = sdk_world
    version = uuid4().hex
    test.world.raw('n')['home_source_version'] = version
    if prepared:
        test.world.raw('n').update(home_prepared=True, home_prepared_source_version=version)
    original = test.api.commit.side_effect
    names = []

    def commit(*, request, **kwargs):
        boundary, _ = augment_commit(request)
        names.extend(write.update.name.split('/documents/', 1)[1] for write in boundary.writes)
        return original(request=request, **kwargs)

    test.api.commit.side_effect = commit
    result, created, _ = _sdk_assign(test, _chunk('wal-receipt', 26), target_id='n')

    assert result['id'] == 'n' and not created
    assert f'users/{UID}/conversations/n' in names
    assert f'users/{UID}/episode_links/home_feed_control' in names
    assert (f'users/{UID}/episode_links/n' in names) is prepared
