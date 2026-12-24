"""The deletion audit is one fleet-wide pass every five minutes, whichever process leads."""

import importlib.util
import json
import random
import re
import time
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
import yaml
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.query import Query
from google.cloud.firestore_v1.types import StructuredQuery

from database import conversation_deletion_audit as audit

BACKEND = Path(__file__).resolve().parents[2]
START = datetime(2027, 1, 10, tzinfo=timezone.utc)
HOUR = 3600
DAY = 24 * HOUR
DAILY_READ_LIMIT = 86_400


class Reference(SimpleNamespace):
    @property
    def id(self):
        return self.path.rsplit('/', 1)[1]


class Marker:
    def __init__(self, path, at):
        self.reference = Reference(path=path)
        self.at = at

    def get(self, field):
        assert field == 'deleted_at'
        return self.at


class Store:
    """Read-only Firestore stand-in: any write is an AttributeError. Counts billed documents."""

    def __init__(self, now):
        self.now = now
        self.documents = {}
        self.markers = []
        self.keys = []
        self.reads = []
        self.checked = {}
        self.on_read = None

    def delete(self, name, at, parent=None, job=False):
        """A deletion marker, and optionally what is left of its conversation."""
        path = f'users/private-owner/deleted_conversations/{name}'
        self.keys.append((at, path))
        self.markers.append(Marker(path, at))
        if parent is not None:
            self.documents[f'users/private-owner/conversations/{name}'] = parent
        if job:
            self.documents[audit.erasure_job_ref(self, 'private-owner', name).path] = {}

    def document(self, *segments):
        return Reference(path='/'.join(segments))

    def collection(self, name):
        return SimpleNamespace(document=lambda key: Reference(path=f'{name}/{key}'))

    def page(self, since, until, *, after_path='', firestore_client=None):
        start = bisect_left(self.keys, (since, after_path))
        if after_path and start < len(self.keys) and self.keys[start] == (since, after_path):
            start += 1
        rows = [row for row in self.markers[start : start + audit.PAGE + 1] if row.at < until]
        self.reads.append([self.now(), max(1, len(rows))])
        return rows

    def get_all(self, references, *, field_paths, **_):
        assert field_paths == ['deleted', 'sync_merged_into']
        if self.on_read:
            self.on_read()
        self.reads[-1][1] += len(references)
        for reference in references:
            if reference.path.startswith('users/'):
                self.checked.setdefault(reference.id, []).append(self.now())
        found = [
            SimpleNamespace(
                reference=reference,
                exists=reference.path in self.documents,
                to_dict=lambda path=reference.path: self.documents.get(path),
            )
            for reference in references
        ]
        return reversed(found)

    def daily_reads(self):
        days = {}
        for at, count in self.reads:
            days[int(at // DAY)] = days.get(int(at // DAY), 0) + count
        return days


@pytest.fixture
def fleet(monkeypatch):
    clock = SimpleNamespace(now=START.timestamp())
    monkeypatch.setattr(time, 'time', lambda: clock.now)
    redis = fakeredis.FakeRedis()
    store = Store(lambda: clock.now)

    def process():
        """A separate copy of the module, so state kept in one process is not shared by accident."""
        spec = importlib.util.spec_from_file_location('deletion_audit_process', audit.__file__)
        module = importlib.util.module_from_spec(spec)
        with patch.multiple('prometheus_client', Gauge=lambda *_: MagicMock(), Counter=lambda *_: MagicMock()):
            spec.loader.exec_module(module)
        module.aged_markers = store.page
        module.leads = lambda client=redis: module.tick(firestore_client=store, redis_client=client)
        module.results = lambda: [call.args[0] for call in module._PASSES.labels.call_args_list[4:]]
        return module

    def later(seconds=audit.SLOT_SECONDS):
        clock.now += seconds

    def ago(**age):
        return datetime.fromtimestamp(clock.now, timezone.utc) - timedelta(**age)

    def record():
        return {key.decode(): value.decode() for key, value in redis.hgetall(audit.KEY).items()}

    return SimpleNamespace(clock=clock, redis=redis, store=store, process=process, later=later, ago=ago, record=record)


@pytest.fixture
def started(fleet):
    """A fleet whose next slot is ready to be claimed."""
    fleet.process().leads()
    fleet.later()
    return fleet


@pytest.mark.parametrize('processes', [1, 3, 30, 100])
def test_new_markers_are_checked_in_time_however_often_the_leader_changes(fleet, processes):
    for number, second in enumerate(range(-DAY, 2 * DAY, 15)):
        fleet.store.delete(f'{number:06d}', START + timedelta(seconds=second), {'deleted': True})
    leaders = [fleet.process() for _ in range(processes)]
    pick = random.Random(processes)
    for _ in range(2 * DAY // audit.SLOT_SECONDS):
        # Two leader ticks inside one slot, usually won by different processes.
        pick.choice(leaders).leads()
        fleet.later(60)
        pick.choice(leaders).leads()
        fleet.later(audit.SLOT_SECONDS - 60)

    def checked_within_two_hours(day):
        """Share of one day's deletions checked within two hours of the deletion itself."""
        opens = START.timestamp() + day * DAY
        due = [row for row in fleet.store.markers if opens <= row.at.timestamp() < opens + DAY - 2 * HOUR]
        checked = [fleet.store.checked.get(row.reference.id, [float('inf')])[0] for row in due]
        return sum(at <= row.at.timestamp() + 2 * HOUR for at, row in zip(checked, due)) / len(due)

    assert checked_within_two_hours(1) >= 0.99
    assert checked_within_two_hours(0) >= 0.70  # The first hours go to the 24-hour replay.
    assert all(len(times) == 1 for times in fleet.store.checked.values())
    assert max(fleet.store.daily_reads().values()) <= DAILY_READ_LIMIT
    assert len(fleet.store.reads) <= 2 * 288


def test_the_largest_page_fits_the_daily_limit_of_the_whole_fleet(started):
    for index in range(audit.PAGE + 1):
        started.store.delete(f'{index:03d}', started.ago(hours=3), {}, job=True)
    started.process().leads()
    assert started.store.reads == [[started.clock.now, 3 * audit.PAGE + 1]]
    assert (DAY // audit.SLOT_SECONDS) * (3 * audit.PAGE + 1) <= DAILY_READ_LIMIT


def test_two_leaders_at_once_share_one_pass(started):
    started.store.delete('one', started.ago(hours=2), {})
    first, second = started.process(), started.process()
    started.store.on_read = second.leads
    first.leads()
    second.leads()
    assert len(started.store.reads) == 1
    assert first.results() == ['saved'] and second.results() == []


def test_a_leader_replaced_mid_pass_cannot_move_the_position_back(started, caplog):
    for index in range(3 * audit.PAGE):
        started.store.delete(f'{index:03d}', started.ago(hours=5), {'deleted': True})
    slow, successor = started.process(), started.process()
    positions = []

    def stall():
        started.store.on_read = None
        for _ in range(2):
            started.later()
            successor.leads()
            positions.append(started.record())

    started.store.on_read = stall
    slow.leads()
    assert successor.results() == ['saved', 'saved'] and slow.results() == ['position_refused']
    assert started.record() == positions[-1]
    assert positions[-1]['path'].endswith(f'/{2 * audit.PAGE - 1:03d}')
    slow._OLDEST_UNPROCESSED.set.assert_not_called()
    assert 'event=conversation_deletion_audit_position_refused' in caplog.messages


def test_an_unfinished_claim_expires_and_the_same_page_is_retried(started):
    started.later(audit.SLOT_SECONDS - 10)
    for index in range(audit.PAGE + 1):
        started.store.delete(f'{index:03d}', started.ago(hours=2), {'deleted': True})
    dead, successor = started.process(), started.process()

    def die():
        started.store.on_read = None
        raise ConnectionError

    started.store.on_read = die
    with pytest.raises(ConnectionError):
        dead.leads()
    assert dead.results() == ['read_failed'] and 'at' not in started.record()
    started.later(60)  # The next slot has begun, but the claim is still held.
    successor.leads()
    assert successor.results() == []
    started.later(60)
    successor.leads()
    assert successor.results() == ['saved']
    assert started.record()['path'].endswith(f'/{audit.PAGE - 1:03d}')


def test_a_pass_that_outlives_its_claim_is_not_saved(started):
    started.store.delete('one', started.ago(hours=2), {'deleted': True})
    process = started.process()
    started.store.on_read = lambda: started.later(120)
    process.leads()
    assert process.results() == ['position_refused'] and 'at' not in started.record()


def test_losing_redis_state_replays_a_day_without_a_second_page_in_the_slot(started, caplog):
    for hours in (30, 23, 2):
        started.store.delete(f'{hours}h', started.ago(hours=hours), {'deleted': True})
    process = started.process()
    process.leads()
    started.redis.flushall()
    process.leads()
    started.later(60)
    process.leads()
    assert len(started.store.reads) == 1
    started.later()
    process.leads()
    assert len(started.store.reads) == 2
    assert {name: len(times) for name, times in started.store.checked.items()} == {'23h': 2, '2h': 2}
    assert caplog.messages == ['event=conversation_deletion_audit_started replay_hours=24']


def test_state_lost_every_few_minutes_still_fits_the_daily_limit(started):
    process = started.process()
    for minute in range(DAY // 60):
        if minute % 7 == 0:
            started.redis.flushall()
        process.leads()
        started.later(60)
    assert 0 < len(started.store.reads) <= 288


def test_without_redis_no_process_reads_and_each_warns_once(started, caplog):
    started.store.delete('one', started.ago(hours=2), {})
    processes = [started.process() for _ in range(3)]
    down = MagicMock()
    down.eval.side_effect = ConnectionError('private-owner')
    for _ in range(30):
        for process in processes:
            process.leads(down)
        started.later(60)
    assert started.store.reads == []
    assert all(process.results() == ['redis_unavailable'] * 30 for process in processes)
    assert (
        caplog.messages
        == ['event=conversation_deletion_audit_skipped reason=redis_unavailable exception_type=ConnectionError'] * 3
    )
    processes[0].leads()
    assert len(started.store.reads) == 1


def test_redis_lost_during_a_pass_repeats_the_page_and_publishes_no_age(started):
    started.store.delete('one', started.ago(hours=2), {})
    process = started.process()
    flaky = MagicMock()
    flaky.eval.side_effect = [started.redis.eval(audit._CLAIM, 1, audit.KEY, 'token', 300, 120, 9999), TimeoutError()]
    process.leads(flaky)
    assert process.results() == ['redis_unavailable']
    process._OBSERVED_AT.set.assert_not_called()
    started.later()
    process.leads()
    assert len(started.store.checked['one']) == 2
    process._OLDEST_UNPROCESSED.set.assert_called_once_with(0)
    process._OBSERVED_AT.set.assert_called_once_with(started.clock.now)


def test_a_restarted_process_continues_from_the_saved_position(started, caplog):
    for index in range(201):
        started.store.delete(f'{index:03d}', started.ago(hours=3), {}, job=index == 0)
    ages = []
    for _ in range(3):
        process = started.process()
        process.leads()
        ages.append(int(process._OLDEST_UNPROCESSED.set.call_args.args[0]))
        started.later()
    assert ages == [3 * HOUR, 3 * HOUR + 300, 0]
    assert sorted(started.store.checked) == [f'{index:03d}' for index in range(201)]
    assert all(len(times) == 1 for times in started.store.checked.values())
    assert [line for line in caplog.messages if 'audit_lag' in line] == [
        f'event=conversation_deletion_audit_lag oldest_age_seconds={age}' for age in ages[:2]
    ]
    assert started.record()['path'] == ''


def test_warnings_hold_counts_only(started, caplog):
    started.store.delete('gone', started.ago(minutes=80))
    for name, parent in {'soft': {'deleted': True}, 'absent': {}, 'false': {'deleted': False}}.items():
        started.store.delete(name, started.ago(minutes=75), parent)
    started.store.delete('queued', started.ago(minutes=70), {'deleted': None}, job=True)
    started.store.delete('merged', started.ago(minutes=78), {'sync_merged_into': 'private-owner'})
    started.store.delete('recent', started.ago(minutes=60), {})
    process = started.process()
    process.leads()
    process._MERGED.inc.assert_called_once_with(1)
    assert [call.args[0] for call in process._GAPS.labels.call_args_list[2:]] == ['missing', 'unfinished']
    assert [call.args[0] for call in process._GAPS.labels.return_value.inc.call_args_list] == [2, 1]
    assert caplog.messages == [
        'event=conversation_deletion_gap checked=6 missing_jobs=2 unfinished_jobs=1 unknown_mode=3 merged=1 '
        'oldest_age_seconds=4500'
    ]


def test_a_merged_conversation_alone_is_counted_without_a_warning_or_a_job_read(started, caplog):
    started.store.delete('merged', started.ago(hours=1, minutes=5), {'sync_merged_into': 'survivor'})
    process = started.process()
    process.leads()
    process._MERGED.inc.assert_called_once_with(1)
    assert started.store.reads == [[started.clock.now, 2]]
    assert process.results() == ['saved'] and caplog.messages == []


def test_an_incomplete_read_reports_nothing_and_keeps_the_position(started, caplog):
    started.store.delete('one', started.ago(hours=2), {})
    process = started.process()
    with patch.object(started.store, 'get_all', return_value=[]), pytest.raises(ValueError, match='Incomplete'):
        process.leads()
    assert process.results() == ['read_failed'] and 'at' not in started.record()
    assert caplog.messages == []


def test_exactly_two_hours_of_lag_does_not_warn(started, caplog):
    for index in range(audit.PAGE + 1):
        started.store.delete(f'{index:03d}', started.ago(hours=2), {'deleted': True})
    process = started.process()
    process.leads()
    assert process.results() == ['saved'] and caplog.messages == []


def test_the_redis_record_holds_a_position_for_48_hours_and_claims_do_not_extend_it(started):
    for index in range(audit.PAGE + 1):
        started.store.delete(f'{index:03d}', started.ago(hours=2), {'deleted': True})
    process = started.process()
    process.leads()
    assert set(started.record()) == {'slot', 'at', 'path'}
    assert started.redis.ttl(audit.KEY) == 48 * HOUR
    started.store.on_read = MagicMock(side_effect=ConnectionError)
    started.later(HOUR)
    with pytest.raises(ConnectionError):
        process.leads()
    assert started.redis.ttl(audit.KEY) == 47 * HOUR
    started.later(47 * HOUR + 1)
    assert not started.redis.exists(audit.KEY)


METRICS = (
    'omi_conversation_deletion_audit_oldest_unprocessed_seconds',
    'omi_conversation_deletion_audit_observed_at_seconds',
    'omi_conversation_deletion_audit_passes_total',
    'omi_conversation_deletion_audit_gaps_total',
    'omi_conversation_deletion_audit_merged_total',
)


@pytest.mark.parametrize('profile', ['sidecar', 'sync', 'backend_sync', 'backend_integration'])
def test_every_cloud_run_service_that_can_lead_exports_the_metrics(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / f'cloud_run_gmp_{profile}.yaml').read_text())
    keep = [
        rule['regex']
        for rule in config['spec']['endpoints'][0]['metricRelabeling']
        if rule['action'] == 'keep' and rule['sourceLabels'] == ['__name__']
    ]
    assert keep and all(re.fullmatch(pattern, name) for pattern in keep for name in METRICS)


def test_the_real_query_is_one_bounded_page_in_marker_order():
    client = firestore.Client(project='test', credentials=AnonymousCredentials())
    since, until = START, START + timedelta(hours=1)
    path = 'users/u/deleted_conversations/c'
    with patch.object(Query, 'stream', autospec=True, return_value=[]) as stream:
        audit.aged_markers(since, until, firestore_client=client)
        audit.aged_markers(since, until, after_path=path, firestore_client=client)
    first, after = (call.args[0]._to_protobuf() for call in stream.call_args_list)
    assert all(call.kwargs == {'retry': audit.FIRESTORE_NO_RETRY, 'timeout': 2.0} for call in stream.call_args_list)
    source = getattr(first, 'from_')[0]
    assert (source.collection_id, source.all_descendants) == ('deleted_conversations', True)
    assert first.limit == after.limit == audit.PAGE + 1
    assert [field.field_path for field in first.select.fields] == ['deleted_at']
    assert [order.field.field_path for order in first.order_by] == ['deleted_at', '__name__']
    operator = StructuredQuery.FieldFilter.Operator
    assert [
        (part.field_filter.op, part.field_filter.value.timestamp_value) for part in first.where.composite_filter.filters
    ] == [
        (operator.GREATER_THAN_OR_EQUAL, since),
        (operator.LESS_THAN, until),
    ]
    assert not first.start_at.values
    assert after.start_at.before is False
    assert after.start_at.values[0].timestamp_value == since
    assert after.start_at.values[1].reference_value.endswith(f'/documents/{path}')


def test_alerts_drop_a_former_leaders_value():
    rules = {
        rule['uid']: rule['data'][0]['model']['expr']
        for rule in json.loads((BACKEND / 'charts/monitoring/alerts/conversation-deletion-audit.json').read_text())
    }
    clock = 'omi_conversation_deletion_audit_observed_at_seconds{project_id="based-hardware"}'
    newest = f'and topk by (project_id) (1, {clock} > time() - 1800)'
    assert newest in rules['omi-conversation-deletion-audit-lag']
    assert rules['omi-conversation-deletion-audit-stale'] == f'((time() - max({clock})) >= bool 1800) or vector(1)'
