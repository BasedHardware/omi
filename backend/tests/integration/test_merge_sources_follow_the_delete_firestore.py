"""The owner deletes a merged card before its merge is over. Its sources go with it, as far as that delete covers."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from tests.integration.test_card_delete_atomic_firestore import (  # noqa: F401
    _busy,
    _hold,
    _lost_before_the_seal,
    _mark,
    _rows,
    _sealed_merge,
    cards,
    plane,
    route,
)
from utils.conversations import deletion_batch_purge, merge_conversations

pytestmark = pytest.mark.integration

SOURCES = ('gone', 'kept')
RUNNERS = {
    'erasure': (jobs.ERASURE_COLLECTION, 'erase_accepted_conversation'),
    'partial_erasure': (jobs.PARTIAL_ERASURE_COLLECTION, 'erase_interrupted_delete'),
}


@pytest.fixture
def owner(cards, monkeypatch):  # noqa: F811
    """Each source has a task and a memory. Only the stores outside Firestore are left out."""
    monkeypatch.setenv('MEMORY_MODE', 'read')
    now = datetime.now(timezone.utc)
    user = cards.client.collection('users').document(cards.uid)
    for cid in SOURCES:
        times = {'created_at': now, 'updated_at': now}
        user.collection('action_items').document(f'task-{cid}').set(
            {'id': f'task-{cid}', 'conversation_id': cid, 'description': 'Synthetic', 'completed': False, **times}
        )
        user.collection('memories').document(f'memory-{cid}').set(
            {
                'id': f'memory-{cid}',
                'uid': cards.uid,
                'conversation_id': cid,
                'content': 'Synthetic',
                'category': 'interesting',
                **times,
            }
        )
    return cards


def _left(plane, kind):  # noqa: F811
    rows = plane.client.collection('users').document(plane.uid).collection(kind).stream()
    return {row.id.rpartition('-')[2] for row in rows}


def _assert_covers(plane, scope):  # noqa: F811
    assert not _left(plane, 'conversations') & {*SOURCES, 'merged'}
    assert _left(plane, 'action_items') == (set() if scope == 'everything' else set(SOURCES))
    assert _left(plane, 'memories') == (set(SOURCES) if scope == 'conversation' else set())


def _said(plane):  # noqa: F811
    return [(_mark(plane, cid).to_dict() or {}).get(tombstones.DELETE_SCOPE) for cid in SOURCES]


def _delete(route, *, cascade, platform='ios'):  # noqa: F811
    with TestClient(route.app) as client:
        headers = {'X-App-Platform': platform} if platform else {}
        path = '/v1/conversations/merged' + ('?cascade=true' if cascade else '')
        assert client.delete(path, headers=headers).status_code == 204


def _run_erasures(monkeypatch, route, passes=30):  # noqa: F811
    """The reconciler and the consumer of both kinds of erasure, until none is due."""
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_consumer_ready', lambda: True)
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
    outcomes = []
    for _ in range(passes):
        sent = []
        monkeypatch.setattr(
            deletion_batch_purge,
            'enqueue_conversation_batch_purge',
            lambda job, generation, **kind: sent.extend((job, generation, name) for name in kind if name in RUNNERS),
        )
        future = jobs._now() + timedelta(hours=2)
        monkeypatch.setattr(jobs, '_now', lambda: future)
        deletion_batch_purge.reconcile_conversation_batch_purges()
        if not sent:
            break
        for job, generation, name in sent:
            collection, erase = RUNNERS[name]
            outcomes.append(
                jobs.run_erasure_job(job, generation, erase=getattr(route.routes, erase), collection=collection)
            )
    return outcomes


@pytest.fixture(params=['its record says', 'an older record'])
def older(request):
    return request.param == 'an older record'


@pytest.fixture
def said(older):
    """What a source's record says: nothing, if the older record of a plain delete does not show its scope."""
    return lambda scope: None if older and scope == 'conversation' else scope


@pytest.fixture(params=['sealed', 'before the seal'])
def finish(request, monkeypatch, owner, older):
    """Finish the merge, with a record of the card's delete that says what it covers or an older one that does not."""
    if request.param == 'sealed':
        run = _sealed_merge(monkeypatch, owner, *SOURCES)
    else:
        monkeypatch.setattr(merge_conversations, 'cleanup_failed_merge_target', lambda *_: True)
        run = _lost_before_the_seal(owner)

    def after_the_delete():
        if older:
            _mark(owner, 'merged').reference.update({tombstones.DELETE_SCOPE: firestore.DELETE_FIELD})
        return run()

    return after_the_delete


def _assert_goes_as_far(monkeypatch, plane, route, finish, scope, said):  # noqa: F811
    assert finish()
    assert all(_mark(plane, cid).exists for cid in SOURCES)
    assert all(_rows(plane).document(cid).get().to_dict()['deleted'] for cid in SOURCES)
    full = [jobs.erasure_job_ref(plane.client, plane.uid, cid).get().exists for cid in SOURCES]
    assert full == [scope == 'everything'] * 2 and _said(plane) == [said] * 2

    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    _assert_covers(plane, scope)
    assert finish(), 'a repeat finds nothing to delete'
    assert _run_erasures(monkeypatch, route) == []
    _assert_covers(plane, scope)
    assert _said(plane) == [said] * 2


CASCADES = pytest.mark.parametrize(('cascade', 'scope'), [(True, 'everything'), (False, 'conversation')])


@CASCADES
@pytest.mark.parametrize('platform', ['ios', 'android', 'macos', 'web'])
def test_sources_go_as_far_as_the_delete_of_their_card(
    monkeypatch, owner, route, finish, said, cascade, scope, platform
):
    """The request has done all its work by the time that the merge is finished."""
    _delete(route, cascade=cascade, platform=platform)
    assert not _rows(owner).document('merged').get().exists
    _assert_goes_as_far(monkeypatch, owner, route, finish, scope, said(scope))


@CASCADES
@pytest.mark.parametrize('first', ['merge', 'erasure'])
def test_a_delete_left_to_the_runner(monkeypatch, owner, route, finish, said, cascade, scope, first):
    _busy(monkeypatch, route)
    _delete(route, cascade=cascade)
    if first == 'erasure':
        _run_erasures(monkeypatch, route)
        assert not _rows(owner).document('merged').get().exists
    _assert_goes_as_far(monkeypatch, owner, route, finish, scope, said(scope))


@pytest.mark.parametrize('scope', list(tombstones.DeleteScope))
def test_a_delete_whose_request_was_lost(monkeypatch, owner, route, finish, scope):
    with tombstones.defer_batch_purges(owner.uid):
        tombstones.record_deletion(owner.uid, 'merged', owes=scope)
    _assert_goes_as_far(monkeypatch, owner, route, finish, scope.value, scope.value)


@pytest.mark.parametrize('ran', [False, True])
@pytest.mark.parametrize(
    ('narrow', 'owed'),
    [
        ('not_by_person', 'everything'),
        ('conversation', 'everything'),
        ('with_memories', 'everything'),
        ('conversation', 'with_memories'),
    ],
)
@pytest.mark.parametrize('older', ['its record says'], indirect=True)
def test_an_erasure_wider_than_the_record(monkeypatch, owner, route, finish, narrow, owed, ran):
    """A server from before the field adds the erasure and leaves the record as it is."""
    with tombstones.defer_batch_purges(owner.uid):
        tombstones.record_deletion(owner.uid, 'merged', owes=tombstones.DeleteScope(owed))
    _mark(owner, 'merged').reference.update({tombstones.DELETE_SCOPE: narrow})
    if ran:
        assert set(_run_erasures(monkeypatch, route)) == {'erased'}
        assert not _rows(owner).document('merged').get().exists
    _assert_goes_as_far(monkeypatch, owner, route, finish, owed, owed)


@CASCADES
def test_a_repeated_erasure_of_a_source_takes_no_more(monkeypatch, owner, route, finish, said, cascade, scope):
    _delete(route, cascade=cascade)
    assert finish()
    erase = getattr(route.routes, 'erase_accepted_conversation' if cascade else 'erase_interrupted_delete')
    erase(owner.uid, 'gone', [])  # A run that was lost before it could retire its job.
    assert _run_erasures(monkeypatch, route).count('erased') >= 2
    _assert_covers(owner, scope)
    assert _said(owner) == [said(scope)] * 2


@CASCADES
def test_under_a_hold_the_sources_wait_and_then_go_as_far(monkeypatch, owner, route, finish, said, cascade, scope):
    _hold(owner)
    _delete(route, cascade=cascade)
    assert finish()
    assert _said(owner) == [said(scope)] * 2
    for cid in SOURCES:
        mark = _mark(owner, cid).to_dict()
        assert mark['legal_hold_deferred'] is True and mark['erasure_armed'] is True
    assert set(_run_erasures(monkeypatch, route, passes=1)) == {'held'}
    assert _left(owner, 'conversations') >= {*SOURCES}
    assert _left(owner, 'action_items') == _left(owner, 'memories') == set(SOURCES)

    _hold(owner, active=False)
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    assert not _left(owner, 'conversations') & {*SOURCES}
    assert _left(owner, 'action_items') == _left(owner, 'memories') == (set() if cascade else set(SOURCES))
    assert not any(_mark(owner, cid).to_dict()['legal_hold_deferred'] for cid in SOURCES)


@pytest.mark.parametrize('held', [False, True])
@pytest.mark.parametrize('cascade', [False, True])
def test_a_finished_delete_goes_by_its_record_and_an_older_one_takes_only_the_conversations(
    monkeypatch, owner, route, finish, older, cascade, held, caplog
):
    """Without its record, a plain delete does not show its scope, nor does a cascade that no person tapped."""
    caplog.set_level('INFO')
    _delete(route, cascade=cascade, platform=None)
    if held:
        _hold(owner)
    assert finish()
    lines = [record.getMessage() for record in caplog.records if 'source_delete_scope_unknown' in record.getMessage()]
    assert len(lines) == (2 if older else 0)
    assert not any(name in line for line in lines for name in (owner.uid, *SOURCES, 'merged'))
    if held:
        _hold(owner, active=False)
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    scope = 'everything' if cascade else 'conversation'
    _assert_covers(owner, 'conversation' if older else scope)
    assert _said(owner) == [None if older else scope] * 2


def test_a_source_deleted_on_its_own_keeps_its_wider_delete(monkeypatch, owner, route, finish, said):
    tombstones.accept_deletion(owner.uid, 'gone')
    _delete(route, cascade=False)
    assert finish()
    assert _said(owner) == ['everything', said('conversation')]
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    assert not _left(owner, 'conversations') & {*SOURCES}
    assert _left(owner, 'action_items') == _left(owner, 'memories') == {'kept'}


def test_a_smaller_erasure_does_not_end_the_wait_of_a_wider_one(monkeypatch, owner, route, finish):
    _hold(owner)
    _delete(route, cascade=False)
    assert finish()
    tombstones.accept_deletion(owner.uid, 'gone', legal_hold_deferred=True)
    _hold(owner, active=False)
    collection, erase = RUNNERS['partial_erasure']
    small = jobs.erasure_job_ref(owner.client, owner.uid, 'gone', collection=collection)
    run = lambda: jobs.run_erasure_job(
        small.id, 0, erase=getattr(route.routes, erase), collection=collection, firestore_client=owner.client
    )
    assert run() == 'erased' and not small.get().exists
    assert _mark(owner, 'gone').to_dict()['legal_hold_deferred'] is True
    assert _left(owner, 'memories') == set(SOURCES)
    _run_erasures(monkeypatch, route)
    assert _mark(owner, 'gone').to_dict()['legal_hold_deferred'] is False
    assert _left(owner, 'memories') == {'kept'}
