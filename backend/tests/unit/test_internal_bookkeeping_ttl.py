"""Data-safety and behavioral unit tests for internal-only bookkeeping TTLs and prod-jobs pruning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from scripts import prune_prod_jobs_postgres as pg_prune  # noqa: E402
from scripts import stamp_internal_bookkeeping_ttl as ttl_stamp  # noqa: E402

USER_DATA_COLLECTIONS = (
    'users',
    'conversations',
    'memories',
    'memory_items',
    'transcript_segments',
    'transcript_parts',
    'audio_files',
    'photos',
    'action_items',
    'messages',
    'recording_sessions',
    'screen_activity',
    'llm_gateway_user_days',
    'llm_gateway_idempotency_claims',
    'llm_gateway_idempotency_results',
)


@pytest.mark.parametrize('collection', USER_DATA_COLLECTIONS)
def test_firestore_ttl_stamper_refuses_every_user_data_collection(collection: str) -> None:
    with pytest.raises(ValueError):
        ttl_stamp.resolve_target(collection)


@pytest.mark.parametrize('collection', ('users/u1/conversations', 'arbitrary_collection', ''))
def test_firestore_ttl_stamper_refuses_subpaths_and_unknown_collections(collection: str) -> None:
    with pytest.raises(ValueError):
        ttl_stamp.resolve_target(collection)


def test_firestore_ttl_stamper_allowlist_is_strictly_internal_bookkeeping() -> None:
    assert set(ttl_stamp.INTERNAL_BOOKKEEPING_TARGETS) == {
        'batch_pipeline_prod_artifacts',
        'batch_pipeline_dev_artifacts',
        'llm_gateway_attempts',
    }
    assert ttl_stamp.INTERNAL_BOOKKEEPING_TARGETS['llm_gateway_attempts'].ttl_field == 'ledger_expires_at'
    assert ttl_stamp.INTERNAL_BOOKKEEPING_TARGETS['batch_pipeline_prod_artifacts'].ttl_field == 'expires_at'


def test_llm_gateway_attempts_eligibility_protects_notes_v2_claims_and_existing_stamps() -> None:
    target = ttl_stamp.resolve_target('llm_gateway_attempts')
    assert ttl_stamp.is_eligible_for_ttl_stamp(target, 'inv1:1', {'attempt_id': 'inv1:1'}) == (True, 'eligible')
    assert ttl_stamp.is_eligible_for_ttl_stamp(
        target, 'inv1:1', {'attempt_id': 'inv1:1', 'ledger_expires_at': datetime.now(timezone.utc)}
    ) == (False, 'already_stamped')
    assert ttl_stamp.is_eligible_for_ttl_stamp(target, 'notes_v2_abc', {'expires_at': 123}) == (
        False,
        'notes_v2_claim',
    )
    assert ttl_stamp.is_eligible_for_ttl_stamp(target, 'custom_claim', {'claim_token': 'tok'}) == (
        False,
        'claim_document',
    )


def test_artifacts_eligibility_only_stamps_already_cleaned_terminal_receipts() -> None:
    target = ttl_stamp.resolve_target('batch_pipeline_prod_artifacts')
    assert ttl_stamp.is_eligible_for_ttl_stamp(target, 'cleaned-1', {'owner_key': 'k', 'kind': 'audio'}) == (
        True,
        'eligible',
    )
    assert ttl_stamp.is_eligible_for_ttl_stamp(
        target, 'active-1', {'owner_key': 'k', 'uri': 'gs://bucket/obj.enc'}
    ) == (False, 'active_object_uri')
    assert ttl_stamp.is_eligible_for_ttl_stamp(
        target, 'pending-1', {'owner_key': 'k', 'cleanup_after': datetime.now(timezone.utc)}
    ) == (False, 'cleanup_pending')
    assert ttl_stamp.is_eligible_for_ttl_stamp(target, 'erasure-1', {'owner_key': 'k', 'erasure_requested': True}) == (
        False,
        'erasure_requested',
    )
    assert ttl_stamp.is_eligible_for_ttl_stamp(
        target, 'held-1', {'owner_key': 'k', 'cleanup_hold': 'incident-window'}
    ) == (False, 'cleanup_held')
    assert ttl_stamp.is_eligible_for_ttl_stamp(target, 'err-1', {'owner_key': 'k', 'cleanup_error': 'mismatch'}) == (
        False,
        'cleanup_error',
    )
    assert ttl_stamp.is_eligible_for_ttl_stamp(
        target, 'stamped-1', {'owner_key': 'k', 'expires_at': datetime.now(timezone.utc)}
    ) == (False, 'already_stamped')


class _FakeSnap:
    def __init__(self, doc_id: str, data: dict):
        self.id = doc_id
        self._data = dict(data)
        self.updates: list[dict] = []
        self.reference = SimpleNamespace(update=self._update)

    def _update(self, patch: dict) -> None:
        self.updates.append(dict(patch))
        self._data.update(patch)

    def to_dict(self) -> dict:
        return dict(self._data)


class _FakeQuery:
    def __init__(self, snaps: list[_FakeSnap]):
        self._snaps = snaps
        self._after: str | None = None
        self._limit: int | None = None

    def order_by(self, field: str):
        assert field == '__name__'
        return self

    def start_after(self, cursor: dict):
        self._after = cursor['__name__'].id
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def stream(self):
        ordered = sorted(self._snaps, key=lambda s: s.id)
        if self._after is not None:
            ordered = [s for s in ordered if s.id > self._after]
        if self._limit is not None:
            ordered = ordered[: self._limit]
        return iter(ordered)


class _FakeDB:
    def __init__(self, docs_by_col: dict[str, list[_FakeSnap]]):
        self._cols = docs_by_col

    def collection(self, name: str):
        snaps = self._cols[name]
        q = _FakeQuery(snaps)
        return SimpleNamespace(
            order_by=q.order_by,
            document=lambda doc_id: SimpleNamespace(id=doc_id),
        )


def test_stamp_collection_dry_run_and_apply_with_confirmation() -> None:
    now = datetime(2026, 12, 19, 16, 0, 0, tzinfo=timezone.utc)
    snaps = [
        _FakeSnap('inv1:1', {'attempt_id': 'inv1:1'}),
        _FakeSnap('inv2:1', {'attempt_id': 'inv2:1', 'ledger_expires_at': now}),
        _FakeSnap('notes_v2_keep', {'expires_at': now}),
    ]
    db = _FakeDB({'llm_gateway_attempts': snaps})

    dry = ttl_stamp.stamp_collection(db, 'llm_gateway_attempts', apply=False, now=now)
    assert dry['mode'] == 'dry_run'
    assert dry['scanned'] == 3
    assert dry['eligible'] == 1
    assert dry['stamped'] == 0
    assert dry['skipped'] == {'already_stamped': 1, 'notes_v2_claim': 1}
    assert snaps[0].updates == []

    with pytest.raises(ValueError, match='STAMP_INTERNAL_BOOKKEEPING_TTL'):
        ttl_stamp.stamp_collection(db, 'llm_gateway_attempts', apply=True, confirmation='WRONG', now=now)

    applied = ttl_stamp.stamp_collection(
        db,
        'llm_gateway_attempts',
        apply=True,
        confirmation=ttl_stamp.CONFIRMATION,
        now=now,
    )
    assert applied['stamped'] == 1
    assert snaps[0].updates == [{'ledger_expires_at': now + timedelta(days=30)}]
    assert 'expires_at' not in snaps[0].to_dict()
    assert snaps[2].updates == []


@pytest.mark.parametrize(
    'table',
    (
        'users',
        'conversations',
        'memories',
        'memory_items',
        'transcript_segments',
        'transcript_parts',
        'audio_files',
        'photos',
        'action_items',
        'messages',
        'recording_sessions',
        'screen_activity',
        'content',
        'queue_tenants',
        'queue_erasure',
        'queue_settings',
        'owner_usage',
    ),
)
def test_postgres_pruner_refuses_every_user_and_authority_table(table: str) -> None:
    with pytest.raises(ValueError):
        pg_prune.validate_targets([table])


def test_postgres_pruner_sql_never_touches_user_tables_or_non_terminal_rows() -> None:
    from config import batch_census
    from database.jobstore import codec

    registered_job_states = {entry.state for entry in batch_census.JOB_ENTRIES}
    assert set(pg_prune.TERMINAL_JOB_STATES).issubset(registered_job_states)
    assert pg_prune.TERMINAL_JOB_STATES == ('committed', 'provider_superseded')

    registered_projection_states = {entry.state for entry in batch_census.PROJECTION_ENTRIES}
    assert set(pg_prune.TERMINAL_RESULT_PROJECTION_STATES).issubset(registered_projection_states)
    assert pg_prune.TERMINAL_RESULT_PROJECTION_STATES == ('completed',)

    for name, spec in pg_prune.PRUNE_SPECS.items():
        sql_blob = f'{spec.count_sql}\n{spec.delete_sql}'
        for forbidden in ('conversations', 'memories', 'transcript', 'audio_files', 'users', 'queue_erasure'):
            assert forbidden not in sql_blob.lower(), f'{name} unexpectedly mentions {forbidden}'

    docs_sql = pg_prune.PRUNE_SPECS['docs_internal_bookkeeping'].delete_sql
    assert "tbl IN ('intakes', 'artifacts')" in docs_sql
    # Verify jobstore codec.dumps tagged datetime shape is matched safely inside CASE.
    encoded = codec.dumps({'expires_at': datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)})
    assert '"$datetime"' in encoded
    assert "jsonb_typeof(doc->'expires_at') = 'object'" in docs_sql
    assert "doc->'expires_at'->>'$datetime'" in docs_sql
    assert 'CASE ' in docs_sql

    assert "state = 'completed' AND outcome IS NOT NULL" in pg_prune.PRUNE_SPECS['queue_jobs'].delete_sql
    assert "state IN ('committed', 'provider_superseded')" in pg_prune.PRUNE_SPECS['jobs'].delete_sql
    assert "projection_state IN ('completed')" in pg_prune.PRUNE_SPECS['results'].delete_sql
    assert 'done_at IS NOT NULL' in pg_prune.PRUNE_SPECS['outbox'].delete_sql


def test_postgres_pruner_separates_jobstore_and_workerd_databases() -> None:
    assert pg_prune.validate_targets(['jobs', 'results'], db='jobstore') == ('jobs', 'results')
    assert pg_prune.validate_targets(['queue_jobs'], db='workerd') == ('queue_jobs',)

    with pytest.raises(ValueError, match='separate databases'):
        pg_prune.validate_targets(['jobs', 'queue_jobs'])

    with pytest.raises(ValueError, match='lives in database'):
        pg_prune.validate_targets(['queue_jobs'], db='jobstore')

    with pytest.raises(ValueError, match='lives in database'):
        pg_prune.validate_targets(['jobs'], db='workerd')


class _FakeCursor:
    def __init__(self, counts: dict[str, int]):
        self.counts = counts
        self.executed: list[tuple[str, tuple]] = []
        self._last_count = 0
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str, params: tuple):
        self.executed.append((sql, params))
        if sql.startswith('SELECT count(*)'):
            for table, n in self.counts.items():
                if f'FROM {table} ' in sql or (table == 'docs' and 'FROM docs ' in sql):
                    self._last_count = n
                    break
        elif sql.startswith('DELETE FROM'):
            self.rowcount = min(self._last_count, params[-1])

    def fetchone(self):
        return (self._last_count,)


class _FakeConn:
    def __init__(self, counts: dict[str, int]):
        self.cur = _FakeCursor(counts)
        self.committed = False

    def cursor(self):
        return self.cur

    def commit(self):
        self.committed = True


def test_postgres_pruner_dry_run_confirmation_and_apply() -> None:
    now = datetime(2026, 12, 19, 16, 0, 0, tzinfo=timezone.utc)
    jobstore_conn = _FakeConn({'jobs': 12, 'results': 8, 'outbox': 4, 'docs': 3})

    dry = pg_prune.prune_prod_jobs(jobstore_conn, db='jobstore', apply=False, now=now)
    assert dry['db'] == 'jobstore'
    assert dry['mode'] == 'dry_run'
    assert dry['retention_days'] == 30
    assert set(dry['tables']) == {'jobs', 'results', 'outbox', 'docs_internal_bookkeeping'}
    assert not jobstore_conn.committed

    with pytest.raises(ValueError, match='PRUNE_PROD_JOBS_POSTGRES'):
        pg_prune.prune_prod_jobs(jobstore_conn, db='jobstore', apply=True, confirmation='NOPE', now=now)

    with pytest.raises(ValueError, match='retention_days'):
        pg_prune.prune_prod_jobs(jobstore_conn, db='jobstore', retention_days=3, now=now)

    applied = pg_prune.prune_prod_jobs(
        jobstore_conn,
        db='jobstore',
        apply=True,
        confirmation=pg_prune.CONFIRMATION,
        batch_size=10,
        now=now,
    )
    assert applied['mode'] == 'apply'
    assert jobstore_conn.committed
    assert applied['tables']['jobs'] == {'eligible': 12, 'deleted': 10}
    assert applied['tables']['results'] == {'eligible': 8, 'deleted': 8}

    workerd_conn = _FakeConn({'queue_jobs': 25})
    w_applied = pg_prune.prune_prod_jobs(
        workerd_conn,
        db='workerd',
        apply=True,
        confirmation=pg_prune.CONFIRMATION,
        batch_size=10,
        now=now,
    )
    assert w_applied['db'] == 'workerd'
    assert w_applied['namespace'] is None
    assert workerd_conn.committed
    assert w_applied['tables'] == {'queue_jobs': {'eligible': 25, 'deleted': 10}}
