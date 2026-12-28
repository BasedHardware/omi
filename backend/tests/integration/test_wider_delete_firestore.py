"""A repeated delete that covers more than the first one, whose conversation is gone already. Loopback only."""

from unittest.mock import Mock

from fastapi import HTTPException
from google.api_core.exceptions import ServiceUnavailable
from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from routers import developer
from tests.integration.test_card_delete_atomic_firestore import (  # noqa: F401
    _delete,
    _hold,
    _lost_before_the_seal,
    _mark,
    _replace_commit,
    _rows,
    cards,
    plane,
    route,
)
from tests.integration.test_merge_sources_follow_the_delete_firestore import (  # noqa: F401
    SOURCES,
    _left,
    _run_erasures,
    owner,
)
from utils.conversations import merge_conversations, merge_conversations_job, wider_delete

pytestmark = pytest.mark.integration

EVERYTHING, WITH_MEMORIES = tombstones.DeleteScope.EVERYTHING, tombstones.DeleteScope.WITH_MEMORIES


@pytest.fixture(params=['its record says', 'an older record'])
def older(request):
    return request.param == 'an older record'


@pytest.fixture
def first(monkeypatch, owner, route, older):  # noqa: F811
    """The first delete, with all its work done: only the conversation went."""

    def delete(cid='gone'):
        assert _delete(route, cid, cascade=False).status_code == 204
        _run_erasures(monkeypatch, route)
        assert not _rows(owner).document(cid).get().exists
        assert _left(owner, 'memories') == _left(owner, 'action_items') == set(SOURCES)
        if older:
            _mark(owner, cid).reference.update({tombstones.DELETE_SCOPE: firestore.DELETE_FIELD})

    return delete


def _said(plane, cid='gone'):  # noqa: F811
    return _mark(plane, cid).to_dict().get(tombstones.DELETE_SCOPE)


def _jobs(plane):  # noqa: F811
    names = (jobs.ERASURE_COLLECTION, jobs.PARTIAL_ERASURE_COLLECTION)
    return [row.to_dict()['conversation_id'] for name in names for row in plane.client.collection(name).stream()]


def _repeat(route, cid='gone', *, cascade=True):  # noqa: F811
    response = _delete(route, cid, cascade=cascade)
    return response.status_code, response.headers.get('X-Omi-Delete-Outcome')


@pytest.fixture
def asked(monkeypatch, route):  # noqa: F811
    """The sources that each retraction of memories was told about."""
    calls, real = [], route.routes.MemoryService.retract_conversation_memories
    monkeypatch.setattr(
        route.routes.MemoryService,
        'retract_conversation_memories',
        lambda self, uid, cid, **kwargs: calls.append(kwargs.get('cascade_sources')) or real(self, uid, cid, **kwargs),
    )
    return calls


@pytest.fixture
def developer_delete(monkeypatch, plane):  # noqa: F811
    monkeypatch.setattr(developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: Mock(allowed=True))
    key = developer.ApiKeyAuth(plane.uid, ['conversations:write', 'memories:write'], app_id='app', key_id='key')

    def delete(cascade=True):
        try:
            return developer.delete_conversation_endpoint('gone', cascade=cascade, uid=key)
        except HTTPException as error:
            return error.status_code

    return delete


def test_a_wider_repeat_is_recorded_and_owed_and_then_adds_nothing(monkeypatch, owner, route, first):  # noqa: F811
    first()
    assert _repeat(route) == (204, 'accepted_deferred')
    assert _said(owner) == 'everything' and _jobs(owner) == ['gone']
    assert _repeat(route) == _repeat(route, cascade=False) == (204, 'already_deleted')
    assert _said(owner) == 'everything' and _jobs(owner) == ['gone']

    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _left(owner, 'memories') == _left(owner, 'action_items') == {'kept'}
    mark = _mark(owner)
    assert _repeat(route) == _repeat(route, cascade=False) == (204, 'already_deleted')
    assert _mark(owner).update_time == mark.update_time and _jobs(owner) == []


def test_the_sources_say_what_an_erasure_wider_than_the_record_covers(
    monkeypatch, owner, route, first, asked  # noqa: F811
):
    """A server from before the field adds the erasure and leaves the record as it is."""
    _rows(owner).document('kept').delete()
    source = {'conversation_id': 'kept', 'erased_with': 'gone', 'delete_scope': 'conversation'}
    _mark(owner, 'kept').reference.set(source)
    first()
    with tombstones.defer_batch_purges(owner.uid):
        tombstones.accept_deletion(owner.uid, 'gone')
    _mark(owner).reference.update({tombstones.DELETE_SCOPE: 'conversation'})
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert asked == [{'gone', 'kept'}] and _said(owner) == _said(owner, 'kept') == 'everything'


def test_a_plain_repeat_adds_nothing(owner, route, first):  # noqa: F811
    first()
    mark = _mark(owner)
    assert _repeat(route, cascade=False) == (204, 'already_deleted')
    assert _mark(owner).update_time == mark.update_time and _jobs(owner) == []


def test_under_a_hold_a_wider_repeat_waits_for_the_release(monkeypatch, owner, route, first):  # noqa: F811
    first()
    _hold(owner)
    assert _repeat(route) == (204, 'held_deferred')
    mark = _mark(owner).to_dict()
    assert mark['legal_hold_deferred'] is True and mark['erasure_armed'] is True and _said(owner) == 'everything'
    assert _run_erasures(monkeypatch, route, passes=1) == ['held']
    assert _left(owner, 'memories') == _left(owner, 'action_items') == set(SOURCES)
    _hold(owner, active=False)
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _left(owner, 'memories') == _left(owner, 'action_items') == {'kept'}
    assert _mark(owner).to_dict()['legal_hold_deferred'] is False


def _unavailable(*_args, **_kwargs):
    raise ServiceUnavailable('synthetic')


def test_no_success_before_the_wider_delete_is_written(
    monkeypatch, owner, route, first, developer_delete  # noqa: F811
):
    first()
    said, real = _said(owner), firestore.Transaction._commit
    _replace_commit(monkeypatch, _unavailable)
    assert _repeat(route)[0] == 503 and developer_delete() == 503
    _replace_commit(monkeypatch, real)
    assert _said(owner) == said and _jobs(owner) == []
    assert _repeat(route) == (204, 'accepted_deferred')
    assert _jobs(owner) == ['gone']


def test_the_developer_delete_adds_the_memories_and_never_the_tasks(
    monkeypatch, owner, route, first, older, developer_delete  # noqa: F811
):
    first()
    assert developer_delete(cascade=False) == 404
    assert developer_delete() == {'success': True}
    # A record that does not say can stand for a wider delete, so this one is not written there.
    assert _said(owner) == (None if older else 'with_memories')
    assert developer_delete() == 404 and _jobs(owner) == ['gone']
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _left(owner, 'memories') == {'kept'} and _left(owner, 'action_items') == set(SOURCES)

    assert _repeat(route) == (204, 'accepted_deferred')
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _left(owner, 'action_items') == {'kept'} and _said(owner) == 'everything'
    assert developer_delete() == 404 and _jobs(owner) == []


def test_under_a_hold_the_developer_delete_waits_too(monkeypatch, owner, route, first, developer_delete):  # noqa: F811
    first()
    _hold(owner)
    assert developer_delete() == {'success': True}
    assert _run_erasures(monkeypatch, route, passes=1) == ['held']
    assert _left(owner, 'memories') == set(SOURCES)
    _hold(owner, active=False)
    assert _run_erasures(monkeypatch, route) == ['erased']
    assert _left(owner, 'memories') == {'kept'} and _left(owner, 'action_items') == set(SOURCES)


@pytest.mark.parametrize('mark', [{'kept_by_merge': True}, {'sync_merged_into': 'merged'}])
def test_what_a_merge_removed_is_not_deleted_by_a_repeat(owner, route, developer_delete, mark):  # noqa: F811
    with tombstones.defer_batch_purges(owner.uid):
        tombstones.record_deletion(owner.uid, 'gone', kept_by_merge=True)
    _mark(owner).reference.update(mark)
    _rows(owner).document('gone').delete()
    assert _repeat(route) == (204, 'already_deleted') and developer_delete() == 404
    assert _said(owner) == 'not_by_person' and _jobs(owner) == []


@pytest.fixture
def merged(monkeypatch, owner, first):  # noqa: F811
    """An unfinished merge whose card the owner deleted without the rest. ``finish`` deletes its sources."""
    monkeypatch.setattr(merge_conversations, 'cleanup_failed_merge_target', lambda *_: True)
    finish = _lost_before_the_seal(owner)
    first('merged')
    return finish


def _sources_are_gone(monkeypatch, plane, route):  # noqa: F811
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    assert _left(plane, 'memories') == _left(plane, 'action_items') == set()
    assert [_said(plane, cid) for cid in ('merged', *SOURCES)] == ['everything'] * 3
    assert _repeat(route, 'merged') == (204, 'already_deleted') and _jobs(plane) == []


def test_the_sources_of_an_unfinished_merge_follow_a_wider_repeat(monkeypatch, owner, route, merged):  # noqa: F811
    assert merged()
    _run_erasures(monkeypatch, route)
    assert _left(owner, 'memories') == set(SOURCES)
    assert _repeat(route, 'merged') == (204, 'accepted_deferred')
    assert set(_jobs(owner)) == {'merged', *SOURCES}
    _sources_are_gone(monkeypatch, owner, route)


@pytest.mark.parametrize('by', ['app', 'developer'])
def test_the_sources_follow_a_wider_repeat_also_while_the_card_is_still_there(
    monkeypatch, owner, route, by  # noqa: F811
):
    monkeypatch.setattr(merge_conversations, 'cleanup_failed_merge_target', lambda *_: True)
    finish = _lost_before_the_seal(owner)
    _hold(owner)
    assert _repeat(route, 'merged', cascade=False) == (204, 'held_deferred')
    assert finish() and _rows(owner).document('merged').get().exists
    if by == 'app':
        assert _repeat(route, 'merged') == (204, 'held_deferred')
    _hold(owner, active=False)
    if by == 'developer':
        monkeypatch.setattr(
            developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: Mock(allowed=True)
        )
        monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', Mock())
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', Mock())
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', Mock())
        monkeypatch.setattr(developer, 'vector_db', Mock())
        key = developer.ApiKeyAuth(owner.uid, ['conversations:write', 'memories:write'], app_id='app', key_id='key')
        assert developer.delete_conversation_endpoint('merged', cascade=True, uid=key) == {'success': True}
    assert 'erased' in _run_erasures(monkeypatch, route)
    assert _left(owner, 'memories') == set()
    assert _left(owner, 'action_items') == (set() if by == 'app' else set(SOURCES))
    scope = 'everything' if by == 'app' else 'with_memories'
    assert [_said(owner, cid) for cid in ('merged', *SOURCES)] == [scope] * 3


def test_a_repeat_that_failed_between_the_card_and_its_sources_is_finished_by_the_next(
    monkeypatch, owner, route, merged  # noqa: F811
):
    assert merged()
    _run_erasures(monkeypatch, route)
    real = wider_delete.accept
    monkeypatch.setattr(wider_delete, 'accept', _unavailable)
    assert _repeat(route, 'merged')[0] == 503 and _said(owner, 'merged') == 'everything'
    monkeypatch.setattr(wider_delete, 'accept', real)
    assert _repeat(route, 'merged') == (204, 'accepted_deferred')
    _sources_are_gone(monkeypatch, owner, route)


def test_a_merge_that_finishes_after_a_wider_repeat_reads_it(monkeypatch, owner, route, merged):  # noqa: F811
    assert _repeat(route, 'merged') == (204, 'accepted_deferred')
    assert merged()
    _sources_are_gone(monkeypatch, owner, route)


def test_a_merge_that_read_the_card_before_a_wider_repeat_reads_it_again(
    monkeypatch, owner, route, merged  # noqa: F811
):
    real, repeated = merge_conversations_job._accept_as_far, []

    def accept(*args):
        if not repeated:
            repeated.append(_repeat(route, 'merged'))
        real(*args)

    monkeypatch.setattr(merge_conversations_job, '_accept_as_far', accept)
    assert merged() and repeated == [(204, 'accepted_deferred')]
    _sources_are_gone(monkeypatch, owner, route)


def test_the_erasure_of_a_wider_repeat_knows_the_sources_of_the_first_delete(
    monkeypatch, owner, route, first, asked  # noqa: F811
):
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', Mock())
    _rows(owner).document('early').set({'id': 'early', 'deleted': True, 'sync_merged_into': 'gone'})
    _rows(owner).document('gone').update({'sync_merged_from': ['early']})
    first()
    if _said(owner) is None:
        _mark(owner, 'early').reference.update({tombstones.DELETE_SCOPE: firestore.DELETE_FIELD})
    asked.clear()
    assert _repeat(route) == (204, 'accepted_deferred')
    assert sorted(_jobs(owner)) == ['early', 'gone'] and _run_erasures(monkeypatch, route) == ['erased'] * 2
    assert {'gone', 'early'} in asked and _said(owner, 'early') == 'everything'
