"""Deleting a person's voice sample waits out a short storage outage. The real storage client, no network."""

import json
import logging
from types import SimpleNamespace

import pytest
import requests
from google.api_core.retry import retry_base, retry_unary
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage as gcs

from utils.other import storage

UID, PERSON, FILE = 'synthetic-owner', 'synthetic-person', 'sample.wav'
PATH = f'{UID}/people_profiles/{PERSON}/{FILE}'
DELETES = {
    'by path': lambda: storage.delete_speech_profile_blob(PATH),
    'one of a person': lambda: storage.delete_user_person_speech_sample(UID, PERSON, FILE),
    'all of a person': lambda: storage.delete_user_person_speech_samples(UID, PERSON),
}


@pytest.fixture
def service(monkeypatch):
    """Answers each DELETE with the next status, the last one forever, on a clock that only sleeping moves."""
    state = SimpleNamespace(statuses=[204], deletes=0, now=0.0, reason='forbidden')

    def request(method, url, timeout=None, **_kwargs):
        response = requests.Response()
        response.request = requests.Request(method, url).prepare()
        response.url, response.status_code, response._content = url, 200, b'{}'
        if method == 'GET':
            response._content = json.dumps({'items': [{'name': PATH}]}).encode()
        else:
            assert method == 'DELETE' and timeout <= 10, 'a stuck request must not outlast the retries'
            state.deletes += 1
            response.status_code = state.statuses.pop(0) if len(state.statuses) > 1 else state.statuses[0]
            response._content = json.dumps({'error': {'errors': [{'reason': state.reason}], 'message': PATH}}).encode()
        return response

    def sleep(seconds):
        state.now += seconds

    clock = SimpleNamespace(monotonic=lambda: state.now, sleep=sleep)
    monkeypatch.setattr(retry_unary, 'time', clock)
    monkeypatch.setattr(retry_base, 'time', clock)
    client = gcs.Client(
        project='synthetic', credentials=AnonymousCredentials(), _http=SimpleNamespace(request=request, is_mtls=False)
    )
    monkeypatch.setattr(storage, 'speech_profiles_bucket', 'synthetic-samples')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    return state


@pytest.mark.parametrize('delete', DELETES.values(), ids=DELETES)
def test_one_storage_error_does_not_leave_the_file(service, delete, caplog):
    service.statuses = [503, 204]
    delete()
    assert service.deletes == 2
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


@pytest.mark.parametrize('delete', DELETES.values(), ids=DELETES)
def test_a_lasting_outage_is_reported_without_naming_anyone(service, delete, caplog):
    service.statuses = [503]
    with pytest.raises(RuntimeError) as raised:
        delete()
    assert service.deletes > 2 and service.now <= 30
    assert raised.value.__suppress_context__, 'the storage error names the path and must not reach a traceback'
    [record] = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert 'event=voice_sample_delete outcome=failed' in record.getMessage()
    for private in (UID, PERSON, FILE):
        assert private not in caplog.text and private not in str(raised.value)


@pytest.mark.parametrize('delete', DELETES.values(), ids=DELETES)
def test_a_file_that_is_already_gone_is_not_an_error(service, delete, caplog):
    service.statuses = [404]
    delete()
    assert service.deletes == 1
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


@pytest.mark.parametrize('reason, error', [('objectUnderActiveHold', storage.VoiceSampleHeld), ('other', RuntimeError)])
def test_a_file_under_a_storage_hold_is_told_apart_from_a_failure(service, caplog, reason, error):
    service.statuses, service.reason = [403], reason
    with pytest.raises(RuntimeError) as raised:
        storage.delete_speech_profile_blob(PATH)
    held = error is storage.VoiceSampleHeld
    assert type(raised.value) is error and service.deletes == 1
    assert bool([record for record in caplog.records if record.levelno >= logging.ERROR]) is not held
    assert ('outcome=held' in caplog.text) is held
    assert PATH not in caplog.text and PATH not in str(raised.value)


def test_the_result_says_whether_there_was_a_file(service):
    service.statuses = [204, 404]
    assert storage.delete_speech_profile_blob(PATH) is True
    assert storage.delete_speech_profile_blob(PATH) is False
