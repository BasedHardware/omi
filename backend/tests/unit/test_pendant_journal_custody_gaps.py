"""Journal erasure under the legal-hold gate, and journal generations in every settling fence (#27974)."""

import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import PreconditionFailed

from database import legal_holds
from database import pendant_journal_erasure as erasure
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key

UID = 'synthetic-owner'
OWNER = privacy_owner_key(UID)
NAME = hashlib.sha256(b'attempt').hexdigest()
BUCKET = SimpleNamespace(name='archive-bucket')
ARCHIVE = f'pendant-journal:archive:archive-bucket:{OWNER}:{NAME}'
GATE = f'{legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION}/{UID}'


class _GateDoc:
    def __init__(self, client, path):
        self.client, self.path = client, path

    def get(self, transaction=None):
        payload = self.client.docs.get(self.path)
        return SimpleNamespace(exists=payload is not None, to_dict=lambda: dict(payload or {}))


class _GateClient:
    """Just the gate documents; transactions apply their writes inline."""

    def __init__(self):
        self.docs = {}

    def document(self, path):
        return _GateDoc(self, path)

    def transaction(self):
        return SimpleNamespace(set=lambda ref, payload: self.docs.__setitem__(ref.path, dict(payload)))


@pytest.fixture
def gates(monkeypatch):
    """The real gate transactions (mark, claim, settle) over one in-memory client."""
    for name in (
        '_mark_remote_erasure_transaction',
        '_claim_remote_erasure_transaction',
        '_settle_claimed_remote_erasure_transaction',
    ):
        monkeypatch.setattr(legal_holds, name, getattr(legal_holds, name).to_wrap)
    client = _GateClient()
    client.qualified = []
    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket, **k: client.qualified.append(bucket.name))
    return client


def _seed(client, *, kind='pendant_original_erasure', token='t1', target=ARCHIVE, unit='u1', age=200, **extra):
    now = datetime.now(timezone.utc)
    client.docs[GATE] = {
        'schema_version': legal_holds.LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
        'uid': UID,
        'kind': kind,
        'token': token,
        'state': 'running',
        'started_at': now - timedelta(seconds=age),
        'finished_at': None,
        'remote_inflight': True,
        'remote_inflight_at': now - timedelta(seconds=age),
        'remote_target': target,
        'remote_unit': unit,
        **extra,
    }
    return client.docs[GATE]


def _pages(monkeypatch, *results, side_effect=None):
    """erase_versions returning (or raising) each result in turn; records its bounds."""
    seen, queue = [], list(results)

    def erase(storage, locator, *, limit, timeout, deadline):
        seen.append((storage.name, locator.path, limit, timeout))
        if side_effect is not None:
            side_effect()
        result = queue.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(erasure, 'erase_versions', erase)
    return seen


def _settle(client, bucket=BUCKET):
    return erasure.settle_stuck_erasure(UID, client=client, bucket=bucket, stage='dev')


def _held(gate):
    return gate['state'] == 'running' and gate['remote_inflight'] is True and not gate.get('remote_recovery_claim')


def test_stuck_unit_is_claimed_replayed_to_final_proof_and_settled(monkeypatch, gates):
    _seed(gates)
    pages = _pages(monkeypatch, False, False, True)
    assert _settle(gates) is True
    assert pages == [('archive-bucket', f'pendant-journal-v1/{OWNER}/{NAME}', 4, 5)] * 3
    assert gates.qualified == ['archive-bucket']
    gate = gates.docs[GATE]
    assert gate['state'] == 'failed' and gate['remote_inflight'] is False
    assert gate['remote_unit'] is None and gate['remote_recovery_claim'] is None


def test_a_unit_younger_than_the_live_worst_case_is_not_stuck(monkeypatch, gates):
    # A live unit keeps its mark ~95 s at most (deadline plus one page); recovery waits longer.
    assert erasure._STUCK_SECONDS > erasure._UNIT_SECONDS + 35 and erasure._CLAIM_SECONDS > erasure._UNIT_SECONDS + 35
    _seed(gates, age=erasure._UNIT_SECONDS + 35)
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed a live unit'))
    assert _settle(gates) is False and _held(gates.docs[GATE])


def test_an_abandoned_account_wipe_gate_is_settled_by_standalone_recovery(monkeypatch, gates):
    _seed(gates, kind='account_deletion', token='account-deletion:' + UID)
    _pages(monkeypatch, True)
    assert _settle(gates) is True
    assert gates.docs[GATE]['state'] == 'failed'


def test_the_same_wipe_retrying_only_clears_its_own_mark(monkeypatch, gates):
    _seed(gates, kind='account_deletion', token='account-deletion:' + UID)
    _pages(monkeypatch, True)
    with legal_holds.account_wipe_gate(UID, 'account-deletion:' + UID):
        assert _settle(gates) is True
    gate = gates.docs[GATE]
    assert gate['state'] == 'running' and gate['remote_inflight'] is False and gate['remote_unit'] is None


def test_settlement_never_runs_inside_another_live_gate(monkeypatch, gates):
    _seed(gates)
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed inside a live gate'))
    reset = legal_holds._ACTIVE_GATE.set((UID, 'pendant_original_erasure', 'live-unit'))
    try:
        assert _settle(gates) is False
    finally:
        legal_holds._ACTIVE_GATE.reset(reset)
    assert _held(gates.docs[GATE])


@pytest.mark.parametrize(
    'target',
    [
        'late-batch:batch_pipeline_dev:gs://other/object',  # another consumer's gate
        f'pendant-journal:archive:archive-bucket:{"0" * 64}:{NAME}',  # a different owner's locator
        f'pendant-journal:archive:{OWNER}:{NAME}',  # pre-v2 target without its bucket
        f'pendant-journal:archive:Not_A_Bucket!:{OWNER}:{NAME}',  # not a bucket name
        'pendant-journal:archive:archive-bucket',  # malformed
        'pendant-journal:unknown:x',
    ],
)
def test_gates_held_for_other_targets_are_left_alone(monkeypatch, gates, target):
    _seed(gates, target=target)
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('re-issued a foreign erasure'))
    assert _settle(gates) is False
    assert _held(gates.docs[GATE])


def test_unidentified_marks_are_never_claimed(monkeypatch, gates):
    _seed(gates, unit=None)  # written by a consumer that does not identify its units
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed an unidentified unit'))
    assert _settle(gates) is False


@pytest.mark.parametrize(
    'outcome, reason',
    [
        ([PreconditionFailed('a concurrent writer moved the locator')], 'unproven'),  # 412 is never proof
        ([TimeoutError('synthetic lost reply')], 'unavailable'),
        ([False] * erasure._MAX_PAGES, 'incomplete'),  # versions remain
    ],
    ids=['412-race', 'timeout', 'incomplete'],
)
def test_unproven_replay_keeps_the_gate_held_and_resumable(monkeypatch, gates, outcome, reason):
    _seed(gates)
    _pages(monkeypatch, *outcome)
    assert _settle(gates) is False
    gate = gates.docs[GATE]
    assert _held(gate) and gate['remote_recovery_reason'] == reason
    _pages(monkeypatch, True)  # the next run resumes the same unit
    assert _settle(gates) is True and gates.docs[GATE]['state'] == 'failed'


def test_a_bucket_that_fails_qualification_keeps_the_gate_held(monkeypatch, gates):
    _seed(gates)

    def soft_delete(bucket, **k):
        raise RuntimeError('journal bucket does not permit immediate physical erasure')

    monkeypatch.setattr(erasure, 'qualify_bucket', soft_delete)
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed on an unqualified bucket'))
    assert _settle(gates) is False
    assert _held(gates.docs[GATE]) and gates.docs[GATE]['remote_recovery_reason'] == 'unavailable'


def test_recovery_uses_the_persisted_bucket_after_config_drift(monkeypatch, gates):
    from utils.other import local_storage

    _seed(gates, target=f'pendant-journal:archive:old-bucket:{OWNER}:{NAME}')
    monkeypatch.setattr(
        local_storage, 'create_storage_client', lambda: SimpleNamespace(bucket=lambda name: SimpleNamespace(name=name))
    )
    pages = _pages(monkeypatch, True)
    assert _settle(gates, bucket=SimpleNamespace(name='new-bucket')) is True
    assert gates.qualified == ['old-bucket'] and pages[0][0] == 'old-bucket'


def test_a_live_claim_blocks_a_second_recoverer_until_its_lease_lapses(monkeypatch, gates):
    now = datetime.now(timezone.utc)
    _seed(gates, remote_recovery_claim='other', remote_recovery_claimed_at=now)
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed under a live claim'))
    assert _settle(gates) is False
    gates.docs[GATE]['remote_recovery_claimed_at'] = now - timedelta(seconds=erasure._CLAIM_SECONDS + 1)
    _pages(monkeypatch, True)
    assert _settle(gates) is True


def test_settlement_re_proves_the_exact_unit_and_claim(monkeypatch, gates):
    gate = _seed(gates)

    def another_unit_marks():
        gates.docs[GATE] = {**gate, 'remote_unit': 'u2', 'remote_recovery_claim': None}

    _pages(monkeypatch, True, side_effect=another_unit_marks)
    assert _settle(gates) is False
    assert gates.docs[GATE]['state'] == 'running' and gates.docs[GATE]['remote_unit'] == 'u2'


def _mark(gates, inflight, *, unit=None, target=None):
    legal_holds._mark_remote_erasure_transaction(
        gates.transaction(),
        gates,
        UID,
        'pendant_original_erasure',
        't1',
        inflight,
        datetime.now(timezone.utc),
        target,
        **({} if unit is None else {'unit': unit}),
    )


@pytest.mark.parametrize('clearing_unit', [None, 'u1'], ids=['unitless-go-erase-clear', 'another-unit'])
def test_a_clear_never_removes_another_units_mark(gates, clearing_unit):
    # A retried account wipe re-runs the Go queue erase's unitless clear after a journal unit (u2)
    # lost its outcome under the same gate: the journal mark must survive until it is settled.
    _seed(gates, unit='u2', age=1)
    _mark(gates, False, unit=clearing_unit, target='go_queue_erase')
    gate = gates.docs[GATE]
    assert gate['remote_inflight'] is True and gate['remote_unit'] == 'u2' and gate['remote_target'] == ARCHIVE


def test_an_identified_unit_never_clears_an_unidentified_mark(gates):
    _seed(gates, unit=None, target='go_queue_erase', age=1)
    _mark(gates, False, unit='u1')
    assert gates.docs[GATE]['remote_inflight'] is True and gates.docs[GATE]['remote_target'] == 'go_queue_erase'


@pytest.mark.parametrize('held_unit, new_unit', [('u1', 'u2'), ('u1', None), (None, 'u2')])
def test_no_unit_marks_over_an_unresolved_identified_erasure(gates, held_unit, new_unit):
    _seed(gates, unit=held_unit, age=1)
    with pytest.raises(legal_holds.DestructiveGateTakeover):
        _mark(gates, True, unit=new_unit, target=ARCHIVE)
    assert gates.docs[GATE]['remote_unit'] == held_unit


def test_unidentified_consumers_keep_re_marking_their_own_erasures(gates):
    _seed(gates, unit=None, target='gs://bucket/owners/a', age=1)
    del gates.docs[GATE]['remote_unit']
    _mark(gates, True, target='gs://bucket/owners/b')
    _mark(gates, False)
    assert gates.docs[GATE]['remote_inflight'] is False and 'remote_unit' not in gates.docs[GATE]


def test_a_units_own_clear_releases_its_mark(gates):
    _seed(gates, unit='u1', age=1)
    _mark(gates, False, unit='u1')
    assert gates.docs[GATE]['remote_inflight'] is False and gates.docs[GATE]['remote_unit'] is None


def test_unidentified_consumers_write_no_identity_fields(gates):
    _seed(gates, unit=None)
    del gates.docs[GATE]['remote_unit']
    now = datetime.now(timezone.utc)
    legal_holds._mark_remote_erasure_transaction(
        gates.transaction(), gates, UID, 'pendant_original_erasure', 't1', False, now, None
    )
    assert 'remote_unit' not in gates.docs[GATE] and 'remote_recovery_claim' not in gates.docs[GATE]


def test_no_page_starts_after_the_unit_deadline(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(erasure.time, 'monotonic', lambda: clock.now)

    def slow_page():
        clock.now += 25  # each page takes 25 s

    pages = _pages(monkeypatch, *([False] * 10), side_effect=slow_page)
    with pytest.raises(erasure.JournalErasureIncomplete):
        erasure._erase_through(BUCKET, erasure.Intent(OWNER, NAME), erasure._UNIT_SECONDS)
    assert len(pages) == 3  # pages start at 0, 25 and 50 s; none at 75 s


def test_a_412_never_reaches_settles_unknown_erasure_as_proof(monkeypatch):
    locator = erasure.Intent(OWNER, NAME)
    _pages(monkeypatch, PreconditionFailed('concurrent writer'))
    assert legal_holds.settles_unknown_erasure(lambda: erasure._erase_page(BUCKET, locator, 1e12)) is False
    _pages(monkeypatch, *([False] * erasure._MAX_PAGES))
    assert legal_holds.settles_unknown_erasure(lambda: erasure._erase_through(BUCKET, locator, 1e12)) is False
    _pages(monkeypatch, False, True)
    assert legal_holds.settles_unknown_erasure(lambda: erasure._erase_through(BUCKET, locator, 1e12)) is True


def test_unit_resolves_an_unknown_outcome_with_its_proof_not_the_page(monkeypatch):
    marks, proofs = [], []
    monkeypatch.setattr(
        legal_holds, 'mark_remote_erasure', lambda *a, inflight, **k: marks.append((inflight, k.get('unit')))
    )
    unit = legal_holds.UnitAuthority(UID, 'pendant_original_erasure', 'token', object(), None)

    def lost():
        raise TimeoutError('synthetic lost reply')

    def prove():
        proofs.append(True)
        raise erasure.JournalErasureIncomplete('journal versions remain')

    with pytest.raises(TimeoutError):
        unit.remote(lost, target=ARCHIVE, prove=prove, unit='u1')
    assert proofs == [True] * legal_holds.UNIT_REMOTE_RESOLVE_ATTEMPTS
    assert unit.unresolved is True and marks == [(True, 'u1')]  # the mark stays set: the gate stays held


@pytest.mark.parametrize('proof_succeeds', [True, False])
def test_live_412_after_partial_erasure_requires_final_proof(monkeypatch, proof_succeeds):
    marks = []
    monkeypatch.setattr(
        legal_holds, 'mark_remote_erasure', lambda *a, inflight, **k: marks.append((inflight, k.get('unit')))
    )
    unit = legal_holds.UnitAuthority(UID, 'pendant_original_erasure', 'token', object(), None)
    proof_pages = (
        [False, True]
        if proof_succeeds
        else [
            PreconditionFailed('writer moved the locator again')
            for _ in range(legal_holds.UNIT_REMOTE_RESOLVE_ATTEMPTS)
        ]
    )

    def assert_gate_held():
        assert marks == [(True, 'u1')]

    seen = _pages(
        monkeypatch, False, PreconditionFailed('writer moved the locator'), *proof_pages, side_effect=assert_gate_held
    )

    def erase():
        return erasure._erase_through(BUCKET, erasure.Intent(OWNER, NAME), 1e12)

    with pytest.raises(erasure.JournalErasureUnproven):
        unit.remote(erase, target=ARCHIVE, prove=erase, unit='u1')

    assert len(seen) == 2 + len(proof_pages)
    assert unit.unresolved is (not proof_succeeds)
    assert marks == ([(True, 'u1'), (False, 'u1')] if proof_succeeds else [(True, 'u1')])


def test_account_wipe_gate_is_visible_to_journal_erasure_only():
    with legal_holds.account_wipe_gate(UID, 'account-deletion:' + UID):
        assert legal_holds.bound_journal_authority(UID) == ('account_deletion', 'account-deletion:' + UID)
        with legal_holds.journal_erasure_unit(UID, firestore_client=object()) as unit:
            assert (unit.kind, unit.token) == ('account_deletion', 'account-deletion:' + UID)
        # Every other active-gate consumer is unchanged inside the wipe.
        with pytest.raises(legal_holds.LegalHoldAuthorityUnavailable):
            legal_holds.current_destructive_operation_token(UID, kind='account_deletion')
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            legal_holds.bound_journal_authority('another-owner')
    assert legal_holds.bound_journal_authority(UID) is None


def test_erase_owner_settles_even_when_nothing_is_pending(monkeypatch):
    settled = []
    monkeypatch.setattr(erasure, '_begin_erasure', lambda uid, **k: [])
    monkeypatch.setattr(
        erasure, 'settle_stuck_erasure', lambda uid, *, client, bucket, stage: settled.append((bucket.name, stage))
    )
    erasure.erase_owner(UID, client=object(), bucket=BUCKET)
    assert settled == [('archive-bucket', 'prod'), ('archive-bucket', 'dev')]


def test_every_stage_settles_before_any_stage_erases(monkeypatch):
    events = []
    client = object()
    repos = [SimpleNamespace(client=client, stage=name) for name in ('prod', 'dev')]
    requests = [(repo, SimpleNamespace(id=OWNER), object(), 3) for repo in repos]
    monkeypatch.setattr(erasure, '_begin_erasure', lambda uid, **k: requests)
    monkeypatch.setattr(
        erasure, 'settle_stuck_erasure', lambda uid, *, client, bucket, stage: events.append(('settle', stage))
    )
    monkeypatch.setattr(erasure, '_erase_generation', lambda uid, key, repo, *a: events.append(('erase', repo.stage)))
    erasure.erase_owner(UID, client=client, bucket=BUCKET)
    assert events == [('settle', 'prod'), ('settle', 'dev'), ('erase', 'prod'), ('erase', 'dev')]


def test_an_input_target_is_claimed_only_by_its_own_stage(monkeypatch, gates):
    from utils.sync import stage as sync_stage

    monkeypatch.setattr(sync_stage, 'current_stage', lambda: 'dev')
    path = f'batch-pipeline/batch_pipeline_dev/owners/{OWNER}/audio/{"a" * 64}/{"b" * 8}.enc'
    _seed(gates, target=f'pendant-journal:input:gs://batch-bucket/{path}')
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed in the wrong stage'))
    assert erasure.settle_stuck_erasure(UID, client=gates, bucket=BUCKET, stage='prod') is False
    gate = gates.docs[GATE]
    assert _held(gate) and 'remote_recovery_reason' not in gate  # never claimed by prod


def test_batch_inputs_are_erased_on_their_persisted_bucket(monkeypatch):
    from utils.other import local_storage
    from utils.sync import stage

    monkeypatch.setattr(stage, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(
        local_storage, 'create_storage_client', lambda: SimpleNamespace(bucket=lambda name: SimpleNamespace(name=name))
    )
    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket, **k: None)
    path = f'batch-pipeline/batch_pipeline_dev/owners/{OWNER}/audio/{"a" * 64}/{"b" * 8}.enc'
    storage, locator = erasure.batch_input(UID, f'gs://old-batch-bucket/{path}', 'dev')
    assert storage.name == 'old-batch-bucket' and locator.path == path
    for uri in (
        f'gs://old-batch-bucket/batch-pipeline/batch_pipeline_dev/owners/{"0" * 64}/audio/{"a" * 64}/b.enc',
        f'gs://Bad_Bucket!/{path}',
        f'https://old-batch-bucket/{path}',
    ):
        with pytest.raises(ValueError):
            erasure.batch_input(UID, uri, 'dev')


class _Snap:
    def __init__(self, row, ref=None):
        self.row, self.reference, self.id = row, ref or object(), NAME

    def to_dict(self):
        return dict(self.row)


def _generation(monkeypatch, unit_cls, rows):
    from contextlib import contextmanager

    finished = []

    class Repo:
        client = object()
        stage = 'dev'

        def fence_owner(self, key, check):
            return True

        def transaction(self, operation):
            finished.append(operation.__name__)

    @contextmanager
    def unit_scope(uid, *, firestore_client):
        yield unit_cls()

    monkeypatch.setattr(erasure, 'child_rows', lambda ref, name: rows.get(name, []))
    monkeypatch.setattr(erasure, 'journal_erasure_unit', unit_scope)
    monkeypatch.setattr(erasure, 'Key', lambda *a: None)
    monkeypatch.setattr(erasure, 'dispatch_queue', lambda client, stage: None)
    return Repo(), finished


def test_one_identified_unit_holds_the_gate_across_pages_on_the_persisted_bucket(monkeypatch):
    from utils.other import local_storage

    calls, qualified = [], []

    class Unit:
        unresolved = False

        def remote(self, call, *, target, prove, unit):
            calls.append((target, unit, call is prove, call()))

    monkeypatch.setattr(
        local_storage, 'create_storage_client', lambda: SimpleNamespace(bucket=lambda name: SimpleNamespace(name=name))
    )
    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket, *, deadline: qualified.append(bucket.name))
    pages = _pages(monkeypatch, False, False, True)
    row = {'key': [OWNER, 'x', 'y', 7], 'bucket': 'old-bucket', 'object': NAME}
    repo, finished = _generation(monkeypatch, Unit, {'batch_inputs': [], 'intents': [_Snap(row)]})
    erasure._erase_generation(UID, OWNER, repo, object(), object(), 7, BUCKET)
    [(target, unit, same, done)] = calls
    assert target == f'pendant-journal:archive:old-bucket:{OWNER}:{NAME}' and unit and same and done is True
    assert len(pages) == 3 and qualified == ['old-bucket']
    assert finished[-1] == 'finish'


def test_an_unresolved_unit_never_lets_the_generation_finish(monkeypatch):
    class Unit:
        unresolved = False

        def remote(self, call, *, target, prove, unit):
            self.unresolved = True  # the in-flight mark could not be cleared
            return True

    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket, **k: None)
    row = {'key': [OWNER, 'x', 'y', 7], 'bucket': 'archive-bucket', 'object': NAME}
    repo, finished = _generation(monkeypatch, Unit, {'batch_inputs': [], 'intents': [_Snap(row)]})
    with pytest.raises(RuntimeError, match='unresolved'):
        erasure._erase_generation(UID, OWNER, repo, object(), object(), 7, BUCKET)
    assert 'finish' not in finished


# --- every settling fence honours journal_generation -------------------------------------------


class _Ref:
    def __init__(self, row):
        self.row = row

    def get(self, transaction=None):
        return _Snap(self.row)


class _Client:
    def __init__(self, job):
        self.job = job
        self.updates = []

    def collection(self, name):
        return SimpleNamespace(document=lambda doc_id: _Ref(self.job))

    def transaction(self):
        return SimpleNamespace(update=lambda ref, update: self.updates.append(update))


def _journal(monkeypatch, journal_open):
    import database.pendant_journal_intake as journal

    def check(client, transaction, owner_id, generation):
        if generation is None:
            pytest.fail('read the journal for a non-journal job')
        if not journal_open:
            raise BatchPrivacyBlocked('recording_privacy_changed')

    monkeypatch.setattr(journal, 'check_journal_generation', check)


def _quarantine(monkeypatch, job, journal_open):
    from database import batch_pipeline_recovery as recovery

    monkeypatch.setattr(recovery.firestore, 'transactional', lambda operation: operation)
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', lambda *a, **k: None)
    monkeypatch.setattr(recovery.flow, 'stage_job', lambda *a, **k: None)
    monkeypatch.setattr(recovery, 'mirror_refresh', lambda *a, **k: None)
    _journal(monkeypatch, journal_open)
    client = _Client(job)
    return recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'segment', 10.0), client.updates


def test_revoked_journal_job_leaves_the_owner_merge(monkeypatch):
    job = {
        'state': 'provider_pending',
        'owner_id': UID,
        'privacy_generation': 1,
        'journal_generation': 5,
        'merge_pending': True,
    }
    revoked, updates = _quarantine(monkeypatch, job, journal_open=False)
    assert revoked is True
    assert updates and updates[0]['state'] == 'privacy_blocked' and updates[0]['merge_pending'] is False


def test_open_journal_and_non_journal_jobs_are_not_quarantined(monkeypatch):
    job = {'state': 'leased', 'owner_id': UID, 'privacy_generation': 1, 'journal_generation': 5}
    assert _quarantine(monkeypatch, job, journal_open=True) == (False, [])
    plain = {'state': 'leased', 'owner_id': UID, 'privacy_generation': 1}
    assert _quarantine(monkeypatch, plain, journal_open=False) == (False, [])


def _recovery_job(**extra):
    return {'recovery': True, 'conversation_id': 'c1', 'projection_binding': {}, **extra}


def _cancel_seams(monkeypatch):
    import google.cloud.firestore as gcf

    from database import batch_pipeline_privacy as privacy
    from database import batch_pipeline_projection_protocol as protocol
    from database import batch_pipeline_shadow_hook as shadow

    binding = SimpleNamespace(owner_id=UID, target_conversation_id=None, privacy_generation=1)
    monkeypatch.setattr(gcf, 'transactional', lambda operation: operation)
    monkeypatch.setattr(privacy, 'assert_batch_write_allowed', lambda *a, **k: None)
    monkeypatch.setattr(protocol, 'normalized_binding', lambda raw: binding)
    monkeypatch.setattr(shadow, 'mirror_refresh', lambda *a, **k: None)
    return binding


@pytest.mark.parametrize('journal_open, cancelled', [(False, True), (True, False)])
def test_firestore_store_cancels_a_revoked_journal_recovery(monkeypatch, journal_open, cancelled):
    from database import batch_pipeline_store as store_module

    _cancel_seams(monkeypatch)
    _journal(monkeypatch, journal_open)
    monkeypatch.setattr(store_module, 'track_queue_transaction', lambda wrap: wrap)
    monkeypatch.setattr(store_module, 'assert_batch_write_allowed', lambda *a, **k: None)
    monkeypatch.setattr(store_module.batch_pipeline_queue_flow, 'stage_job', lambda *a, **k: None)
    client = _Client(_recovery_job(journal_generation=5))
    monkeypatch.setattr(store_module.FirestoreStore, '_require_stage', lambda self: None)
    store = store_module.FirestoreStore('batch_pipeline_dev', firestore_client=client)
    assert store.cancel_fenced_recovery('segment') is cancelled
    assert client.updates == ([{'recovery_state': 'cancelled'}] if cancelled else [])


@pytest.mark.parametrize('journal_open, cancelled', [(False, True), (True, False)])
def test_fallback_cancel_honours_the_journal_generation(monkeypatch, journal_open, cancelled):
    from database import batch_pipeline_quarantine_recovery as quarantine

    binding = _cancel_seams(monkeypatch)
    monkeypatch.setattr(quarantine, 'normalized_binding', lambda raw: binding)
    _journal(monkeypatch, journal_open)
    store = SimpleNamespace(client=_Client(_recovery_job(journal_generation=5)), namespace='batch_pipeline_dev')
    assert quarantine.cancel_fenced_recovery(store, 'segment') is cancelled


def test_fallback_cancel_reads_no_journal_state_for_ordinary_jobs(monkeypatch):
    from database import batch_pipeline_quarantine_recovery as quarantine

    binding = _cancel_seams(monkeypatch)
    monkeypatch.setattr(quarantine, 'normalized_binding', lambda raw: binding)
    _journal(monkeypatch, journal_open=False)
    store = SimpleNamespace(client=_Client(_recovery_job()), namespace='batch_pipeline_dev')
    assert quarantine.cancel_fenced_recovery(store, 'segment') is False


class _View:
    def __init__(self, job):
        self.writes = {('jobs', 'segment'): job}
        self.client, self.transaction, self.direct_reads = object(), object(), set()

    def _check_privacy(self, owner_id, **kwargs):
        return 1


@pytest.mark.parametrize('journal_open', [False, True])
def test_buffered_writes_refuse_a_revoked_journal_generation(monkeypatch, journal_open):
    from database import batch_privacy_write_authority as authority

    monkeypatch.setattr(authority, 'lever_percent', lambda *a, **k: 0)
    _journal(monkeypatch, journal_open)
    view = _View({'owner_id': UID, 'conversation_id': 'c1', 'privacy_generation': 1, 'journal_generation': 5})
    if journal_open:
        authority.authorize_buffered_writes(view)
    else:
        with pytest.raises(BatchPrivacyBlocked):
            authority.authorize_buffered_writes(view)
    plain = _View({'owner_id': UID, 'conversation_id': 'c1', 'privacy_generation': 1})
    authority.authorize_buffered_writes(plain)  # reads no journal state


def _session(job, guard):
    from database.batch_pipeline_projection_session import ProjectionSession

    session = object.__new__(ProjectionSession)
    session.client = object()
    session.binding = SimpleNamespace(owner_id=UID)
    session.job = job
    session.entry = {}
    session.receipt = lambda: {}
    session.guard = guard
    return session


def _projection(monkeypatch, journal_open):
    from database import batch_pipeline_projection_session as projection

    _journal(monkeypatch, journal_open)
    monkeypatch.setattr(projection, '_input_privacy_ids', lambda *a, **k: ['c1'])


def test_projection_settles_a_revoked_journal_result_as_a_privacy_hold(monkeypatch):
    from database.batch_pipeline_projection_privacy import HOLD_REASONS

    _projection(monkeypatch, journal_open=False)
    with pytest.raises(BatchPrivacyBlocked) as refused:
        _session({'journal_generation': 5}, lambda *a, **k: None)._prepare_privacy(object())
    assert refused.value.reason in HOLD_REASONS


def test_projection_account_reason_wins_over_a_revoked_journal(monkeypatch):
    def account_deleted(*a, **k):
        raise BatchPrivacyBlocked('account_deleted')

    _projection(monkeypatch, journal_open=False)
    with pytest.raises(BatchPrivacyBlocked) as refused:
        _session({'journal_generation': 5}, account_deleted)._prepare_privacy(object())
    assert refused.value.args[0] == 'account_deleted'


def test_projection_reads_no_journal_state_for_ordinary_results(monkeypatch):
    _projection(monkeypatch, journal_open=False)
    _session({}, lambda *a, **k: None)._prepare_privacy(object())


def test_pull_transaction_skips_the_journal_probe_on_stores_without_the_flush_fence():
    from utils.batch_pipeline.queue_transaction import PullTransaction

    PullTransaction(SimpleNamespace()).check_journal(UID, 5)  # e.g. Postgres: no journal flush fence


# --- a bounded unit that ran a slow remote erasure still releases its gate promptly ---


@pytest.mark.parametrize('remote', [True, False])
def test_bounded_unit_release_window_follows_a_slow_remote_erasure(monkeypatch, remote):
    from database import rpc_deadline

    clock = SimpleNamespace(now=100.0)
    releases = []
    monkeypatch.setattr(rpc_deadline, 'now', lambda: clock.now)
    monkeypatch.setattr(legal_holds, '_acquire_with_same_kind_wait', lambda *a, **k: clock.now)
    monkeypatch.setattr(legal_holds, 'mark_remote_erasure', lambda *a, **k: None)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda **k: object())
    monkeypatch.setattr(rpc_deadline, 'bind_firestore_client', lambda client: client)
    monkeypatch.setattr(
        legal_holds,
        '_release_bounded_unit',
        lambda uid, kind, token, outcome, client, deadline: releases.append(deadline),
    )

    def slow():
        clock.now += 9.0  # past UNIT_HOLD_SECONDS, inside UNIT_EXPIRY_SECONDS

    with legal_holds.bounded_destructive_unit(UID, kind='pendant_original_erasure') as unit:
        if remote:
            unit.remote(slow, target=ARCHIVE, unit='u1')
    expected = 109.0 + legal_holds.UNIT_REMOTE_CLEAR_SECONDS if remote else 100.0 + legal_holds.UNIT_HOLD_SECONDS
    assert releases == [expected]


# --- one deadline caps every GCS call; the generic stale path never touches identified units ---


class _Blob:
    def __init__(self, bucket, generation=None):
        self.bucket, self.generation, self.size = bucket, generation, None

    def _call(self, name, timeout):
        self.bucket.calls.append((name, timeout))
        self.bucket.clock.now += self.bucket.cost

    def reload(self, *, timeout, retry, if_generation_match=None):
        assert retry is None
        self._call('reload', timeout)
        self.generation, self.size = self.bucket.live, 1

    def upload_from_string(self, data, *, if_generation_match, retry, timeout):
        self._call('upload', timeout)
        self.generation = self.bucket.live = self.bucket.live + 1

    def delete(self, *, if_generation_match, retry, timeout):
        self._call('delete', timeout)


class _Bucket:
    name = 'archive-bucket'

    def __init__(self, clock, cost, versions):
        self.clock, self.cost, self.live, self.calls = clock, cost, 100, []
        self.versions = versions

    def blob(self, path, generation=None):
        return _Blob(self, generation)

    def list_blobs(self, *, prefix, versions, max_results, timeout, retry):
        self.calls.append(('list', timeout))
        self.clock.now += self.cost
        rows = [SimpleNamespace(name=prefix, generation=g) for g in range(1, self.versions + 1)]
        return rows + [SimpleNamespace(name=prefix, generation=self.live)]


def test_every_gcs_call_is_capped_by_the_time_left_and_none_is_sent_after_it(monkeypatch):
    from utils.batch_pipeline import pendant_journal_archive as archive

    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(archive.time, 'monotonic', lambda: clock.now)
    monkeypatch.setattr(erasure.time, 'monotonic', lambda: clock.now)
    bucket = _Bucket(clock, cost=4.0, versions=200)
    with pytest.raises((archive.ErasureDeadlineReached, erasure.JournalErasureIncomplete)):
        erasure._erase_through(bucket, erasure.Intent(OWNER, NAME), 10.0)
    assert len(bucket.calls) >= 3  # it made progress before stopping
    sent_at, at = [], 0.0
    for name, timeout in bucket.calls:
        assert timeout <= min(erasure._RPC_SECONDS, 10.0 - at) and timeout > 0
        sent_at.append(at)
        at += 4.0
    assert max(sent_at) < 10.0  # nothing was sent at or after the deadline


def test_replay_qualification_is_capped_by_the_replay_deadline(monkeypatch, gates):
    _seed(gates)
    seen = []
    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket, *, deadline: seen.append(deadline))
    _pages(monkeypatch, True)
    assert _settle(gates) is True
    [deadline] = seen
    assert 0 < deadline - erasure.time.monotonic() <= erasure._UNIT_SECONDS


def test_qualify_bucket_never_waits_past_the_deadline(monkeypatch):
    reloads = []
    bucket = SimpleNamespace(
        reload=lambda *, timeout, retry: reloads.append(timeout),
        soft_delete_policy=SimpleNamespace(retention_duration_seconds=0),
        retention_period=None,
        default_event_based_hold=False,
    )
    now = erasure.time.monotonic()
    erasure.qualify_bucket(bucket, deadline=now + 3)
    assert reloads and reloads[0] <= 3
    with pytest.raises(TimeoutError):
        erasure.qualify_bucket(bucket, deadline=now - 1)
    assert len(reloads) == 1


@pytest.mark.parametrize('kind', ['pendant_original_erasure', 'account_deletion', 'explicit_memory_deletion'])
def test_a_competing_generic_stale_settlement_never_fails_an_identified_unit(gates, kind):
    # A wipe or sweep using the generic 60 s stale path, after 60 s, sees no stuck erasure and cannot settle it.
    _seed(gates, kind=kind, age=legal_holds.UNIT_REMOTE_STUCK_SECONDS + 1)
    assert legal_holds.stuck_remote_erasure(UID, kind=kind, firestore_client=gates) is None
    settled = legal_holds._settle_remote_erasure_transaction.to_wrap(
        gates.transaction(), gates, UID, kind, 't1', datetime.now(timezone.utc)
    )
    assert settled is False and _held(gates.docs[GATE])


def test_an_expired_replay_cannot_settle_or_release_after_a_new_claim(gates):
    unit = dict(kind='pendant_original_erasure', token='t1', target=ARCHIVE, unit='u1')
    _seed(gates)
    lease = erasure._CLAIM_SECONDS
    assert legal_holds.claim_stuck_remote_erasure(UID, **unit, claim='A', firestore_client=gates, lease=lease)
    gates.docs[GATE]['remote_recovery_claimed_at'] -= timedelta(seconds=lease + 1)  # A's lease lapses mid-replay
    assert legal_holds.claim_stuck_remote_erasure(UID, **unit, claim='B', firestore_client=gates, lease=lease)
    assert not legal_holds.settle_claimed_remote_erasure(UID, **unit, claim='A', firestore_client=gates, release=True)
    assert not legal_holds.release_remote_erasure_claim(
        UID, **unit, claim='A', reason='incomplete', firestore_client=gates
    )
    gate = gates.docs[GATE]
    assert gate['state'] == 'running' and gate['remote_inflight'] is True and gate['remote_recovery_claim'] == 'B'


# --- fix-check on 50d9e7a: paging, the protected-share probe, and a late live clear under recovery ---


class _Listing:
    def __init__(self, page, token):
        self.pages, self.next_page_token = iter([page]), token


class _PagedBucket(_Bucket):
    """Real SDK shape: one request per page, each page possibly short or empty with a next token."""

    def __init__(self, clock, cost, pages):
        super().__init__(clock, cost, 0)
        self.pages = pages  # list of (items, next_token) keyed by the token that requests them

    def list_blobs(self, *, prefix, versions, max_results, timeout, retry, page_token=None):
        assert retry is None
        self.calls.append(('list', timeout))
        self.clock.now += self.cost
        items, token = self.pages[page_token]
        return _Listing([SimpleNamespace(name=prefix, generation=g) for g in items][:max_results], token)


def test_listing_pages_one_capped_request_at_a_time(monkeypatch):
    from utils.batch_pipeline import pendant_journal_archive as archive

    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(archive.time, 'monotonic', lambda: clock.now)
    pages = {None: ([], 'p2'), 'p2': ([1], 'p3'), 'p3': ([], 'p4'), 'p4': ([2, 3], None)}
    bucket = _PagedBucket(clock, cost=1.0, pages=pages)
    found = archive._list_versions(bucket, 'x', limit=5, timeout=5, deadline=100.0)
    assert [item.generation for item in found] == [1, 2, 3] and len(bucket.calls) == 4
    # Endless empty pages stop at the deadline: every request is capped and none is sent after it.
    endless = {None: ([], 'n'), 'n': ([], 'n')}
    bucket = _PagedBucket(clock, cost=2.0, pages=endless)
    start = clock.now
    with pytest.raises(archive.ErasureDeadlineReached):
        archive._list_versions(bucket, 'x', limit=5, timeout=5, deadline=start + 7.0)
    at = start
    for name, timeout in bucket.calls:
        assert 0 < timeout <= min(5, start + 7.0 - at)
        at += 2.0


def test_listing_stops_on_a_mock_like_token():
    from utils.batch_pipeline import pendant_journal_archive as archive

    listing = SimpleNamespace(pages=iter([[]]), next_page_token=object())
    bucket = SimpleNamespace(list_blobs=lambda **k: listing)
    assert archive._list_versions(bucket, 'x', limit=3, timeout=5, deadline=None) == []


@pytest.mark.parametrize('probe', ['check_journal', '_check_journal_generation'])
def test_unit_privacy_probe_refuses_a_revoked_journal_generation(probe):
    # _prefer_protected, unit_anchor, stage_in_transaction and source fallback all probe through it.
    from database.batch_pipeline_policy import check_unit_privacy

    seen = []

    def journal(uid, generation):
        seen.append(generation)
        raise BatchPrivacyBlocked('recording_privacy_changed')

    tx = SimpleNamespace(check_privacy=lambda *a: 0, **{probe: journal})
    with pytest.raises(BatchPrivacyBlocked):
        check_unit_privacy(tx, {'owner_id': UID, 'conversation_id': 'c1', 'journal_generation': 5})
    check_unit_privacy(tx, {'owner_id': UID, 'conversation_id': 'c1'})  # no journal read
    check_unit_privacy(SimpleNamespace(check_privacy=lambda *a: 0), {'owner_id': UID, 'journal_generation': 5})
    assert seen == [5]


@pytest.mark.parametrize(
    'recovery', [{'remote_recovery_claim': 'B'}, {'remote_recovery_reason': 'unavailable'}], ids=['claimed', 'tried']
)
def test_a_late_live_unit_never_clears_a_mark_under_recovery(gates, recovery):
    _seed(gates, unit='u1', age=erasure._STUCK_SECONDS + 1, **recovery)
    with pytest.raises(legal_holds.DestructiveGateTakeover):
        _mark(gates, False, unit='u1')
    gate = gates.docs[GATE]
    assert gate['remote_inflight'] is True and gate['remote_unit'] == 'u1'


def test_a_new_unit_never_inherits_an_earlier_recovery_reason(gates):
    _seed(gates, unit=None, age=1, remote_recovery_reason='incomplete')
    gates.docs[GATE]['remote_inflight'] = False
    _mark(gates, True, unit='u2', target=ARCHIVE)
    assert gates.docs[GATE]['remote_unit'] == 'u2' and gates.docs[GATE]['remote_recovery_reason'] is None


def test_live_qualification_runs_inside_the_unit_under_its_deadline(monkeypatch):
    order = []

    class Unit:
        unresolved = False

        def remote(self, call, *, target, prove, unit):
            order.append('marked')
            return call()

    def qualify(bucket, *, deadline):
        order.append(('qualify', bucket.name, 0 < deadline - erasure.time.monotonic() <= erasure._UNIT_SECONDS))

    monkeypatch.setattr(erasure, 'qualify_bucket', qualify)
    _pages(monkeypatch, True)
    row = {'key': [OWNER, 'x', 'y', 7], 'bucket': 'archive-bucket', 'object': NAME}
    repo, _ = _generation(monkeypatch, Unit, {'batch_inputs': [], 'intents': [_Snap(row)]})
    erasure._erase_generation(UID, OWNER, repo, object(), object(), 7, BUCKET)
    assert order == ['marked', ('qualify', 'archive-bucket', True)]
