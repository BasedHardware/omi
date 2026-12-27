"""SCA-9435: the refused-upload speech count, through the upload route. It may only count."""

from concurrent.futures import Future
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import struct
from threading import Event
from time import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import fakeredis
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
from tests.unit.test_record_wal_settle import RATE, voice, wav
from utils import executors
from utils.batch_pipeline import capture_decode, live_upload as live
from utils.batch_pipeline import recording_coverage, refused_speech as measure
from utils.sync.capture_manifest import RECOVERY_HEADER, issue_capture_manifest, issue_coverage_recovery_handle
from utils.sync.segment_split import _cleanup_files


def packed(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320))


def give_units_sound(case, monkeypatch):
    """Fake manifests. ``case.sound[segment]`` lists when that unit has sound; a unit not listed there is full."""
    case.sound, case.manifests = {}, []

    def load(item, *, read_budget):
        read_budget.begin()
        case.manifests.append(item.segment_id)
        spans = case.sound.get(item.segment_id, [(item.capture_at, item.capture_at + item.duration_seconds)])
        return item.capture_at, [
            dict(
                path='raw-live/pack',
                start_frame=round((start - item.capture_at) * RATE),
                frames=round((end - start) * RATE),
            )
            for start, end in spans
        ]

    case.sources = SimpleNamespace(load_record_source_table=load, authorize_read=lambda item: None)
    monkeypatch.setattr(recording_coverage, 'artifacts_for', lambda store: case.sources)


def totals():
    named = [((), metric) for metric in (measure.seconds, measure.files)]
    named += [((), metric) for metric in (measure.go_seconds, measure.go_files, measure.go_refusals)]
    named += [(('unproven',), metric) for metric in (measure.unproven_seconds, measure.unproven_files)]
    return {
        (*name, *sample.labels.values()): sample.value
        for name, metric in named
        for sample in next(iter(metric.collect())).samples
        if sample.name.endswith('_total') and sample.value
    }


def added(before):
    return {key: round(value - before.get(key, 0), 2) for key, value in totals().items() if value != before.get(key)}


@pytest.fixture
def refused(rollover, client, monkeypatch):  # noqa: F811
    rollover.sample_cache = fakeredis.FakeRedis()
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: rollover.sample_cache)
    monkeypatch.setattr(sync_record_wait_cache, '_sample_redis', rollover.sample_cache)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_ENDS_AT', int(time()) + 86400)
    monkeypatch.setattr(config, 'GO_ENDS_AT', int(time()) + 86400)
    rollover.start = int(time()) - 7200
    rollover.rows[UNIT].update(capture_at=float(rollover.start), duration_seconds=4.0)
    rollover.seen, rollover.dirs, rollover.markers = [], [], set()
    rollover.bounds = []
    rollover.generation_ids = [CID]
    rollover.speech = [{'start': 0.0, 'end': 1.5, 'duration': 1.5}]
    give_units_sound(rollover, monkeypatch)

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
        if executor is measure.sync_executor:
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

    def post(seconds=30.0, sid=ORIGIN, skew=0, device='12345678', status=409, measuring=False, grant=False):
        name, body = f'audio_omi_pcm16_16000_1_fs160_{rollover.start}.bin', packed(voice(seconds, seed=3))
        claims = [dict(name=name, sha256=hashlib.sha256(body).hexdigest())]
        before = deepcopy(rollover.rows)
        arrival = time()
        stamp = {} if skew is None else {'X-Request-Start-Time': str(arrival + skew)}
        if grant:
            stamp[RECOVERY_HEADER] = issue_coverage_recovery_handle(UID, f'android_{device}', CID, claims[0])
        monkeypatch.setattr(router, 'started_at', MagicMock(get=lambda: arrival))
        response = client.post(
            '/v2/sync-local-files',
            params=dict(conversation_id=CID, **({'recording_session_id': sid} if sid else {})),
            headers={
                **stamp,
                'X-App-Platform': 'android',
                'X-Device-Id-Hash': device,
                'X-Omi-Sync-Capture-Manifest': issue_capture_manifest(UID, f'android_{device}', CID, claims),
            },
            files=[('files', (name, body, 'application/octet-stream'))],
        )
        if status == 409:
            assert response.status_code == 409
            # A deleted or opted-out target is refused by the privacy check, before the measurement is reached.
            assert response.json()['code'] in ('record_capture_conflict', 'record_capture_privacy_blocked')
            assert rollover.rows == before
        if not measuring:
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
        refused.rows[UNIT],
        segment_id=segment,
        audio_uri='gs://neighbor',
        capture_at=refused.start + 4.0,
        duration_seconds=26.0,
    )
    refused.rows[(*ROW_PATH[:-1], neighbor)] = dict(refused.rows[ROW_PATH], id=neighbor)
    refused.generation_ids.append(neighbor)
    before = totals()
    refused.send()
    assert not refused.seen and added(before) == {('paid', 'new', 'covered'): 30.0, ('measured',): 1.0}


def test_a_hole_in_a_finished_unit_is_not_covered(refused):
    refused.rows[UNIT].update(duration_seconds=30.0)
    refused.sound[UNIT[1]] = [(refused.start, refused.start + 4.0), (refused.start + 29.0, refused.start + 30.0)]
    before = totals()
    refused.send()
    assert refused.seen == [25.0] and added(before)['paid', 'new', 'covered'] == 5.0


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


@pytest.mark.parametrize('jobs, expected', [(11, 'measured'), (12, 'many_units')])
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
    monkeypatch.setattr(config, 'GO_ENDS_AT', time() + 86400)
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'false')
    refused.accounts = {}
    monkeypatch.setattr(measure, 'refused_speech_accounts', lambda *found: refused.accounts)

    def lines():
        found = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{')]
        return [event for event in found if event.get('event', '').startswith('refused_speech')]

    refused.lines = lines
    return refused


def test_a_go_account_is_counted_apart_and_no_file_is_logged(pinned):
    before = totals()
    pinned.send()
    assert pinned.seen == [26.0]
    assert added(before) == {
        ('same', 'paid', 'new', 'covered'): 4.0,
        ('same', 'paid', 'new', 'edge_speech'): 1.5,
        ('same', 'paid', 'new', 'edge_non_speech'): 8.5,
        ('same', 'paid', 'new', 'non_speech'): 16.0,
        ('same', 'measured'): 1.0,
        ('session_mismatch', 'python'): 1.0,
    }
    before = totals()
    pinned.send()
    assert added(before) == {('same', 'repeat'): 1.0, ('session_mismatch', 'python'): 1.0}
    assert not pinned.lines()


def test_the_only_log_line_is_totals_over_the_group(pinned):
    pinned.accounts = dict(accounts=12, audio_seconds=3600.0, largest_share=0.2, speech_share=0.013579, error=0.004)
    pinned.send()
    assert pinned.lines() == [
        dict(
            event='refused_speech_go_totals',
            severity='INFO',
            phone_id='same',
            accounts=12,
            audio_seconds=3600.0,
            largest_share=0.2,
            speech_share=0.01358,
            error=0.004,
        )
    ]


def test_a_go_account_with_a_changed_phone_id_is_measured_against_its_own_recording(pinned):
    before = totals()
    pinned.send(device='87654321')
    counted = added(before)
    assert counted['changed', 'measured'] == 1.0 and counted['changed', 'paid', 'new', 'covered'] == 4.0
    assert counted['owner_context_mismatch', 'python'] == 1.0


@pytest.mark.parametrize(
    'path, change, outcome',
    [
        (UNIT, dict(state='queued'), 'unclear_unfinished'),
        (UNIT, dict(recovery_state='held'), 'unclear_unfinished'),
        (UNIT, dict(live_receipt_overlap_samples=[0, 16000]), 'unclear_unit_holes'),
        (INTAKE, dict(segment_ids=[]), 'unclear_no_units'),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other')), 'unclear_restricted'),
    ],
)
def test_a_go_account_counts_why_a_file_was_skipped(pinned, path, change, outcome):
    pinned.rows[path].update(change)
    before = totals()
    pinned.send()
    assert added(before) == {('same', outcome): 1.0, ('session_mismatch', 'python'): 1.0}
    assert not pinned.seen and not pinned.lines()


@pytest.mark.parametrize('device', ['12345678', '87654321'])
@pytest.mark.parametrize('go', [None, 'pinned'])
@pytest.mark.parametrize(
    'broken',
    [
        'go_refused_speech_selected',
        'refused_speech_selected',
        'go_account_selected',
        'refused_speech_dir',
        'claim_refused_speech_marker',
        'refused_speech_accounts',
        'submit_with_context',
        'counters',
        'stdout',
        'logger',
    ],
)
def test_a_failing_count_or_log_line_never_changes_the_answer(refused, request, monkeypatch, broken, go, device):
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'false')
    if go:
        request.getfixturevalue('pinned').accounts = dict(accounts=12)
    monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    answer = refused.send(device=device)
    monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'true')

    def fail(*args, **kwargs):
        raise RuntimeError('unavailable')

    broke = MagicMock()
    broke.labels.side_effect = broke.info.side_effect = broke.stdout.write.side_effect = fail
    if broken == 'counters':
        for name in ('files', 'seconds', 'go_files', 'go_seconds', 'go_refusals'):
            monkeypatch.setattr(measure, name, broke)
    elif broken in ('stdout', 'logger'):
        monkeypatch.setattr(measure, 'sys' if broken == 'stdout' else 'logger', broke)
    else:
        monkeypatch.setattr(measure, broken, fail)
    if broken == 'logger':  # both the work and the line that would report its failure
        monkeypatch.setattr(measure, 'offline_pcm_speech_segments', fail)
        monkeypatch.setattr(measure, 'refused_speech_accounts', fail)
    found = refused.send(device=device)
    assert (found.status_code, found.content) == (answer.status_code, answer.content)
    same = lambda response: {k: v for k, v in response.headers.items() if k not in ('date', 'x-request-id')}
    assert same(found) == same(answer)


def ledger_path(record):
    return sync_content_document(StrictFirestore({}), UID, record).path


def test_a_neighbor_held_by_go_is_skipped_and_said_so(pinned):
    neighbor = 'neighbor'
    record, _ = measure.record_identity(UID, neighbor)
    pinned.rows[(*ROW_PATH[:-1], neighbor)] = dict(pinned.rows[ROW_PATH], id=neighbor)
    pinned.rows[ledger_path(record)] = dict(engine='go', kind='native_record')
    pinned.generation_ids.append(neighbor)
    before = totals()
    pinned.send()
    assert added(before) == {('same', 'unclear_go_held'): 1.0, ('session_mismatch', 'python'): 1.0} and not pinned.seen


def test_a_recording_held_by_go_is_counted_but_not_measured(pinned, monkeypatch):
    pinned.rows[OWNER] = dict(batch_engine='go', batch_engine_epoch=3, go_batch_external=True)
    pinned.rows[ledger_path(RECORD)] = dict(engine='go', kind='native_record')
    launch, before = MagicMock(), totals()
    monkeypatch.setattr(measure, 'launch', launch)
    response = pinned.send(device='87654321')
    assert response.json() == dict(code='record_capture_conflict', detail='Retain local audio', retryable=False)
    launch.assert_not_called()
    assert added(before) == {('owner_context_mismatch', 'go'): 1.0}


@pytest.mark.parametrize('case', ['switch', 'account', 'ended'])
def test_a_go_account_outside_the_sample_costs_nothing(pinned, monkeypatch, case):
    if case == 'switch':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    else:
        monkeypatch.setattr(config, 'GO_ACCOUNT_PERCENT' if case == 'account' else 'GO_ENDS_AT', 0)
    before = totals()
    pinned.send()
    assert not pinned.markers and not pinned.dirs and not pinned.lines() and not added(before)


class Redis:
    """The few commands the account sums use, with real expiry times."""

    def __init__(self):
        self.rows, self.ends, self.due, self.out = {}, {}, True, []

    def pipeline(self):
        self.out = []
        return self

    __enter__ = lambda self: self
    __exit__ = lambda self, *error: None

    def _add(self, value):
        self.out.append(value)
        return self

    def hincrbyfloat(self, key, field, value):
        row = self.rows.setdefault(key, {})
        row[field.encode()] = str(float(row.get(field.encode(), 0)) + value).encode()
        return self._add(None)

    def expireat(self, key, when):
        self.ends.setdefault(key, set()).add(when)
        return self._add(True)

    def set(self, key, value, ex, nx):
        return self._add(True if self.due else None)

    def hgetall(self, key):
        return self._add(self.rows.get(key, {}))

    def execute(self):
        return self.out


def test_only_group_totals_leave_redis_and_their_end_never_moves(monkeypatch):
    redis = Redis()
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: redis)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_MIN_ACCOUNTS', 2)
    add = sync_record_wait_cache.refused_speech_accounts
    assert add('one', 'same', 60, 0) == {}  # one account is not a group
    redis.due = False
    assert add('one', 'same', 30, 0) == {}  # reported within the last ten minutes
    redis.due = True
    found = add('two', 'same', 10, 5)
    assert (found['accounts'], found['audio_seconds']) == (2, 100)
    assert (found['largest_share'], found['speech_share']) == (0.9, 0.05)
    # Residuals are -4.5 and 4.5 seconds: sqrt(2 * 40.5) / 100.
    assert found['error'] == pytest.approx(0.09)
    assert not any(b'one' in account or b'two' in account for row in redis.rows.values() for account in row)
    assert len(redis.ends) == 2 and all(ends == {config.GO_ENDS_AT} for ends in redis.ends.values())
    assert datetime.fromtimestamp(config.GO_ENDS_AT, timezone.utc) == datetime(2027, 1, 9, tzinfo=timezone.utc)
    redis.execute = MagicMock(side_effect=ConnectionError)
    assert add('one', 'same', 1, 0) == {}


def test_go_sums_keep_their_own_ten_minute_report_lock(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: client)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_ENDS_AT', int(time()) + 3600)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_MIN_ACCOUNTS', 2)
    add = sync_record_wait_cache.refused_speech_accounts
    key = 'sync:refused_speech:accounts:v1:same:reported'
    assert add('first', 'same', 20, 5) == {}
    assert add('second', 'same', 10, 5) == {}
    assert client.ttl(key) in (599, 600)
    client.delete(key)
    assert add('second', 'same', 10, 5)['audio_seconds'] == 40
    assert add('third', 'same', 10, 5) == {}


@pytest.mark.parametrize('uid', ['', ' \t\n'])
def test_empty_account_never_touches_redis(monkeypatch, uid):
    client = MagicMock()
    monkeypatch.setattr(sync_record_wait_cache, '_sample_redis', client)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_ENDS_AT', int(time()) + 3600)
    assert sync_record_wait_cache.sampled_refusal_count(uid) is None
    client.pipeline.assert_not_called()


def test_membership_expiry_and_size_are_one_transaction(refused, monkeypatch):
    pipeline = type(refused.sample_cache.pipeline())
    execute, transactions = pipeline.execute, []

    def observe(pipe):
        transactions.append((pipe.transaction, [args[0] for args, _ in pipe.command_stack]))
        return execute(pipe)

    monkeypatch.setattr(pipeline, 'execute', observe)
    sync_record_wait_cache.sampled_refusal_count(UID)
    assert transactions == [(True, ['SADD', 'EXPIREAT', 'SCARD'])]


def test_unknown_people_have_one_fresh_expiring_set_and_one_report_per_ten_minutes(monkeypatch):
    client = fakeredis.FakeRedis()
    end = int(time()) + 3600
    monkeypatch.setattr(sync_record_wait_cache, '_sample_redis', client)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_ENDS_AT', end)
    monkeypatch.setattr(sync_record_wait_cache, 'GO_MIN_ACCOUNTS', 2)
    add = sync_record_wait_cache.sampled_refusal_count
    key = 'sync:refused_speech:sampled:v3'
    client.sadd('sync:refused_speech:sampled:v1', 'stale')
    # Both names shared the old 20-bit bucket. Full account digests keep them apart.
    assert add('a484') is None
    assert add('a484') is None
    assert add('a122') == 2
    assert client.smembers(key) == {hashlib.sha256(name).hexdigest().encode() for name in (b'a484', b'a122')}
    assert add('other') is None
    assert client.ttl(f'{key}:reported') in (599, 600)
    assert client.expiretime(key) == end
    client.delete(f'{key}:reported')
    assert add('a122') == 3
    monkeypatch.setattr(sync_record_wait_cache, 'GO_ENDS_AT', 0)
    assert add('late') is None and client.scard(key) == 3


def test_different_reasons_and_retries_share_one_unknown_person(pinned, monkeypatch):
    monkeypatch.setattr(sync_record_wait_cache, 'GO_MIN_ACCOUNTS', 1)
    pinned.rows[UNIT]['duration_seconds'] = 30
    pinned.send()
    pinned.send()
    pinned.send(seconds=31, device='87654321')
    assert pinned.lines() == [
        dict(event='refused_speech_sample_totals', severity='INFO', unknown_accounts=1, proven_missing_accounts=None)
    ]
    assert pinned.sample_cache.scard('sync:refused_speech:sampled:v3') == 1


def test_sample_failure_logs_only_the_step_and_exception_type(monkeypatch, caplog, capsys):
    uid = 'count-test-owner'
    digest = hashlib.sha256(uid.encode()).hexdigest()
    failure = ConnectionError(f'unavailable-store {uid} {digest}')
    monkeypatch.setattr(measure, 'sampled_refusal_count', MagicMock(side_effect=failure))
    with caplog.at_level(logging.INFO, logger=measure.logger.name):
        measure._count_sampled_account(uid)
    captured = capsys.readouterr()
    output = captured.out + captured.err + caplog.text
    assert 'sample_count_failed' in output and 'ConnectionError' in output
    assert all(value not in output for value in (uid, digest, 'unavailable-store'))


@pytest.mark.parametrize('skip', ['disabled', 'daily_limit', 'expired'])
def test_skipped_counts_never_submit_work(refused, monkeypatch, skip):
    if skip == 'disabled':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    elif skip == 'daily_limit':
        monkeypatch.setattr(measure, 'claim_refused_speech_marker', lambda _: None)
    else:
        monkeypatch.setattr(config, 'GO_ENDS_AT', 0)
    count = MagicMock()
    monkeypatch.setattr(measure, '_count_sampled_account', count)
    refused.send()
    count.assert_not_called()
    assert refused.seen == ([26.0] if skip == 'expired' else [])


@pytest.mark.parametrize('failure', ['submit', 'write', None])
def test_one_count_attempt_per_claim_and_measurement_survives_failure(pinned, monkeypatch, failure):
    monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    control = pinned.send()
    monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'true')
    count = MagicMock(return_value=None, side_effect=ConnectionError if failure == 'write' else None)
    monkeypatch.setattr(measure, 'sampled_refusal_count', count)
    inline = measure.submit_with_context
    offers = []

    def submit(executor, fn, *args):
        if executor is measure.refused_sample_executor:
            offers.append(args)
            if failure == 'submit':
                raise RuntimeError('unavailable')
        return inline(executor, fn, *args)

    monkeypatch.setattr(measure, 'submit_with_context', submit)
    before = totals()
    for _ in range(2):
        response = pinned.send()
        assert (response.status_code, response.content) == (control.status_code, control.content)
    assert offers == [(UID,)]
    if failure == 'submit':
        count.assert_not_called()
    else:
        count.assert_called_once_with(UID)
    delta = added(before)
    assert delta['same', 'measured'] == delta['same', 'repeat'] == 1
    assert delta['same', 'paid', 'new', 'edge_speech'] == 1.5
    assert pinned.seen == [26.0]


def test_busy_counter_drops_the_next_count_without_delaying_measurement(pinned, monkeypatch):
    started, release = Event(), Event()
    inline, workers = measure.submit_with_context, []

    def block(uid):
        started.set()
        release.wait(10)

    def submit(executor, fn, *args):
        if executor is measure.sync_executor:
            return inline(executor, fn, *args)
        future = executors.submit_with_context(executor, fn, *args)
        workers.append(future)
        return future

    count = MagicMock(side_effect=block)
    monkeypatch.setattr(measure, 'sampled_refusal_count', count)
    monkeypatch.setattr(measure, 'submit_with_context', submit)
    try:
        pinned.send()
        assert started.wait(2)
        pinned.send(seconds=31)
        assert pinned.seen == [26.0, 27.0]
        assert len(workers) == 1 and not workers[0].done()
    finally:
        release.set()
        for future in workers:
            future.result(timeout=2)
    count.assert_called_once_with(UID)


@pytest.mark.parametrize('reason', [None, 'same', 'changed', measure.UNPROVEN])
def test_unresolved_before_decode_for_each_sample_source(refused, monkeypatch, reason):
    def fail(_):
        assert refused.sample_cache.scard('sync:refused_speech:sampled:v3') == 1
        raise ValueError('decode failed')

    monkeypatch.setattr(measure, '_staged_seconds', fail)
    with pytest.raises(ValueError, match='decode failed'):
        measure.measure(None, UID, ORIGIN, CID, 'omi', 'device', 'group', 0, reason, ['synthetic'])


def test_no_verdict_from_manifest_time_or_failed_second_write(pinned, monkeypatch):
    monkeypatch.setattr(sync_record_wait_cache, 'GO_MIN_ACCOUNTS', 1)
    pinned.rows[UNIT]['duration_seconds'] = 30
    pinned.send()
    cache = pinned.sample_cache
    key = 'sync:refused_speech:sampled:v3'
    assert cache.scard(key) == 1
    with monkeypatch.context() as patch:
        patch.setattr(cache, 'pipeline', MagicMock(side_effect=ConnectionError))
        pinned.send(seconds=50)
    pinned.send(seconds=50)
    cache.delete(f'{key}:reported')
    measure._count_sampled_account('second')
    assert pinned.lines() == [
        dict(event='refused_speech_sample_totals', severity='INFO', unknown_accounts=n, proven_missing_accounts=None)
        for n in (1, 2)
    ]


@pytest.mark.parametrize('pieces', [(b'',), (b'', b'\0\0'), (b'\0\0', b'')])
def test_empty_decoded_file_stays_unknown_and_adds_no_measured_time(pinned, monkeypatch, pieces):
    units = [SimpleNamespace(capture_at=pinned.start, wav=piece) for piece in pieces]
    monkeypatch.setattr(measure, 'source_units', lambda paths: units)
    monkeypatch.setattr(measure, 'wav_pcm', lambda wav: wav)
    before = totals()
    pinned.send()
    assert added(before)['same', 'unclear_audio'] == 1
    assert not pinned.seen and not pinned.manifests
    assert pinned.sample_cache.scard('sync:refused_speech:sampled:v3') == 1


def test_existing_time_estimate_keeps_edge_speech_separate_from_people(pinned, monkeypatch):
    account = MagicMock(return_value={})
    monkeypatch.setattr(measure, 'refused_speech_accounts', account)
    pinned.speech = [{'start': 8.0, 'end': 12.0, 'duration': 4.0}]
    before = totals()
    pinned.send()
    assert added(before)['same', 'paid', 'new', 'edge_speech'] == 2
    account.assert_called_once_with(UID, 'same', 30, 4)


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


@pytest.fixture
def unproven(refused, monkeypatch):
    """Uploads the right session and phone, but its audio does not match the unit the recording has."""
    refused.rows[ROW_PATH]['external_data']['recording_origin_id'] = LATEST
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', lambda *a: [])
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setattr(live, 'decode_units', capture_decode.decode_units)
    refused.waits = set()
    monkeypatch.setattr(live, 'cached_record_wait', lambda *a: None)
    monkeypatch.setattr(live, 'cached_coverage_wait', refused.waits.__contains__)
    monkeypatch.setattr(live, 'remember_coverage_wait', refused.waits.add)
    refused.artifacts = SimpleNamespace(fetch_audio=lambda item: wav(voice(item.duration_seconds, seed=9)))
    refused.checks = []
    check = live._covered

    def covered(paths, *args):
        result = check(paths, *args)
        refused.checks.append([os.path.exists(path) for path in paths])
        return result

    monkeypatch.setattr(live, '_covered', covered)
    return refused


def test_audio_the_server_cannot_match_is_counted_apart_after_its_file_is_gone(unproven):
    before = totals()
    unproven.send(sid=LATEST)
    assert unproven.checks == [[False]]  # the check itself removes the staged file
    assert unproven.seen == [26.0]
    assert added(before) == {
        ('unproven', 'paid', 'new', 'covered'): 4.0,
        ('unproven', 'paid', 'new', 'edge_speech'): 1.5,
        ('unproven', 'paid', 'new', 'edge_non_speech'): 8.5,
        ('unproven', 'paid', 'new', 'non_speech'): 16.0,
        ('unproven', 'measured'): 1.0,
    }
    before = totals()
    unproven.send(sid=LATEST)  # answered from the remembered check
    assert len(unproven.checks) == 1 and added(before) == {('unproven', 'repeat'): 1.0}


@pytest.mark.parametrize(
    'path, change, outcome',
    [
        (UNIT, dict(state='queued'), 'unclear_unfinished'),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other')), 'unclear_restricted'),
        (ROW_PATH, dict(private_cloud_sync_enabled=False), None),
    ],
)
def test_unmatched_audio_that_cannot_be_judged_reaches_no_detector(unproven, path, change, outcome):
    unproven.rows[path].update(change)
    before = totals()
    unproven.send(sid=LATEST)
    assert not unproven.seen and added(before) == ({('unproven', outcome): 1.0} if outcome else {})


def test_unmatched_audio_that_names_no_recording_is_skipped_and_said_so(unproven):
    before = totals()
    unproven.send(sid=None)
    assert unproven.checks and not unproven.seen
    assert added(before) == {('unproven', 'unclear_no_recording'): 1.0}


@pytest.mark.parametrize(
    'case', ['switch', 'sample', 'busy', 'keep', 'folder', 'link', 'detector', 'submit', 'too_large']
)
def test_the_count_never_changes_the_answer_to_unmatched_audio(unproven, monkeypatch, case):
    expected = unproven.send(sid=LATEST)
    unproven.markers.clear()
    unproven.seen.clear()
    unproven.waits.clear()

    def broken(*args, **kwargs):
        raise RuntimeError('unavailable')

    if case == 'switch':
        monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    elif case == 'sample':
        monkeypatch.setattr(config, 'SAMPLE_PERCENT', 0)
    elif case == 'too_large':
        monkeypatch.setattr(measure, 'MAX_BYTES', 10)
    elif case == 'link':
        monkeypatch.setattr(measure.os, 'link', broken)
    elif case in ('keep', 'folder'):
        monkeypatch.setattr(measure, dict(keep='_Links', folder='refused_speech_dir')[case], broken)
    elif case == 'busy':
        original = measure.keep

        def while_busy(*args):
            assert measure._slot.acquire(blocking=False)
            try:
                return original(*args)
            finally:
                measure._slot.release()

        monkeypatch.setattr(measure, 'keep', while_busy)
    else:
        name = dict(detector='offline_pcm_speech_segments', submit='submit_with_context')[case]
        monkeypatch.setattr(measure, name, broken)
    before = totals()
    response = unproven.send(sid=LATEST)
    assert (response.content, response.headers) == (expected.content, expected.headers)
    outcome = {
        'switch': None,
        'sample': None,
        'keep': None,
        'folder': None,
        'busy': 'busy',
        'too_large': 'too_large',
    }.get(case, 'failed')
    assert not unproven.seen and added(before) == ({('unproven', outcome): 1.0} if outcome else {})


@pytest.mark.parametrize('end', ['matched', 'raised', 'recent', 'unsampled'])
def test_only_a_final_refusal_is_counted_and_the_links_always_go(unproven, monkeypatch, end):
    links = config.refused_speech_dir(os.getpid())
    held = []

    def covered(paths, *args):
        held.append(links.exists())
        if end == 'raised':
            raise RuntimeError('storage is away')
        return end == 'matched'

    monkeypatch.setattr(live, '_covered', covered)
    if end == 'recent':
        monkeypatch.setattr(live, 'record_wait_expired', lambda _: False)
    if end == 'unsampled':
        monkeypatch.setattr(config, 'SAMPLE_PERCENT', 0)
    before = totals()
    status = {'matched': 202, 'unsampled': 409}.get(end, 503)
    assert unproven.send(sid=LATEST, status=None).status_code == status
    assert held == [end in ('matched', 'raised')] and not links.exists()
    assert not unproven.seen and not added(before)


@pytest.mark.parametrize('field, status', [('awaiting_recovery', 503), ('handoff_held', 409)])
def test_an_open_recovery_or_an_original_the_server_holds_is_not_counted(unproven, monkeypatch, field, status):
    answer = live._coverage_pending

    def waiting(*args, **kwargs):
        response = answer(*args, **kwargs)
        setattr(response, field, True)
        return response

    monkeypatch.setattr(live, '_coverage_pending', waiting)
    before = totals()
    assert unproven.send(sid=LATEST, status=None).status_code == status
    assert unproven.checks and not unproven.seen and not added(before)


def test_an_upload_with_a_recovery_grant_is_not_counted(unproven, monkeypatch):
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    before = totals()
    unproven.send(sid=LATEST, grant=True)
    assert unproven.checks == [[False]] and not unproven.seen and not added(before)


def test_an_original_the_server_took_before_is_not_counted_while_its_recording_is_open(unproven, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    row = dict(unproven.rows[ROW_PATH], record_wal_handoff_present=True, record_audio_closed=False)
    unproven.rows[ROW_PATH] = row

    def provenance(*args, snapshot_out, **kwargs):
        snapshot_out.update(row)
        return True

    monkeypatch.setattr(router, '_capture_matches_server_conversation', provenance)
    before = totals()
    unproven.send(sid=LATEST)
    assert not unproven.checks and not unproven.seen and not added(before)
    assert not config.refused_speech_dir(os.getpid()).exists()


def test_the_phone_clock_is_corrected_for_unmatched_audio_too(unproven):
    server_start = unproven.start - 120
    unproven.rows[UNIT].update(capture_at=server_start, duration_seconds=30.0)
    before = totals()
    unproven.send(sid=LATEST, skew=120)
    assert unproven.bounds == [(server_start, server_start + 30)] and not unproven.seen
    assert added(before) == {('unproven', 'paid', 'new', 'covered'): 30.0, ('unproven', 'measured'): 1.0}


def test_unmatched_audio_beside_a_neighbor_held_by_go_is_skipped(unproven):
    neighbor = 'neighbor'
    record, _ = measure.record_identity(UID, neighbor)
    unproven.rows[(*ROW_PATH[:-1], neighbor)] = dict(unproven.rows[ROW_PATH], id=neighbor)
    unproven.rows[ledger_path(record)] = dict(engine='go', kind='native_record')
    unproven.generation_ids.append(neighbor)
    before = totals()
    unproven.send(sid=LATEST)
    assert added(before) == {('unproven', 'unclear_go_held'): 1.0} and not unproven.seen


def test_the_links_outlive_the_answer_until_the_measurement_ends(unproven, monkeypatch):
    links, future = config.refused_speech_dir(os.getpid()), Future()
    monkeypatch.setattr(measure, 'submit_with_context', lambda *args: future)
    unproven.send(sid=LATEST, measuring=True)
    assert unproven.checks == [[False]] and len(list(links.iterdir())) == 1
    assert not measure._slot.acquire(blocking=False)
    future.set_result(None)
    assert not links.exists() and measure._slot.acquire(blocking=False)
    measure._slot.release()


@pytest.mark.parametrize('sid', [ORIGIN, LATEST])
def test_too_many_bytes_free_the_slot(unproven, monkeypatch, sid):
    unproven.rows[ROW_PATH]['external_data']['recording_origin_id'] = ORIGIN
    monkeypatch.setattr(measure, 'MAX_BYTES', 10)
    before = totals()
    unproven.send(sid=sid)
    assert added(before) == {('too_large',) if sid == ORIGIN else ('unproven', 'too_large'): 1.0}
