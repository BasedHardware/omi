"""Requested language against the one the vendor reported, through the real clients (mock transport, synthetic words)."""

import asyncio

import httpx
import pytest

from utils import http_client
from utils.batch_pipeline import language_metrics, provider_stt
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.stt import allowance_watch, soniox_batch

SECONDS = 5.0


@pytest.fixture(autouse=True)
def vendors(monkeypatch):
    monkeypatch.setattr(allowance_watch, 'entitlement', lambda *a, **kw: ('paid_or_trial', None))
    monkeypatch.setattr(soniox_batch, 'authorization', lambda *a, **kw: {})
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-not-a-key')
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'false')

    async def no_hint(*args, **kwargs):
        return None

    monkeypatch.setattr('utils.stt.modulate_batch.single_language_hint_for_user_async', no_hint)


def reply(service, pieces):
    """``pieces`` are (text, reported language or None), one second each."""

    def handler(request):
        if service == 'modulate':
            utterances = [
                {
                    'text': t,
                    'start_ms': i * 1000,
                    'duration_ms': 800,
                    'speaker': 1,
                    **({} if c is None else {'language': c}),
                }
                for i, (t, c) in enumerate(pieces)
            ]
            return httpx.Response(200, json={'text': 'synthetic', 'duration_ms': 5000, 'utterances': utterances})
        if request.url.path.endswith('/transcript'):
            tokens = [
                {'text': f' {t}', 'start_ms': i * 1000, 'end_ms': i * 1000 + 800, 'speaker': '1', 'language': c}
                for i, (t, c) in enumerate(pieces)
            ]
            return httpx.Response(200, json={'text': 'synthetic', 'tokens': tokens})
        return httpx.Response(200, json={'id': '11111111-1111-4111-8111-111111111111', 'status': 'completed'})

    return handler


def counts():
    return {
        tuple(sample.labels[k] for k in ('provider', 'language', 'outcome')): sample.value
        for sample in language_metrics.VENDOR_LANGUAGES.collect()[0].samples
        if sample.name.endswith('_total')
    }


def transcribe(monkeypatch, service, language, pieces):
    item = WorkItem('unit', 'synthetic-owner', 1700000000.0, 'gs://synthetic/pcm', SECONDS, Priority.FRESH)
    inspected = (b'\0\0' * int(16000 * SECONDS), SECONDS, [{'start': 0.0, 'end': SECONDS}])
    before = counts()

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply(service, pieces))) as client:
            monkeypatch.setattr(http_client, 'get_batch_vendor_client', lambda: client)
            return await provider_stt.transcribe_async(item, language, inspected, service=service)

    payload = asyncio.run(call())
    after = counts()
    return payload, {key: after[key] - before.get(key, 0) for key in after if after[key] != before.get(key, 0)}


@pytest.mark.parametrize('service', ['modulate', 'soniox'])
@pytest.mark.parametrize(
    'requested,pieces,language,outcome',
    [
        ('he', [('synthetic', 'he')], 'he', 'same'),
        ('iw', [('synthetic', 'he-IL')], 'he', 'same'),
        ('no', [('synthetic', 'nb')], 'no', 'same'),
        ('he', [('synthetic', 'ar')], 'he', 'other'),
        # Most text decides, not the last word heard and not the number of words.
        ('he', [('synthetic', 'he'), ('ok', 'en'), ('ok', 'en')], 'he', 'same'),
        ('tr', [('ok', 'tr'), ('synthetic', 'de')], 'tr', 'other'),
        ('he', [('synthetic', None)], 'he', 'unknown'),
        ('he', [('synthetic', 'und')], 'he', 'unknown'),
    ],
)
def test_one_reply_counts_once_by_requested_language(monkeypatch, service, requested, pieces, language, outcome):
    payload, counted = transcribe(monkeypatch, service, requested, pieces)
    assert counted == {(service, language, outcome): 1}
    # The mark is for the count only: the stored words keep their shape.
    assert all(set(word) == {'text', 'word', 'timestamp', 'speaker'} for word in payload['words'])


def test_an_unreported_language_is_unknown_although_the_result_names_the_requested_one(monkeypatch):
    payload, counted = transcribe(monkeypatch, 'modulate', 'he', [('synthetic', None)])
    assert payload['language'] == 'he' and counted == {('modulate', 'he', 'unknown'): 1}


@pytest.mark.parametrize('requested', ['en', 'multi', '', None, 'synthetic'])
def test_a_language_outside_the_closed_set_is_not_counted(monkeypatch, requested):
    assert transcribe(monkeypatch, 'soniox', requested, [('synthetic', 'en')])[1] == {}


def test_every_series_starts_at_zero_in_a_closed_set():
    assert set(counts()) == {
        (provider, language, outcome)
        for provider in ('modulate', 'soniox')
        for language in language_metrics.COUNTED_LANGUAGES
        for outcome in ('same', 'other', 'unknown')
    }
    assert {'he', 'no', 'id', 'ar', 'hi', 'tr'} <= language_metrics.COUNTED_LANGUAGES
    assert not {'multi', 'en', 'de'} & language_metrics.COUNTED_LANGUAGES


def test_a_failing_counter_never_costs_the_paid_reply(monkeypatch):
    class Broken:
        def labels(self, *args):
            raise RuntimeError('synthetic')

    monkeypatch.setattr(language_metrics, 'VENDOR_LANGUAGES', Broken())
    language_metrics.record_vendor_language('soniox', 'he', [{'text': 'synthetic', 'language': 'he'}])
