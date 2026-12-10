"""Journal erasure under the legal-hold gate, and journal generations in every settling fence (#27974)."""

import hashlib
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


def _stuck(kind_target, seen=None):
    def stuck(uid, *, kind, firestore_client, stuck_after):
        if seen is not None:
            seen.append(stuck_after)
        return ('token-' + kind, kind_target[kind]) if kind in kind_target else None

    return stuck


@pytest.fixture
def gate(monkeypatch):
    """Stub the gate document's settle/clear writes and bucket qualification."""
    calls = SimpleNamespace(settled=[], cleared=[], qualified=[])
    monkeypatch.setattr(
        legal_holds,
        'settle_stuck_remote_erasure',
        lambda uid, *, kind, token, firestore_client: calls.settled.append((kind, token)) or True,
    )
    monkeypatch.setattr(
        legal_holds,
        'mark_remote_erasure',
        lambda uid, *, kind, token, inflight, firestore_client, target=None: calls.cleared.append(
            (kind, token, inflight)
        ),
    )
    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket: calls.qualified.append(bucket.name))
    return calls


def _pages(monkeypatch, *results):
    """erase_versions returning (or raising) each result in turn; records its bounds."""
    seen, queue = [], list(results)

    def erase(storage, locator, *, limit, timeout, deadline):
        seen.append((storage.name, locator.path, limit, timeout))
        result = queue.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(erasure, 'erase_versions', erase)
    return seen


def test_stuck_erasure_is_replayed_to_completion_on_its_qualified_bucket(monkeypatch, gate):
    thresholds = []
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': ARCHIVE}, thresholds))
    pages = _pages(monkeypatch, False, False, True)
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is True
    assert pages == [('archive-bucket', f'pendant-journal-v1/{OWNER}/{NAME}', 4, 5)] * 3
    assert gate.qualified == ['archive-bucket']
    assert gate.settled == [('pendant_original_erasure', 'token-pendant_original_erasure')]
    # A live unit keeps its mark ~125 s at most (body plus resolves); settlement waits longer.
    assert thresholds and all(value == erasure._STUCK_SECONDS > 125 for value in thresholds)


def test_an_abandoned_account_wipe_gate_is_settled_by_standalone_recovery(monkeypatch, gate):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'account_deletion': ARCHIVE}))
    _pages(monkeypatch, True)
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is True
    assert gate.settled == [('account_deletion', 'token-account_deletion')] and gate.cleared == []


def test_the_same_wipe_retrying_only_clears_its_own_mark(monkeypatch, gate):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'account_deletion': ARCHIVE}))
    _pages(monkeypatch, True)
    with legal_holds.account_wipe_gate(UID, 'token-account_deletion'):
        assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is True
    assert gate.settled == []
    assert gate.cleared == [('account_deletion', 'token-account_deletion', False)]


def test_settlement_never_runs_inside_another_live_gate(monkeypatch, gate):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': ARCHIVE}))
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed inside a live gate'))
    reset = legal_holds._ACTIVE_GATE.set((UID, 'pendant_original_erasure', 'live-unit'))
    try:
        assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is False
    finally:
        legal_holds._ACTIVE_GATE.reset(reset)
    assert gate.settled == [] and gate.cleared == []


@pytest.mark.parametrize(
    'target',
    [
        'late-batch:batch_pipeline_dev:gs://other/object',  # another consumer's gate
        f'pendant-journal:archive:other-bucket:{OWNER}:{NAME}',  # bucket changed since the attempt
        f'pendant-journal:archive:archive-bucket:{"0" * 64}:{NAME}',  # a different owner's locator
        f'pendant-journal:archive:{OWNER}:{NAME}',  # pre-v2 target without its bucket
        'pendant-journal:archive:archive-bucket',  # malformed
        'pendant-journal:unknown:x',
    ],
)
def test_gates_held_for_other_targets_are_left_alone(monkeypatch, gate, target):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': target}))
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('re-issued a foreign erasure'))
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is False
    assert gate.settled == [] and gate.cleared == []


@pytest.mark.parametrize(
    'outcome',
    [
        [PreconditionFailed('a concurrent writer moved the locator')],  # 412 is never proof
        [TimeoutError('synthetic lost reply')],
        [False] * erasure._SETTLE_PAGES,  # versions remain
    ],
    ids=['412-race', 'timeout', 'partial'],
)
def test_unproven_replay_keeps_the_gate_held(monkeypatch, gate, outcome):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': ARCHIVE}))
    _pages(monkeypatch, *outcome)
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is False
    assert gate.settled == []


def test_a_bucket_that_fails_qualification_keeps_the_gate_held(monkeypatch, gate):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': ARCHIVE}))

    def soft_delete(bucket):
        raise RuntimeError('journal bucket does not permit immediate physical erasure')

    monkeypatch.setattr(erasure, 'qualify_bucket', soft_delete)
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a, **k: pytest.fail('replayed on an unqualified bucket'))
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket=BUCKET, stage='dev') is False
    assert gate.settled == []


def test_a_412_never_reaches_settles_unknown_erasure_as_proof(monkeypatch):
    _pages(monkeypatch, PreconditionFailed('concurrent writer'))
    assert (
        legal_holds.settles_unknown_erasure(lambda: erasure._erase_page(BUCKET, erasure.Intent(OWNER, NAME))) is False
    )
    _pages(monkeypatch, False)
    assert (
        legal_holds.settles_unknown_erasure(lambda: erasure._prove_erased(BUCKET, erasure.Intent(OWNER, NAME))) is False
    )
    _pages(monkeypatch, True)
    assert (
        legal_holds.settles_unknown_erasure(lambda: erasure._prove_erased(BUCKET, erasure.Intent(OWNER, NAME))) is True
    )


def test_unit_resolves_an_unknown_outcome_with_its_proof_not_the_page(monkeypatch):
    marks, proofs = [], []
    monkeypatch.setattr(legal_holds, 'mark_remote_erasure', lambda *a, inflight, **k: marks.append(inflight))
    unit = legal_holds.UnitAuthority(UID, 'pendant_original_erasure', 'token', object(), None)

    def lost():
        raise TimeoutError('synthetic lost reply')

    def prove():
        proofs.append(True)
        raise erasure.JournalErasureUnproven('journal versions remain')

    with pytest.raises(TimeoutError):
        unit.remote(lost, target=ARCHIVE, prove=prove)
    assert proofs == [True] * legal_holds.UNIT_REMOTE_RESOLVE_ATTEMPTS
    assert unit.unresolved is True and marks == [True]  # the mark stays set: the gate stays held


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


class _Snap:
    def __init__(self, row, ref=None):
        self.row, self.reference, self.id = row, ref or object(), NAME

    def to_dict(self):
        return dict(self.row)


def test_an_unresolved_unit_never_lets_the_generation_finish(monkeypatch):
    from contextlib import contextmanager

    finished = []

    class Repo:
        client = object()
        stage = 'dev'

        def fence_owner(self, key, check):
            return True

        def transaction(self, operation):
            finished.append(operation.__name__)

    class Unit:
        unresolved = False

        def remote(self, call, *, target, prove):
            self.unresolved = True  # the in-flight mark could not be cleared
            return True

    @contextmanager
    def unit_scope(uid, *, firestore_client):
        yield Unit()

    rows = {
        'batch_inputs': [],
        'intents': [_Snap({'key': [OWNER, 'x', 'y', 7], 'bucket': 'archive-bucket', 'object': NAME})],
    }
    monkeypatch.setattr(erasure, 'child_rows', lambda ref, name: rows.get(name, []))
    monkeypatch.setattr(erasure, 'journal_erasure_unit', unit_scope)
    monkeypatch.setattr(erasure, 'qualify_bucket', lambda bucket: None)
    monkeypatch.setattr(erasure, 'Key', lambda *a: None)
    with pytest.raises(RuntimeError, match='unresolved'):
        erasure._erase_generation(UID, OWNER, Repo(), object(), object(), 7, BUCKET)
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
