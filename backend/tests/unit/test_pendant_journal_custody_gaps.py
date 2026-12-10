"""Custody gaps found in review of #27957: stuck journal erasure gates (F1), revoked journal generations (F2)."""

import hashlib

import pytest

from database import legal_holds
from database import pendant_journal_erasure as erasure
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key

UID = 'synthetic-owner'
OWNER = privacy_owner_key(UID)
NAME = hashlib.sha256(b'attempt').hexdigest()


def _stuck(kind_target):
    def stuck(uid, *, kind, firestore_client):
        return ('token-' + kind, kind_target[kind]) if kind in kind_target else None

    return stuck


def test_stuck_journal_erasure_is_reissued_then_released(monkeypatch):
    erased, released = [], []
    monkeypatch.setattr(
        legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': f'pendant-journal:archive:{OWNER}:{NAME}'})
    )
    monkeypatch.setattr(erasure, 'erase_versions', lambda storage, locator: erased.append((storage, locator.path)) or True)
    monkeypatch.setattr(
        legal_holds,
        'settle_stuck_remote_erasure',
        lambda uid, *, kind, token, firestore_client: released.append((kind, token)) or True,
    )
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket='archive-bucket', stage='dev') is True
    assert erased == [('archive-bucket', f'pendant-journal-v1/{OWNER}/{NAME}')]
    assert released == [('pendant_original_erasure', 'token-pendant_original_erasure')]


def test_account_wipe_gate_held_by_a_journal_erasure_is_also_settled(monkeypatch):
    released = []
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'account_deletion': f'pendant-journal:archive:{OWNER}:{NAME}'}))
    monkeypatch.setattr(erasure, 'erase_versions', lambda storage, locator: True)
    monkeypatch.setattr(
        legal_holds,
        'settle_stuck_remote_erasure',
        lambda uid, *, kind, token, firestore_client: released.append(kind) or True,
    )
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket='archive-bucket', stage='dev') is True
    assert released == ['account_deletion']


@pytest.mark.parametrize(
    'target',
    [
        'late-batch:batch_pipeline_dev:gs://other/object',  # another consumer's gate
        f'pendant-journal:archive:{"0" * 64}:{NAME}',  # a different owner's locator
        'pendant-journal:archive:not-hex:also-not-hex',  # malformed
        'pendant-journal:unknown:x',
    ],
)
def test_gates_held_for_other_targets_are_left_alone(monkeypatch, target):
    monkeypatch.setattr(legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': target}))
    monkeypatch.setattr(erasure, 'erase_versions', lambda *a: pytest.fail('re-issued a foreign erasure'))
    monkeypatch.setattr(legal_holds, 'settle_stuck_remote_erasure', lambda *a, **k: pytest.fail('released a foreign gate'))
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket='archive-bucket', stage='dev') is False


def test_unproven_reissue_keeps_the_gate_held(monkeypatch):
    monkeypatch.setattr(
        legal_holds, 'stuck_remote_erasure', _stuck({'pendant_original_erasure': f'pendant-journal:archive:{OWNER}:{NAME}'})
    )

    def timeout(storage, locator):
        raise TimeoutError('synthetic lost reply')

    monkeypatch.setattr(erasure, 'erase_versions', timeout)
    monkeypatch.setattr(legal_holds, 'settle_stuck_remote_erasure', lambda *a, **k: pytest.fail('released unproven'))
    assert erasure.settle_stuck_erasure(UID, client=object(), bucket='archive-bucket', stage='dev') is False


class _Ref:
    def __init__(self, row):
        self.row = row

    def get(self, transaction=None):
        row = self.row
        return type('Snap', (), {'to_dict': lambda self: dict(row)})()


class _Client:
    def __init__(self, job):
        self.job = job
        self.updates = []

    def collection(self, name):
        return type('Coll', (), {'document': lambda _, doc_id: _Ref(self.job)})()

    def transaction(self):
        client = self
        return type('Tx', (), {'update': lambda _, ref, update: client.updates.append(update)})()


def _quarantine(monkeypatch, job, journal_open):
    from database import batch_pipeline_recovery as recovery
    import database.pendant_journal_intake as journal

    monkeypatch.setattr(recovery.firestore, 'transactional', lambda operation: operation)
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', lambda *a, **k: None)
    monkeypatch.setattr(recovery.flow, 'stage_job', lambda *a, **k: None)
    monkeypatch.setattr(recovery, 'mirror_refresh', lambda *a, **k: None)

    def check(client, transaction, owner_id, generation):
        if generation is None:
            pytest.fail('read the journal for a non-journal job')
        if not journal_open:
            raise BatchPrivacyBlocked('recording_privacy_changed')

    monkeypatch.setattr(journal, 'check_journal_generation', check)
    client = _Client(job)
    return recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'segment', 10.0), client.updates


def test_revoked_journal_job_leaves_the_owner_merge(monkeypatch):
    job = {'state': 'provider_pending', 'owner_id': UID, 'privacy_generation': 1, 'journal_generation': 5, 'merge_pending': True}
    revoked, updates = _quarantine(monkeypatch, job, journal_open=False)
    assert revoked is True
    assert updates and updates[0]['state'] == 'privacy_blocked' and updates[0]['merge_pending'] is False


def test_open_journal_and_non_journal_jobs_are_not_quarantined(monkeypatch):
    job = {'state': 'leased', 'owner_id': UID, 'privacy_generation': 1, 'journal_generation': 5}
    assert _quarantine(monkeypatch, job, journal_open=True) == (False, [])
    plain = {'state': 'leased', 'owner_id': UID, 'privacy_generation': 1}
    assert _quarantine(monkeypatch, plain, journal_open=False) == (False, [])


class _Stop(Exception):
    pass


def _session(job):
    from types import SimpleNamespace

    from database.batch_pipeline_projection_session import ProjectionSession

    session = object.__new__(ProjectionSession)
    session.client = object()
    session.binding = SimpleNamespace(owner_id=UID)
    session.job = job
    return session


def test_projection_settles_a_revoked_journal_result_as_a_privacy_hold(monkeypatch):
    import database.pendant_journal_intake as journal
    from database import batch_pipeline_projection_session as projection
    from database.batch_pipeline_projection_privacy import HOLD_REASONS

    def closed(client, transaction, owner_id, generation):
        raise BatchPrivacyBlocked('recording_privacy_changed')

    monkeypatch.setattr(journal, 'check_journal_generation', closed)
    monkeypatch.setattr(projection, '_input_privacy_ids', lambda *a, **k: pytest.fail('ran account fences first'))
    with pytest.raises(BatchPrivacyBlocked) as refused:
        _session({'journal_generation': 5})._prepare_privacy(object())
    assert refused.value.reason in HOLD_REASONS


def test_projection_reads_no_journal_state_for_ordinary_results(monkeypatch):
    import database.pendant_journal_intake as journal
    from database import batch_pipeline_projection_session as projection

    monkeypatch.setattr(journal, 'check_journal_generation', lambda *a: pytest.fail('read the journal'))

    def stop(*a, **k):
        raise _Stop

    monkeypatch.setattr(projection, '_input_privacy_ids', stop)
    with pytest.raises(_Stop):
        _session({})._prepare_privacy(object())
