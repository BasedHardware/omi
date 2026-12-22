"""Only synthetic transcripts. Exercise the real projection commit as well as the sample ceiling."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import InvalidArgument

from config.policy import ProjectionPolicy
from database import conversations as db
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import projection, wal_pair_sample as sample
from utils.batch_pipeline.audio import audio_unit, with_context
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key

START = sample.ROLLOUT
FLAG = 'BATCH_WAL_PAIR_SAMPLE_ENABLED'


def line(key, text='SYNTHETIC', start=0, scope='second'):
    return dict(id=key, text=text, start=start, end=start + 1, speaker_id_scope=scope)


@pytest.fixture
def active(monkeypatch):
    monkeypatch.setenv(FLAG, 'true')
    run = sample.Sample()
    monkeypatch.setattr(sample, '_SAMPLE', run)
    return run


class Control:
    """One atomic create across many independent samplers. No user documents."""

    def __init__(self):
        self.lock = threading.Lock()
        self.data = None

    def collection(self, name):
        assert name == 'batch_pipeline_prod_maintenance'
        return self

    def document(self, name):
        assert name == 'wal_pairs_sca9818'
        return self

    def create(self, data, **kwargs):
        with self.lock:
            if self.data is not None:
                raise RuntimeError('already claimed')
            self.data = data

    def get(self, **kwargs):
        return SimpleNamespace(to_dict=lambda: self.data.copy(), update_time=1)

    def write_option(self, last_update_time):
        return last_update_time

    def update(self, data, option, **kwargs):
        assert option == 1
        self.data.update(data)


def test_exact_short_three_way_repeated_id_later_phrase_and_approximate():
    segments = [
        line('a', 'Ｙｅｓ!', scope='first'),
        line('a', 'yes'),
        line('b', 'YES', 0.2),
        line('c', 'yes', 20),
        line('d', 'one two three four', 30, 'first'),
        line('e', 'one two three five', 30),
        line('f', 'one two three four', 30),
    ]
    counts = sample._compare(segments, 'first')
    assert counts == dict(
        segments=7,
        conversations=1,
        cross_upload_pairs=10,
        exact_short_same=1,
        exact_short_distinct=2,
        exact_short_cross_upload=2,
        exact_long_distinct=1,
        exact_long_cross_upload=1,
        approximate_distinct=2,
        approximate_cross_upload=1,
    )


def test_concurrent_replicas_one_budget_and_restart(active):
    db = Control()
    workers = [active, sample.Sample(), sample.Sample()]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda w: w.observe(db, [line('a'), line('b')], 'first'), workers))
    assert sum(w.counts['segments'] for w in workers) == 2
    restarted = sample.Sample()
    restarted.observe(db, [line('a')], 'first')
    assert not restarted.counts['segments'] and restarted.stopped
    assert db.data == {'activations': 1}


def test_999_1000_1001_redaction_and_no_cross_conversation_pairs(active, caplog):
    db = Control()
    for _ in range(333):
        active.observe(db, [line('sensitive', scope='first'), line('b'), line('c', start=20)], 'first')
    assert active.counts['segments'] == 999 and db.data == {'activations': 1}
    active.observe(db, [line('a'), line('must-not-fit', text=None)], 'first')
    active.observe(db, [line('extra')], 'first')
    assert active.stopped and db.data['segments'] == 1000
    assert db.data['exact_short_distinct'] == db.data['exact_short_cross_upload'] == 333
    assert db.data['cross_upload_pairs'] == 666 and db.data['conversations'] == 334
    assert all(type(v) is int for v in db.data.values())
    assert 'sensitive' not in str(db.data) + caplog.text and 'SYNTHETIC' not in str(db.data) + caplog.text


@pytest.mark.parametrize('value', [None, '', 'false', '1', 'on', 'TRUE', ' true ', 'true'])
def test_live_opt_in_is_literal_even_in_serve_mode(monkeypatch, value):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'serve')
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    assert sample.enabled() is (value == 'true')


def test_switch_removed_during_control_read_stops_before_comparison(active, monkeypatch):
    db = Control()
    read = db.get

    def disable(**kwargs):
        monkeypatch.delenv(FLAG)
        return read(**kwargs)

    monkeypatch.setattr(db, 'get', disable)
    compare = Mock()
    monkeypatch.setattr(sample, '_compare', compare)
    active.observe(db, [line('x')], 'first')
    compare.assert_not_called()
    assert active.stopped and db.data == {'activations': 1}


def test_kill_and_control_failure(active, monkeypatch, caplog):
    db = Control()
    monkeypatch.delenv(FLAG)
    active.observe(db, [line('x')], 'first')
    assert db.data is None
    monkeypatch.setenv(FLAG, 'true')
    active.observe(db, [line('x')], 'first')
    db.data['stopped'] = 1
    active.observe(db, [line('x')], 'first')
    assert active.stopped and active.counts['segments'] == 1
    db = Control()
    db.get = Mock(side_effect=RuntimeError('sensitive'))
    failed = sample.Sample()
    failed.observe(db, [line('x')], 'first')
    assert failed.stopped and 'sensitive' not in caplog.text
    assert db.data == {'activations': 1}


@pytest.fixture
def lane(monkeypatch, active):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'off')
    monkeypatch.setenv('BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED', 'false')
    monkeypatch.setattr(db, 'index_sync_assignment', lambda *a: None)
    monkeypatch.setattr(db, 'find_sync_live_overlap_candidates', lambda *a, **kw: ())
    monkeypatch.setattr(db, 'get_closest_fenced_conversation_to_timestamps', lambda *a: None)
    client = StrictFirestore()
    namespace = 'batch_pipeline_prod'
    client.rows[('users', 'u')] = dict(data_protection_level='standard', private_cloud_sync_enabled=True)
    client.rows[(namespace + '_owners', owner_key('u'))] = {}
    manifests = {}
    predecessor = None
    for index, key in enumerate(('first', 'second')):
        capture = START + 10 + index * 5
        binding = ProjectionBinding(
            'u',
            'job' + key,
            'content' + key,
            (key,),
            source='phone',
            client_device_id='phone',
            client_platform='ios',
            private_cloud_sync_enabled=True,
            data_protection_level='standard',
        )
        work = WorkItem(
            key,
            'u',
            capture,
            'gs://synthetic/audio#1',
            4,
            Priority.FRESH,
            unit_kind='capture_span',
            privacy_generation=0,
            requires_compute_admission=True,
            timing_store='sync',
        )
        result = dict(outcome='success', result_uri='gs://synthetic/result#1')
        client.rows[(namespace + '_jobs', key)] = {
            **asdict(work),
            'projection_binding': asdict(binding),
            'result': result,
            'policy_parts': {'projection': ProjectionPolicy(async_projection=True).to_dict()},
        }
        client.rows[(namespace + '_results', key)] = dict(
            protocol_version=1,
            segment_id=key,
            owner_key=owner_key('u'),
            capture_at=capture,
            previous_segment_id=predecessor,
            result=result,
            projection_state='pending',
            committed_at=START + 42,
        )
        ledger = sync_content_ledger_ref(client, 'u', binding.content_id)
        client.rows[ledger.path] = dict(
            dispatch_protocol='batch_v1',
            status='processing',
            job_id=binding.job_id,
            batch_pipeline=dict(protocol_version=1, namespace=namespace, segment_ids=[key]),
            upload_arrived_at=START + 38,
        )
        manifests[key] = dict(
            owner_id='u',
            job_id=binding.job_id,
            content_id=binding.content_id,
            segment_id=key,
            capture_at=capture,
            source='phone',
            should_lock=False,
            client_device_id='phone',
            client_platform='ios',
            conversation_id=None,
            filenames=[f'audio_phonemic_pcm16_16000_1_fs160_{capture}.bin'],
            upload_arrived_at=START + 38,
        )
        predecessor = key

    def payload(item, uri):
        return dict(
            audio_seconds=4,
            speech_seconds=4,
            speech_spans=[dict(start=0, end=4)],
            words=[dict(word='Synthetic words for this ' + item.segment_id, timestamp=[0, 4])],
            diarization=dict(turns=[dict(start=0, end=4, speaker='SPEAKER_00')]),
        )

    store = SimpleNamespace(
        client=client,
        namespace=namespace,
        projection_successor=lambda owner, prev: {None: 'first', 'first': 'second'}.get(prev),
    )
    projector = projection.Projector(
        store,
        payload,
        clock=lambda: START + 50,
        fetch_audio=lambda item: with_context(audio_unit(item.capture_at, b'\0\0').wav, manifests[item.segment_id]),
    )
    observed = Mock()
    monkeypatch.setattr(active, 'observe', observed)

    def walk():
        return projector._walk_rows(
            'u', recovered=None, limit=3, budget_seconds=30, seed=None, drain=True, prefetch=None, deferred=False
        )

    return SimpleNamespace(**locals())


def test_real_owner_walk_only_after_commit_and_no_replay(lane):
    walk = lane.walk()
    assert walk.advanced == ['first', 'second'], walk
    lane.observed.assert_called_once()
    _, segments, previous = lane.observed.call_args.args
    assert [s['start'] for s in segments] == [0, 5]
    assert sample._compare(segments, previous)['cross_upload_pairs'] == 1
    assert sample._compare(segments, previous)['approximate_distinct'] == 0
    # The strict transaction fake does not materialize ArrayUnion on commit.
    entry = lane.client.rows[(lane.namespace + '_results', 'second')]
    entry['conversation_ids'] = [entry['projection']['conversation_id']]
    lane.client.rows[(lane.namespace + '_jobs', 'second')]['conversation_ids'] = entry['conversation_ids']
    job, entry, binding = lane.projector.store.read('second')
    lane.projector._persist_read(
        'second', job, entry, binding, claimed=True, hint=projection.WalkHint(successor=True, wal_step=sample.Step(1))
    )
    assert lane.observed.call_count == 1


@pytest.mark.parametrize(
    'which,changes',
    [
        ('first', dict(filenames=[f'audio_phonemic_pcm16_16000_1_fs160_{START-1}.bin'])),
        ('second', dict(filenames=['audio_unknown_pcm16_16000_1_fs160_1800000000.bin'])),
        ('first', dict(capture_clock_policy='estimated')),
        ('first', dict(capture_received_at=START + 10)),
        ('second', dict(upload_arrived_at=START - 1)),
        ('second', dict(upload_recovered=True)),
    ],
)
def test_ineligible_predecessor_or_append_keeps_product(lane, which, changes):
    lane.manifests[which].update(changes)
    assert lane.walk().advanced == ['first', 'second']
    lane.observed.assert_not_called()


def test_privacy_revocation_excludes_both(lane):
    lane.client.rows[('users', 'u')]['private_cloud_sync_enabled'] = False
    assert lane.walk().advanced == ['first', 'second']
    lane.observed.assert_not_called()


def test_temporal_separation_other_conversations(lane):
    capture = START + 4000
    lane.projector.clock = lambda: capture + 60
    ledger = sync_content_ledger_ref(lane.client, 'u', 'contentsecond')
    lane.client.rows[ledger.path]['upload_arrived_at'] = capture + 20
    lane.manifests['second']['upload_arrived_at'] = capture + 20
    for suffix in ('_jobs', '_results'):
        lane.client.rows[(lane.namespace + suffix, 'second')]['capture_at'] = capture
    lane.manifests['second']['capture_at'] = capture
    assert lane.walk().advanced == ['first', 'second']
    assert len([key for key in lane.client.rows if key[:3] == ('users', 'u', 'conversations')]) == 2
    lane.observed.assert_not_called()


def test_transaction_retry_only_observes_winning_commit(lane, monkeypatch):
    transaction = lane.client.transaction
    aborted = []

    def retry_once(*args, **kwargs):
        tx = transaction(*args, **kwargs)
        before = deepcopy(lane.client.rows)
        commit = tx._commit

        def attempt():
            if not aborted and lane.client.rows[(lane.namespace + '_results', 'second')].get('projection'):
                lane.observed.assert_not_called()
                lane.client.rows = before
                aborted.append(True)
                raise InvalidArgument('transaction has expired')
            commit()

        monkeypatch.setattr(tx, '_commit', attempt)
        return tx

    monkeypatch.setattr(lane.client, 'transaction', retry_once)
    assert lane.walk().advanced == ['first', 'second']
    assert aborted
    lane.observed.assert_called_once()


@pytest.mark.parametrize(
    'change',
    [
        dict(sync_live_target=True),
        dict(deleted=True),
        dict(is_locked=True),
        dict(visibility='shared'),
        dict(sync_content_revision=3),
    ],
)
def test_live_erased_restricted_and_later_revisions_abstain(lane, monkeypatch, change):
    committed = sample.Step.committed

    def simulate_row(self, session, manifest, receipt, assigned, entry):
        row, created, survivors = assigned
        if not created:
            row = {**row, **change}
        return committed(self, session, manifest, receipt, (row, created, survivors), entry)

    monkeypatch.setattr(sample.Step, 'committed', simulate_row)
    assert lane.walk().advanced == ['first', 'second']
    lane.observed.assert_not_called()


def test_zero_duration_and_malformed_text(active, caplog):
    control = Control()
    active.observe(control, [dict(line('a'), end=0)], 'first')
    assert not active.counts['segments']
    active.observe(control, [line('b', text=object())], 'first')
    assert active.stopped and control.data == {'activations': 1}
    assert not caplog.records
