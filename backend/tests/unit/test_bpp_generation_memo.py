"""Task scope and physical reads through production transactional/sync callers."""

import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from google.api_core.exceptions import Aborted
import pytest

from config import firestore_read_levers as levers
from database import batch_pipeline_privacy as privacy, batch_pipeline_store as storage
from database.batch_privacy_attempt import batch_privacy_attempt, current_attempt
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils.batch_pipeline import serving, projection_followup
from utils.executors import db_executor, run_blocking

UID = 'wq26-owner'
TOKEN_PATH = ('batch_pipeline_privacy', privacy.privacy_owner_key(UID))
MARKER_PATH = ('account_deletions', UID)
SOURCE_PATH = ('users', UID, 'conversations', 'source')


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')


@pytest.fixture
def reads(monkeypatch):
    reads = []
    original = StrictFirestoreDocument.get

    def get(reference, transaction=None, **kwargs):
        reads.append(reference.path)
        snapshot = original(reference, transaction=transaction, **kwargs)
        # The narrow ordering fixture omits SDK metadata. Model only this read
        # metadata seam here; real revision changes/replay are emulator-tested.
        snapshot.update_time = datetime(2026, 10, 27, tzinfo=timezone.utc) if snapshot.exists else None
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    return reads


def database():
    return StrictFirestore(
        {
            ('users', UID): {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True},
            TOKEN_PATH: {'generation': 7, 'memo_token': 'a' * 32, 'memo_schema': 1},
            SOURCE_PATH: {'id': 'source', 'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True},
        }
    )


def enabled(monkeypatch, on=True):
    # Never edit runtime configuration literals: these are process-local test gates.
    monkeypatch.setattr(privacy, 'lever_enabled', lambda name, uid: on if name == 'bpp_generation_memo' else False)


def check(db, ids=('source',), generation=7, **kwargs):
    return privacy.assert_batch_write_allowed(
        db,
        db.transaction(),
        UID,
        conversation_ids=ids,
        expected_generation=generation,
        **kwargs,
    )


def test_real_store_transactions_100_to_43_and_retry_scope_reset(monkeypatch, reads):
    enabled(monkeypatch)
    db = database()
    store = storage.FirestoreStore('batch_pipeline_dev', firestore_client=db)
    with batch_privacy_attempt() as attempt:
        for _ in range(20):
            assert store.run(lambda view: view.check_privacy(UID, ['source'], 7)) == 7
        assert len(db.transactions) == 20
        assert len(reads) == 43
        assert Counter(reads)[TOKEN_PATH] == 20
        assert Counter(reads)[MARKER_PATH] == 20
        attempt.reset()
        assert store.run(lambda view: view.check_privacy(UID, ['source'], 7)) == 7
        assert len(reads) == 48
    with batch_privacy_attempt():
        assert store.run(lambda view: view.check_privacy(UID, ['source'], 7)) == 7
    assert len(reads) == 53
    assert current_attempt() is None


def test_owner_candidates_ship_on_but_missing_admission_never_enforces(monkeypatch):
    # Ruling 2026-11-14 (SCA-2190): the owner-level memo is default on behind the
    # privacy_decision_cache kill switch. The exact off path below therefore needs
    # bpp_owner_memo set to 0 explicitly; an absent or empty map turns it on.
    for raw in (None, '{}', '{"bpp_generation_memo": 0}'):
        if raw is None:
            monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)
        else:
            monkeypatch.setenv('FIRESTORE_READ_LEVERS', raw)
        assert levers.lever_percent('bpp_owner_memo') == 100
        assert levers.lever_enabled('bpp_owner_memo', UID)
        assert levers.lever_percent('bpp_owner_memo_enforce') == 0


@pytest.mark.parametrize('raw', ['{"bpp_owner_memo": 0}', '{"bpp_generation_memo": 0, "bpp_owner_memo": 0}'])
def test_exact_off_path_reads_and_rows_byte_identical(monkeypatch, reads, raw):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', raw)
    assert 'bpp_generation_memo' in levers.KNOWN_LEVERS
    assert levers.lever_percent('bpp_generation_memo') == 0
    db = database()
    before = json.dumps(list(db.rows.items()), sort_keys=True)
    with batch_privacy_attempt():
        for _ in range(20):
            check(db)
    expected = [
        ('account_deletions', UID),
        ('users', UID),
        TOKEN_PATH,
        ('users', UID, 'deleted_conversations', 'source'),
        SOURCE_PATH,
    ]
    assert reads == expected * 20
    assert json.dumps(list(db.rows.items()), sort_keys=True) == before


@pytest.mark.parametrize(
    'row',
    [
        None,
        {},
        {'memo_token': 'bad', 'memo_schema': 1},
        {'memo_token': 'a' * 32, 'memo_schema': True},
        {'memo_token': 'a' * 32, 'memo_schema': 2},
        {'memo_token': 'a' * 32, 'memo_schema': 1, 'memo_blocked': True},
    ],
)
def test_missing_malformed_or_blocked_token_stays_live(monkeypatch, reads, row):
    enabled(monkeypatch)
    db = database()
    if row is None:
        db.rows.pop(TOKEN_PATH)
    else:
        db.rows[TOKEN_PATH] = {'generation': 7, **row}
    with batch_privacy_attempt():
        for _ in range(3):
            check(db, generation=None)
    assert len(reads) == 15


def test_changed_token_new_source_redirect_owner_and_plane(monkeypatch, reads):
    enabled(monkeypatch)
    db = database()
    with batch_privacy_attempt():
        check(db)
        db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
        db.rows[SOURCE_PATH] = {'deleted': True, 'sync_merged_into': 'target'}
        db.rows[('users', UID, 'conversations', 'target')] = {'id': 'target'}
        check(db)
        assert len(reads) == 12
        check(db)
        assert len(reads) == 14
        db.rows[('users', UID, 'deleted_conversations', 'new')] = {}
        with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
            check(db, ids=('source', 'new'))
        other = database()
        other.rows[('users', UID)]['data_protection_level'] = 'e2ee'
        with pytest.raises(privacy.BatchPrivacyBlocked, match='data_protection_changed'):
            check(other)
        db.rows[('users', 'other')] = {'data_protection_level': 'e2ee'}
        with pytest.raises(privacy.BatchPrivacyBlocked, match='data_protection_changed'):
            privacy.assert_batch_write_allowed(db, db.transaction(), 'other')


def test_snapshots_exports_stay_live_and_do_not_populate_decisions(monkeypatch, reads):
    enabled(monkeypatch)
    db = database()
    with batch_privacy_attempt():
        for i in range(3):
            db.rows[SOURCE_PATH]['title'] = f'fresh-{i}'
            output = {}
            check(db, snapshots=output)
            assert output['conversations']['source']['title'] == f'fresh-{i}'
        assert len(reads) == 15
        check(db)
        assert len(reads) == 20


@pytest.mark.parametrize('failure', [TOKEN_PATH, SOURCE_PATH])
def test_failed_reads_never_publish_partial_decisions(monkeypatch, reads, failure):
    enabled(monkeypatch)
    db = database()
    original = StrictFirestoreDocument.get
    failed = False

    def get(reference, **kwargs):
        nonlocal failed
        if reference.path == failure and not failed:
            failed = True
            raise RuntimeError('synthetic unavailable')
        return original(reference, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    with batch_privacy_attempt():
        if failure == TOKEN_PATH:
            # An unavailable certificate cannot authorize reuse. A successful
            # full authority read may still ALLOW, without memoizing the result.
            assert check(db) == 7
            assert len(reads) == 5
        else:
            with pytest.raises(RuntimeError, match='unavailable'):
                check(db)
        reads.clear()
        check(db)
        assert len(reads) == 5
        db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
        db.rows[('account_deletions', UID)] = {}
        with pytest.raises(privacy.BatchPrivacyBlocked, match='account_deleted'):
            check(db)


def test_real_sdk_transaction_retry_revalidates_token_and_denies(monkeypatch, reads):
    enabled(monkeypatch)
    # This test isolates the SDK callback retry. Current main normally gives
    # retries to a separate fresh-transaction budget, covered below.
    monkeypatch.setattr(storage, 'contention_retry_enabled', lambda: False)
    db = database()
    store = storage.FirestoreStore('batch_pipeline_dev', firestore_client=db)
    transaction = db.transaction()
    transaction._max_attempts = 2
    monkeypatch.setattr(db, 'transaction', lambda: transaction)
    commits = []

    def commit():
        commits.append(True)
        db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
        db.rows[('users', UID, 'deleted_conversations', 'source')] = {}
        raise Aborted('synthetic concurrent deletion')

    monkeypatch.setattr(transaction, '_commit', commit)
    with batch_privacy_attempt():
        with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
            store.run(lambda view: view.check_privacy(UID, ['source'], 7))
    assert len(commits) == 1
    assert Counter(reads)[TOKEN_PATH] == 2


def test_outer_contention_retry_uses_fresh_transaction_and_revalidates_token(monkeypatch, reads):
    from functools import partial

    enabled(monkeypatch)
    db = database()
    store = storage.FirestoreStore('batch_pipeline_dev', firestore_client=db)
    original_transaction = db.transaction
    commits = []

    def transaction(*, max_attempts=None):
        tx = original_transaction(max_attempts=max_attempts)

        def commit():
            commits.append(tx)
            db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
            db.rows[('users', UID, 'deleted_conversations', 'source')] = {}
            raise Aborted('synthetic concurrent deletion')

        monkeypatch.setattr(tx, '_commit', commit)
        return tx

    monkeypatch.setattr(db, 'transaction', transaction)
    monkeypatch.setattr(storage, 'contention_retry_enabled', lambda: True)
    monkeypatch.setattr(
        storage,
        'run_with_transaction_contention_retry',
        partial(storage.run_with_transaction_contention_retry, sleep=lambda delay: None, random_value=lambda: 0.0),
    )
    with batch_privacy_attempt():
        with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
            store.run(lambda view: view.check_privacy(UID, ['source'], 7))
    assert len(commits) == 1
    assert len(db.transactions) == 2 and db.transactions[0] is not db.transactions[1]
    assert Counter(reads)[TOKEN_PATH] == 2


def test_expected_generation_is_always_compared_and_no_cross_request_cache(monkeypatch, reads):
    enabled(monkeypatch)
    db = database()
    with batch_privacy_attempt():
        check(db)
        with pytest.raises(privacy.BatchPrivacyBlocked, match='privacy_generation_changed'):
            check(db, generation=8)
    # A new request is cold even if the token is unchanged.
    reads.clear()
    with batch_privacy_attempt():
        check(db)
    assert len(reads) == 5
    reads.clear()
    for _ in range(3):
        check(db)  # No explicitly owned scope => no memo.
    assert len(reads) == 15


@pytest.mark.asyncio
async def test_attempt_decorator_propagates_to_real_executor_and_retry_starts_cold(monkeypatch, reads):
    from database.batch_privacy_attempt import with_batch_privacy_attempt
    from utils.executors import db_executor, run_blocking

    enabled(monkeypatch)
    db = database()
    scopes = []

    @with_batch_privacy_attempt
    async def job(fail=False):
        scopes.append(current_attempt())
        for _ in range(2):
            await run_blocking(db_executor, check, db)
        if fail:
            raise RuntimeError('retry job')

    with pytest.raises(RuntimeError, match='retry job'):
        await job(fail=True)
    assert current_attempt() is None
    assert len(reads) == 7
    await job()
    assert len(reads) == 14 and scopes[0] is not scopes[1]
    # A captured executor context cannot keep using an ended attempt.
    assert scopes[0].get((db, UID, frozenset(['source'])), 'a' * 32) is None


def test_cross_request_mutation_is_denied_and_token_read_failure_discards_warm_entry(monkeypatch, reads):
    enabled(monkeypatch)
    db = database()
    with batch_privacy_attempt():
        check(db)
    db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
    db.rows[SOURCE_PATH]['deleted'] = True
    with batch_privacy_attempt():
        with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
            check(db)
    db.rows[SOURCE_PATH].pop('deleted')
    original = StrictFirestoreDocument.get
    with batch_privacy_attempt():
        check(db)

        def fail(reference, **kwargs):
            if reference.path == TOKEN_PATH:
                raise RuntimeError('token unavailable')
            return original(reference, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(StrictFirestoreDocument, 'get', fail)
            with pytest.raises(RuntimeError, match='token unavailable'):
                check(db)
        reads.clear()
        check(db)
        assert len(reads) == 5


@pytest.mark.parametrize('revision', [None, 'bad', datetime(2026, 10, 27)])
def test_missing_or_malformed_server_revision_never_reuses_token(monkeypatch, reads, revision):
    enabled(monkeypatch)
    db = database()
    original = StrictFirestoreDocument.get

    def get(reference, **kwargs):
        snapshot = original(reference, **kwargs)
        if reference.path == TOKEN_PATH:
            snapshot.update_time = revision
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    with batch_privacy_attempt():
        check(db)
        check(db)
    assert len(reads) == 10


@pytest.mark.parametrize('on', [False, True])
def test_native_subscription_export_uses_exactly_the_existing_protection_reads(monkeypatch, reads, on):
    from utils.batch_pipeline import retention

    enabled(monkeypatch, on)
    monkeypatch.setattr(retention, 'lever_enabled', lambda *a: on)
    item = SimpleNamespace(owner_id=UID, conversation_id='source', privacy_generation=7)
    sequences = []
    for export in (False, True):
        db = database()
        store = SimpleNamespace(client=db)
        reads.clear()
        with batch_privacy_attempt():
            for plan in ('plus', 'basic'):
                db.rows['users', UID]['subscription'] = {'plan': plan}
                subscription = {} if export else None
                retention.batch_artifact_authorize(store, item, subscription_out=subscription)
                if export:
                    assert subscription == {'plan': plan}
        sequences.append(list(reads))
    assert sequences[0] == sequences[1]
    # A cold decision-only memo also reads the owner in the privacy walk before the protection read.
    assert sequences[1].count(('users', UID)) == (3 if on else 2)


@pytest.mark.parametrize('export_snapshots', [False, True])
def test_actual_artifact_authorize_path_read_counts_and_exact_off_order(monkeypatch, reads, export_snapshots):
    from types import SimpleNamespace
    from database import privacy_check_metrics as metrics
    from utils.batch_pipeline import retention

    item = SimpleNamespace(owner_id=UID, conversation_id='source', privacy_generation=7)
    counts, results = [], []
    for on in (False, True):
        enabled(monkeypatch, on)
        monkeypatch.setattr(retention, 'lever_enabled', lambda *a: on)
        db = database()
        store = SimpleNamespace(client=db)
        reads.clear()
        reads_before = sum(
            metrics.READS.labels('batch', 'live', result, 'unattributed')._value.get() for result in ('hit', 'miss')
        )
        with batch_privacy_attempt():
            outputs = []
            for i in range(20):
                db.rows[SOURCE_PATH]['title'] = f'live-{i}'
                snapshots = {} if export_snapshots else None
                outputs.append(retention.batch_artifact_authorize(store, item, snapshots=snapshots))
                if snapshots is not None:
                    assert snapshots['conversations']['source']['title'] == f'live-{i}'
        counts.append(len(reads))
        reads_after = sum(
            metrics.READS.labels('batch', 'live', result, 'unattributed')._value.get() for result in ('hit', 'miss')
        )
        assert reads_after - reads_before == len(reads)
        results.append(outputs)
        if not on:
            assert (
                reads
                == [
                    ('account_deletions', UID),
                    ('users', UID),
                    TOKEN_PATH,
                    ('users', UID, 'deleted_conversations', 'source'),
                    SOURCE_PATH,
                ]
                * 20
            )
    assert results[0] == results[1]
    # The artifact check reads the protection level separately on memo hits.
    assert counts == ([100, 100] if export_snapshots else [100, 63])


@pytest.mark.parametrize('export_snapshots', [False, True])
def test_artifact_authorizer_shadows_every_caller_without_enforcement_but_exports_stay_live(
    monkeypatch, reads, export_snapshots
):
    from types import SimpleNamespace
    from database import privacy_check_metrics as metrics
    from utils.batch_pipeline import retention

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"privacy_checks_shadow":100}')
    assert not levers.lever_enabled('bpp_generation_memo', UID)
    db = database()
    store = SimpleNamespace(client=db)
    item = SimpleNamespace(owner_id=UID, conversation_id='source', privacy_generation=7)
    before = metrics.SHADOW_CHECKS.labels('batch', 'match')._value.get()
    outputs = []
    with batch_privacy_attempt():
        for i in range(2):
            db.rows[SOURCE_PATH]['title'] = f'fresh-shadow-{i}'
            snapshots = {} if export_snapshots else None
            outputs.append(retention.batch_artifact_authorize(store, item, snapshots=snapshots))
            if snapshots is not None:
                # The live decision still exports its rows; the shadow
                # candidate never publishes into this dict.
                assert snapshots['conversations']['source']['title'] == f'fresh-shadow-{i}'
    assert outputs[0] == outputs[1] and outputs[0].generation == 7
    # The sampled cohort compares an owner-memo candidate on the export path too.
    assert metrics.SHADOW_CHECKS.labels('batch', 'match')._value.get() == before + 2


@pytest.mark.parametrize('on', [False, True])
def test_absent_cloud_sync_consent_matches_main_default_and_explicit_opt_out_denies(monkeypatch, reads, on):
    enabled(monkeypatch, on)
    db = database()
    db.rows[('users', UID)].pop('private_cloud_sync_enabled')
    with batch_privacy_attempt():
        assert check(db) == 7
        assert check(db) == 7
        assert len(reads) == (7 if on else 10)
        # Model the atomic consent write + token rotation; emulator coverage
        # below verifies the actual SDK writer rather than this fixture seam.
        db.rows[('users', UID)]['private_cloud_sync_enabled'] = False
        db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
        with pytest.raises(privacy.BatchPrivacyBlocked, match='recording_privacy_changed'):
            check(db)


@pytest.mark.parametrize('outer_retry', [False, True])
def test_real_store_transaction_retries_revalidate_token_and_deny(monkeypatch, reads, outer_retry):
    enabled(monkeypatch)
    db = database()
    store = storage.FirestoreStore('batch_pipeline_dev', firestore_client=db)
    monkeypatch.setattr(storage, 'contention_retry_enabled', lambda: outer_retry)
    original_transaction = db.transaction
    commits = []

    def commit():
        commits.append(True)
        db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
        db.rows[('users', UID, 'deleted_conversations', 'source')] = {}
        raise Aborted('synthetic concurrent deletion')

    def transaction(max_attempts=None):
        tx = original_transaction(max_attempts=2 if max_attempts is None else max_attempts)
        monkeypatch.setattr(tx, '_commit', commit)
        return tx

    monkeypatch.setattr(db, 'transaction', transaction)
    with batch_privacy_attempt():
        with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
            store.run(lambda view: view.check_privacy(UID, ['source'], 7))
    assert len(commits) == 1
    assert len(db.transactions) == (2 if outer_retry else 1)
    assert Counter(reads)[TOKEN_PATH] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('entrypoint', ['reconcile', 'record_drain', 'followup'])
@pytest.mark.parametrize('mutation', [None, 'deletion', 'privacy_flip'])
async def test_serving_attempt_second_commit_reads_token_and_marker_and_mutations_block(
    monkeypatch, reads, entrypoint, mutation
):
    enabled(monkeypatch)
    db = database()
    store = storage.FirestoreStore('batch_pipeline_dev', firestore_client=db)
    attempts, failures, token_transactions = [], [], []
    finished = asyncio.Event()
    original_get = StrictFirestoreDocument.get

    def get(reference, transaction=None, **kwargs):
        if reference.path == TOKEN_PATH:
            assert transaction is not None
            token_transactions.append(transaction)
        return original_get(reference, transaction=transaction, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)

    def commit_pair():
        try:
            attempt = current_attempt()
            assert attempt is not None and attempt not in attempts
            attempts.append(attempt)
            job = {'owner_id': UID, 'conversation_id': 'source', 'privacy_generation': 7}
            reads.clear()
            store.run(lambda tx: tx.put('jobs', 'first', job))
            assert len(reads) == 5  # Full walk on the first commit of each tick.
            if mutation:
                db.rows[TOKEN_PATH]['memo_token'] = 'b' * 32
                if mutation == 'deletion':
                    db.rows[('users', UID, 'deleted_conversations', 'source')] = {}
                else:
                    db.rows[('users', UID)]['private_cloud_sync_enabled'] = False
            reads.clear()
            if mutation:
                reason = 'conversation_deleted' if mutation == 'deletion' else 'recording_privacy_changed'
                with pytest.raises(privacy.BatchPrivacyBlocked, match=reason):
                    store.run(lambda tx: tx.put('jobs', 'second', job))
                assert ('batch_pipeline_dev_jobs', 'second') not in db.rows
                assert reads[0] == TOKEN_PATH
            else:
                store.run(lambda tx: tx.put('jobs', 'second', job))
                assert reads == [TOKEN_PATH, MARKER_PATH]
                assert db.rows[('batch_pipeline_dev_jobs', 'second')] == job
        except BaseException as error:
            failures.append(error)
        finally:
            # Reset authority so a second tick must start with a cold walk.
            db.rows[TOKEN_PATH]['memo_token'] = 'a' * 32
            db.rows[('users', UID)].pop('private_cloud_sync_enabled', None)
            db.rows.pop(('users', UID, 'deleted_conversations', 'source'), None)
            db.rows.pop(('batch_pipeline_dev_jobs', 'second'), None)

    if entrypoint == 'reconcile':
        service = serving.Serving(store)
        monkeypatch.setattr(service, 'reconcile', lambda **kwargs: commit_pair())
        await service.reconcile_async()
        await service.reconcile_async()
    elif entrypoint == 'followup':
        followups = projection_followup.ProjectionFollowups(Mock())

        async def followup(segment):
            await run_blocking(db_executor, commit_pair)

        monkeypatch.setattr(followups, '_run', followup)
        await followups.run('source')
        await followups.run('source')
    else:
        from utils.batch_pipeline import upload_coalescing

        monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', 'off')
        service = SimpleNamespace(
            store=store,
            reconcile_async=AsyncMock(),
            sweep_held_dead_letters=Mock(),
        )
        monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)

        async def no_upload_drain(_store):
            # The runtime's own coalescing loop reads its quota document on this
            # shared client; keep the read window to this tick's privacy reads.
            return None

        monkeypatch.setattr(upload_coalescing, 'drain', no_upload_drain)

        async def drain(*args, **kwargs):
            await run_blocking(db_executor, commit_pair)
            if len(attempts) == 2 or failures:
                finished.set()
                return False
            return True  # Repeat immediately; the next tick must start cold.

        monkeypatch.setattr(serving, 'drain_recordings', drain)
        runtime = serving.start_serving_from_env()
        try:
            await asyncio.wait_for(finished.wait(), timeout=5)
        finally:
            await serving.stop_serving(runtime)
    if failures:
        raise failures[0]
    assert len(attempts) == 2
    assert len(token_transactions) == 4
    assert len({id(tx) for tx in token_transactions}) == 4
    assert current_attempt() is None
    assert all(attempt._closed for attempt in attempts)


@pytest.mark.parametrize('value', [False, None, 0])
def test_disabled_marker_rechecks_live_account_after_a_cached_decision(monkeypatch, reads, value):
    enabled(monkeypatch)
    db = database()
    db.rows[('users', UID)]['private_cloud_sync_enabled'] = value
    with batch_privacy_attempt():
        assert check(db, ids=()) == 7
        with pytest.raises(privacy.BatchPrivacyBlocked, match='recording_privacy_changed') as caught:
            check(db)
        assert caught.value.account_sync_disabled is (value is False)


@pytest.mark.parametrize(
    'user, authority, passing',
    [
        ({'migration_status': {'status': 'in_progress'}}, {}, True),
        ({}, {'purging': True}, True),
        ({'migration_status': {'status': 'in_progress'}, 'data_protection_level': 'e2ee'}, {}, False),
        ({}, {'purging': True, 'blocked': True}, False),
        ({}, {'purging': True, 'go_deleting': True}, False),
        ({}, {'generation': 8}, False),
    ],
)
def test_upload_waits_out_a_protection_change_but_not_a_refusal(user, authority, passing):
    """A phone never sends a file again after the 409, so a state that ends by itself answers 503."""
    from utils.batch_pipeline import live_upload
    from utils.sync.admission_responses import privacy_blocked_response

    db = database()
    db.rows[('users', UID)].update(user)
    db.rows[TOKEN_PATH].update(authority)
    with pytest.raises(privacy.BatchPrivacyBlocked) as refused:
        check(db)
    answers = [privacy_blocked_response(refused.value), live_upload._privacy_blocked(refused.value)]
    assert [answer.status_code for answer in answers] == ([503, 503] if passing else [409, 409])
    if passing:
        assert all('retry-after' in answer.headers for answer in answers)
