import json
import time
from contextlib import closing
from types import SimpleNamespace

import fakeredis
import httpx
import pytest
from redis.exceptions import ConnectionError
from twilio.rest import Client

from parity.port_goldens.app import (
    _csat_clock,
    _mask_server_time,
    _redis_outage,
    _request_args,
    _request_clock,
    _seed_side_stores,
    freeze_clock,
    parse_instant,
)
from parity.port_goldens.providers import ProviderStub, redirect_twilio_api
from parity.port_goldens.snapshot import load_case


def test_recording_cannot_override_python(tmp_path):
    case = {'schema': 'parity-case/v1', 'unit': 'delete', 'id': 'delete-one', 'given': {}, 'when': {}, 'rules': ['one']}
    path = tmp_path / 'delete-one.json'
    path.write_text(json.dumps(case))
    assert load_case(path, 'delete') == case
    case['expect_go'] = {'firestore_after': {}}
    path.write_text(json.dumps(case))
    with pytest.raises(SystemExit, match='expect_go'):
        load_case(path, 'delete')


def test_text_body_is_delivered_verbatim():
    body = 'name=caf%C3%A9&note=café\n'
    with httpx.Client() as client:
        request = client.build_request(
            'POST',
            'http://test.local/',
            **_request_args({'path': '/', 'text': body, 'headers': [['content-type', 'application/x-www-form-urlencoded']]}),
        )
    assert request.content == body.encode()
    assert request.headers['content-type'] == 'application/x-www-form-urlencoded'
    with pytest.raises(ValueError, match='mutually exclusive'):
        _request_args({'path': '/', 'text': '', 'json': {}})
    with pytest.raises(ValueError, match='mutually exclusive'):
        _request_args({'path': '/', 'text': 'a', 'body': 'b'})


def test_stub_method_and_subset_query():
    rows = [
        {
            'lane': 'twilio',
            'match': {'method': 'GET', 'path': '/list', 'query': {'old': '1'}, 'query_contains': {'blank': ''}},
        }
    ]
    with closing(ProviderStub(rows)) as stub:
        query = (('old', '1'), ('blank', 'different'), ('blank', ''), ('extra', '2'))
        assert stub.answer('GET', '/list', b'', query)[0] == 200
        assert stub.answer('POST', '/list', b'', query)[0] == 599
        assert stub.answer('GET', '/list', b'', query[:2])[0] == 599


def test_redis_set_seeding_and_request_outage():
    client = fakeredis.FakeRedis()
    _seed_side_stores(
        {'redis': {'plain': 'ok', 'cache:<project>': 'value'}, 'redis_sets': {'apps': ['a', 'b', 'a'], 'empty': []}},
        client,
        'demo-test',
    )
    assert client.get('cache:demo-test') == b'value'
    assert client.smembers('apps') == {b'a', b'b'}
    assert not client.exists('empty')
    with _redis_outage(client), pytest.raises(ConnectionError):
        client.smembers('apps')
    assert client.get('plain') == b'ok'
    assert client.smembers('apps') == {b'a', b'b'}


def test_invalid_query_timestamp_is_preserved():
    invalid = '2026-01-02T25:04:05Z'
    hits = []
    assert _mask_server_time(invalid, (0, 1), hits) == invalid
    assert hits == []


def test_recorder_clocks(monkeypatch):
    import datetime

    from grpc import _channel

    instant = parse_instant('2026-01-02T03:04:05Z')
    monkeypatch.setattr(datetime, 'datetime', datetime.datetime)
    freeze_clock(instant)
    assert datetime.datetime.now(datetime.timezone.utc) == instant
    module = SimpleNamespace(time=time)
    real_time = time.time
    with _csat_clock(module, instant):
        assert int(module.time.time()) == int(instant.timestamp())
        assert time.time is real_time
    assert module.time is time
    monotonic = time.monotonic
    with _request_clock(instant):
        assert time.time() == instant.timestamp()
        assert time.monotonic is monotonic
        assert _channel._deadline(10) >= real_time()
    assert time.time is real_time


def test_twilio_sdk_call_stays_on_loopback(monkeypatch):
    from twilio.http.http_client import TwilioHttpClient

    monkeypatch.setattr(TwilioHttpClient, 'request', TwilioHttpClient.request)
    path = '/2010-04-01/Accounts/ACsynthetic/OutgoingCallerIds.json'
    rows = [
        {
            'lane': 'twilio',
            'match': {'method': 'GET', 'path': path, 'query_contains': {'PhoneNumber': '+15550100000'}},
            'respond': {'json': {'outgoing_caller_ids': [], 'next_page_uri': None}},
        }
    ]
    with closing(ProviderStub(rows)) as stub:
        redirect_twilio_api(stub.url)
        assert Client('ACsynthetic', 'test').outgoing_caller_ids.list(phone_number='+15550100000') == []
        assert [(call['method'], call['path']) for call in stub.calls] == [('GET', path)]
