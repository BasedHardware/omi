"""The playback repair pass: which markers it touches, what it spends, and what a repair may write."""

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition, PermissionDenied
from google.rpc.error_details_pb2 import ErrorInfo

from config import playback_repair as limits
from database import record_projection_rebuild as jobs
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import record_projection_rebuild as consumer
from utils.batch_pipeline import record_projection_rebuild as rebuilds
from utils.conversations.v3 import planner
from utils.batch_pipeline.record_seal_budget import BudgetExhausted, SweepBudget

NOW = datetime.now(timezone.utc)
STATE = (consumer.MAINTENANCE_COLLECTION, consumer.STATE_DOCUMENT)


class Ref:
    def __init__(self, store, path):
        self.store, self.path, self.id = store, '/'.join(path), path[-1]

    def collection(self, name):
        return Query(self.store, (*self.path.split('/'), name))

    def get(self, **_):
        return Snapshot(self.store, self)

    def set(self, data, **_):
        self.store.rows[self.path] = json.loads(json.dumps(data, default=str)) and _copy(data)
        self.store.saved.append(_copy(data))

    def delete(self, option=None, **_):
        if self.path in self.store.replaced:
            raise FailedPrecondition('newer marker')
        assert option == {'last_update_time': 'seen'}
        self.store.deleted.append(self.store.rows.pop(self.path)['conversation_id'])


def _copy(value):
    return {k: _copy(v) for k, v in value.items()} if isinstance(value, dict) else value


class Snapshot:
    def __init__(self, store, ref):
        self.reference, self.id, self.data = ref, ref.id, store.rows.get(ref.path)
        self.exists, self.update_time = self.data is not None, 'seen'
        self.create_time = (self.data or {}).get('created') or (self.data or {}).get('requested_at')

    def to_dict(self):
        return _copy(self.data) if self.exists else None


class Query:
    """Newest-first range reads over one collection, as the pass issues them."""

    def __init__(self, store, path, bounds=None):
        self.store, self.path, self.bounds = store, path, bounds or {}

    def document(self, name):
        return Ref(self.store, (*self.path, name))

    def _with(self, **bounds):
        return Query(self.store, self.path, {**self.bounds, **bounds})

    def order_by(self, *_, direction=None):
        assert direction == 'DESCENDING'
        return self

    def start_at(self, values):
        return self._with(top=(values[0], '~'))

    def start_after(self, values):
        return self._with(after=(values[0], values[1].id))

    def end_before(self, values):
        return self._with(floor=values[0])

    def limit(self, count):
        return self._with(limit=count)

    def stream(self, **_):
        if self.store.error:
            raise self.store.error
        prefix = '/'.join(self.path) + '/'
        found = [Ref(self.store, tuple(path.split('/'))) for path in self.store.rows if path.startswith(prefix)]
        rows = sorted((Snapshot(self.store, ref) for ref in found), key=self._key, reverse=True)
        bounds = self.bounds
        rows = [row for row in rows if 'top' not in bounds or self._key(row) <= bounds['top']]
        rows = [row for row in rows if 'after' not in bounds or self._key(row) < bounds['after']]
        rows = [row for row in rows if 'floor' not in bounds or row.data['requested_at'] > bounds['floor']]
        return iter(rows[: bounds['limit']])

    @staticmethod
    def _key(row):
        return row.data['requested_at'], row.id


class Store:
    def __init__(self):
        self.rows, self.deleted, self.saved, self.replaced, self.error = {'users/u': {}}, [], [], set(), None

    def collection(self, name):
        return Query(self, (name,))

    def get_all(self, refs, **_):
        return [Snapshot(self, ref) for ref in refs]

    @staticmethod
    def write_option(**option):
        return option

    def add(self, cid, *, age=timedelta(hours=1), row=None, uid='u'):
        """A marker, and its conversation unless ``row`` is False."""
        path = f'{jobs.COLLECTION}/{jobs.marker_id(uid, cid)}'
        self.rows[path] = {
            'kind': jobs.KIND,
            'owner_id': uid,
            'conversation_id': cid,
            'requested_at': NOW - age,
        }
        if row is not False:
            self.rows[f'users/{uid}/conversations/{cid}'] = {'status': 'completed', **(row or {})}
        return path

    @property
    def state(self):
        return self.rows['/'.join(STATE)]


@pytest.fixture
def store(monkeypatch):
    client = Store()
    client.states, client.repaired, client.retired, client.held = {}, [], [], set()
    monkeypatch.setattr(jobs, 'preflight_projection', lambda uid, cid, **_: cid not in client.held)
    client.unreadable = {}

    def classify(uid, cid, *, unreadable):
        unreadable.update(client.unreadable.get(cid, ()))
        return client.states.get(cid, 'complete')

    monkeypatch.setattr(consumer, 'classify', classify)
    monkeypatch.setattr(consumer, 'rebuild', lambda uid, cid, repair: client.repaired.append(cid) or True)
    monkeypatch.setattr(jobs, 'retire_stale', lambda uid, cid, **_: client.retired.append(cid) or 'retired_no_objects')
    return client


def run(store, mode='apply', **options):
    return consumer.run(mode=mode, budget=SweepBudget(60), firestore_client=store, **options)


def test_only_an_incomplete_list_is_rebuilt(store):
    for cid, state in {'good': 'complete', 'none': 'empty', 'short': 'incomplete', 'unsure': 'deferred'}.items():
        store.add(cid)
        store.states[cid] = state
    report = run(store)
    assert store.repaired == ['short'] and store.retired == ['none']
    assert sorted(store.deleted) == ['good', 'short']
    assert report['dispositions'] == {'complete': 1, 'retired_no_objects': 1, 'rebuilt': 1, 'deferred': 1}
    assert report['outcome'] == 'ok'


@pytest.mark.parametrize(
    'row,disposition',
    [
        ({'status': 'in_progress'}, 'recording'),
        ({'record_upload_sessions': {'live': 'token'}}, 'recording'),
        ({'private_cloud_sync_enabled': False}, 'marked_off'),
        ({'private_cloud_sync_enabled': None, 'record_lane_owner': 'batch_live_v1'}, 'marked_off'),
        ({'deleted': True}, 'gone_recently'),
        (False, 'gone_recently'),
    ],
)
def test_marker_stays_and_audio_is_not_listed(store, monkeypatch, row, disposition):
    store.add('c', row=row)
    monkeypatch.setattr(consumer, 'classify', MagicMock(side_effect=AssertionError('must not list')))
    assert run(store)['dispositions'] == {disposition: 1}
    assert store.deleted == []


@pytest.mark.parametrize('mode', ['apply', 'count'])
def test_a_privacy_hold_or_a_deletion_under_way_is_never_listed(store, monkeypatch, mode):
    store.add('c')
    store.held.add('c')
    monkeypatch.setattr(consumer, 'classify', MagicMock(side_effect=AssertionError('must not list')))
    assert run(store, mode=mode)['dispositions'] == {'held': 1}
    assert store.deleted == []


@pytest.mark.parametrize(
    'synced,disposition,deleted',
    [
        (True, 'cards_updated', ['c']),
        ('unchanged', 'complete', ['c']),
        (False, 'complete', ['c']),
        (None, 'deferred', []),
    ],
)
def test_a_complete_list_still_reaches_its_finished_cards(store, monkeypatch, synced, disposition, deleted):
    store.add('c', row={'recording': True})
    sync = MagicMock(return_value=synced)
    monkeypatch.setattr(jobs, 'sync_cards', sync)
    assert run(store, mode='count')['dispositions'] == {'complete': 1}
    sync.assert_not_called()
    assert run(store)['dispositions'] == {disposition: 1}
    assert store.deleted == deleted and store.repaired == []


def test_account_with_sync_off_is_never_listed(store, monkeypatch):
    store.rows['users/u'] = {'private_cloud_sync_enabled': False}
    store.add('c')
    monkeypatch.setattr(consumer, 'classify', MagicMock(side_effect=AssertionError('must not list')))
    assert run(store)['dispositions'] == {'sync_off': 1}


@pytest.mark.parametrize('row', [False, {'deleted': True}, {'discarded': True}, {'sync_merged_into': 'other'}])
def test_marker_of_a_conversation_gone_for_a_day_is_deleted(store, row):
    store.add('c', age=timedelta(days=2), row=row)
    assert run(store)['dispositions'] == {'owner_gone': 1}
    assert store.deleted == ['c']


def test_a_newer_marker_survives(store):
    store.replaced.add(store.add('c'))
    assert run(store)['dispositions'] == {'changed': 1}


def test_a_marker_waits_for_pushers_own_retries(store):
    store.add('fresh', age=timedelta(minutes=5))
    assert run(store)['attempted'] == 0


def test_counting_pass_changes_nothing_but_its_own_position(store):
    for cid, state in {'good': 'complete', 'none': 'empty', 'short': 'incomplete'}.items():
        store.add(cid)
        store.states[cid] = state
    store.add('gone', age=timedelta(days=3), row=False)
    before = {path: row for path, row in store.rows.items()}
    report = run(store, mode='count')
    assert report['dispositions'] == {'complete': 1, 'empty': 1, 'incomplete': 1, 'owner_gone': 1}
    assert store.repaired == store.retired == store.deleted == []
    assert {path: row for path, row in store.rows.items() if path != '/'.join(STATE)} == before


def test_recent_markers_go_first_and_older_ones_keep_a_share(store, monkeypatch):
    monkeypatch.setattr(consumer, 'PASS_MARKERS', 8)
    monkeypatch.setattr(consumer, 'CHUNK', 1)
    seen = []
    monkeypatch.setattr(consumer, 'classify', lambda uid, cid, **_: seen.append(cid) or 'deferred')
    for i in range(10):
        store.add(f'new{i}', age=timedelta(hours=1 + i))
        store.add(f'old{i}', age=timedelta(days=20 + i))
    run(store)
    assert seen == [f'new{i}' for i in range(6)] + ['old0', 'old1']
    seen.clear()
    run(store)
    # The recent lane ends here, so the older lane takes what is left of the pass.
    assert seen == ['new6', 'new7', 'new8', 'new9', 'old2', 'old3', 'old4', 'old5']
    seen.clear()
    run(store)
    assert seen == [f'old{i}' for i in range(6, 10)]


def test_a_marker_left_in_the_queue_is_not_listed_again_until_the_daily_lap(store, monkeypatch):
    seen = []
    monkeypatch.setattr(consumer, 'classify', lambda uid, cid, **_: seen.append(cid) or 'deferred')
    store.add('held')
    run(store)
    run(store)
    assert seen == ['held']
    store.state['modes']['apply']['old_done_at'] = NOW - timedelta(days=1, minutes=1)
    run(store)
    assert seen == ['held', 'held']


def test_trial_stops_at_its_marker_limit(store):
    for i in range(5):
        store.add(f'c{i}', age=timedelta(hours=1 + i))
    assert run(store, marker_limit=3)['attempted'] == 3
    assert run(store, marker_limit=3)['outcome'] == 'limit_reached'
    assert len(store.deleted) == 3


@pytest.mark.parametrize(
    'spent', [{'day_reads': limits.MAX_DAILY_READS - 100}, {'total_listings': 3_954_000}, {'total_reads': 147_300_000}]
)
def test_job_stops_itself_before_either_limit(store, spent):
    store.add('c')
    store.rows['/'.join(STATE)] = {'day': datetime.now(timezone.utc).date().isoformat(), **spent}
    report = run(store)
    assert report['outcome'] == 'budget_stopped' and report['attempted'] == 0
    assert consumer.BUDGET_STOPPED.collect()[0].samples[0].value == 1
    assert store.deleted == [] and store.saved == []


def test_daily_reads_reset_but_the_total_does_not(store):
    store.rows['/'.join(STATE)] = {'day': '2026-01-01', 'day_reads': limits.MAX_DAILY_READS, 'total_reads': 7_000_000}
    store.add('c')
    assert run(store)['outcome'] == 'ok'
    assert store.state['total_reads'] >= 7_000_000 and store.state['day_reads'] < 1000


def test_spending_is_charged_before_the_pass_and_settled_after_a_deadline(store, monkeypatch):
    store.add('c')

    def exhaust(uid, cid, **_):
        raise BudgetExhausted()

    monkeypatch.setattr(consumer, 'classify', exhaust)
    with pytest.raises(BudgetExhausted):
        run(store)
    assert store.saved[0]['total_listings'] == consumer.PASS_LISTINGS
    assert store.saved[0]['day_reads'] == consumer.PASS_READS
    assert store.state['total_listings'] == 0
    assert 'after' not in store.state['modes']['apply']['recent']  # The interrupted batch is walked again.


def test_one_unreadable_recording_does_not_fail_the_pass(store, monkeypatch, caplog):
    for i in range(20):
        store.add(f'c{i}')

    def classify(uid, cid, **_):
        if cid == 'c0':
            raise OSError('private path')
        return 'complete'

    monkeypatch.setattr(consumer, 'classify', classify)
    report = run(store)
    assert report['outcome'] == 'ok' and report['dispositions'] == {'complete': 19, 'error': 1}
    assert 'private' not in caplog.text and 'private' not in str(report)
    monkeypatch.setattr(consumer, 'classify', MagicMock(side_effect=OSError()))
    store.add('c21', age=timedelta(minutes=30))
    store.state['modes'].clear()
    assert run(store)['outcome'] == 'error'


@pytest.mark.parametrize('days', [1, 8, 400])
def test_a_refused_piece_keeps_its_marker(store, monkeypatch, days):
    store.add('c', age=timedelta(days=days))
    store.states['c'] = 'incomplete'
    monkeypatch.setattr(consumer, 'rebuild', MagicMock(side_effect=consumer.RawProjectionInvalid('overlap')))
    assert run(store)['dispositions'] == {'raw_invalid': 1}
    assert store.deleted == store.retired == []


@pytest.mark.parametrize('mode', ['apply', 'count'])
@pytest.mark.parametrize('state', ['complete', 'empty', 'incomplete'])
def test_stored_audio_that_cannot_be_read_keeps_its_marker(store, mode, state):
    store.add('c', age=timedelta(days=30))
    store.states['c'], store.unreadable['c'] = state, {'invalid', 'missing_manifest'}
    report = run(store, mode=mode)
    assert report['dispositions'] == {'unreadable_piece': 1}
    assert report['unreadable'] == {'invalid': 1, 'missing_manifest': 1}
    assert store.deleted == store.retired == []
    # What can be listed still is.
    assert store.repaired == (['c'] if (mode, state) == ('apply', 'incomplete') else [])


def _piece(start, end, reason='invalid'):
    return {'reason': reason, 'start': str(start), 'end': str(end)}


@pytest.mark.parametrize(
    'listed,skipped,expected',
    [
        ((0, 60), _piece(60, 90), ('complete', {'invalid'})),
        ((0, 60), _piece(10, 20), ('complete', set())),
        ((0, 60), _piece(10, 20, 'arrival_clock'), ('complete', {'arrival_clock'})),
        ((0, 60), {'reason': 'bounds', 'start': None, 'end': None}, ('complete', {'bounds'})),
        (None, _piece(0, 30, 'missing_manifest'), ('empty', {'missing_manifest'})),
    ],
)
def test_a_skipped_piece_counts_unless_its_time_is_listed(monkeypatch, listed, skipped, expected):
    chunks = []
    if listed:
        start, end = listed
        span = {'start': start, 'samples': (end - start) * 16000, 'sample_rate': 16000}
        chunks = [{'timestamp': start, 'path': 'chunk', 'span': span}]
    files = [part(listed[0])] if listed else []
    monkeypatch.setattr(rebuilds.audio_archive, 'admitted', lambda *_: True)
    monkeypatch.setattr(rebuilds.storage, 'get_private_cloud_sync_bucket', lambda: None)
    monkeypatch.setattr(rebuilds.storage, 'list_audio_chunks', lambda *_, **__: chunks)
    monkeypatch.setattr(
        rebuilds.storage, 'list_packs', lambda *_, skipped, **__: skipped.append(piece) or [], raising=False
    )
    monkeypatch.setattr(
        rebuilds.conversations_db, 'get_conversation_raw_snapshot', lambda *_, **__: {'audio_files': files}
    )
    monkeypatch.setattr(
        rebuilds.conversations_db,
        'create_audio_files_from_chunks',
        lambda *_, **__: [SimpleNamespace(model_dump=lambda f=f: f) for f in files],
    )
    piece, unreadable = skipped, set()
    assert (rebuilds.classify('u', 'c', unreadable=unreadable), unreadable) == expected


def test_nothing_is_decided_while_raw_pieces_are_not_served(monkeypatch):
    monkeypatch.setattr(rebuilds.audio_archive, 'admitted', lambda *_: False)
    assert rebuilds.classify('u', 'c') == 'deferred'


def test_a_list_that_would_get_shorter_keeps_its_marker(store, monkeypatch):
    store.add('c')
    store.states['c'] = 'incomplete'
    monkeypatch.setattr(consumer, 'rebuild', lambda *_, repair: 'would_shorten')
    assert run(store)['dispositions'] == {'would_shorten': 1}
    assert store.deleted == []


def test_kill_switch_and_foreign_marker(store, monkeypatch):
    path = store.add('c')
    store.rows[path]['conversation_id'] = 'someone-elses'
    assert run(store)['dispositions'] == {'invalid': 1}
    monkeypatch.setenv('PUSHER_PROJECTION_DEBT_DURABLE_ENABLED', 'off')
    assert run(store)['outcome'] == 'disabled'


def test_query_failure_logs_only_safe_fields(store, caplog):
    store._credentials = SimpleNamespace(service_account_email='projection@worker.iam.gserviceaccount.com')
    store._database_string = 'projects/customer/databases/projection'
    store.error = PermissionDenied(
        'private query payload',
        error_info=ErrorInfo(
            reason='IAM_PERMISSION_DENIED',
            domain='firestore.googleapis.com',
            metadata={
                'permission': 'datastore.entities.list',
                'policyName': 'organizations/123/policies/custom.firestoreAccess',
                'resource': 'projects/customer/databases/projection/documents/users/private-uid',
            },
        ),
    )
    with pytest.raises(PermissionDenied):
        run(store)
    (record,) = [record for record in caplog.records if record.name == consumer.__name__]
    assert json.loads(record.getMessage()) == {
        'event': 'record_projection_rebuild_rpc_failure',
        'caller_service_account_email': 'projection@worker.iam.gserviceaccount.com',
        'database': 'projects/customer/databases/projection',
        'rpc_method': 'RunQuery',
        'grpc_status_code': 'PERMISSION_DENIED',
        'reason': 'IAM_PERMISSION_DENIED',
        'domain': 'firestore.googleapis.com',
        'permission': 'datastore.entities.list',
        'policy': 'organizations/123/policies/custom.firestoreAccess',
    }


def test_deadline_is_reported(monkeypatch):
    from config import record_seal_repair

    monkeypatch.setattr(record_seal_repair, 'require_runtime', lambda: None)
    monkeypatch.setattr(consumer, 'run', MagicMock(side_effect=BudgetExhausted()))
    assert consumer.run_job()['outcome'] == 'budget_exhausted'


# What counts as missing.
def part(*stamps, spans=None, seconds=60.0):
    spans = [(stamp, stamp + seconds) for stamp in stamps] if spans is None else spans
    return {'chunk_timestamps': list(stamps), 'chunk_spans': [{'start': a, 'end': b} for a, b in spans]}


@pytest.mark.parametrize(
    'stored,saved,missing',
    [
        ([part(0, 60)], [part(0, 60)], 0),
        ([part(0, 60)], [], 120),
        ([part(0, 60, 120)], [part(0, 60)], 60),
        ([part(0, 60, 120)], [part(0, 120)], 60),
        ([part(5, spans=[(5, 55)])], [part(0, 60)], 0),
        ([part(0, 60)], [part(0.0004, 60)], 0),
        ([part(0, 60)], [part(0, 60, spans=[])], 0),
        ([part(0, 60, spans=[])], [part(0)], float('inf')),
    ],
)
def test_missing_seconds(stored, saved, missing):
    assert rebuilds.missing_seconds(stored, saved) == pytest.approx(missing, abs=0.01)


# What a repair may write.
START = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
RECORDING = ('users', 'u', 'conversations', 'rec')


def audio(name, offset, seconds):
    begin = START.timestamp() + offset
    return {
        'id': name,
        'uid': 'u',
        'conversation_id': 'rec',
        'chunk_timestamps': [begin],
        'chunk_spans': [{'start': begin, 'end': begin + seconds}],
        'started_at': START + timedelta(seconds=offset),
        'duration': float(seconds),
    }


def claim(card, start, end):
    return {
        'conversation_id': card,
        'start': START + timedelta(seconds=start),
        'end': START + timedelta(seconds=end),
    }


CARD = {
    'v3_derived': True,
    'status': 'completed',
    'created_at': START,
    'structured': {'title': 'Edited by hand', 'overview': 'My notes'},
    'user_title': 'Edited by hand',
    'transcript_segments': 'unchanged',
    'home_hidden': False,
    'recording_pieces': [],
    'audio_files': [],
}


def card_path(name):
    return 'users', 'u', 'conversations', name


@pytest.fixture
def recordings():
    pieces, files = planner.recording_audio(
        'rec', {'audio_files': [audio('one', 0, 100)]}, [(START, START + timedelta(seconds=90))]
    )
    return StrictFirestore(
        {
            ('users', 'u'): {'private_cloud_sync_enabled': True},
            RECORDING: {
                'recording': True,
                'audio_files': [audio('one', 0, 100)],
                'claims': [claim('a', 0, 90), claim('b', 120, 200)],
                'private_cloud_sync_enabled': True,
            },
            card_path('a'): {**CARD, 'recording_pieces': pieces, 'audio_files': files},
            card_path('b'): CARD,
        }
    )


def repair(client, *files):
    saved = client.rows[RECORDING]['audio_files']
    return jobs.apply_projection(
        'u', 'rec', {'audio_files': list(files)}, expected_audio_files=saved, firestore_client=client, cards=True
    )


def test_repair_writes_the_list_and_the_two_audio_fields_of_its_cards_only(recordings, monkeypatch):
    from utils.conversations.v3 import triggers

    monkeypatch.setattr(triggers, 'changed', MagicMock(side_effect=AssertionError('no builder pass')))
    before = {name: dict(recordings.rows[card_path(name)]) for name in 'ab'}
    assert repair(recordings, audio('one', 0, 100), audio('two', 110, 100)) is True
    written = dict(recordings.transactions[-1].updates)
    assert set(written) == {RECORDING, card_path('b')}
    assert set(written[RECORDING]) == {'audio_files'}
    assert set(written[card_path('b')]) == {'recording_pieces', 'audio_files'}
    assert written[card_path('b')]['recording_pieces'] == [
        {'recording_id': 'rec', 'audio_file_id': 'two', 'start': 10.0, 'end': 90.0}
    ]
    for name, old in before.items():
        now = recordings.rows[card_path(name)]
        assert {k: v for k, v in now.items() if k not in ('recording_pieces', 'audio_files')} == {
            k: v for k, v in old.items() if k not in ('recording_pieces', 'audio_files')
        }


def test_a_card_that_missed_an_earlier_repair_gets_its_audio_without_a_new_list(recordings):
    listed = [audio('one', 0, 100), audio('two', 110, 100)]
    recordings.rows[RECORDING]['audio_files'] = listed
    assert jobs.sync_cards('u', 'rec', firestore_client=recordings) is True
    assert [path for path, _ in recordings.transactions[-1].updates] == [card_path('b')]
    assert recordings.rows[card_path('b')]['recording_pieces'][0]['audio_file_id'] == 'two'
    assert jobs.sync_cards('u', 'rec', firestore_client=recordings) == 'unchanged'
    assert recordings.rows[RECORDING]['audio_files'] == listed


def test_a_regrouped_file_moves_the_card_to_its_new_id(recordings):
    assert repair(recordings, audio('grown', 0, 210)) is True
    first = recordings.rows[card_path('a')]
    assert first['recording_pieces'] == [{'recording_id': 'rec', 'audio_file_id': 'grown', 'start': 0.0, 'end': 90.0}]
    assert [af['recording_file_id'] for af in first['audio_files']] == ['grown']


def test_repair_keeps_audio_from_other_recordings(recordings):
    other = {'recording_id': 'phone', 'audio_file_id': 'p', 'start': 0.0, 'end': 5.0}
    recordings.rows[card_path('b')] = {
        **CARD,
        'recording_pieces': [other],
        'audio_files': [{'id': 'p-alias', 'recording_id': 'phone', 'recording_file_id': 'p'}],
    }
    repair(recordings, audio('one', 0, 100), audio('two', 110, 100))
    card = recordings.rows[card_path('b')]
    assert card['recording_pieces'][0] == other and len(card['recording_pieces']) == 2
    assert card['audio_files'][0]['id'] == 'p-alias' and len(card['audio_files']) == 2


@pytest.mark.parametrize(
    'change', ['tombstone', 'deleted', 'discarded', 'v3_unlocked', 'v3_claims_transferred_to', 'missing', 'sync_off']
)
def test_repair_never_touches_a_deleted_or_open_card(recordings, change):
    path = card_path('b')
    if change == 'tombstone':
        recordings.rows[('users', 'u', 'deleted_conversations', 'b')] = {}
    elif change == 'missing':
        recordings.rows.pop(path)
    elif change == 'sync_off':
        recordings.rows[path] = {**CARD, 'private_cloud_sync_enabled': False}
    else:
        recordings.rows[path] = {**CARD, change: True}
    repair(recordings, audio('one', 0, 100), audio('two', 110, 100))
    assert [written for written, _ in recordings.transactions[-1].updates] == [RECORDING]


def test_a_recording_the_builder_already_owes_leaves_its_cards_to_it(recordings):
    recordings.rows[RECORDING]['v3_pending'] = True
    repair(recordings, audio('one', 0, 100), audio('two', 110, 100))
    assert [written for written, _ in recordings.transactions[-1].updates] == [RECORDING]


def test_rebuild_refuses_to_shorten_a_list(monkeypatch):
    monkeypatch.setattr(rebuilds, 'projection_owner_gone', lambda *_: False)
    monkeypatch.setattr(jobs, 'preflight_projection', lambda *_: True)
    stored = SimpleNamespace(model_dump=lambda: part(0))
    monkeypatch.setattr(rebuilds, 'discover', lambda *_, **__: ([part(0, 60)], [1], [stored], True))
    apply = MagicMock()
    monkeypatch.setattr(jobs, 'apply_projection', apply)
    assert rebuilds.rebuild('u', 'c', repair=True) == 'would_shorten'
    apply.assert_not_called()
