"""Shadow observations leave the existing projection guard's decisions and evidence intact."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from types import SimpleNamespace

import fakeredis
import pytest

from config.policy import ProjectionPolicy
from database import batch_pipeline_projection_session as session_module
from database import batch_privacy_projection_shadow as shadow
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_projection import ProjectionStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.scheduler import owner_key

UID = 'projection-shadow-synthetic'
TOKEN = ('batch_pipeline_privacy', privacy_owner_key(UID))
SOURCE = ('users', UID, 'conversations', 'source')
TARGET = ('users', UID, 'conversations', 'redirect-target')
TOMBSTONE = ('users', UID, 'deleted_conversations', 'redirect-target')
ENABLED = '{"bpp_tokenless_owner_shadow":100}'


@pytest.fixture
def world(monkeypatch):
    redis = fakeredis.FakeRedis()
    read_time = [1_800_000_000.0]
    revision = [datetime.fromtimestamp(read_time[0] - 10, timezone.utc)]
    db = StrictFirestore(
        {
            ('users', UID): {'data_protection_level': 'standard'},
            TOKEN: {'memo_token': 'a' * 32, 'memo_schema': 1, 'generation': 7},
            SOURCE: {'deleted': True, 'sync_merged_into': 'redirect-target'},
            TARGET: {},
        }
    )
    db._database_string = 'projects/synthetic/databases/(default)'
    calls = []
    get = StrictFirestoreDocument.get

    def stamp(ref, **kwargs):
        calls.append(ref.path)
        snapshot = get(ref, **kwargs)
        snapshot.read_time = datetime.fromtimestamp(read_time[0], timezone.utc)
        if ref.path == TOKEN:
            snapshot.update_time = revision[0]
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', stamp)
    monkeypatch.setattr(shadow, '_redis', lambda: redis)
    monkeypatch.setattr(shadow, 'time', SimpleNamespace(time=lambda: read_time[0]))
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv('REDIS_DB_HOST', 'synthetic-projection-shadow')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ENABLED)
    binding = ProjectionBinding(UID, 'job', 'content', ('segment',), privacy_generation=7)
    store = ProjectionStore(SimpleNamespace(client=db, namespace='batch_projection_shadow'))
    yield SimpleNamespace(
        db=db,
        redis=redis,
        now=read_time,
        reads=calls,
        new_session=lambda: store.session('segment', binding, 0, policy=ProjectionPolicy()),
        revision=revision,
        version=('a' * 32, revision[0].isoformat(), 0),
    )
    redis.close()


@pytest.mark.parametrize('site', ['precheck', 'certified'])
@pytest.mark.parametrize('mode', ['enabled', 'disabled', 'failing'])
@pytest.mark.parametrize('refused', [False, True])
def test_candidate_observation_preserves_live_outcome_and_outputs(world, monkeypatch, site, mode, refused):
    precheck = site == 'precheck'
    warm = world.new_session()
    assert warm.guard(world.db.transaction(), ['source'], precheck=precheck) == 7
    (key,) = world.redis.keys()
    proof = world.redis.get(key)
    assert b'source' not in proof and b'redirect-target' not in proof and UID.encode() not in key

    world.now[0] += 1
    if refused:
        world.db.rows[TOMBSTONE] = {}
    if mode == 'disabled':
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    elif mode == 'failing':

        def unavailable():
            raise TimeoutError('synthetic Redis failure')

        monkeypatch.setattr(shadow, '_redis', unavailable)

    live_outputs = {}
    original = session_module.assert_batch_write_allowed

    def authorize(*args, **kwargs):
        live_outputs['verified'] = kwargs['verified_out']
        live_outputs['versions'] = kwargs['live_version_out']
        try:
            return original(*args, **kwargs)
        except BatchPrivacyBlocked as error:
            live_outputs['error'] = error
            raise

    observed = []
    pair = shadow.Observation.pair

    def record(self, **kwargs):
        observed.append(kwargs)
        return pair(self, **kwargs)

    monkeypatch.setattr(session_module, 'assert_batch_write_allowed', authorize)
    monkeypatch.setattr(shadow.Observation, 'pair', record)
    counts = {
        outcome: shadow.SHADOW.labels(site, outcome)._value
        for outcome in ('match', 'authority_changed', 'mismatch', 'unavailable')
    }
    before = {outcome: count.get() for outcome, count in counts.items()}
    other_site = 'certified' if precheck else 'precheck'
    other_outcome = shadow.SHADOW.labels(other_site, 'mismatch' if refused else 'match')._value
    before_other = other_outcome.get()
    world.reads.clear()
    before_rows = deepcopy(world.db.rows)
    session = world.new_session()
    session.capture_followup_privacy = not precheck
    session._privacy_fence_ids = set()
    if refused:
        with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted') as caught:
            session.guard(world.db.transaction(), ['source'], precheck=precheck)
        assert caught.value is live_outputs['error']
        assert caught.value.conversation_id == 'redirect-target'
        assert not session.followup_privacy_proof
    else:
        assert session.guard(world.db.transaction(), ['source'], precheck=precheck) == 7
        if not precheck:
            assert session.followup_privacy_proof.version == world.version
            assert session.followup_privacy_proof.ids == frozenset({'source'})

    assert live_outputs['verified'] == session._privacy_fence_ids == {'source', 'redirect-target'}
    assert live_outputs['versions'] == (None if precheck else [] if refused else [world.version])
    assert world.db.rows == before_rows
    assert world.redis.get(key) == proof
    assert world.reads == [
        ('account_deletions', UID),
        ('users', UID),
        TOKEN,
        ('users', UID, 'deleted_conversations', 'source'),
        SOURCE,
        TOMBSTONE,
        *([] if refused else [TARGET]),
    ]
    if mode != 'disabled':
        (evidence,) = observed
        assert evidence == {
            'generation': None if refused else 7,
            'requested': frozenset({'source'}),
            'verified': frozenset({'source', 'redirect-target'}),
            'live_versions': () if precheck or refused else (world.version,),
        }
        assert isinstance(evidence['verified'], frozenset) and isinstance(evidence['live_versions'], tuple)
    else:
        assert not observed
    expected = 'mismatch' if refused else 'match'
    assert {outcome: counter.get() - before[outcome] for outcome, counter in counts.items()} == {
        outcome: int(mode == 'enabled' and outcome == expected) for outcome in counts
    }
    assert other_outcome.get() == before_other


@pytest.mark.parametrize('site', ['precheck', 'certified'])
@pytest.mark.parametrize('missing_authority', [False, True])
def test_refusal_pair_uses_only_the_authority_revision_already_read(world, site, missing_authority):
    precheck = site == 'precheck'
    assert world.new_session().guard(world.db.transaction(), ['source'], precheck=precheck) == 7
    world.now[0] += 1
    if missing_authority:
        del world.db.rows[('users', UID)]
    else:
        world.db.rows[TOMBSTONE] = {}
        world.revision[0] = datetime.fromtimestamp(world.now[0], timezone.utc)

    outcome = 'unavailable' if missing_authority else 'authority_changed'
    counter = shadow.SHADOW.labels(site, outcome)._value
    before = counter.get()
    world.reads.clear()
    reason = 'account_missing' if missing_authority else 'conversation_deleted'
    with pytest.raises(BatchPrivacyBlocked, match=reason):
        world.new_session().guard(world.db.transaction(), ['source'], precheck=precheck)
    assert counter.get() == before + 1
    assert world.reads.count(TOKEN) == int(not missing_authority)


def test_expired_candidate_is_a_warmup_without_a_comparison(world):
    assert world.new_session().guard(world.db.transaction(), ['source'], precheck=True) == 7
    (key,) = world.redis.keys()
    original = world.redis.get(key)
    count = shadow.SHADOW.labels('precheck', 'match')._value
    before = count.get()

    world.now[0] += shadow.WINDOW
    assert world.new_session().guard(world.db.transaction(), ['source'], precheck=True) == 7
    assert count.get() == before
    assert world.redis.get(key) != original


@pytest.mark.parametrize(
    'requested_precheck, state, compute_admission, observed_precheck',
    [
        (True, 'pending', False, True),
        (True, 'ready', False, False),
        (True, 'pending', True, False),
        (False, 'pending', False, False),
    ],
)
def test_read_only_check_tags_only_the_initial_ordinary_guard(
    world, monkeypatch, requested_precheck, state, compute_admission, observed_precheck
):
    session = world.new_session()
    result = {'outcome': 'success', 'result_uri': 'gs://synthetic/result'}
    session.job_ref.create(
        {
            'projection_binding': asdict(session.binding),
            'owner_id': UID,
            'capture_at': 1000,
            'privacy_generation': 7,
            'result': result,
            'requires_compute_admission': compute_admission,
        }
    )
    session.result_ref.create(
        {
            'owner_key': owner_key(UID),
            'protocol_version': 1,
            'segment_id': 'segment',
            'capture_at': 1000,
            'previous_segment_id': None,
            'projection_state': state,
            'result': result,
        }
    )

    def guard(transaction, ids, *, precheck=False):
        assert precheck is observed_precheck
        raise BatchPrivacyBlocked('conversation_deleted')

    monkeypatch.setattr(session, 'guard', guard)
    monkeypatch.setattr(session.store, 'run', lambda callback, **kwargs: callback.to_wrap(world.db.transaction()))
    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        session.store.check(session, precheck=requested_precheck)
