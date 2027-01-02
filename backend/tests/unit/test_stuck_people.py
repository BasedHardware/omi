"""People with stuck recordings: who counts, under which age and cause, and what fails closed."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import fakeredis
import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response

from database import stuck_people as store
from utils.sync import capture_receipt_telemetry, stuck_people

DAY = store.DAY
NOW = 1_800_000_000.0


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(store, '_client', client)
    return client


@pytest.fixture(autouse=True)
def fresh_gauges(monkeypatch):
    stuck_people.PEOPLE.clear()
    stuck_people.ANY_REFUSAL_24H_168H.clear()
    stuck_people.OBSERVED_AT.clear()
    monkeypatch.setattr(stuck_people, '_published', {})


def _series():
    return {
        (s.labels['symptom'], s.labels['cause'], s.labels['age']): s.value
        for s in stuck_people.PEOPLE.collect()[0].samples
    }


def _observed():
    return {s.labels['symptom']: s.value for s in stuck_people.OBSERVED_AT.collect()[0].samples}


def _any_refusal():
    samples = stuck_people.ANY_REFUSAL_24H_168H.collect()[0].samples
    if not samples:
        return None
    (sample,) = samples
    assert sample.name == 'omi_sync_stuck_people_any_refusal_24h_168h'
    assert sample.labels == {'symptom': 'refused_upload'}
    return sample.value


@pytest.mark.parametrize('age, expected', [(DAY - 1, 0), (DAY, 1), (3 * DAY, 1), (7 * DAY - 1, 1), (7 * DAY, 0)])
def test_any_refusal_uses_the_first_refusal_age(redis, age, expected):
    store.record_refusal('u1', ['a.bin'], 'other', NOW - age)
    store.record_refusal('u1', ['a.bin'], 'privacy', NOW)
    assert store.refused_people(NOW).any_24h_168h == expected


def test_the_last_refusal_must_be_recent_for_the_same_file(redis):
    store.record_refusal('u1', ['a.bin'], 'other', NOW - 2 * DAY)
    store.record_refusal('u1', ['a.bin'], 'privacy', NOW - DAY)
    store.record_refusal('u1', ['fresh.bin'], 'other', NOW)
    assert store.refused_people(NOW).any_24h_168h == 1
    assert store.refused_people(NOW + 1).any_24h_168h == 0
    store.record_refusal('u1', ['a.bin'], 'privacy', NOW + 2)
    assert store.refused_people(NOW + 1).any_24h_168h == 0


def test_first_refusal_time_survives_retries_and_acceptance_clears_the_file(redis):
    store.record_refusal('u1', ['a.bin', 'b.bin'], 'session_mismatch', NOW - 2 * DAY)
    store.record_refusal('u1', ['a.bin', 'b.bin'], 'coverage_unproven', NOW)
    expected = store.Refusals({store.owner_key('u1'): (NOW - 2 * DAY, 'coverage_unproven')}, 1)
    assert store.refused_people(NOW) == expected

    store.record_acceptance('u1', ['a.bin'])
    assert store.refused_people(NOW) == expected  # b.bin is still refused
    store.record_acceptance('u1', ['b.bin'])
    assert store.refused_people(NOW) == ({}, 0)


def test_a_file_not_retried_in_a_day_does_not_count_and_is_later_forgotten(redis):
    store.record_refusal('u1', ['old.bin'], 'privacy', NOW - 4 * DAY)
    store.record_refusal('u1', ['new.bin'], 'other', NOW)
    assert store.refused_people(NOW) == ({store.owner_key('u1'): (NOW, 'other')}, 0)
    assert redis.hlen('stuck_people:refused:v1:' + store.owner_key('u1')) == 1


def test_the_store_is_bounded_per_owner_and_holds_no_uid_or_filename(redis):
    names = [f'recording-{i}.bin' for i in range(store.MAX_FILES_PER_OWNER + 20)]
    store.record_refusal('secret-uid', names, 'other', NOW)
    key = 'stuck_people:refused:v1:' + store.owner_key('secret-uid')
    assert redis.hlen(key) == store.MAX_FILES_PER_OWNER
    assert 0 < redis.ttl(key) <= store.FORGET_SECONDS
    stored = b' '.join([*redis.keys(), *redis.hkeys(key), *redis.zrange(store._OWNERS, 0, -1)])
    assert b'secret-uid' not in stored and b'recording-' not in stored


def _marked(status, reason, branch):
    answer = JSONResponse(status_code=status, content={})
    capture_receipt_telemetry.mark(answer, reason=reason, branch=branch, memo='-')
    return answer


@pytest.mark.parametrize(
    'answer, outcome',
    [
        (JSONResponse(status_code=202, content={'job_id': 'j', 'status': 'queued'}), 'accepted'),
        (JSONResponse(status_code=200, content={'new_memories': []}), 'accepted'),
        (JSONResponse(status_code=202, content={'status': 'failed'}), None),
        (JSONResponse(status_code=202, content={'status': 'kept_on_device'}), None),
        (Response(status_code=204), None),
        (JSONResponse(status_code=429, content={'code': 'cloud_admission_refused'}), None),
        (JSONResponse(status_code=503, content={'code': 'backfill_capacity'}), None),
        (_marked(409, 'record_capture_conflict', 'session_mismatch'), 'session_mismatch'),
        (_marked(409, 'record_capture_conflict', 'owner_context_mismatch'), 'device_or_owner_mismatch'),
        (JSONResponse(status_code=409, content={'code': 'record_capture_conflict'}), 'recording_conflict'),
        (_marked(503, 'audio_coverage_unproven', 'coverage'), 'coverage_unproven'),
        (_marked(503, 'record_jobs_missing', 'conversation'), 'recording_not_ready'),
        (_marked(409, 'sync_batch_privacy_blocked', 'conversation_deleted'), 'privacy'),
        (JSONResponse(status_code=400, content={'code': 'audio_decode_failed'}), 'unusable_file'),
        (JSONResponse(status_code=503, content={'code': 'sync_batch_unavailable'}), 'server_unavailable'),
        (HTTPException(status_code=503, detail='x'), 'server_unavailable'),
        (RuntimeError(), 'server_unavailable'),
        (JSONResponse(status_code=409, content={'code': 'brand_new_code'}), 'other'),
    ],
)
def test_classify(answer, outcome):
    assert stuck_people.classify(answer) == outcome
    assert outcome in stuck_people.CAUSES | {'accepted', None}


@pytest.fixture
def inline(monkeypatch):
    monkeypatch.setattr(stuck_people, 'submit_with_context', lambda _executor, fn, *args: fn(*args))


@pytest.mark.asyncio
async def test_handler_answers_are_recorded_and_returned_unchanged(redis, inline):
    refusal = JSONResponse(status_code=409, content={'code': 'record_capture_conflict'})
    answers = [refusal, HTTPException(status_code=503), JSONResponse(status_code=202, content={'status': 'queued'})]

    @stuck_people.observe_upload
    async def handler(**_kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    upload = {'uid': 'u1', 'files': [SimpleNamespace(filename='a.bin')]}
    precheck = {'uid': 'u1', 'payload': SimpleNamespace(files=[SimpleNamespace(name='a.bin')])}
    assert await handler(**upload) is refusal
    with pytest.raises(HTTPException):
        await handler(**precheck)
    assert redis.hlen('stuck_people:refused:v1:' + store.owner_key('u1')) == 1  # both name the same file
    assert (await handler(**upload)).status_code == 202
    assert redis.hlen('stuck_people:refused:v1:' + store.owner_key('u1')) == 0


@pytest.mark.asyncio
async def test_names_are_taken_before_the_handler_renames_the_files(redis, inline):
    upload = SimpleNamespace(filename='a.bin')

    @stuck_people.observe_upload
    async def handler(**_kwargs):
        upload.filename = 'a_1.bin'
        return JSONResponse(status_code=202, content={'status': 'queued'})

    store.record_refusal('u1', ['a.bin'], 'recording_not_ready', NOW)
    await handler(uid='u1', files=[upload])
    assert store.refused_people(NOW) == ({}, 0)


@pytest.mark.asyncio
async def test_a_broken_store_or_the_kill_switch_never_changes_the_answer(monkeypatch, inline):
    calls = []
    monkeypatch.setattr(store, '_client', SimpleNamespace(eval=lambda *a: calls.append(a) or 1 / 0))
    answer = JSONResponse(status_code=409, content={})

    @stuck_people.observe_upload
    async def handler(**_kwargs):
        return answer

    upload = {'uid': 'u1', 'files': [SimpleNamespace(filename='a.bin')]}
    assert await handler(**upload) is answer
    monkeypatch.setenv('BATCH_CENSUS_EXPORT_ENABLED', 'false')
    assert await handler(**upload) is answer
    assert len(calls) == 1
    assert await stuck_people.measure(firestore_client=object(), now=NOW) == {}
    assert _any_refusal() is None


def _jobs(monkeypatch, rows):
    """rows: (state, owner_key, enqueued_at, decision[, last hold]), served in owner order like the index."""

    def next_job(_client, state, after, before, *, seen=None):
        for index, (row_state, owner, enqueued_at, decision, *hold) in enumerate(rows):
            if row_state != state or not after < owner < before:
                continue
            if seen is not None and (owner, index) <= (seen['owner_key'], seen['segment_id']):
                continue
            job = {'owner_key': owner, 'owner_id': owner, 'segment_id': index}
            if state not in ('record_pending', 'record_recovery_waiting'):
                job['capture_at'] = 1  # like the real rows, uncaptured ones have none
            if seen is not None:
                seen['capture_at']  # the real cursor needs it
            last = {'reason': hold[0]} if hold else None
            return {**job, 'enqueued_at': enqueued_at, 'compute_decision': decision, 'last_policy_hold': last}
        return None

    def oldest(_client, state, owner_id):
        return {'enqueued_at': min(row[2] for row in rows if row[0] == state and row[1] == owner_id)}

    rows = sorted(rows, key=lambda row: row[1])
    monkeypatch.setattr(store, 'next_held_job', next_job)
    monkeypatch.setattr(store, 'oldest_owner_job', oldest)


def _held(state):
    people = {}
    for owners in store.OWNER_SLICES:
        people |= store.held_people(None, state, owners, store.ReadBudget(1000))
    return people


def test_an_unordered_state_uses_the_owners_oldest_job(monkeypatch):
    _jobs(monkeypatch, [('record_pending', '0a', NOW, None), ('record_pending', '0a', NOW - 44 * DAY, None)])
    assert _held('record_pending') == {'0a': NOW - 44 * DAY}


@pytest.mark.parametrize('state', ['record_pending', 'record_recovery_waiting'])
def test_a_limit_held_row_without_a_capture_time_does_not_drop_the_count(monkeypatch, state):
    fair_use = {'outcome': 'held', 'reason': 'fair_use_restricted'}
    _jobs(monkeypatch, [(state, '0a', NOW - 9 * DAY, fair_use), (state, '0b', NOW - 5 * DAY, None)])
    assert _held(state) == {'0b': NOW - 5 * DAY}


def test_a_limit_held_job_does_not_hide_the_same_persons_stuck_job(monkeypatch):
    fair_use = {'outcome': 'held', 'reason': 'fair_use_restricted'}
    _jobs(
        monkeypatch,
        [
            ('retry', '0a', NOW - 9 * DAY, fair_use),
            ('retry', '0a', NOW - 8 * DAY, None, 'allowance_unavailable'),
            ('retry', '0a', NOW - 5 * DAY, {'outcome': 'allowed'}, 'allowance_exhausted'),
            ('retry', '0b', NOW - 9 * DAY, fair_use),
            ('retry', '0b1', NOW - 9 * DAY, {'outcome': 'held', 'reason': 'intake_missing'}),
        ],
    )
    assert _held('retry') == {'0a': NOW - 5 * DAY, '0b1': NOW - 9 * DAY}


def test_an_old_hold_does_not_excuse_a_transcript_that_is_already_made(monkeypatch):
    _jobs(monkeypatch, [('result_ready', '0a', NOW - 9 * DAY, None, 'allowance_exhausted')])
    assert _held('result_ready') == {'0a': NOW - 9 * DAY}


@pytest.mark.asyncio
async def test_each_person_counts_once_per_symptom_and_the_union_is_distinct(redis, monkeypatch):
    both, held, fresh, plan = store.owner_key('both'), '0a', 'fb', '7c'
    redis.set(store._SINCE, int(NOW - 40 * DAY))
    store.record_refusal('both', ['a.bin'], 'session_mismatch', NOW - 2 * DAY)
    store.record_refusal('both', ['a.bin'], 'session_mismatch', NOW)
    store.record_refusal('refused-only', ['c.bin'], 'privacy', NOW - DAY)
    store.record_refusal('refused-only', ['c.bin'], 'privacy', NOW)
    store.record_refusal('just-refused', ['d.bin'], 'other', NOW - 60)
    _jobs(
        monkeypatch,
        [
            ('result_ready', both, NOW - 10 * DAY, None),
            ('quarantined', both, NOW - 40 * DAY, None),
            ('provider_pending', held, NOW - 5 * DAY, None),
            ('ready', fresh, NOW - 3600, {'outcome': 'unattempted'}),
            ('ready', plan, NOW - 9 * DAY, {'outcome': 'held', 'reason': 'allowance_exhausted'}),
            ('record_pending', 'aa', 0, None),
        ],
    )

    assert await stuck_people.measure(firestore_client=object(), now=NOW) == {
        'held_upload': 2,
        'refused_upload': 2,
        'either': 3,
    }
    assert _any_refusal() == 2
    assert _series() == {
        ('held_upload', 'transcript_held', '1d_3d'): 0,
        ('held_upload', 'quarantined', '30d_plus'): 1,
        ('held_upload', 'awaiting_transcription', '3d_7d'): 1,
        ('refused_upload', 'session_mismatch', '1d_3d'): 1,
        ('refused_upload', 'privacy', '1d_3d'): 1,
        ('refused_upload', 'other', '1d_3d'): 0,
        ('either', 'any', '30d_plus'): 1,
        ('either', 'any', '3d_7d'): 1,
        ('either', 'any', '1d_3d'): 1,
    }

    _jobs(monkeypatch, [('quarantined', both, NOW - 40 * DAY, None)])
    await stuck_people.measure(firestore_client=object(), now=NOW)
    assert _series()['held_upload', 'awaiting_transcription', '3d_7d'] == 0


@pytest.mark.asyncio
async def test_older_refusal_and_hold_do_not_hide_other_files_or_change_the_oldest_buckets(redis, monkeypatch):
    redis.set(store._SINCE, int(NOW - 10 * DAY))
    _jobs(monkeypatch, [('quarantined', store.owner_key('both'), NOW - 40 * DAY, None)])
    for name, days, cause in [('old', 9, 'privacy'), ('a', 4, 'session_mismatch'), ('b', 2, 'other')]:
        store.record_refusal('both', [name], cause, NOW - days * DAY)
        store.record_refusal('both', [name], cause, NOW)

    assert await stuck_people.measure(firestore_client=object(), now=NOW) == {
        'held_upload': 1,
        'refused_upload': 1,
        'either': 1,
    }
    assert _any_refusal() == 1
    assert _series()['refused_upload', 'privacy', '7d_30d'] == 1
    assert _series()['either', 'any', '30d_plus'] == 1
    original = _series()
    store.record_acceptance('both', ['a', 'b'])
    await stuck_people.measure(firestore_client=object(), now=NOW + 1)
    assert _series() == original
    assert _any_refusal() == 0
    assert _observed()['refused_upload'] == NOW + 1


@pytest.mark.asyncio
async def test_partial_or_failed_refusal_read_keeps_the_last_complete_count_and_clock(redis, monkeypatch):
    redis.set(store._SINCE, int(NOW - 3 * DAY))
    _jobs(monkeypatch, [])
    store.record_refusal('u1', ['a'], 'other', NOW - 2 * DAY)
    store.record_refusal('u1', ['a'], 'other', NOW)
    await stuck_people.measure(firestore_client=object(), now=NOW)
    assert _any_refusal() == 1

    pipe = Mock()
    pipe.execute.side_effect = [[], ConnectionError()]
    monkeypatch.setattr(redis, 'pipeline', lambda **kwargs: pipe)
    for moment in (NOW + 1, NOW + 2):
        assert await stuck_people.measure(firestore_client=object(), now=moment) == {'held_upload': 0}
        assert _observed() == {'held_upload': moment, 'refused_upload': NOW, 'either': NOW}
        assert _any_refusal() == 1


@pytest.mark.asyncio
async def test_one_refusal_pass_and_no_extra_held_queries(redis, monkeypatch):
    redis.set(store._SINCE, int(NOW - 2 * DAY))
    for i in range(51):  # cross the Redis pipeline page boundary
        store.record_refusal(str(i), ['a', 'b'], 'other', NOW - DAY)
    client = Mock(wraps=redis)
    pipe = Mock(wraps=redis.pipeline(transaction=False))
    client.pipeline.return_value = pipe
    monkeypatch.setattr(store, '_client', client)
    next_job = Mock(return_value=None)
    monkeypatch.setattr(store, 'next_held_job', next_job)

    totals = await stuck_people.measure(firestore_client=object(), now=NOW)
    assert totals == {'held_upload': 0, 'refused_upload': 51, 'either': 51}
    assert _any_refusal() == 51
    commands = [call[0] for call in client.method_calls]
    assert commands == ['set', 'get', 'zremrangebyscore', 'zrangebyscore', 'pipeline', 'pipeline']
    assert [call[0] for call in pipe.method_calls] == ['hgetall'] * 50 + ['execute', 'hgetall', 'execute']
    assert next_job.call_count == len(store.HELD_CAUSES) * len(store.OWNER_SLICES)


@pytest.mark.asyncio
async def test_refusals_are_absent_not_zero_until_a_day_has_been_recorded(redis, monkeypatch):
    _jobs(monkeypatch, [])
    assert await stuck_people.measure(firestore_client=object(), now=NOW) == {'held_upload': 0}
    assert _observed() == {'held_upload': NOW}
    assert _any_refusal() is None
    assert _series() == {('held_upload', 'transcript_held', '1d_3d'): 0}  # a measured zero is a series
    assert (await stuck_people.measure(firestore_client=object(), now=NOW + DAY))['refused_upload'] == 0
    assert _observed()['refused_upload'] == NOW + DAY
    assert _any_refusal() == 0


@pytest.mark.asyncio
async def test_a_pass_over_its_read_budget_publishes_no_held_count(redis, monkeypatch):
    redis.set(store._SINCE, int(NOW - 2 * DAY))
    monkeypatch.setattr(stuck_people, 'MAX_READS_PER_PASS', 5)
    _jobs(monkeypatch, [('result_ready', f'{i:x}0', NOW - 2 * DAY, None) for i in range(16)])
    assert await stuck_people.measure(firestore_client=object(), now=NOW) == {'refused_upload': 0}
    assert _observed() == {'refused_upload': NOW}
    assert _any_refusal() == 0


def test_owner_slices_cover_every_owner_key():
    for first in '0123456789abcdef':
        for key in (first + '0' * 63, first + 'f' * 63):
            assert sum(after < key < before for after, before in store.OWNER_SLICES) == 1


def test_alert_reads_the_published_metric(request):
    path = request.config.rootpath
    root = path if (path / 'charts').exists() else path / 'backend'
    (rule,) = json.loads((root / 'charts/monitoring/alerts/stuck-people.json').read_text())
    expr = rule['data'][0]['model']['expr']
    assert 'omi_stuck_people{' in expr and 'omi_stuck_people_observed_at_seconds{' in expr
    assert f'symptom="{stuck_people.HELD}"' in expr
    # A failed measurement keeps exporting the old stamp, so the missing arm must judge its age.
    assert 'absent(max(last_over_time(omi_stuck_people_observed_at_seconds{' in expr and '> time() - 10800)' in expr
