"""SCA-9435: the refused-upload speech count, through the upload route. It may only count."""

from concurrent.futures import Future
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import struct
from time import time
from unittest.mock import MagicMock

import numpy as np
import pytest

from config import batch_pipeline_refused_speech as config
from database.batch_engine_pin import EnginePin
from database import sync_record_wait_cache
from database.sync_content_documents import sync_content_document
from routers import sync as router
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_record_wal_handoff import ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_rollover import (
    CID,
    INTAKE,
    LATEST,
    ORIGIN,
    OWNER,
    RECORD,
    UNIT,
    client,  # noqa: F401
    rollover,  # noqa: F401
)
from tests.unit.test_record_wal_settle import RATE, voice
from utils.batch_pipeline import refused_speech as measure
from utils.sync.capture_manifest import issue_capture_manifest
from utils.sync.segment_split import _cleanup_files


def packed(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320))


def totals():
    return {
        tuple(sample.labels.values()): sample.value
        for metric in (measure.seconds, measure.files)
        for sample in next(iter(metric.collect())).samples
        if sample.name.endswith('_total') and sample.value
    }


def added(before):
    return {key: round(value - before.get(key, 0), 2) for key, value in totals().items() if value != before.get(key)}


@pytest.fixture
def refused(rollover, client, monkeypatch):  # noqa: F811
    rollover.start = int(time()) - 7200
    rollover.rows[UNIT].update(capture_at=float(rollover.start), duration_seconds=4.0)
    rollover.seen, rollover.dirs, rollover.markers = [], [], set()
    rollover.bounds = []
    rollover.generation_ids = [CID]
    rollover.speech = [{'start': 0.0, 'end': 1.5, 'duration': 1.5}]

    def generations(uid, sid, *, started_before, finished_after, **kwargs):
        rollover.bounds.append((finished_after.timestamp(), started_before.timestamp()))
        return [dict(rollover.rows[(*ROW_PATH[:-1], key)], id=key) for key in rollover.generation_ids]

    monkeypatch.setattr(config, 'SAMPLE_PERCENT', 100)
    monkeypatch.setattr(measure, 'get_recording_generations', generations)
    monkeypatch.setattr(measure, '_plan_class', lambda uid, now: 'paid')

    def claim(content_id):
        new = content_id not in rollover.markers
        rollover.markers.add(content_id)
        return new

    def detector(pcm):
        rollover.seen.append(len(pcm) / 2 / RATE)
        return rollover.speech

    def inline(executor, fn, *args):
        rollover.dirs.append(Path(args[-1][0]).parent)
        future = Future()
        try:
            future.set_result(fn(*args))
        except BaseException as error:
            future.set_exception(error)
        return future

    monkeypatch.setattr(measure, 'claim_refused_speech_marker', claim)
    monkeypatch.setattr(measure, 'offline_pcm_speech_segments', detector)
    monkeypatch.setattr(measure, 'submit_with_context', inline)

    def post(seconds=30.0, sid=ORIGIN, skew=0, device='12345678'):
        name, body = f'audio_omi_pcm16_16000_1_fs160_{rollover.start}.bin', packed(voice(seconds, seed=3))
        claims = [dict(name=name, sha256=hashlib.sha256(body).hexdigest())]
        before = deepcopy(rollover.rows)
        arrival = time()
        stamp = {} if skew is None else {'X-Request-Start-Time': str(arrival + skew)}
        monkeypatch.setattr(router, 'started_at', MagicMock(get=lambda: arrival))
        response = client.post(
            '/v2/sync-local-files',
            params=dict(conversation_id=CID, recording_session_id=sid),
            headers={
                **stamp,
                'X-App-Platform': 'android',
                'X-Device-Id-Hash': device,
                'X-Omi-Sync-Capture-Manifest': issue_capture_manifest(UID, f'android_{device}', CID, claims),
            },
            files=[('files', (name, body, 'application/octet-stream'))],
        )
        assert response.status_code == 409
        # A deleted or opted-out target is refused by the privacy check, before the measurement is reached.
        assert response.json()['code'] in ('record_capture_conflict', 'record_capture_privacy_blocked')
        assert rollover.rows == before
        assert not any(path.exists() for path in rollover.dirs) and measure._slot.acquire(blocking=False)
        measure._slot.release()
        return response

    rollover.send = post
    return rollover


def test_counts_uncovered_speech_once_and_removes_its_copy(refused):
    before = totals()
    refused.send()
    assert refused.seen == [26.0]  # only the part no finished unit covers reaches the detector
    assert added(before) == {
        ('paid', 'new', 'covered'): 4.0,
        # The first ten seconds after covered audio may be clock error, so they are counted apart.
        ('paid', 'new', 'edge_speech'): 1.5,
        ('paid', 'new', 'edge_non_speech'): 8.5,
        ('paid', 'new', 'non_speech'): 16.0,
        ('measured',): 1.0,
    }
    before = totals()
    refused.send()
    assert added(before) == {('repeat',): 1.0} and len(refused.dirs) == 2


def test_audio_held_by_a_neighbor_conversation_is_covered(refused):
    neighbor = 'neighbor'
    record, segment = measure.record_identity(UID, neighbor)
    namespace = UNIT[0].removesuffix('_jobs')
    refused.rows[namespace + '_intakes', 'bp_' + record] = dict(segment_ids=[segment])
    refused.rows[namespace + '_jobs', segment] = dict(
        state='committed', capture_at=refused.start + 4.0, duration_seconds=26.0
    )
    refused.rows[(*ROW_PATH[:-1], neighbor)] = dict(refused.rows[ROW_PATH], id=neighbor)
    refused.generation_ids.append(neighbor)
    before = totals()
    refused.send()
    assert not refused.seen and added(before) == {('paid', 'new', 'covered'): 30.0, ('measured',): 1.0}


@pytest.mark.parametrize('skew', [171, 349, -171])
def test_late_phone_clock_is_corrected_for_lookup_and_coverage(refused, skew):
    server_start = refused.start - skew
    refused.rows[UNIT].update(capture_at=server_start, duration_seconds=30.0)
    before = totals()
    refused.send(skew=skew)
    assert refused.bounds == [(server_start, server_start + 30)]
    assert not refused.seen
    assert added(before) == {('paid', 'new', 'covered'): 30.0, ('measured',): 1.0}


@pytest.mark.parametrize('skew', [None, float('nan'), 3600])
def test_unknown_clock_skips_before_claim_or_reads(refused, skew):
    before = totals()
    refused.send(skew=skew)
    assert not refused.markers and not refused.dirs and not refused.bounds and not refused.seen
    assert added(before) == {('unclear',): 1.0}


@pytest.mark.parametrize('jobs, expected', [(11, 'measured'), (12, 'too_large')])
def test_document_budget_includes_privacy_lineage_and_plan(refused, jobs, expected):
    # One generation, five privacy reads, one intake and two reserved plan reads leave eleven jobs.
    segments = [f'segment-{i}' for i in range(jobs)]
    refused.rows[INTAKE]['segment_ids'] = segments
    for segment in segments:
        refused.rows[UNIT[0], segment] = dict(refused.rows[UNIT])
    before = totals()
    refused.send()
    assert added(before)[expected,] == 1
    assert bool(refused.seen) == (expected == 'measured')


def test_redis_limits_distinct_samples_per_day(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: client)
    client.set.side_effect = [True, False, True]
    pipe = client.pipeline.return_value.__enter__.return_value
    pipe.incr.return_value.expire.return_value.execute.side_effect = [(3000, True), (3001, True)]
    assert sync_record_wait_cache.claim_refused_speech_marker('last')
    assert not sync_record_wait_cache.claim_refused_speech_marker('last')
    assert sync_record_wait_cache.claim_refused_speech_marker('over') is None
    client.delete.assert_called_once()  # tomorrow's retry may still be measured
    assert pipe.incr.call_count == 2
    assert config.MAX_DAILY_SAMPLES * config.MAX_DOCUMENT_READS == 60_000


@pytest.mark.parametrize(
    'path, change',
    [
        (ROW_PATH, dict(deleted=True)),
        (ROW_PATH, dict(discarded=True)),
        (ROW_PATH, dict(is_locked=True)),
        (ROW_PATH, dict(sync_merged_into='elsewhere')),
        (ROW_PATH, dict(private_cloud_sync_enabled=False)),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other', recording_session_id=LATEST))),
        (ROW_PATH, dict(client_device_id='android_other')),
        (UNIT, dict(state='queued')),
        (INTAKE, dict(segment_ids=[])),
    ],
)
def test_restricted_or_unclear_record_reaches_no_detector(refused, path, change):
    refused.rows[path].update(change)
    before = totals()
    refused.send()
    assert not refused.seen and set(added(before)) <= {('unclear',), ('failed',)}


@pytest.mark.parametrize('case', ['switch', 'sample', 'busy', 'marker', 'detector', 'submit'])
def test_off_busy_or_failing_never_changes_the_answer(refused, monkeypatch, case):
    expected = refused.send().json()
    refused.markers.clear()
    refused.seen.clear()

    def broken(*args, **kwargs):
        raise RuntimeError('unavailable')

    if case == 'switch':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    elif case == 'sample':
        monkeypatch.setattr(config, 'SAMPLE_PERCENT', 0)
    elif case != 'busy':
        name = dict(marker='claim_refused_speech_marker', detector='offline_pcm_speech_segments').get(case)
        monkeypatch.setattr(measure, name or 'submit_with_context', broken)
    before = totals()
    if case == 'busy':
        original = measure.launch

        def while_busy(**kwargs):
            assert measure._slot.acquire(blocking=False)
            try:
                original(**kwargs)
            finally:
                measure._slot.release()

        monkeypatch.setattr(measure, 'launch', while_busy)
    assert refused.send().json() == expected
    assert not refused.seen
    outcome = {'busy': ('busy',), 'switch': None, 'sample': None}.get(case, ('failed',))
    assert added(before) == ({outcome: 1.0} if outcome else {})


@pytest.fixture
def pinned(refused, monkeypatch, capsys):
    """The account is pinned to Go, its recording is still Python's, and the account is in the sample."""

    async def pin(*args, **kwargs):
        return EnginePin('go', 3)

    monkeypatch.setattr(router, 'session_log_configured', lambda: True)
    monkeypatch.setattr(router.go_session_intake, 'admission_pin', pin)
    monkeypatch.setattr(router.go_session_intake, 'record_upload_pin', pin)
    monkeypatch.setattr(router.go_session_intake, 'external_record_enabled', lambda *a, **kw: True)
    monkeypatch.setattr(router.go_session_intake, 'record_wal_enabled', lambda *a, **kw: False)
    monkeypatch.setattr(config, 'SAMPLE_PERCENT', 0)
    monkeypatch.setattr(config, 'GO_ACCOUNT_PERCENT', 100)
    monkeypatch.setattr(config, 'GO_SAMPLE_PERCENT', 100)
    monkeypatch.setattr(measure, 'refused_speech_accounts', lambda *found: dict(accounts=1, seen=sum(found[2:])))

    def events(name='refused_speech_go'):
        found = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{')]
        return [event for event in found if event.get('event') == name]

    refused.events = events
    return refused


def test_a_go_account_is_reported_apart_with_no_identifier(pinned):
    before = totals()
    pinned.send()
    assert pinned.seen == [26.0] and not added(before)  # the counters stay for accounts not pinned to Go
    assert pinned.events() == [
        dict(
            event='refused_speech_go',
            severity='INFO',
            outcome='measured',
            phone_id='same',
            plan='paid',
            age='new',
            covered=4.0,
            speech=0.0,
            non_speech=16.0,
            edge_speech=1.5,
            edge_non_speech=8.5,
            so_far=dict(accounts=1, seen=31.5),
        )
    ]
    pinned.send()
    assert pinned.events() == [dict(event='refused_speech_go', severity='INFO', outcome='repeat', phone_id='same')]


def test_a_go_account_with_a_changed_phone_id_is_measured_against_its_own_recording(pinned, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'false')
    pinned.send(device='87654321')
    (event,) = pinned.events()
    assert (event['outcome'], event['phone_id'], event['covered']) == ('measured', 'changed', 4.0)


@pytest.mark.parametrize('device, branch', [('12345678', 'session_mismatch'), ('87654321', 'owner_context_mismatch')])
def test_each_refusal_says_whether_the_account_is_pinned(pinned, monkeypatch, device, branch):
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'false')
    pinned.send(device=device)
    assert [(e['branch'], e['go_pinned']) for e in pinned.events('sync_upload_decision')] == [(branch, True)]


@pytest.mark.parametrize(
    'path, change, outcome',
    [
        (UNIT, dict(state='queued'), 'unclear_unfinished'),
        (INTAKE, dict(segment_ids=[]), 'unclear_no_units'),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other')), 'unclear_restricted'),
    ],
)
def test_a_go_account_reports_why_a_file_was_skipped(pinned, path, change, outcome):
    pinned.rows[path].update(change)
    pinned.send()
    (event,) = pinned.events()
    assert event == dict(event='refused_speech_go', severity='INFO', outcome=outcome, phone_id='same')
    assert not pinned.seen


def ledger_path(record):
    return sync_content_document(StrictFirestore({}), UID, record).path


def test_changed_device_on_go_owned_recording_is_outside_the_sample(pinned, monkeypatch):
    pinned.rows[OWNER] = dict(batch_engine='go', batch_engine_epoch=3, go_batch_external=True)
    pinned.rows[ledger_path(RECORD)] = dict(engine='go', kind='native_record')
    launch = MagicMock()
    monkeypatch.setattr(measure, 'launch', launch)
    response = pinned.send(device='87654321')
    assert response.json() == dict(code='record_capture_conflict', detail='Retain local audio', retryable=False)
    launch.assert_not_called()
    assert [(e['branch'], e['go_pinned']) for e in pinned.events('sync_upload_decision')] == [
        ('owner_context_mismatch', True)
    ]


def test_a_neighbor_held_by_go_is_skipped_and_said_so(pinned):
    neighbor = 'neighbor'
    record, _ = measure.record_identity(UID, neighbor)
    pinned.rows[(*ROW_PATH[:-1], neighbor)] = dict(pinned.rows[ROW_PATH], id=neighbor)
    pinned.rows[ledger_path(record)] = dict(engine='go', kind='native_record')
    pinned.generation_ids.append(neighbor)
    pinned.send()
    assert [event['outcome'] for event in pinned.events()] == ['unclear_go_held'] and not pinned.seen


@pytest.mark.parametrize('case', ['switch', 'account', 'content'])
def test_a_go_account_outside_the_sample_costs_nothing(pinned, monkeypatch, case):
    if case == 'switch':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    else:
        monkeypatch.setattr(config, 'GO_ACCOUNT_PERCENT' if case == 'account' else 'GO_SAMPLE_PERCENT', 0)
    before = totals()
    pinned.send()
    assert not pinned.markers and not pinned.dirs and not pinned.events() and not added(before)


def test_only_totals_over_the_sampled_accounts_leave_redis(monkeypatch):
    rows, client = {}, MagicMock()
    pipe = client.pipeline.return_value.__enter__.return_value
    pipe.hincrbyfloat.side_effect = lambda key, account, value: (
        rows.setdefault(key, {}).__setitem__(account, rows.get(key, {}).get(account, 0) + value) or pipe
    )
    pipe.expire.return_value = pipe.hgetall.return_value = pipe
    names = ['sync:refused_speech:accounts:v1:same:' + kind for kind in ('audio', 'speech')]
    pipe.execute.side_effect = lambda: [None] * 4 + [
        {name.encode(): str(value).encode() for name, value in rows[key].items()} for key in names
    ]
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: client)
    add = sync_record_wait_cache.refused_speech_accounts
    assert add('one', 'same', 60, 0) == dict(accounts=1, largest_share=1, speech_share=0, error=None)
    add('one', 'same', 30, 0)
    found = add('two', 'same', 10, 5)
    assert (found['accounts'], found['largest_share'], found['speech_share']) == (2, 0.9, 0.05)
    # Residuals are -4.5 and 4.5 seconds: sqrt(2 * 40.5) / 100.
    assert found['error'] == pytest.approx(0.09)
    assert not any('one' in account or 'two' in account for account in rows[names[0]])
    pipe.execute.side_effect = ConnectionError
    assert add('one', 'same', 1, 0) == {}


def test_speech_beyond_the_clock_edge_is_certain(refused):
    # Speech 8 to 12 s after covered audio straddles the ten second edge.
    refused.speech = [{'start': 8.0, 'end': 12.0, 'duration': 4.0}]
    before = totals()
    refused.send()
    counted = added(before)
    assert counted['paid', 'new', 'speech'] == 2.0 and counted['paid', 'new', 'edge_speech'] == 2.0
    assert counted['paid', 'new', 'non_speech'] == 14.0 and counted['paid', 'new', 'edge_non_speech'] == 8.0
    assert refused.seen == [26.0]


def test_length_is_refused_before_decoding(refused, monkeypatch):
    monkeypatch.setattr(measure, 'MAX_AUDIO_SECONDS', 29)
    monkeypatch.setattr(measure, 'source_units', lambda paths: pytest.fail('decoded an oversized upload'))
    before = totals()
    refused.send()
    assert added(before) == {('too_large',): 1.0}


@pytest.mark.parametrize('end', ['dropped', 'raised', 'refused', 'unlinkable'])
def test_links_and_slot_are_released_exactly_once(tmp_path, monkeypatch, end):
    assert not inspect.iscoroutinefunction(measure.launch)  # no await, so no cancellation inside it
    monkeypatch.chdir(tmp_path)
    content_id = next(key for key in map(str, range(10000)) if config.refused_speech_selected(key))
    job = Path('syncing', UID, 'job')
    job.mkdir(parents=True)
    staged = job / f'audio_omi_pcm16_16000_1_fs160_{int(time())}.bin'
    staged.write_bytes(packed(voice(1.0, seed=4)))
    submitted, future = [], Future()

    def submit(executor, fn, *args):
        submitted.append(Path(args[-1][0]))
        if end == 'refused':
            raise RuntimeError('pool is full')
        return future

    monkeypatch.setattr(measure, 'submit_with_context', submit)
    # The second link to one name fails after the first was made.
    paths = [str(staged)] * (2 if end == 'unlinkable' else 1)
    before = totals()
    measure.launch(
        store=None,
        uid=UID,
        sid=ORIGIN,
        cid=CID,
        source='omi',
        device='d',
        content_id=content_id,
        paths=paths,
        clock=('1', 1),
    )
    links = config.refused_speech_dir(os.getpid())
    if end in ('dropped', 'raised'):
        assert submitted[0].samefile(staged)  # a link, not a copy
        _cleanup_files(paths)
        job.rmdir()  # the original is gone while its link is still open to the measurement
        assert submitted[0].exists() and not measure._slot.acquire(blocking=False)
        future.cancel() if end == 'dropped' else future.set_exception(MemoryError())
    else:
        assert staged.exists() and added(before) == {('failed',): 1.0}
        assert bool(submitted) is (end == 'refused')
    assert not links.exists()
    assert measure._slot.acquire(blocking=False)
    measure._slot.release()  # a bounded semaphore raises if anything released it twice


def test_one_percent_of_uploads_and_stable_across_retries():
    keys = [f'content-{n}' for n in range(20000)]
    chosen = [key for key in keys if config.refused_speech_selected(key)]
    assert 140 < len(chosen) < 260 and chosen == [key for key in keys if config.refused_speech_selected(key)]


@pytest.mark.parametrize(
    'spans, holes',
    [
        ([], [(0, 10)]),
        ([(0, 10)], []),
        ([(-5, 4), (3, 6)], [(6, 10)]),
        ([(1.5, 9)], []),  # clock drift: holes under two seconds are not missing audio
        ([(12, 20)], [(0, 10)]),
    ],
)
def test_uncovered(spans, holes):
    assert measure.uncovered(0, 10, spans) == holes


def test_plan_classes(monkeypatch):
    now = datetime.now(timezone.utc).timestamp()
    record = dict(plan='basic', trial_end=None)
    promo = {}

    class Users:
        get_user_subscription = staticmethod(lambda uid, read_only: measure_subscription(record))
        get_user_subscription_promo = staticmethod(lambda uid: promo or None)
        normalize_subscription_promo = staticmethod(lambda value: value)

    def measure_subscription(fields):
        from models.users import Subscription

        return Subscription(**fields)

    monkeypatch.setattr(measure, 'users_db', Users)
    assert measure._plan_class(UID, now) == 'free'
    record['plan'] = 'unlimited'
    assert measure._plan_class(UID, now) == 'paid'
    record['trial_end'] = int(now) + 60
    assert measure._plan_class(UID, now) == 'trial_promo'
    record.update(plan='basic', trial_end=None)
    promo['expires_at'] = int(now) + 60
    assert measure._plan_class(UID, now) == 'trial_promo'
