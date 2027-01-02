import json

import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers

from utils.llm.desktop_lanes import enforce_lane, gate_paused
from utils.llm.desktop_reservation_policy import TASK_TOOLS

LANES = [
    ('OMI_MACOS_TASKS_PAUSED', 'macos', 'task_extraction'),
    ('OMI_WINDOWS_TASKS_PAUSED', 'windows', 'task_extraction'),
    ('OMI_MACOS_SUGGESTIONS_PAUSED', 'macos', 'suggestions'),
    ('OMI_WINDOWS_FOCUS_PAUSED', 'windows', 'focus'),
]


@pytest.fixture(autouse=True)
def normal_settings(monkeypatch):
    for name, _, _ in LANES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize('switch,os,lane', LANES)
@pytest.mark.parametrize('action', ['generateContent', 'streamGenerateContent'])
def test_independent_lanes(monkeypatch, switch, os, lane, action):
    headers = Headers({'X-Omi-Client-Platform': os, 'X-Omi-Lane': lane})
    enforce_lane(headers, action, b'{}')
    monkeypatch.setenv(switch, 'true')
    with pytest.raises(HTTPException) as result:
        enforce_lane(headers, action, b'{}')
    assert result.value.status_code == 409
    assert result.value.headers['X-Omi-Retryable'] == 'false'
    for name, platform, tag in LANES:
        if name != switch:
            enforce_lane(Headers({'X-Omi-Client-Platform': platform, 'X-Omi-Lane': tag}), action, b'{}')
    enforce_lane(headers, 'embedContent', b'{}')
    enforce_lane(Headers({'X-Omi-Client-Platform': os, 'X-Omi-Lane': 'memory'}), action, b'{}')


@pytest.mark.parametrize('switch,platform,lane', LANES[:2])
def test_task_routes(monkeypatch, switch, platform, lane):
    monkeypatch.setenv(switch, '1')
    assert gate_paused(Headers({'X-App-Platform': 'macos'})) == (platform == 'macos')
    assert gate_paused(Headers())
    headers = Headers({'X-Omi-Client-Platform': platform, 'X-Omi-Screen-Task-Gate': 'passed'})
    with pytest.raises(HTTPException):
        enforce_lane(headers, 'generateContent', b'{}')


def test_earlier_task_format(monkeypatch):
    tools = [{'functionDeclarations': [{'name': name} for name in TASK_TOOLS]}]
    body = json.dumps({'tools': tools}).encode()
    monkeypatch.setenv('OMI_WINDOWS_TASKS_PAUSED', 'true')
    with pytest.raises(HTTPException):
        enforce_lane(Headers(), 'generateContent', body)
    monkeypatch.delenv('OMI_WINDOWS_TASKS_PAUSED')
    monkeypatch.setenv('OMI_MACOS_TASKS_PAUSED', 'true')
    with pytest.raises(HTTPException):
        enforce_lane(Headers(), 'generateContent', body)


@pytest.mark.parametrize('switch', [name for name, _, _ in LANES[:2]])
@pytest.mark.parametrize('action', ['generateContent', 'streamGenerateContent'])
def test_task_platform_headers(monkeypatch, switch, action):
    monkeypatch.setenv(switch, 'true')
    for headers, stop in [
        ({'X-Omi-Client-Platform': 'linux'}, False),
        ({'User-Agent': 'Omi-Windows/1.0.38'}, switch == 'OMI_WINDOWS_TASKS_PAUSED'),
        ({'X-Omi-Client-Platform': 'unknown'}, True),
        ({}, True),
    ]:
        request = Headers({**headers, 'X-Omi-Lane': 'task_extraction'})
        assert gate_paused(request) == stop
        if stop:
            with pytest.raises(HTTPException) as result:
                enforce_lane(request, action, b'{}')
            assert result.value.status_code == 409
        else:
            enforce_lane(request, action, b'{}')
