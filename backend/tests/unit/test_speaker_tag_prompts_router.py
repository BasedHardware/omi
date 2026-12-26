import base64
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database.conversation_markers import ConversationMarkersUnavailable
from database.legal_holds import DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable
from models.speaker_tag_prompts import SpeakerTagPromptQualityOutcome, SpeakerTagPromptsResponse
from routers import speaker_tag_prompts as router_module
from utils.other.account_gate_app import register_account_gate_handlers


def _client(monkeypatch):
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(router_module.router)
    app.dependency_overrides[router_module.auth.get_current_user_uid] = lambda: 'u'
    for route in router_module.router.routes:
        for dependency in route.dependant.dependencies:
            if dependency.call is not router_module.auth.get_current_user_uid and dependency.name == 'uid':
                app.dependency_overrides[dependency.call] = lambda: 'u'
    return TestClient(app)


def _answer_body(**extra):
    body = {
        'prompt_id': 'pid',
        'kind': 'identify',
        'origin': 'unnamed',
        'conversation_id': 'c1',
        'speaker_id': 1,
        'segment_ids': ['s1'],
        'answer': 'person',
        'person_id': 'p1',
    }
    body.update(extra)
    return body


@pytest.fixture(autouse=True)
def existing(monkeypatch):
    """Ids of conversations that no longer exist; empty unless a test adds one."""
    gone = set()
    monkeypatch.setattr(router_module, 'deleted_ids', lambda uid, ids: gone & set(ids), raising=False)
    return gone


def test_clip_is_served_only_while_the_conversation_exists(monkeypatch, existing):
    started = datetime(2026, 9, 26, tzinfo=timezone.utc)
    row = {
        'id': 'c1',
        'started_at': started,
        'audio_files': [{'chunk_timestamps': [started.timestamp()], 'duration': 10.0}],
        'transcript_segments': [{'start': 0, 'end': 5, 'speaker_id': 0, 'text': 'one two three four five'}],
    }
    reads = []
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda uid, cid: row)
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *a: reads.append(1) or b'\x00\x00' * (5 * 16000))
    monkeypatch.setattr(router_module.service, 'verified_clip_pcm', lambda uid, row, start, end, text, pcm: pcm)
    client = _client(monkeypatch)
    params = {'conversation_id': 'c1', 'start': 0, 'end': 5}
    assert client.get('/v1/speaker-tag-prompts/clip', params=params).status_code == 200
    assert reads == [1]

    existing.add('c1')
    response = client.get('/v1/speaker-tag-prompts/clip', params=params)
    assert (response.status_code, response.json()) == (404, {'detail': 'Conversation not found'})

    def unavailable(uid, ids):
        raise ConversationMarkersUnavailable('Conversation visibility unavailable')

    monkeypatch.setattr(router_module, 'deleted_ids', unavailable, raising=False)
    assert client.get('/v1/speaker-tag-prompts/clip', params=params).status_code == 503
    assert reads == [1]


@pytest.mark.parametrize(
    'change', [{'id': 'older'}, {'discarded': True}, {'relevance_decision': {'verdict': 'discard'}}]
)
def test_clip_of_a_deleted_or_discarded_conversation_is_never_cut(monkeypatch, existing, change):
    row = {'id': 'c1', 'transcript_segments': [], **change}
    existing.add('older')
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda uid, cid: row)
    monkeypatch.setattr(router_module, 'prompt_window_covered', lambda *a: pytest.fail('went on'))
    response = _client(monkeypatch).get(
        '/v1/speaker-tag-prompts/clip', params={'conversation_id': 'c1', 'start': 0, 'end': 5}
    )
    assert (response.status_code, response.json()) == (404, {'detail': 'Conversation not found'})


def test_clip_is_dropped_when_the_conversation_goes_away_while_it_is_cut(monkeypatch, existing):
    binding = {'clip_start': 0, 'clip_end': 5}
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda uid, cid: {'id': 'c1'})
    monkeypatch.setattr(router_module, 'validate_binding', lambda *a: binding)
    monkeypatch.setattr(router_module, 'prompt_window_covered', lambda *a: True)
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *a: b'\x00\x00' * 16000)
    monkeypatch.setattr(router_module.service, 'clip_expected_text', lambda *a: '')
    monkeypatch.setattr(router_module.service, 'verified_clip_pcm', lambda *a: existing.add('c1') or a[-1])
    monkeypatch.setattr(router_module.owner_confirmation_db, 'record', lambda *a, **k: pytest.fail('recorded'))
    params = {'conversation_id': 'c1', 'start': 0, 'end': 5, 'prompt_id': 'p', 'evidence_id': 'e'}
    response = _client(monkeypatch).get('/v1/speaker-tag-prompts/clip', params=params)
    assert (response.status_code, response.json()) == (404, {'detail': 'Conversation not found'})


def test_list_returns_service_payload(monkeypatch):
    monkeypatch.setattr(
        router_module.service, 'get_prompts', lambda uid, **kwargs: SpeakerTagPromptsResponse(status='cooldown')
    )
    response = _client(monkeypatch).get('/v1/speaker-tag-prompts')
    assert response.status_code == 200 and response.json()['status'] == 'cooldown'


def test_answer_maps_lookup_and_validation_errors(monkeypatch):
    client = _client(monkeypatch)

    def missing(*args, **kwargs):
        raise LookupError('Person not found')

    monkeypatch.setattr(router_module.service, 'apply_answer', missing)
    assert client.post('/v1/speaker-tag-prompts/answer', json=_answer_body()).status_code == 404
    assert client.post('/v1/speaker-tag-prompts/answer', json=_answer_body(extra='x')).status_code == 422


def test_answer_success(monkeypatch):
    seen = {}

    def apply(uid, data, schedule=None):
        seen['uid'] = uid
        return {'status': 'ok', 'quality_outcome': SpeakerTagPromptQualityOutcome.person_missed_known}

    monkeypatch.setattr(router_module.service, 'apply_answer', apply)
    response = _client(monkeypatch).post('/v1/speaker-tag-prompts/answer', json=_answer_body())
    assert response.status_code == 200 and response.json()['quality_outcome'] == 'person_missed_known'
    assert seen['uid'] == 'u'


def test_clip_rejects_long_windows_and_missing_audio(monkeypatch):
    client = _client(monkeypatch)
    assert (
        client.get('/v1/speaker-tag-prompts/clip', params={'conversation_id': 'c1', 'start': 0, 'end': 30}).status_code
        == 400
    )
    started = datetime(2026, 9, 26, tzinfo=timezone.utc)
    row = {
        'id': 'c1',
        'started_at': started,
        'audio_files': [{'chunk_timestamps': [started.timestamp()], 'duration': 10.0}],
        'transcript_segments': [{'start': 0, 'end': 5, 'speaker_id': 0, 'text': 'one two three four five'}],
    }
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda uid, cid: row)
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *a: None)
    assert (
        client.get('/v1/speaker-tag-prompts/clip', params={'conversation_id': 'c1', 'start': 0, 'end': 5}).status_code
        == 404
    )
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *a: b'\x00\x00' * (5 * 16000))
    monkeypatch.setattr(router_module.service, 'verified_clip_pcm', lambda uid, row, start, end, text, pcm: pcm)
    response = client.get('/v1/speaker-tag-prompts/clip', params={'conversation_id': 'c1', 'start': 0, 'end': 5})
    assert response.status_code == 200
    body = response.json()
    assert body['content_type'] == 'audio/wav' and body['duration_seconds'] == 5.0
    assert base64.b64decode(body['audio_base64'])[:4] == b'RIFF'


def test_clip_rejects_deleted_and_locked_before_storage(monkeypatch):
    client = _client(monkeypatch)
    seen = []
    clips = []

    def get_conversation(uid, cid):
        seen.append((uid, cid))
        return {'id': cid, 'deleted': cid == 'deleted-c', 'is_locked': cid == 'locked-c'}

    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', get_conversation)
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *a: clips.append(a) or b'')
    assert (
        client.get(
            '/v1/speaker-tag-prompts/clip', params={'conversation_id': 'deleted-c', 'start': 0, 'end': 5}
        ).status_code
        == 404
    )
    assert (
        client.get(
            '/v1/speaker-tag-prompts/clip', params={'conversation_id': 'locked-c', 'start': 0, 'end': 5}
        ).status_code
        == 402
    )
    assert seen == [('u', 'deleted-c'), ('u', 'locked-c')]
    assert clips == []


def test_clip_endpoint_rejects_uncovered_legacy_window_without_download(monkeypatch):
    started = datetime(2026, 9, 25, 7, 33, 17, tzinfo=timezone.utc)
    row = {
        'id': 'c1',
        'started_at': started,
        'audio_files': [{'chunk_timestamps': [started.timestamp() + 2692], 'duration': 60.0}],
    }
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda uid, cid: row)
    downloads = []
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *args: downloads.append(1) or b'pcm')
    response = _client(monkeypatch).get(
        '/v1/speaker-tag-prompts/clip', params={'conversation_id': 'c1', 'start': 45.61, 'end': 55.61}
    )
    assert response.status_code == 404 and downloads == []


def test_clip_endpoint_rejects_unmatched_audio(monkeypatch):
    started = datetime(2026, 9, 26, tzinfo=timezone.utc)
    row = {
        'id': 'c1',
        'started_at': started,
        'audio_files': [{'chunk_timestamps': [started.timestamp()], 'duration': 92.3}],
        'transcript_segments': [
            {'start': 10.28, 'end': 20.28, 'speaker_id': 0, 'text': 'The expected conversation words'}
        ],
        'sync_merged_from': ['donor'],
    }
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda uid, cid: row)
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *args: b'\x00\x00' * 160000)
    monkeypatch.setattr(router_module.service, 'verified_clip_pcm', lambda *args: None)
    response = _client(monkeypatch).get(
        '/v1/speaker-tag-prompts/clip', params={'conversation_id': 'c1', 'start': 10.28, 'end': 20.28}
    )
    assert response.status_code == 404


def test_settings_patch_passes_source_and_drops_it_from_updates(monkeypatch):
    seen = {}

    def update(uid, updates, source):
        seen.update(updates=updates, source=source)
        return {'speaker_tag_prompts_enabled': True, 'save_other_voice_profiles': False}

    monkeypatch.setattr(router_module.service, 'update_settings', update)
    response = _client(monkeypatch).patch(
        '/v1/users/voice-profile-settings', json={'save_other_voice_profiles': False, 'source': 'first_prompt'}
    )
    assert response.status_code == 200 and response.json()['save_other_voice_profiles'] is False
    assert seen == {'updates': {'save_other_voice_profiles': False}, 'source': 'first_prompt'}
    bad = _client(monkeypatch).patch('/v1/users/voice-profile-settings', json={'source': 'push'})
    assert bad.status_code == 422


def test_ignored_voices_list_and_restore(monkeypatch):
    from models.speaker_tag_prompts import IgnoredVoice, IgnoredVoicesResponse

    client = _client(monkeypatch)
    voice = IgnoredVoice(conversation_id='c1', speaker_id=2, ignored_at=datetime(2026, 9, 30, tzinfo=timezone.utc))
    monkeypatch.setattr(router_module.service, 'list_ignored_voices', lambda uid: IgnoredVoicesResponse(voices=[voice]))
    body = client.get('/v1/speaker-tag-prompts/ignored-voices').json()
    assert body['voices'][0]['speaker_id'] == 2 and body['voices'][0]['conversation_title'] == ''
    calls = []
    monkeypatch.setattr(
        router_module.service, 'restore_ignored_voice', lambda *args: calls.append(args) or args[2] == 2
    )
    assert client.delete('/v1/speaker-tag-prompts/ignored-voices/c1/2').status_code == 204
    assert client.delete('/v1/speaker-tag-prompts/ignored-voices/c1/5').status_code == 404
    assert calls[0] == ('u', 'c1', 2)


def test_not_a_person_answer_is_accepted(monkeypatch):
    seen = []
    monkeypatch.setattr(
        router_module.service,
        'apply_answer',
        lambda uid, data, schedule=None: seen.append(data.answer.value)
        or {'status': 'ok', 'quality_outcome': 'unknown_voice'},
    )
    response = _client(monkeypatch).post('/v1/speaker-tag-prompts/answer', json=_answer_body(answer='not_a_person'))
    assert response.status_code == 200 and seen == ['not_a_person']


def test_answer_does_not_reflect_stored_transcript_decode_error(monkeypatch, caplog):
    client = _client(monkeypatch)

    def corrupt_transcript(*args, **kwargs):
        router_module.conversations_db.decode_transcript_segments_blob('u', 12345, False)

    monkeypatch.setattr(router_module.service, 'apply_answer', corrupt_transcript)
    with caplog.at_level('WARNING', logger=router_module.logger.name):
        res = client.post('/v1/speaker-tag-prompts/answer', json=_answer_body())
    assert res.status_code == 409
    assert 'undecodable' not in res.text and 'transcript_segments' not in res.text
    assert 'undecodable transcript_segments' in caplog.text


def test_answer_does_not_reflect_missing_stored_field_name(monkeypatch, caplog):
    client = _client(monkeypatch)

    def malformed_document(*args, **kwargs):
        {}['origin']

    monkeypatch.setattr(router_module.service, 'apply_answer', malformed_document)
    with caplog.at_level('WARNING', logger=router_module.logger.name):
        res = client.post('/v1/speaker-tag-prompts/answer', json=_answer_body())
    assert res.status_code == 404
    assert 'origin' not in res.text
    assert "'origin'" in caplog.text


def test_answer_keeps_stale_owner_confirmation_message(monkeypatch):
    client = _client(monkeypatch)

    def stale(*args, **kwargs):
        raise router_module.StaleOwnerConfirmation('Owner question is stale; refresh the conversation')

    monkeypatch.setattr(router_module.service, 'apply_answer', stale)
    res = client.post('/v1/speaker-tag-prompts/answer', json=_answer_body())
    assert res.status_code == 409
    assert res.json()['detail'] == 'Owner question is stale; refresh the conversation'


@pytest.mark.parametrize(
    'error_type',
    [DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable],
)
def test_answer_maps_destructive_gate_to_account_gate_busy(monkeypatch, error_type):
    """Answering a card applies a manual assignment through the account fence."""

    def gate_busy(*args, **kwargs):
        raise error_type('external data write blocked by destructive operation')

    monkeypatch.setattr(router_module.service, 'apply_answer', gate_busy)
    response = _client(monkeypatch).post('/v1/speaker-tag-prompts/answer', json=_answer_body())
    assert response.status_code == 503
    assert response.json() == {'detail': 'account_gate_busy'}
    assert response.headers['Retry-After'] == '2'


def test_a_lost_write_race_keeps_the_card_for_another_try(monkeypatch):
    def contended(*args, **kwargs):
        raise ValueError('Failed to commit transaction in 5 attempts.')

    monkeypatch.setattr(router_module.service, 'apply_answer', contended)
    res = _client(monkeypatch).post('/v1/speaker-tag-prompts/answer', json=_answer_body())
    assert res.status_code == 503 and res.headers['Retry-After']
