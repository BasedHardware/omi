"""Scope proof past Firestore's one-hour version window, and proof-stage drain volume (SCA-6348)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from google.api_core.exceptions import FailedPrecondition
import pytest

from database import batch_privacy_late_sweeps as late_sweeps

COMMIT = datetime(2026, 11, 30, 12, 17, 44, 269644, tzinfo=timezone.utc)
MINUTE = datetime(2026, 11, 30, 12, 18, tzinfo=timezone.utc)


class _Client:
    def collection(self, name):
        return _Ref(name)


class _Ref:
    def __init__(self, path):
        self.path = path

    def document(self, name):
        return _Ref(f'{self.path}/{name}')


def _snap(data, *, update_time=COMMIT, create_time=COMMIT - timedelta(minutes=5), exists=True):
    return SimpleNamespace(exists=exists, update_time=update_time, create_time=create_time, to_dict=lambda: dict(data))


def _history(monkeypatch, scope, user=None):
    reads = []

    def read(_client, reference, fields, read_time):
        reads.append((reference.path, tuple(fields), read_time))
        return user if tuple(fields) == late_sweeps.PROTECTION_FIELDS else scope

    monkeypatch.setattr(late_sweeps, '_historical_scope', read)
    return reads


def _scope(monkeypatch, scope, *, user=None, conversation=True, commit=COMMIT):
    reads = _history(monkeypatch, scope, user)
    reference = _Ref('users/uid/conversations/c1' if conversation else 'users/uid')
    fields = late_sweeps.SCOPE_FIELDS if conversation else ('private_cloud_sync_enabled',)
    return late_sweeps._scope_at_commit(_Client(), 'uid', reference, fields, commit, conversation), reads


def test_recent_commit_reads_its_exact_time(monkeypatch):
    commit = datetime.now(timezone.utc) - timedelta(minutes=5)
    snapshot = _snap({}, update_time=commit)
    result, reads = _scope(monkeypatch, snapshot, commit=commit)
    assert result is snapshot
    assert [read[2] for read in reads] == [commit]


def test_old_commit_reads_the_next_whole_minute(monkeypatch):
    # Firestore refuses a non-minute read_time past one hour ("not a whole minute").
    snapshot = _snap({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': False})
    result, reads = _scope(monkeypatch, snapshot)
    assert result is snapshot
    assert reads == [('users/uid/conversations/c1', late_sweeps.SCOPE_FIELDS, MINUTE)]


def test_old_commit_on_a_whole_minute_reads_that_minute(monkeypatch):
    snapshot = _snap({}, update_time=MINUTE)
    _, reads = _scope(monkeypatch, snapshot, commit=MINUTE)
    assert reads[0][2] == MINUTE


def test_later_write_without_a_batch_lane_proves_no_recording_obligation(monkeypatch):
    snapshot = _snap({'private_cloud_sync_enabled': True}, update_time=COMMIT + timedelta(seconds=3))
    user = _snap({'data_protection_level': 'standard'})
    result, reads = _scope(monkeypatch, snapshot, user=user)
    assert result is snapshot
    assert reads[1] == ('users/uid', late_sweeps.PROTECTION_FIELDS, MINUTE)


@pytest.mark.parametrize(
    'scope,user,conversation',
    [
        # A later write may have restored sync on a batch_live_v1 conversation.
        ({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}, None, True),
        # A denying protection level is the one writer that drops a lane.
        ({}, {'data_protection_level': 'maximum'}, True),
        ({}, 'missing', True),
        # Account opt-outs have no immutable field to lean on.
        ({'private_cloud_sync_enabled': True}, None, False),
    ],
)
def test_unprovable_later_write_refuses(monkeypatch, scope, user, conversation):
    later = COMMIT + timedelta(seconds=3)
    user_snapshot = _snap({}, exists=False) if user == 'missing' else _snap(user or {})
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_ambiguous'):
        _scope(monkeypatch, _snap(scope, update_time=later), user=user_snapshot, conversation=conversation)


def test_document_recreated_after_the_commit_refuses(monkeypatch):
    snapshot = _snap({}, update_time=COMMIT + timedelta(seconds=3), create_time=COMMIT + timedelta(seconds=1))
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_ambiguous'):
        _scope(monkeypatch, snapshot, user=_snap({'data_protection_level': 'standard'}))


def test_missing_document_at_the_minute_refuses(monkeypatch):
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_ambiguous'):
        _scope(monkeypatch, _snap({}, exists=False))


class _Intent:
    def __init__(self, data, create_time=COMMIT):
        self.data = data
        self.create_time = create_time
        self.update_time = create_time
        self.reference = SimpleNamespace(update=self._update, delete=self._delete)
        self.updates = []

    def to_dict(self):
        return dict(self.data)

    def _update(self, changes, option=None):
        self.updates.append(changes)

    def _delete(self, option=None):
        self.updates.append('deleted')


def test_account_refusal_keeps_its_cause(monkeypatch):
    _history(monkeypatch, _snap({'private_cloud_sync_enabled': True}, update_time=COMMIT + timedelta(seconds=3)))
    intent = _Intent({})
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_ambiguous'):
        late_sweeps._certify_scope(_Client(), intent, 'uid', 'recording_policy', '', COMMIT, COMMIT)


def test_history_beyond_retention_stays_unavailable(monkeypatch):
    def unavailable(*_args):
        raise FailedPrecondition('read_time is too old')

    monkeypatch.setattr(late_sweeps, '_historical_scope', unavailable)
    with pytest.raises(late_sweeps.PermanentSweepError, match='scope_history_unavailable'):
        late_sweeps._certify_scope(_Client(), _Intent({}), 'uid', 'recording_policy', '', COMMIT, COMMIT)


def test_proof_stage_drains_past_the_destructive_cap(monkeypatch):
    proofs = [_Intent({'due_at': COMMIT}) for _ in range(9)] + [_Intent({'due_at': COMMIT, 'execute_at': COMMIT})]
    ready = [_Intent({'execute_at': COMMIT}) for _ in range(4)]
    ran = []

    def due_jobs(*, now, limit, execution=False, firestore_client=None):
        return (ready if execution else proofs)[:limit]

    monkeypatch.setattr(late_sweeps, 'due_jobs', due_jobs)
    monkeypatch.setattr(late_sweeps, '_run', lambda _client, event, _now: ran.append(event) or 'superseded')
    monkeypatch.setattr(late_sweeps, 'lever_enabled', lambda _name: True)
    monkeypatch.setattr(late_sweeps, 'observe_post_window_pending', lambda *_args: None)
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), proof_limit=50)
    # The capped execution pass, then nine proofs; the proof-listed execute row is left to execution.
    assert counts == {'superseded': 13}
    assert ran == ready + proofs[:9]


def test_proof_stage_stops_at_its_budget(monkeypatch):
    proofs = [_Intent({'due_at': COMMIT}) for _ in range(5)]
    clock = iter([0.0, 0.0, 1.0, 2.5, 99.0, 99.0])
    monkeypatch.setattr(late_sweeps.time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(late_sweeps, 'due_jobs', lambda **kwargs: [] if kwargs.get('execution') else proofs)
    monkeypatch.setattr(late_sweeps, '_run', lambda *_args: 'superseded')
    monkeypatch.setattr(late_sweeps, 'lever_enabled', lambda _name: False)
    monkeypatch.setattr(late_sweeps, 'observe_post_window_pending', lambda *_args: None)
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), budget_seconds=2)
    assert counts == {'superseded': 2}
