"""Unit tests for the overdue-deletion alarm and the T+0 / T+7 post-deletion checks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

from google.cloud import firestore
import pytest

from database import account_deletion_recheck as recheck_db
from database.pinecone_partition_state import PartitionKey
from services.users import account_deletion_recheck as recheck
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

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
    'probe_errors': [],
}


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
                # A requeue refreshes wipe_queued_at; the age still runs from the first request.
                'requeued': {
                    'wipe_status': 'failed',
                    'wipe_queued_at': NOW - timedelta(days=1),
                    'created_at': NOW - timedelta(days=31),
                },
                'at-the-limit': {'wipe_status': 'running', 'wipe_intent_at': NOW - timedelta(days=20)},
                'in-grace': {'wipe_status': 'pending_deletion', 'wipe_intent_at': NOW - timedelta(days=5)},
                'naive-date': {'wipe_status': 'pending', 'wipe_intent_at': datetime(2025, 1, 1)},
                'finished': {'wipe_status': 'completed', 'wipe_intent_at': NOW - timedelta(days=90)},
            }
        ),
    )

    assert (found.active, found.blocked, found.undated) == (1, 1, 1)
    assert found.oldest_age_days == {'active': 31, 'blocked': 25}


def test_overdue_alarm_names_each_kind_and_no_account(monkeypatch, caplog):
    monkeypatch.setattr(
        recheck.recheck_db,
        'scan_overdue_deletions',
        lambda **_kw: recheck_db.OverdueDeletions(active=2, blocked=1, oldest_age_days={'active': 31, 'blocked': 25}),
    )
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.report_overdue_deletions()

    assert [record.getMessage() for record in caplog.records] == [
        'event=account_deletion_overdue kind=active count=2 oldest_age_days=31',
        'event=account_deletion_overdue kind=blocked count=1 oldest_age_days=25',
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

    def list_blobs(self, *, prefix: str, versions: bool, max_results: int | None):
        assert versions is True
        if self._name in self._broken:
            raise PermissionError('denied')
        return [SimpleNamespace(name=name) for name in self._objects if name.startswith(prefix)][:max_results]


@pytest.fixture
def stores(monkeypatch):
    """Configured, empty stores; a test fills ``objects`` / ``vectors`` or breaks a bucket."""
    state = SimpleNamespace(objects={}, vectors=set(), broken=set(), queries=0, transient=set())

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
    return state


def test_empty_stores_are_clean_and_every_checked_bucket_is_recorded(stores):
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree(), now=NOW)

    assert result['clean'] is True and result['residual'] is False
    assert result['gcs_buckets_checked'] == [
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


def test_batch_staging_is_expected_empty_only_a_week_later(stores):
    key = recheck.privacy_owner_key(UID)
    stores.objects['batch'] = [f'batch-pipeline/batch_pipeline_prod/owners/{key}/audio/a']
    db = _UserTree()

    assert recheck.verify_account_deletion(UID, firestore_client=db)['clean'] is True
    week_later = recheck.verify_account_deletion(UID, include_expiring=True, firestore_client=db)
    assert week_later['gcs_nonempty_buckets'] == ['batch']


def test_an_unreadable_bucket_is_reported_without_hiding_the_others(stores):
    stores.broken.add('recordings')
    stores.objects['speech'] = [f'{UID}/speech_profile.wav']
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())

    assert result['gcs_nonempty_buckets'] == ['speech']
    assert result['probe_errors'] == ['gcs:recordings:PermissionError']


def test_vectors_are_checked_in_the_shared_and_the_partitioned_copy(stores):
    partition = PartitionKey('index', 'ns1', UID).partition_namespace
    stores.vectors = {'ns1', partition}
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['vector_nonempty_namespaces'] == sorted(['ns1', partition])


def test_a_vector_still_visible_right_after_its_delete_is_not_a_leftover(stores):
    stores.transient = {'ns1'}
    assert recheck.verify_account_deletion(UID, firestore_client=_UserTree())['clean'] is True


def test_a_missing_vector_index_is_an_error_not_a_clean_result(stores, monkeypatch):
    monkeypatch.setattr(recheck.vector_db, 'index', None)
    result = recheck.verify_account_deletion(UID, firestore_client=_UserTree())
    assert result['clean'] is False and result['probe_errors'] == ['vectors:RuntimeError']


def test_t0_records_the_result_and_arms_the_t7_check(monkeypatch, caplog):
    db = StrictFirestore({('account_deletions', UID): {'wipe_status': 'completed'}})
    monkeypatch.setattr(
        recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN | {'clean': False, 'residual': True}
    )
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_t0_check(UID, firestore_client=db, now=NOW)

    row = db.rows[('account_deletions', UID)]
    assert row['post_delete_t7_status'] == 'pending'
    assert row['post_delete_t7_due_at'] == NOW + timedelta(days=7)
    assert 'event=account_deletion_recheck_failed stage=t0' in caplog.text
    assert UID not in caplog.text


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

    assert recheck.run_due_t7_checks(firestore_client=db, now=NOW)[status] == 1
    row = db.rows[('account_deletions', UID)]
    assert row['post_delete_t7_status'] == status
    assert row['post_delete_t7_due_at'] is firestore.DELETE_FIELD


def test_an_unreadable_store_is_retried_later_and_ends_as_an_error():
    db = StrictFirestore({('account_deletions', UID): _due_row()})
    failed = CLEAN | {'clean': False, 'probe_errors': ['gcs:x:TimeoutError']}
    for _ in range(recheck_db.RECHECK_MAX_PROBE_ATTEMPTS - 1):
        assert recheck_db.record_t7_recheck(UID, failed, firestore_client=db, now=NOW) == 'pending'
        assert db.rows[('account_deletions', UID)]['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_RETRY_DELAY
    assert recheck_db.record_t7_recheck(UID, failed, firestore_client=db, now=NOW) == 'probe_error'


def test_a_service_that_cannot_see_every_bucket_leaves_the_check_to_another(stores, monkeypatch):
    row = _due_row(uid=UID, post_delete_t0_check={'gcs_buckets_checked': ['speech', 'only-elsewhere']})
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: pytest.fail('must not check'))

    assert recheck.run_due_t7_checks(firestore_client=StrictFirestore(), now=NOW)['skipped'] == 1


def test_checks_that_stay_due_for_days_raise_the_alarm(monkeypatch, caplog):
    row = _due_row(uid=UID, post_delete_t7_due_at=NOW - timedelta(days=3))
    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', lambda **_kw: [row])
    monkeypatch.setattr(recheck_db, 'record_t7_recheck', lambda *_a, **_kw: 'clean')
    monkeypatch.setattr(recheck, 'verify_account_deletion', lambda *_a, **_kw: CLEAN)
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_due_t7_checks(now=NOW)
    assert 'stage=t7_stalled due=1' in caplog.text


def test_one_broken_monitor_is_loud_and_does_not_stop_the_other(monkeypatch, caplog):
    def broken():
        raise RuntimeError('query failed')

    ran = []
    monkeypatch.setattr(recheck, 'report_overdue_deletions', broken)
    monkeypatch.setattr(recheck, 'run_due_t7_checks', lambda: ran.append('t7'))
    with caplog.at_level('ERROR', logger=recheck.logger.name):
        recheck.run_monitoring_pass()
    assert ran == ['t7']
    assert 'stage=monitor_overdue error_type=RuntimeError' in caplog.text


def test_monitoring_manifests_match_the_logged_events():
    for name in ('account-deletion-overdue', 'account-deletion-recheck-failed'):
        metric = json.loads((MONITORING_DIR / f'{name}.metric.json').read_text())
        alert = json.loads((MONITORING_DIR / f'{name}.alert.json').read_text())
        assert metric['name'] == name.replace('-', '_')
        assert f'event={metric["name"]} ' in metric['filter']
        # Any service can own the timer, so neither filter may name one.
        assert 'service_name' not in metric['filter']
        condition = alert['conditions'][0]['conditionThreshold']['filter']
        assert f'logging.googleapis.com/user/{metric["name"]}' in condition
