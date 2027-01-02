"""Unit tests for the overdue-deletion alarm and the T+0 / T+7 post-deletion checks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import fakeredis
from google.cloud import firestore
import pytest
import redis

from database import account_deletion_recheck as recheck_db
from database import account_deletion_transitions as transitions
from database import redis_db
from database.pinecone_partition_state import PartitionKey
from services.users import account_deletion_recheck as recheck
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.conversations import typesense_index
from utils.memory import atom_keyword_index
from database import owner_data_registry

MONITORING_DIR = Path(__file__).resolve().parents[2] / 'deploy' / 'monitoring'
NOW = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)
UID = 'uid-sensitive-42'
CLEAN = {
    'checked_at': NOW,
    'clean': True,
    'residual': False,
    'firestore_root_exists': False,
    'firestore_subcollections': [],
    'gcs_buckets_checked': [],
    'gcs_nonempty_buckets': [],
    'vector_nonempty_namespaces': [],
    'search_nonempty_indexes': [],
    'redis_keys': [],
    'probe_errors': [],
}


@pytest.fixture(autouse=True)
def _no_declared_root_stores(monkeypatch):
    # The fakes here model users/{uid} only; test_owner_data_registry_emulator covers the declared stores.
    monkeypatch.setattr(owner_data_registry, 'owner_stores', lambda: ())


class _Markers:
    """The one query the overdue scan makes."""

    def __init__(self, markers: dict[str, dict]):
        self._markers = markers

    def collection(self, name: str):
        assert name == 'account_deletions'
        return self

    def where(self, field: str, op: str, values: list[str]):
        assert (field, op) == ('wipe_status', 'in')
        self._values = values
        return self

    def stream(self):
        for uid, data in self._markers.items():
            if data.get('wipe_status') in self._values:
                yield SimpleNamespace(id=uid, to_dict=lambda data=data: dict(data))


def test_overdue_scan_counts_every_unfinished_deletion_past_the_limit_from_its_first_request():
    found = recheck_db.scan_overdue_deletions(
        now=NOW,
        firestore_client=_Markers(
            {
                'blocked': {'wipe_status': 'blocked_operational_hold', 'wipe_intent_at': NOW - timedelta(days=25)},
                'billing': {'wipe_status': 'billing_failed', 'wipe_intent_at': NOW - timedelta(days=28)},
                # A requeue refreshes wipe_queued_at; without wipe_intent_at the age runs from the earliest fallback.
                'requeued': {
                    'wipe_status': 'failed',
                    'wipe_queued_at': NOW - timedelta(days=1),
                    'created_at': NOW - timedelta(days=31),
                },
                # A fresh deletion request over an old created_at uses wipe_intent_at, not the stale created_at.
                're-requested': {
                    'wipe_status': 'pending',
                    'wipe_intent_at': NOW - timedelta(days=3),
                    'created_at': NOW - timedelta(days=90),
                },
                'at-the-limit': {'wipe_status': 'running', 'wipe_intent_at': NOW - timedelta(hours=72)},
                'past-the-limit': {'wipe_status': 'running', 'wipe_intent_at': NOW - timedelta(hours=73)},
                'blocked-today': {'wipe_status': 'blocked_operational_hold', 'wipe_intent_at': NOW},
                'billing-today': {'wipe_status': 'billing_failed', 'wipe_intent_at': NOW},
                # A grace deletion is late only after its due time.
                'in-grace': {
                    'wipe_status': 'pending_deletion',
                    'wipe_intent_at': NOW - timedelta(days=13),
                    'wipe_due_at': NOW + timedelta(days=1),
                },
                'just-due': {
                    'wipe_status': 'retrying',
                    'wipe_intent_at': NOW - timedelta(days=17),
                    'grace_actions_completed_at': NOW - timedelta(days=16),
                    'wipe_due_at': NOW - timedelta(days=3),
                },
                'past-due': {
                    'wipe_status': 'pending_deletion',
                    'wipe_intent_at': NOW - timedelta(days=18),
                    'wipe_due_at': NOW - timedelta(days=4),
                },
                # A due time keeps nothing quiet after 20 days.
                'late-due': {
                    'wipe_status': 'pending_deletion',
                    'wipe_intent_at': NOW - timedelta(days=21),
                    'wipe_due_at': NOW + timedelta(days=1),
                },
                # Requested with grace, restored, then requested at once: the old due time is not this request's.
                'inherited-due': {
                    'wipe_status': 'failed',
                    'wipe_intent_at': NOW - timedelta(days=4),
                    'grace_actions_completed_at': NOW - timedelta(days=6),
                    'wipe_restored_at': NOW - timedelta(days=5),
                    'wipe_requested_erase_now': False,
                    'wipe_due_at': NOW + timedelta(days=8),
                },
                'erase-now': {
                    'wipe_status': 'running',
                    'wipe_intent_at': NOW - timedelta(days=10),
                    'wipe_requested_erase_now': True,
                    'wipe_due_at': NOW - timedelta(days=1),
                },
                # Moving again: a hold was released, or the T+7 check handed the wipe back.
                'released-hold': {
                    'wipe_status': 'running',
                    'wipe_intent_at': NOW - timedelta(days=9),
                    'wipe_blocked_at': NOW - timedelta(days=2),
                },
                're-wiped': {
                    'wipe_status': 'failed',
                    'wipe_intent_at': NOW - timedelta(days=7),
                    'wipe_completed_at': NOW - timedelta(days=2),
                },
                # The T+7 check hands a wipe back a week or more after it finished: both limits run from that check.
                're-wiped-after-a-week': {
                    'wipe_status': 'running',
                    'wipe_intent_at': NOW - timedelta(days=60),
                    'wipe_completed_at': NOW - timedelta(days=9),
                    'post_delete_t7_check': {'checked_at': NOW - timedelta(days=2)},
                },
                're-wiped-and-stuck': {
                    'wipe_status': 'failed',
                    'wipe_failed_at': NOW - timedelta(hours=1),
                    'wipe_intent_at': NOW - timedelta(days=60),
                    'wipe_completed_at': NOW - timedelta(days=11),
                    'post_delete_t7_check': {'checked_at': NOW - timedelta(days=4)},
                },
                'naive-date': {'wipe_status': 'pending', 'wipe_intent_at': datetime(2025, 1, 1)},
                'finished': {'wipe_status': 'completed', 'wipe_intent_at': NOW - timedelta(days=90)},
            }
        ),
    )

    assert (found.active, found.blocked, found.billing_failed, found.undated) == (6, 2, 2, 1)
    assert found.oldest_age_days == {'active': 31, 'blocked': 25, 'billing_failed': 28}


def test_overdue_alarm_names_each_kind_and_no_account(monkeypatch, caplog):
    monkeypatch.setattr(
        recheck.recheck_db,
        'scan_overdue_deletions',
        lambda **_kw: recheck_db.OverdueDeletions(
            active=2,
            blocked=1,
            billing_failed=3,
            oldest_age_days={'active': 31, 'blocked': 25, 'billing_failed': 40},
        ),
    )
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.report_overdue_deletions()

    assert [record.getMessage() for record in caplog.records] == [
        'event=account_deletion_overdue kind=active count=2 oldest_age_days=31',
        'event=account_deletion_overdue kind=blocked count=1 oldest_age_days=25',
        'event=account_deletion_overdue kind=billing_failed count=3 oldest_age_days=40',
    ]


class _UserTree:
    """``users/{uid}`` with an optional root and named subcollections that hold one row each."""

    def __init__(self, root: bool = False, subcollections: tuple[str, ...] = ()):
        self._root, self._subcollections = root, subcollections

    def collection(self, name: str):
        assert name == 'users'
        return self

    def document(self, uid: str):
        assert uid == UID
        return self

    def get(self):
        return SimpleNamespace(exists=self._root)

    def collections(self):
        return [SimpleNamespace(id=name, list_documents=lambda page_size: ['row']) for name in self._subcollections]


class _Bucket:
    def __init__(self, name: str, objects: dict[str, list[str]], broken: set[str]):
        self._objects, self._broken, self._name = objects.get(name, []), broken, name

    def list_blobs(self, *, prefix: str, versions: bool, max_results: int | None, timeout: float | None = None):
        assert versions is True
        assert timeout == recheck._GCS_LIST_TIMEOUT_SECONDS
        if self._name in self._broken:
            raise PermissionError('denied')
        return [SimpleNamespace(name=name) for name in self._objects if name.startswith(prefix)][:max_results]


@pytest.fixture
def stores(monkeypatch):
    """Configured, empty stores; a test fills ``objects`` / ``vectors`` or breaks a bucket."""
    state = SimpleNamespace(
        objects={}, vectors=set(), broken=set(), queries=0, transient=set(), indexed={}, unsearchable=set()
    )

    class _Index:
        def describe_index_stats(self):
            return {'dimension': 4}

        def query(self, *, namespace, vector, filter, top_k, include_metadata):
            assert (vector, filter, top_k, include_metadata) == ([1.0, 0.0, 0.0, 0.0], {'uid': UID}, 1, False)
            state.queries += 1
            if namespace in state.transient:
                state.transient.discard(namespace)
                return {'matches': [{'id': 'v'}]}
            return {'matches': [{'id': 'v'}] if namespace in state.vectors else []}

    def collection(name):
        def search(query):
            if name in state.unsearchable:
                raise ConnectionError('timed out')
            return {'found': state.indexed.get((name, query['filter_by']), 0), 'hits': []}

        return SimpleNamespace(documents=SimpleNamespace(search=search))

    for name in ('BUCKET_CANONICAL_AUDIO', 'BUCKET_AUDIO_DERIVED', 'BUCKET_FRAME_REQUESTS', 'BUCKET_OMIGLASS'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('PROVIDER_MODE', 'live')
    monkeypatch.setenv('BUCKET_SCREEN_FRAMES', 'frames')
    monkeypatch.setenv('BUCKET_CHAT_FILES', 'chat-files')
    monkeypatch.setenv('BUCKET_MEMORIES_RECORDINGS', 'recordings')
    monkeypatch.setenv('BUCKET_FRAME_REQUESTS_TEMPORARY', 'frame-requests')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'batch')
    monkeypatch.setenv('PINECONE_INDEX_NAME', 'index')
    monkeypatch.setattr(recheck.storage_util, 'speech_profiles_bucket', 'speech')
    monkeypatch.setattr(recheck.storage_util, 'private_cloud_sync_bucket', 'cloud')
    monkeypatch.setattr(recheck.storage_util, 'syncing_local_bucket', 'syncing')
    monkeypatch.setattr(recheck.storage_util, 'omiglass_bucket', None)
    monkeypatch.setattr(recheck.storage_util, 'canonical_regional_bucket', lambda: None)
    client = SimpleNamespace(bucket=lambda name: _Bucket(name, state.objects, state.broken))
    monkeypatch.setattr(recheck.storage_util, '_get_storage_client', lambda: client)
    monkeypatch.setattr(recheck.vector_db, 'index', _Index())
    monkeypatch.setattr(recheck, '_VECTOR_SETTLE_SECONDS', 0)
    monkeypatch.setenv('TYPESENSE_HOST', 'index.invalid')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'key')
    names = (typesense_index.CONVERSATION_TYPESENSE_COLLECTION, atom_keyword_index.memories_collection_name())
    search_client = SimpleNamespace(collections={name: collection(name) for name in names})
    monkeypatch.setattr(typesense_index, '_typesense_client', lambda: search_client)
    monkeypatch.setattr(atom_keyword_index, '_typesense_client', lambda: search_client)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    return state


def test_empty_stores_are_clean_and_every_checked_bucket_is_recorded(stores):
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree(), now=NOW)

    assert result['clean'] is True and result['residual'] is False
    assert result['gcs_buckets_checked'] == [
        'batch',
        'chat-files',
        'cloud',
        'frame-requests',
        'frames',
        'recordings',
        'speech',
        'syncing',
    ]


@pytest.mark.parametrize(
    'bucket, name',
    [
        ('speech', f'{UID}/speech_profile.wav'),
        ('cloud', f'audio-outbox/{UID}/a'),
        ('syncing', f'_incident-hold-1022/syncing/{UID}/a'),
        ('syncing', f'/tmp/{UID}_voice.wav'),
        ('chat-files', f'{UID}/a'),
        ('frames', f'{UID}/a'),
        ('recordings', f'{UID}/a'),
        ('frame-requests', f'frame-requests/{UID}/a'),
    ],
)
def test_a_leftover_object_in_any_purged_place_is_found(stores, bucket, name):
    stores.objects[bucket] = [name]
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())

    assert result['gcs_nonempty_buckets'] == [bucket]
    assert result['residual'] is True and result['clean'] is False


def test_an_object_of_an_account_whose_id_starts_with_this_one_is_not_a_leftover(stores):
    stores.objects['syncing'] = [f'/tmp/{UID}_other_voice.wav']
    assert recheck.verify_account_deletion(UID, firestore_client=_UserTree())['clean'] is True


def test_a_recreated_user_record_or_a_nested_row_is_found(stores):
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree(True, ('conversations',)))
    assert result['firestore_root_exists'] is True
    assert result['firestore_subcollections'] == ['conversations']
    assert result['residual'] is True


def test_batch_owners_checked_at_t0_and_session_staging_checked_a_week_later(stores):
    key = recheck.privacy_owner_key(UID)
    db = _UserTree()
    stores.objects['batch'] = [f'batch-pipeline/batch_pipeline_prod/owners/{key}/audio/a']
    assert recheck.verify_account_deletion(UID, firestore_client=db)['gcs_nonempty_buckets'] == ['batch']

    stores.objects['batch'] = [f'batch-pipeline/batch_pipeline_prod/session-held/owners/{key}/seg-1/audio']
    for include_expiring in (False, True):
        result = recheck.verify_account_deletion(UID, include_expiring=include_expiring, firestore_client=db)
        assert result['gcs_nonempty_buckets'] == ['batch']
        assert result['residual'] is True

    stores.objects['batch'] = [f'batch-pipeline/batch_pipeline_prod/session-staging/owners/{key}/seg-1/a']
    assert recheck.verify_account_deletion(UID, firestore_client=db)['clean'] is True
    week_later = recheck.verify_account_deletion(UID, include_expiring=True, firestore_client=db)
    assert week_later['gcs_nonempty_buckets'] == ['batch']


def test_an_unreadable_bucket_is_reported_without_hiding_the_others(stores):
    stores.broken.add('recordings')
    stores.objects['speech'] = [f'{UID}/speech_profile.wav']
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())

    assert result['gcs_nonempty_buckets'] == ['speech']
    assert result['probe_errors'] == ['gcs:recordings:PermissionError']


def test_a_broken_storage_client_is_reported_without_hiding_firestore_or_vectors(stores, monkeypatch):
    def boom():
        raise RuntimeError('credentials expired')

    monkeypatch.setattr(recheck.storage_util, '_get_storage_client', boom)
    stores.vectors = {'ns1'}
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree(True))

    assert result['firestore_root_exists'] is True
    assert result['vector_nonempty_namespaces'] == ['ns1']
    assert result['probe_errors'] == ['gcs:client:RuntimeError']
    assert result['clean'] is False and result['residual'] is True


def test_vectors_are_checked_in_the_shared_and_the_partitioned_copy(stores):
    partition = PartitionKey('index', 'ns1', UID).partition_namespace
    stores.vectors = {'ns1', partition}
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['vector_nonempty_namespaces'] == sorted(['ns1', partition])


def test_a_vector_still_visible_right_after_its_delete_is_not_a_leftover(stores):
    stores.transient = {'ns1'}
    assert recheck.verify_account_deletion(UID, firestore_client=_UserTree())['clean'] is True


SEARCH_INDEXES = {
    'conversations': typesense_index.CONVERSATION_TYPESENSE_COLLECTION,
    'memories': atom_keyword_index.memories_collection_name(),
}


@pytest.mark.parametrize('name', SEARCH_INDEXES)
def test_a_row_left_in_a_search_index_is_found(stores, name):
    stores.indexed[SEARCH_INDEXES[name], 'userId:=`someone-else`'] = 3
    assert recheck.verify_account_deletion(UID, firestore_client=_UserTree())['clean'] is True

    stores.indexed[SEARCH_INDEXES[name], f'userId:=`{UID}`'] = 1
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['search_nonempty_indexes'] == [name]
    assert result['residual'] is True and result['clean'] is False


@pytest.mark.parametrize('name', SEARCH_INDEXES)
def test_a_search_index_that_does_not_answer_is_an_error_not_a_clean_result(stores, name):
    stores.unsearchable.add(SEARCH_INDEXES[name])
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['probe_errors'] == [f'search_index:{name}:ConnectionError']
    assert result['clean'] is False and result['residual'] is False


@pytest.mark.parametrize('name', SEARCH_INDEXES)
def test_a_search_index_that_does_not_answer_never_hides_a_leftover_in_the_other(stores, name):
    (other,) = set(SEARCH_INDEXES) - {name}
    stores.unsearchable.add(SEARCH_INDEXES[name])
    stores.indexed[SEARCH_INDEXES[other], f'userId:=`{UID}`'] = 1
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['search_nonempty_indexes'] == [other] and result['residual'] is True
    assert result['probe_errors'] == [f'search_index:{name}:ConnectionError']


@pytest.mark.parametrize(
    'probe', [typesense_index.user_has_indexed_conversations, atom_keyword_index.user_has_indexed_memories]
)
def test_a_search_index_without_its_settings_or_a_count_is_an_error(stores, monkeypatch, probe):
    empty = SimpleNamespace(documents=SimpleNamespace(search=lambda _query: {}))
    client = SimpleNamespace(collections={name: empty for name in SEARCH_INDEXES.values()})
    monkeypatch.setattr(typesense_index, '_typesense_client', lambda: client)
    monkeypatch.setattr(atom_keyword_index, '_typesense_client', lambda: client)
    with pytest.raises(KeyError):
        probe(UID)
    monkeypatch.delenv('TYPESENSE_HOST')
    with pytest.raises(RuntimeError):
        probe(UID)


def test_a_leftover_redis_key_is_found_without_naming_the_account(stores):
    redis_db.set_user_preferred_app(UID, 'app')
    redis_db.set_user_preferred_app('someone-else', 'app')
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())

    assert result['redis_keys'] == ['user:{uid}:preferred_app']
    assert result['residual'] is True and result['clean'] is False


def test_an_unreachable_redis_is_an_error_not_a_clean_result(stores, monkeypatch):
    monkeypatch.setattr(redis_db, 'r', redis.Redis(host='127.0.0.1', port=1))  # nothing listens there
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())

    assert result['probe_errors'] == ['redis:ConnectionError']
    assert result['clean'] is False and result['residual'] is False


def test_a_missing_vector_index_is_an_error_not_a_clean_result(stores, monkeypatch):
    monkeypatch.setattr(recheck.vector_db, 'index', None)
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['clean'] is False and result['probe_errors'] == ['vectors:RuntimeError']


def test_t0_records_the_result_and_preserves_already_armed_t7(monkeypatch, caplog):
    armed_due = NOW + timedelta(days=7, minutes=5)
    db = StrictFirestore(
        {
            ('account_deletions', UID): {
                'wipe_status': 'completed',
                'post_delete_t7_status': 'pending',
                'post_delete_t7_due_at': armed_due,
                'post_delete_t7_attempts': 0,
            }
        }
    )
    monkeypatch.setattr(
        recheck,
        'verify_account_deletion',
        lambda *_a, **_kw: CLEAN | {'clean': False, 'residual': True, 'search_nonempty_indexes': ['memories']},
    )
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_t0_check(UID, firestore_client=db, now=NOW)

    row = db.rows[('account_deletions', UID)]
    assert row['post_delete_t0_check']['residual'] is True
    assert row['post_delete_t7_status'] == 'pending'
    assert row['post_delete_t7_due_at'] == armed_due
    assert 'event=account_deletion_recheck_failed stage=t0' in caplog.text
    assert ' search_indexes=1 ' in caplog.text
    assert UID not in caplog.text


def test_t0_arms_t7_when_marker_was_completed_without_t7_fields(monkeypatch):
    db = StrictFirestore({('account_deletions', UID): {'wipe_status': 'completed'}})
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN)

    recheck.run_t0_check(UID, firestore_client=db, now=NOW)

    row = db.rows[('account_deletions', UID)]
    assert row['post_delete_t7_status'] == 'pending'
    assert row['post_delete_t7_due_at'] == NOW + timedelta(days=7)
    assert row['post_delete_t7_attempts'] == 0


def test_t0_failure_is_logged_and_never_raised(monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise RuntimeError(UID)

    monkeypatch.setattr(recheck, 'verify_account_deletion', broken)
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_t0_check(UID, firestore_client=StrictFirestore(), now=NOW)
    assert 'stage=t0 error_type=RuntimeError' in caplog.text
    assert UID not in caplog.text


def _due_row(**fields):
    return {
        'wipe_status': 'completed',
        'post_delete_t7_status': 'pending',
        'post_delete_t7_due_at': NOW,
        'post_delete_t7_attempts': 0,
    } | fields


@pytest.mark.parametrize(
    'result, status',
    [({}, 'clean'), ({'clean': False, 'residual': True}, 'residual_found')],
)
def test_a_finished_t7_check_is_recorded_and_leaves_the_due_query(monkeypatch, result, status):
    db = StrictFirestore({('account_deletions', UID): _due_row()})
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [_due_row(uid=UID)])
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN | result)
    # A sign-in that exists again keeps leftovers as a recorded result; the re-run is tested below.
    monkeypatch.setattr(recheck, 'sign_in_exists', lambda _uid: True)

    assert recheck.run_due_t7_checks(firestore_client=db, now=NOW)[status] == 1
    row = db.rows[('account_deletions', UID)]
    assert row['post_delete_t7_status'] == status
    assert row['post_delete_t7_due_at'] is firestore.DELETE_FIELD


@pytest.mark.parametrize(
    'scenario,expected',
    [
        ('legacy', 'clean'),
        ('stale_opt_in', 'clean'),
        ('empty', 'clean'),
        ('on', 'retained_expiring'),
        ('off', 'retained_ttl_off'),
        ('over_budget', 'pending'),
        ('leftover', 'residual_found'),
    ],
)
def test_t7_ledger_outcomes(monkeypatch, scenario, expected, caplog):
    row = _due_row(uid=UID, wipe_job_id='job', wipe_completed_at=NOW - timedelta(days=7))
    if scenario != 'legacy':
        row['gateway_ledger_wipe_job_id'] = 'old' if scenario == 'stale_opt_in' else 'job'
    db = StrictFirestore({('account_deletions', UID): row})
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(
        recheck,
        'verify_account_deletion',
        lambda *_a, **_kw: {
            **CLEAN,
            'probe_errors': [],
            'firestore_subcollections': [],
        },
    )
    monkeypatch.setenv('LLM_GATEWAY_ATTEMPTS_TTL', 'off' if scenario == 'off' else 'on')
    monkeypatch.setattr(recheck, 'sign_in_exists', lambda uid: True)

    def probe(uid, *, firestore_client, remaining_seconds, now, progress):
        assert uid == UID and firestore_client is db and 0 < remaining_seconds() <= 5
        assert now == NOW and progress.after is None
        if scenario in ('legacy', 'stale_opt_in'):
            pytest.fail('old deletion queried the ledger')
        if scenario == 'over_budget':
            raise recheck.account_deletion_ledger.LedgerScanIncomplete()
        if scenario == 'leftover':
            return ['/llm_gateway_user_days'], False
        return [], scenario != 'empty'

    monkeypatch.setattr(recheck.account_deletion_ledger, 'probe_gateway_ledger', probe)
    assert recheck.run_due_t7_checks(firestore_client=db, now=NOW)[expected] == 1
    marker = db.rows['account_deletions', UID]
    assert marker['post_delete_t7_status'] == expected
    result = marker['post_delete_t7_check']
    assert result['clean'] == (expected == 'clean')
    assert result['residual'] == (scenario == 'leftover')
    alerts = [r for r in caplog.records if r.levelname == 'ERROR' and r.name == recheck.logger.name]
    if scenario == 'off':
        assert [r.getMessage() for r in alerts] == [
            'event=account_deletion_recheck_failed stage=t7 reason=retained_ttl_off'
        ]
    elif scenario != 'leftover':
        assert not alerts
    if scenario == 'over_budget':
        assert result['probe_errors'] == ['gateway_ledger:LedgerScanIncomplete']
        assert marker['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_RETRY_DELAY


@pytest.mark.parametrize('stale', ['job', 'completion', 'cursor', 'reopened'])
def test_stale_ledger_probe_cannot_close_or_reopen_a_newer_wipe(stale):
    row = _due_row(wipe_job_id='job', gateway_ledger_wipe_job_id='job', wipe_completed_at=NOW)
    expected = ('other' if stale == 'job' else 'job', NOW - timedelta(days=8) if stale == 'completion' else NOW)
    if stale == 'cursor':
        row['post_delete_t7_ledger_cursor'] = {
            'job_id': 'job',
            'completed_at': NOW,
            'after': 'b',
            'earliest_expiry': NOW,
        }
    elif stale == 'reopened':
        row['wipe_status'] = 'failed'
    db = StrictFirestore({('account_deletions', UID): row})
    assert not transitions._reopen_wipe_txn(
        db.transaction(),
        db.document(f'account_deletions/{UID}'),
        {'residual': True},
        operation_id='stale',
        expected_ledger_wipe=expected,
    )
    assert (
        recheck_db.record_t7_recheck(
            UID,
            CLEAN,
            firestore_client=db,
            now=NOW,
            expected_ledger_wipe=expected,
        )
        == 'skipped'
    )
    assert (
        recheck_db.record_t7_recheck(
            UID,
            CLEAN,
            firestore_client=db,
            now=NOW,
            expected_ledger_wipe=expected,
            ledger_progress={'after': 'a', 'earliest_expiry': NOW},
        )
        == 'skipped'
    )
    assert not any(txn.updates or txn.sets for txn in db.transactions)
    assert db.rows['account_deletions', UID] == row


def test_an_unreadable_store_is_retried_later_and_ends_as_an_error():
    db = StrictFirestore({('account_deletions', UID): _due_row()})
    failed = CLEAN | {'clean': False, 'probe_errors': ['gcs:x:TimeoutError']}
    for _ in range(recheck_db.RECHECK_MAX_PROBE_ATTEMPTS - 1):
        assert recheck_db.record_t7_recheck(UID, failed, firestore_client=db, now=NOW) == 'pending'
        assert db.rows[('account_deletions', UID)]['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_RETRY_DELAY
    assert recheck_db.record_t7_recheck(UID, failed, firestore_client=db, now=NOW) == 'probe_error'


def test_a_service_that_cannot_see_every_bucket_defers_the_row_without_starving_others(stores, monkeypatch):
    row = _due_row(uid=UID, post_delete_t0_check={'gcs_buckets_checked': ['speech', 'only-elsewhere']})
    db = StrictFirestore({('account_deletions', UID): _due_row(post_delete_t0_check=row['post_delete_t0_check'])})
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: pytest.fail('must not check'))

    assert recheck.run_due_t7_checks(firestore_client=db, now=NOW)['skipped'] == 1
    assert db.rows[('account_deletions', UID)]['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_SKIP_DELAY
    assert db.rows[('account_deletions', UID)]['post_delete_t7_attempts'] == 0


def test_stalled_unconfigured_bucket_row_runs_and_records_unconfigured_probe_error(stores, monkeypatch, caplog):
    completed_at = NOW - timedelta(days=10)
    t0 = {'gcs_buckets_checked': ['speech', 'only-elsewhere']}
    row = _due_row(uid=UID, wipe_completed_at=completed_at, post_delete_t0_check=t0)
    db = StrictFirestore(
        {('account_deletions', UID): _due_row(wipe_completed_at=completed_at, post_delete_t0_check=t0)}
    )
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN)

    with caplog.at_level('ERROR', logger=recheck.logger.name):
        summary = recheck.run_due_t7_checks(firestore_client=db, now=NOW)

    assert summary['pending'] == 1
    stored = db.rows[('account_deletions', UID)]
    assert stored['post_delete_t7_attempts'] == 1
    assert stored['post_delete_t7_check']['probe_errors'] == ['gcs:only-elsewhere:unconfigured']
    assert stored['post_delete_t7_check']['clean'] is False
    assert 'stage=t7_stalled due=1' in caplog.text


def test_t7_checks_stop_when_pass_budget_is_exhausted(monkeypatch):
    rows = [_due_row(uid=f'u{i}') for i in range(3)]
    checked: list[str] = []
    clock = iter([100.0, 100.0, 130.0, 165.0])
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: rows)
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda uid, **_kw: checked.append(uid) or CLEAN)
    monkeypatch.setattr(recheck_db, 'record_t7_recheck', lambda *_a, **_kw: 'clean')

    summary = recheck.run_due_t7_checks(now=NOW, budget_seconds=60.0, monotonic=lambda: next(clock))
    assert checked == ['u0', 'u1']
    assert summary['clean'] == 2


def test_checks_that_stay_due_for_days_raise_the_alarm(monkeypatch, caplog):
    row = _due_row(uid=UID, post_delete_t7_due_at=NOW - timedelta(days=3))
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(recheck_db, 'record_t7_recheck', lambda *_a, **_kw: 'clean')
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN)
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_due_t7_checks(now=NOW)
    assert 'stage=t7_stalled due=1' in caplog.text


def test_recently_completed_deferred_row_is_not_stalled(monkeypatch, caplog):
    row = _due_row(
        uid=UID,
        wipe_completed_at=NOW - timedelta(days=7, hours=2),
        post_delete_t7_due_at=NOW - timedelta(minutes=1),
    )
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(recheck_db, 'record_t7_recheck', lambda *_a, **_kw: 'clean')
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN)
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_due_t7_checks(now=NOW)
    assert 'stage=t7_stalled' not in caplog.text


def test_raising_t7_row_is_deferred_so_it_cannot_starve_newer_rows(monkeypatch, caplog):
    row = _due_row(uid=UID)
    db = StrictFirestore({('account_deletions', UID): _due_row()})
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])

    def boom(*_args, **_kwargs):
        raise RuntimeError('transient failure')

    monkeypatch.setattr(recheck, 'verify_account_deletion', boom)
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_due_t7_checks(firestore_client=db, now=NOW)
    assert 'stage=t7 error_type=RuntimeError' in caplog.text
    assert 'post_delete_t7_pending_residual_since' not in db.rows[('account_deletions', UID)]
    assert db.rows[('account_deletions', UID)]['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_SKIP_DELAY


def test_auth_outage_keeps_first_residual_time_until_a_definitive_result(monkeypatch, caplog):
    ref = ('account_deletions', UID)
    db = StrictFirestore({ref: _due_row()})
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [dict(db.rows[ref], uid=UID)])
    monkeypatch.setattr(
        recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN | {'clean': False, 'residual': True}
    )
    monkeypatch.setattr(recheck, 'reopen_user_deletion_wipe', lambda *_: pytest.fail('unexpected repeat wipe'))

    def unavailable(_uid):
        raise ConnectionError('private error')

    monkeypatch.setattr(recheck, 'sign_in_exists', unavailable)
    for elapsed in (timedelta(), timedelta(hours=24), timedelta(hours=24, minutes=15)):
        caplog.clear()
        now = NOW + elapsed
        with caplog.at_level('INFO', logger=recheck.logger.name):
            summary = recheck.run_due_t7_checks(firestore_client=db, now=now)
        assert summary['pending_with_residual'] == 1
        assert summary['oldest_pending_with_residual_seconds'] == int(elapsed.total_seconds())
        assert summary['clean'] == summary['residual_found'] == 0
        assert db.rows[ref]['post_delete_t7_pending_residual_since'] == NOW
        assert db.rows[ref]['post_delete_t7_due_at'] == now + timedelta(minutes=15)
        assert db.rows[ref]['post_delete_t7_attempts'] == 0
        assert db.rows[ref]['wipe_status'] == 'completed'
        assert ('event=account_deletion_recheck_failed stage=t7_pending_with_residual' in caplog.text) == (
            elapsed > timedelta(hours=24)
        )
        assert 'pending_with_residual=1' in caplog.text
        assert UID not in caplog.text and 'private error' not in caplog.text

    monkeypatch.setattr(recheck, 'sign_in_exists', lambda _uid: True)
    summary = recheck.run_due_t7_checks(firestore_client=db, now=NOW + timedelta(hours=25))
    assert summary['residual_found'] == 1
    assert not summary.get('pending_with_residual')
    assert db.rows[ref]['post_delete_t7_pending_residual_since'] is firestore.DELETE_FIELD


def test_pending_residual_age_survives_an_unreadable_probe_and_a_short_pass(monkeypatch, caplog):
    first = NOW - timedelta(hours=25)
    db = StrictFirestore({('account_deletions', UID): _due_row(post_delete_t7_pending_residual_since=first)})
    rows = [
        _due_row(uid=UID, post_delete_t7_pending_residual_since=first),
        _due_row(uid='second', post_delete_t7_pending_residual_since=NOW),
        _due_row(uid='unverified'),
    ]
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: rows)
    failed = CLEAN | {'clean': False, 'probe_errors': ['store:unreadable']}
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: failed)
    clock = iter([0.0, 0.0, 61.0])
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        summary = recheck.run_due_t7_checks(
            firestore_client=db, now=NOW, budget_seconds=60.0, monotonic=lambda: next(clock)
        )
    assert summary['pending'] == 1
    assert summary['pending_with_residual'] == 2
    assert summary['oldest_pending_with_residual_seconds'] == 90000
    assert 'stage=t7_pending_with_residual pending_with_residual=2 oldest_seconds=90000' in caplog.text
    assert db.rows[('account_deletions', UID)]['post_delete_t7_pending_residual_since'] == first
    assert recheck_db.record_t7_recheck(UID, CLEAN, firestore_client=db, now=NOW) == 'clean'
    assert db.rows[('account_deletions', UID)]['post_delete_t7_pending_residual_since'] is firestore.DELETE_FIELD


def test_saving_a_residual_does_not_advance_a_later_retry_or_taint_a_new_wipe():
    ref = ('account_deletions', UID)
    later = NOW + timedelta(hours=3)
    db = StrictFirestore({ref: _due_row(post_delete_t7_due_at=later)})
    kwargs = dict(retry_at=NOW + timedelta(minutes=15), residual_seen_at=NOW, firestore_client=db)
    assert recheck_db.defer_t7_recheck(UID, **kwargs)
    assert db.rows[ref]['post_delete_t7_due_at'] == later
    assert db.rows[ref]['post_delete_t7_pending_residual_since'] == NOW
    db.rows[ref] = _due_row(wipe_completed_at=NOW + timedelta(minutes=1), post_delete_t7_due_at=later)
    assert not recheck_db.defer_t7_recheck(UID, **kwargs)
    assert 'post_delete_t7_pending_residual_since' not in db.rows[ref]


def test_reopened_deletion_drops_due_date_on_record_or_defer():
    db = StrictFirestore(
        {
            ('account_deletions', 'reopened-record'): _due_row(wipe_status='running'),
            ('account_deletions', 'reopened-defer'): _due_row(wipe_status='failed'),
            ('account_deletions', 'already-later'): _due_row(post_delete_t7_due_at=NOW + timedelta(hours=2)),
        }
    )

    assert recheck_db.record_t7_recheck('reopened-record', CLEAN, firestore_client=db, now=NOW) == 'skipped'
    assert db.rows[('account_deletions', 'reopened-record')]['post_delete_t7_due_at'] is firestore.DELETE_FIELD

    assert (
        recheck_db.defer_t7_recheck('reopened-defer', retry_at=NOW + recheck_db.RECHECK_SKIP_DELAY, firestore_client=db)
        is False
    )
    assert db.rows[('account_deletions', 'reopened-defer')]['post_delete_t7_due_at'] is firestore.DELETE_FIELD

    assert (
        recheck_db.defer_t7_recheck('already-later', retry_at=NOW + recheck_db.RECHECK_SKIP_DELAY, firestore_client=db)
        is False
    )
    assert db.rows[('account_deletions', 'already-later')]['post_delete_t7_due_at'] == NOW + timedelta(hours=2)


def test_one_broken_monitor_is_loud_and_does_not_stop_the_other(monkeypatch, caplog):
    monkeypatch.setattr(recheck, '_last_overdue_scan_at', None)
    monkeypatch.setattr(recheck, '_last_holdback_health_scan_at', None)

    def broken():
        raise RuntimeError('query failed')

    ran = []
    monkeypatch.setattr(recheck, 'report_overdue_deletions', broken)
    monkeypatch.setattr(recheck, '_claim_holdback_health_fleet_slot', lambda _ttl: True)
    monkeypatch.setattr(recheck, 'report_plugin_holdback_store_health', lambda: ran.append('holdback') or True)
    monkeypatch.setattr(recheck, 'run_due_t7_checks', lambda: ran.append('t7'))
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_monitoring_pass()
    assert ran == ['holdback', 't7']
    assert 'stage=monitor_overdue error_type=RuntimeError' in caplog.text
    assert recheck._last_overdue_scan_at is None
    assert recheck._last_holdback_health_scan_at is not None


def test_monitoring_pass_throttles_overdue_scan_to_hourly_and_retries_after_error(monkeypatch):
    monkeypatch.setattr(recheck, '_last_overdue_scan_at', None)
    monkeypatch.setattr(recheck, '_last_holdback_health_scan_at', None)
    calls: list[str] = []
    now_mono = [1000.0]
    fail_once = [True]

    def overdue():
        calls.append('overdue')
        if fail_once[0]:
            fail_once[0] = False
            raise RuntimeError('transient')

    monkeypatch.setattr(recheck, 'report_overdue_deletions', overdue)
    monkeypatch.setattr(recheck, '_claim_holdback_health_fleet_slot', lambda _ttl: True)
    monkeypatch.setattr(recheck, 'report_plugin_holdback_store_health', lambda: calls.append('holdback') or True)
    monkeypatch.setattr(recheck, 'run_due_t7_checks', lambda: calls.append('t7'))

    recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
    assert calls == ['overdue', 'holdback', 't7']

    # Failed overdue scan does not start the 1-hour throttle; next pass retries immediately.
    now_mono[0] = 1300.0
    recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
    assert calls == ['overdue', 'holdback', 't7', 'overdue', 't7']

    # Within an hour of a successful scan, overdue and holdback health are skipped while T+7 still runs.
    now_mono[0] = 2000.0
    recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
    assert calls == ['overdue', 'holdback', 't7', 'overdue', 't7', 't7']

    # After an hour, overdue and holdback health run again.
    now_mono[0] = 4900.0
    recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
    assert calls == ['overdue', 'holdback', 't7', 'overdue', 't7', 't7', 'overdue', 'holdback', 't7']


def test_holdback_health_failure_is_throttled_and_fleet_cooldown_dedupes_handoffs(monkeypatch, caplog):
    monkeypatch.setattr(recheck, '_last_overdue_scan_at', 1000.0)
    monkeypatch.setattr(recheck, '_last_holdback_health_scan_at', None)
    monkeypatch.setattr(recheck, 'report_overdue_deletions', lambda: None)
    monkeypatch.setattr(recheck, 'run_due_t7_checks', lambda: {})

    fleet_claimed = [True]
    checks = 0
    now_mono = [1000.0]

    def failing_health() -> bool:
        nonlocal checks
        checks += 1
        recheck.log_plugin_holdback_unavailable(reason='manifest_missing', source='monitor')
        return False

    monkeypatch.setattr(recheck, '_claim_holdback_health_fleet_slot', lambda _ttl: fleet_claimed[0])
    monkeypatch.setattr(recheck, 'report_plugin_holdback_store_health', failing_health)

    with caplog.at_level('ERROR'):
        # 1) First failing check logs once and starts the 50-minute cooldown (no 5m log flood).
        recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 1

        # 2) Subsequent 5-minute passes within <3000s do NOT repeat the failing check.
        for elapsed in (300.0, 600.0, 1800.0, 2999.0):
            now_mono[0] = 1000.0 + elapsed
            recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 1

        # 3) After >=3000s (<3600s alert window), a continuing outage emits one fresh alert event.
        now_mono[0] = 4001.0
        recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 2

        # 4) Even if a fresh leader starts with _last_holdback_health_scan_at=None, fleet cooldown skips it
        #    WITHOUT locking the new leader out for another 3000s (so once TTL expires 100s later, the
        #    very next 5-minute pass runs the check and keeps the gap <= 3300s < 3600s).
        recheck._last_holdback_health_scan_at = None
        fleet_claimed[0] = False
        now_mono[0] = 6900.0
        recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 2
        assert recheck._last_holdback_health_scan_at is None

        # Next 5-minute pass after Redis TTL expires claims the slot and runs immediately.
        fleet_claimed[0] = True
        now_mono[0] = 7200.0
        recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 3

        # 5) Unexpected exception raised by report_plugin_holdback_store_health is also logged and throttled.
        def raising_health() -> bool:
            nonlocal checks
            checks += 1
            raise RuntimeError('unexpected boom')

        monkeypatch.setattr(recheck, 'report_plugin_holdback_store_health', raising_health)
        now_mono[0] = 10201.0
        recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 4
        now_mono[0] = 10501.0
        recheck.run_monitoring_pass(monotonic=lambda: now_mono[0])
        assert checks == 4

    unavailable_lines = [
        r.getMessage() for r in caplog.records if 'event=account_deletion_plugin_holdback_unavailable' in r.getMessage()
    ]
    assert len(unavailable_lines) == 4
    assert 'reason=store_read_failed source=monitor' in unavailable_lines[-1]


def test_claim_holdback_health_fleet_slot_scopes_key_and_fails_open(monkeypatch):
    from database import redis_connection

    # Offline mode always permits the local check without touching Redis.
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setattr(
        redis_connection,
        'create_bounded_redis_client',
        lambda _t: (_ for _ in ()).throw(AssertionError('offline mode must not call Redis')),
    )
    assert recheck._claim_holdback_health_fleet_slot(3000) is True

    # Stage + project isolation: dev and prod produce distinct Redis keys on shared Redis.
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'based-hardware-dev')
    monkeypatch.delenv('PROVIDER_MODE', raising=False)
    dev_key = recheck._holdback_health_fleet_cooldown_key()

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'based-hardware')
    prod_key = recheck._holdback_health_fleet_cooldown_key()
    assert dev_key != prod_key
    assert dev_key.endswith(':dev:based-hardware-dev')
    assert prod_key.endswith(':prod:based-hardware')

    # Real Redis claim uses 0.25s timeout and SET ... NX EX ttl; second claim returns False.
    seen_timeouts: list[float] = []
    held_keys: dict[str, int] = {}

    class _FakeRedis:
        def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None):
            assert nx is True and value == '1' and ex == 3000
            if key in held_keys:
                return False
            held_keys[key] = ex
            return True

    monkeypatch.setattr(
        redis_connection,
        'create_bounded_redis_client',
        lambda timeout: (seen_timeouts.append(timeout), _FakeRedis())[1],
    )
    assert recheck._claim_holdback_health_fleet_slot(3000) is True
    assert recheck._claim_holdback_health_fleet_slot(3000) is False
    assert seen_timeouts == [0.25, 0.25]
    assert prod_key in held_keys and dev_key not in held_keys

    # Redis errors fail open to True so the local 50-minute cap takes over.
    monkeypatch.setattr(
        redis_connection,
        'create_bounded_redis_client',
        lambda _t: (_ for _ in ()).throw(RuntimeError('redis down')),
    )
    assert recheck._claim_holdback_health_fleet_slot(3000) is True


def test_reconcile_runs_wipe_retries_before_monitoring(monkeypatch):
    from services.users import account_deletion

    order: list[str] = []
    monkeypatch.setattr(
        account_deletion.users_db, 'get_pending_deletion_wipes', lambda **_kw: order.append('wipes') or []
    )
    monkeypatch.setattr(
        account_deletion.account_deletion_recheck, 'run_monitoring_pass', lambda: order.append('monitor')
    )

    assert account_deletion.reconcile_pending_deletion_wipes() == {'requeued': 0, 'skipped': 0}
    assert order == ['wipes', 'monitor']


def test_reconcile_still_runs_monitoring_when_pending_query_fails(monkeypatch):
    from services.users import account_deletion

    order: list[str] = []

    def boom(**_kw):
        order.append('wipes_failed')
        raise RuntimeError('db down')

    monkeypatch.setattr(account_deletion.users_db, 'get_pending_deletion_wipes', boom)
    monkeypatch.setattr(
        account_deletion.account_deletion_recheck, 'run_monitoring_pass', lambda: order.append('monitor')
    )

    assert account_deletion.reconcile_pending_deletion_wipes() == {'requeued': 0, 'skipped': 0, 'error': 1}
    assert order == ['wipes_failed', 'monitor']


def test_monitoring_manifests_match_the_logged_events():
    import re

    for name in (
        'account-deletion-overdue',
        'account-deletion-recheck-failed',
        'account-deletion-plugin-holdback-unavailable',
    ):
        metric = json.loads((MONITORING_DIR / f'{name}.metric.json').read_text())
        alert = json.loads((MONITORING_DIR / f'{name}.alert.json').read_text())
        assert metric['name'] == name.replace('-', '_')
        assert f'textPayload =~ "event={metric["name"]} "' in metric['filter']
        assert f'jsonPayload.message =~ "event={metric["name"]} "' in metric['filter']
        # Any service can own the timer, so neither filter may name one.
        assert 'service_name' not in metric['filter']
        assert alert['combiner'] == 'OR'
        filters = [cond['conditionThreshold']['filter'] for cond in alert['conditions']]
        assert len(filters) == 2
        assert all(f'logging.googleapis.com/user/{metric["name"]}' in f and 'one_of(' not in f for f in filters)
        assert any('resource.type="cloud_run_revision"' in f for f in filters)
        assert any('resource.type="k8s_container"' in f for f in filters)

    overdue_metric = json.loads((MONITORING_DIR / 'account-deletion-overdue.metric.json').read_text())
    kind_extractor = overdue_metric['labelExtractors']['kind']
    pattern = re.search(r'"(kind=[^"]+)"', kind_extractor).group(1)
    assert re.search(pattern, 'event=account_deletion_overdue kind=billing_failed count=1').group(1) == 'billing_failed'

    holdback_metric = json.loads(
        (MONITORING_DIR / 'account-deletion-plugin-holdback-unavailable.metric.json').read_text()
    )
    reason_pattern = re.search(r'"(reason=[^"]+)"', holdback_metric['labelExtractors']['reason']).group(1)
    source_pattern = re.search(r'"(source=[^"]+)"', holdback_metric['labelExtractors']['source']).group(1)
    sample = 'event=account_deletion_plugin_holdback_unavailable reason=marker_missing source=wipe owner_hash=abc123'
    assert re.search(reason_pattern, sample).group(1) == 'marker_missing'
    assert re.search(source_pattern, sample).group(1) == 'wipe'


@pytest.mark.parametrize('signed_up_again', [False, True])
def test_t7_leftovers_hand_the_wipe_back_unless_the_sign_in_exists_again(monkeypatch, signed_up_again):
    reopened = []

    def get_user(uid):
        if not signed_up_again:
            raise recheck.firebase_auth.UserNotFoundError('absent')

    monkeypatch.setattr(recheck.firebase_auth, 'get_user', get_user)
    monkeypatch.setattr(recheck, 'reopen_user_deletion_wipe', lambda uid, _check: reopened.append(uid) or True)
    monkeypatch.setattr(recheck.recheck_db, 'list_due_t7_rechecks', lambda **_kw: [{'uid': UID}])
    monkeypatch.setattr(recheck.recheck_db, 'record_t7_recheck', lambda *_a, **_kw: 'residual_found')
    monkeypatch.setattr(recheck, '_storage_targets', lambda *_a, **_kw: [])
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: {**CLEAN, 'residual': True})
    recheck.run_due_t7_checks(now=NOW)
    assert reopened == ([] if signed_up_again else [UID])


def test_a_wipe_is_handed_back_once_so_a_stuck_leftover_stays_residual(monkeypatch):
    writes = []
    monkeypatch.setattr(transitions, 'write_account_authority', lambda _txn, _ref, patch, **_kw: writes.append(patch))
    row = {
        'wipe_status': 'completed',
        'wipe_intent_at': NOW - timedelta(days=60),
        'wipe_completed_at': NOW - timedelta(days=8),
    }
    doc_ref = SimpleNamespace(get=lambda **_kw: SimpleNamespace(exists=True, to_dict=lambda: dict(row)))
    check = {'residual': True, 'checked_at': NOW}
    reopen = lambda: transitions._reopen_wipe_txn.to_wrap(None, doc_ref, check, operation_id='op')

    assert reopen() is True
    row.update(writes[-1])
    active = lambda after: recheck_db.scan_overdue_deletions(
        now=NOW + after, firestore_client=_Markers({UID: row})
    ).active
    assert (active(timedelta(hours=71)), active(timedelta(hours=73))) == (0, 1)
    row.update(wipe_status='completed')  # the second wipe finished; the leftover is still there
    assert reopen() is False
    assert len(writes) == 1
