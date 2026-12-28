from unittest.mock import Mock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from utils.observability import speaker_edits as edits


@pytest.fixture
def counter(monkeypatch):
    metric = Mock()
    monkeypatch.setattr(edits, 'EDITS', metric)
    monkeypatch.setattr(edits, '_cohort', lambda uid: 'on')
    return metric.labels


def request_for(callback, headers):
    app = FastAPI()

    @app.patch('/edit', dependencies=[Depends(edits.observe_edit)])
    def edit():
        callback()
        return True

    with TestClient(app) as client:
        assert client.patch('/edit', headers=headers).json() is True


def change(old, new):
    edits.committed_edit('private-user', [dict(id='secret', **old)], [dict(id='secret', **new)])


def test_bulk_and_repeated_commit_once(counter):
    old = dict(is_user=True, speaker_match_source='sync_embedding')
    new = dict(person_id='private-name')

    def commit():
        change({}, new)
        change(old, new)
        change(old, new)

    request_for(commit, {'x-app-platform': 'web', 'user-agent': 'Bun/1'})
    request_for(lambda: change(new, new), {'x-app-platform': 'web'})
    counter.assert_called_once_with('owner', 'named', 'upload', 'web', 'on')
    counter.return_value.inc.assert_called_once_with()


@pytest.mark.parametrize('agent', ['python-requests/2', 'curl/8', 'Bun/1', 'unknown'])
def test_skip_automation_and_non_request(counter, agent):
    change({}, dict(is_user=True))
    request_for(lambda: change({}, dict(is_user=True)), {'user-agent': agent})
    counter.assert_not_called()


def test_reassign_named_person_without_exporting_identity(counter):
    request_for(
        lambda: change(dict(person_id='a', speaker_label_source='manual'), dict(person_id='b')),
        {'x-app-platform': 'macos'},
    )
    counter.assert_called_once_with('named', 'named', 'person', 'mac', 'on')


def test_failed_and_noop_edits_do_not_count(counter):
    request_for(lambda: None, {'x-app-platform': 'ios'})
    request_for(lambda: change(dict(is_user=True), dict(is_user=True)), {'x-app-platform': 'ios'})
    counter.assert_not_called()


def test_live_rejection_and_metric_failure(counter, monkeypatch):
    monkeypatch.setattr(edits, '_cohort', lambda uid: 'off')
    counter.side_effect = RuntimeError()
    request_for(lambda: change(dict(is_user=True, speaker_match_source='live_embedding'), {}), {'user-agent': 'Dart/3'})
    counter.assert_called_once_with('owner', 'unknown', 'live', 'phone', 'off')


def test_commit_observer_ignores_unresolved_and_handles_mixed_sources(counter, monkeypatch):
    from database import people_stats_cache, speaker_assignment_effects

    monkeypatch.setattr(people_stats_cache, 'invalidate_people_stats_cache', lambda uid: None)
    before = [
        dict(
            id='a',
            is_user=True,
            speaker_match_source='conversation_voice',
            speaker_id_scope='final:batch:conversation:c',
        ),
        dict(id='b', is_user=True, speaker_label_source='manual'),
    ]
    after = [dict(id='b', person_id='new'), dict(id='a', person_id='new')]

    def commit(resolved):
        result = ({'id': 'c', 'transcript_segments': after}, resolved, [], before)
        speaker_assignment_effects.record_assignment_commit('private', result, None)

    request_for(lambda: commit([]), {'x-app-platform': 'android'})
    counter.assert_not_called()
    request_for(lambda: commit(['a', 'b']), {'x-app-platform': 'android'})
    counter.assert_called_once_with('owner', 'named', 'mixed', 'phone', 'on')


def test_flag_absence_and_unproven_source_stay_unknown(monkeypatch):
    from utils import omi_flags

    monkeypatch.setattr(omi_flags, 'resolve', lambda key, uid: None)
    assert edits._cohort('u') == 'unknown'
    assert edits._source({'speaker_match_source': 'conversation_voice'}) == 'unknown'
    assert (
        edits._source({'speaker_match_source': 'conversation_voice', 'speaker_id_scope': 'final:batch:conversation:c'})
        == 'upload'
    )


@pytest.mark.parametrize('platform', ['windows', 'linux', 'desktop'])
def test_other_desktops(counter, platform):
    request_for(lambda: change({}, dict(is_user=True)), {'x-app-platform': platform})
    counter.assert_called_once_with('unknown', 'owner', 'unknown', 'other_desktop', 'on')


def test_sync_request_survives_observer_reset_failure(counter, monkeypatch):
    context = Mock(wraps=edits._current)
    context.reset.side_effect = ValueError('wrong context')
    monkeypatch.setattr(edits, '_current', context)
    request_for(lambda: change({}, dict(is_user=True)), {'x-app-platform': 'web'})
    context.reset.assert_called_once()
    counter.assert_not_called()


@pytest.mark.parametrize('version', ['v1', 'v2'])
def test_review_answer_observes_committed_speaker_edit(counter, monkeypatch, version):
    from routers import review as routes
    from database import speaker_assignment_effects, people_stats_cache

    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(people_stats_cache, 'invalidate_people_stats_cache', lambda uid: None)

    def answer_item(uid, item_id, answer, *, schedule):
        assert answer.speaker.is_me
        current = {'id': 'c', 'transcript_segments': [{'id': 's', 'is_user': True}]}
        speaker_assignment_effects.record_assignment_commit(uid, (current, ['s'], [], [{'id': 's'}]), None)
        return {'item_id': item_id, 'applied': True, 'remaining_today': 0}

    monkeypatch.setattr(routes.review, 'answer_item', answer_item)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.WriteUser.dependency] = lambda: 'u'
    with TestClient(app) as client:
        response = client.post(
            f'/{version}/review/items/speaker:toy/answer',
            headers={'x-app-platform': 'ios'},
            json={'speaker': {'is_me': True}},
        )
    assert response.status_code == 200
    counter.assert_called_once_with('unknown', 'owner', 'unknown', 'phone', 'on')
