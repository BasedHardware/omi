"""Scope proof past Firestore's one-hour version window, and proof-stage drain volume (SCA-6348)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from google.api_core.exceptions import FailedPrecondition
import pytest

from database import batch_privacy_late_sweeps as late_sweeps

COMMIT = datetime(2026, 11, 30, 12, 17, 44, 269644, tzinfo=timezone.utc)
MINUTE = datetime(2026, 11, 30, 12, 18, tzinfo=timezone.utc)
ERASURE_ON = '{"bpp_late_erasure_execute":100}'


class _Client:
    def collection(self, name):
        return _Ref(name)

    def document(self, path):
        return _Ref(path)


class _Ref:
    current = None

    def __init__(self, path):
        self.path = path

    def get(self, **_kwargs):
        return _Ref.current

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


@pytest.mark.parametrize('marked,age,accepted', [(False, 6, False), (False, 7, True), (True, 8, False)])
def test_legacy_history_expiry_schedules_execution(monkeypatch, marked, age, accepted):
    now = COMMIT + timedelta(days=age)
    intent = _Intent(
        {
            'uid': 'uid',
            'reason': 'recording_policy',
            'conversation_id': '',
            'changed_at': COMMIT,
            'due_at': COMMIT,
            'scope_history_required': marked,
        }
    )
    certified = []
    monkeypatch.setattr(late_sweeps, '_certify_scope', lambda *args: certified.append(args) or 'checked_history')

    result = late_sweeps._run(_Client(), intent, now)

    if accepted:
        assert result == 'scope_verified'
        assert not certified
        (changes,) = intent.updates
        assert changes['scope_verified'] is True
        assert changes['scope_proof'] == 'legacy_history_expired'
        assert changes['execute_at'] == now
        assert changes['due_at'] is late_sweeps.firestore.DELETE_FIELD
    else:
        assert result == 'checked_history'
        assert certified and not intent.updates


def test_proof_stage_drains_past_the_destructive_cap(monkeypatch):
    proofs = [_Intent({'due_at': COMMIT}) for _ in range(9)] + [_Intent({'due_at': COMMIT, 'execute_at': COMMIT})]
    ready = [_Intent({'execute_at': COMMIT}) for _ in range(4)]
    ran = []

    def due_jobs(*, now, limit, execution=False, firestore_client=None, after=None):
        return (ready if execution else proofs)[:limit]

    monkeypatch.setattr(late_sweeps, 'due_jobs', due_jobs)
    monkeypatch.setattr(late_sweeps, '_run', lambda _client, event, _now: ran.append(event) or 'superseded')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    monkeypatch.setattr(late_sweeps, 'observe_post_window_pending', lambda *_args: None)
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), proof_limit=50)
    # The execution pass, then nine proofs; the proof-listed execute row is left to execution.
    assert counts == {'superseded': 13}
    assert ran == ready + proofs[:9]


def test_proof_stage_stops_at_its_budget(monkeypatch):
    proofs = [_Intent({'due_at': COMMIT}) for _ in range(5)]
    clock = iter([0.0, 0.0, 1.0, 2.5])
    monkeypatch.setattr(late_sweeps, '_clock', lambda: next(clock))
    monkeypatch.setattr(late_sweeps, 'due_jobs', lambda **kwargs: [] if kwargs.get('execution') else proofs)
    monkeypatch.setattr(late_sweeps, '_run', lambda *_args: 'superseded')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    monkeypatch.setattr(late_sweeps, 'observe_post_window_pending', lambda *_args: None)
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), budget_seconds=2)
    assert counts == {'superseded': 2}


@pytest.fixture(autouse=True)
def _no_census(monkeypatch):
    monkeypatch.setattr(late_sweeps, '_publish_backlog', lambda *_args: None)
    monkeypatch.setattr(late_sweeps, 'observe_post_window_pending', lambda *_args: None)


def test_whole_minute_accept_supersedes_and_deletes_the_intent(monkeypatch):
    # F6: an intent past the version window, a later write in its commit minute
    # and no batch lane at that minute settles as superseded in a reconcile tick.
    old = datetime.now(timezone.utc) - timedelta(days=2)
    intent = _Intent(
        {'uid': 'uid', 'reason': 'recording_policy', 'conversation_id': 'c1', 'changed_at': old, 'due_at': old},
        create_time=old,
    )
    _Ref.current = _snap({'private_cloud_sync_enabled': True}, update_time=datetime.now(timezone.utc))
    minute = _snap(
        {'private_cloud_sync_enabled': True},
        update_time=old + timedelta(seconds=1),
        create_time=old - timedelta(days=1),
    )
    reads = _history(monkeypatch, minute, _snap({'data_protection_level': 'standard'}))
    monkeypatch.setattr(late_sweeps, 'due_jobs', lambda **kwargs: [] if kwargs.get('execution') else [intent])
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client())
    assert counts == {'superseded': 1}
    assert intent.updates == ['deleted']
    assert reads and all(read[2].second == 0 and read[2].microsecond == 0 for read in reads)


def test_ambiguous_history_parks_the_intent_recoverably():
    intent = _Intent({'due_at': COMMIT})
    error = late_sweeps.PermanentSweepError('scope_history_ambiguous')
    assert late_sweeps._intent_failure(intent, COMMIT, error, 'due_at') == 'proof_unresolved'
    (changes,) = intent.updates
    assert changes['proof_unresolved_cause'] == 'scope_history_ambiguous'
    assert changes['proof_unresolved_at'] == COMMIT
    assert changes['due_at'] == COMMIT + late_sweeps.LEGACY_HISTORY_RETENTION
    assert 'dead_letter_error' not in changes and 'dead_lettered_at' not in changes


def test_unavailable_history_retries_then_parks():
    error = late_sweeps.PermanentSweepError('scope_history_unavailable')
    assert late_sweeps._intent_failure(_Intent({'due_at': COMMIT}), COMMIT, error, 'due_at') == 'retry'
    last = _Intent({'due_at': COMMIT, 'permanent_attempts': late_sweeps.DEFAULT_PERMANENT_ATTEMPTS - 1})
    assert late_sweeps._intent_failure(last, COMMIT, error, 'due_at') == 'proof_unresolved'
    assert 'dead_letter_error' not in last.updates[0]


def test_other_permanent_errors_still_dead_letter():
    last = _Intent({'due_at': COMMIT, 'permanent_attempts': late_sweeps.DEFAULT_PERMANENT_ATTEMPTS - 1})
    error = late_sweeps.PermanentSweepError('malformed_intent')
    assert late_sweeps._intent_failure(last, COMMIT, error, 'due_at') == 'dead_lettered'


class _Live(_Intent):
    """An execution intent whose reference re-reads its current snapshot."""

    def __init__(self, data):
        super().__init__(data)
        self.exists = True
        self.reference = SimpleNamespace(update=self._update, delete=self._delete, get=lambda: self)


def test_execution_continues_an_intent_within_its_budget(monkeypatch):
    intent = _Live({'reason': 'account_deleted', 'execute_at': COMMIT})
    outcomes = iter(['progress', 'progress', 'completed'])
    monkeypatch.setattr(late_sweeps, 'due_jobs', lambda **kwargs: [intent] if kwargs.get('execution') else [])
    monkeypatch.setattr(late_sweeps, '_run', lambda *_args: next(outcomes))
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client())
    assert counts == {'progress': 2, 'completed': 1}


def test_execution_stops_continuing_at_its_budget(monkeypatch):
    intent = _Live({'reason': 'account_deleted', 'execute_at': COMMIT})
    clock = iter([0.0, 0.0, 1.0, 30.0, 30.0, 30.0])
    monkeypatch.setattr(late_sweeps, '_clock', lambda: next(clock))
    monkeypatch.setattr(late_sweeps, 'due_jobs', lambda **kwargs: [intent] if kwargs.get('execution') else [])
    monkeypatch.setattr(late_sweeps, '_run', lambda *_args: 'progress')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    counts = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), execute_budget_seconds=5)
    assert counts == {'progress': 2}


def test_execution_can_be_restricted_to_account_deletions(monkeypatch):
    rows = [_Intent({'reason': reason, 'execute_at': COMMIT}) for reason in ('recording_policy', 'account_deleted')]
    ran, limits = [], []

    def due_jobs(*, now, limit, execution=False, firestore_client=None, after=None):
        limits.append((execution, limit))
        return rows if execution else []

    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', 'account_deleted')
    monkeypatch.setattr(late_sweeps, 'due_jobs', due_jobs)
    monkeypatch.setattr(late_sweeps, '_run', lambda _client, event, _now: ran.append(event) or 'completed')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client())
    assert ran == [rows[1]]
    assert (True, late_sweeps.RESTRICTED_EXECUTE_SCAN) in limits


def _owners(share):
    """Two owner ids on either side of ``share`` for the execute lever's stable uid cohort."""
    inside = outside = None
    for n in range(10_000):
        uid = f'owner-{n}'
        if late_sweeps.lever_enabled(late_sweeps.EXECUTE_LEVER, uid):
            inside = inside or uid
        else:
            outside = outside or uid
        if inside and outside:
            return inside, outside
    raise AssertionError('no split')


def test_partial_share_executes_only_its_owners(monkeypatch):
    # SCA-6348 ramp: a share between 0 and 100 selects owners by a stable uid hash.
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_late_erasure_execute":10}')
    inside, outside = _owners(10)
    rows = [_Intent({'uid': uid, 'reason': 'account_deleted', 'execute_at': COMMIT}) for uid in (outside, inside)]
    ran, run = [], late_sweeps._run
    monkeypatch.setattr(late_sweeps, 'due_jobs', lambda **kwargs: rows if kwargs.get('execution') else [])
    monkeypatch.setattr(late_sweeps, '_run', lambda _client, event, _now: ran.append(event) or 'completed')
    late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), limit=1)
    # The skipped owner does not use the one execution slot.
    assert ran == [rows[1]]
    # A continuation or re-drive for an owner outside the share pauses before any read.
    paused = _Intent(
        {'uid': outside, 'reason': 'account_deleted', 'conversation_id': '', 'changed_at': COMMIT, 'execute_at': COMMIT}
    )
    assert run(_Client(), paused, COMMIT + timedelta(days=1)) == 'paused'


def test_filtered_execution_pages_past_a_skipped_head(monkeypatch):
    # 500 recording rows at the head no longer hide the deleted-account row behind them.
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', 'account_deleted')
    size = late_sweeps.RESTRICTED_EXECUTE_SCAN
    head = [_Intent({'uid': 'u', 'reason': 'recording_policy', 'execute_at': COMMIT}) for _ in range(size)]
    wanted = _Intent({'uid': 'u', 'reason': 'account_deleted', 'execute_at': COMMIT})
    for index, event in enumerate(head):
        event.id = f'a-skipped-{index:04d}'
    wanted.id = 'z-admitted'
    rows = head + [wanted]
    ran = []

    def cursor_key(event):
        return event.to_dict()['execute_at'], event.id

    def due_jobs(*, now, limit, execution=False, firestore_client=None, after=None):
        if not execution:
            return []
        assert limit == size
        remaining = sorted(rows, key=cursor_key)
        if after is not None:
            cursor = cursor_key(after)
            remaining = [event for event in remaining if cursor_key(event) > cursor]
        return remaining[:limit]

    monkeypatch.setattr(late_sweeps, 'due_jobs', due_jobs)
    monkeypatch.setattr(late_sweeps, '_run', lambda _client, event, _now: ran.append(event) or 'completed')
    late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client())
    assert ran == [wanted]


def test_filtered_execution_scan_is_bounded(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', 'account_deleted')
    calls = []

    def due_jobs(*, now, limit, execution=False, firestore_client=None, after=None):
        if not execution:
            return []
        calls.append(after)
        return [_Intent({'uid': 'u', 'reason': 'recording_policy', 'execute_at': COMMIT}) for _ in range(limit)]

    monkeypatch.setattr(late_sweeps, 'due_jobs', due_jobs)
    monkeypatch.setattr(late_sweeps, '_run', lambda *_args: pytest.fail('nothing is admitted'))
    late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client())
    assert len(calls) == late_sweeps.RESTRICTED_EXECUTE_PAGES


@pytest.mark.parametrize(
    'levers,reasons,scan',
    [
        ('{"bpp_late_erasure_execute":100}', None, 3),
        ('{"bpp_late_erasure_execute":10}', None, late_sweeps.RESTRICTED_EXECUTE_SCAN),
        ('{"bpp_late_erasure_execute":100}', 'account_deleted', late_sweeps.RESTRICTED_EXECUTE_SCAN),
    ],
)
def test_execution_scan_widens_only_when_filtered(monkeypatch, levers, reasons, scan):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', levers)
    if reasons:
        monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', reasons)
    else:
        monkeypatch.delenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', raising=False)
    limits = []

    def due_jobs(*, now, limit, execution=False, firestore_client=None, after=None):
        if execution:
            limits.append(limit)
        return []

    monkeypatch.setattr(late_sweeps, 'due_jobs', due_jobs)
    late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client(), limit=3)
    assert limits == [scan]


@pytest.mark.parametrize('levers', ['{}', '{"bpp_late_erasure_execute":0}'])
def test_closed_lever_skips_the_execution_scan(monkeypatch, levers):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', levers)
    monkeypatch.setattr(
        late_sweeps,
        'due_jobs',
        lambda **kwargs: pytest.fail('no execution scan') if kwargs.get('execution') else [],
    )
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=_Client()) == {}


def test_partial_share_keeps_the_delayed_conversation_purge_closed(monkeypatch):
    # The conversation purge checks the lever without an owner key, so only 100 opens it.
    from database import conversation_batch_purge_jobs as purge_jobs
    from utils.conversations import deletion_batch_purge

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_late_erasure_execute":99}')
    assert purge_jobs.lever_enabled(late_sweeps.EXECUTE_LEVER) is False
    assert deletion_batch_purge.lever_enabled(late_sweeps.EXECUTE_LEVER) is False
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', ERASURE_ON)
    assert purge_jobs.lever_enabled(late_sweeps.EXECUTE_LEVER) is True


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def where(self, *, filter):
        field, op, value = filter.field_path, filter.op_string, filter.value
        test = {
            '<=': lambda row: field in row.data and row.data[field] <= value,
            '>=': lambda row: field in row.data and row.data[field] >= value,
            '==': lambda row: row.data.get(field) == value,
        }[op]
        return _Query([row for row in self.rows if test(row)])

    def order_by(self, field):
        return _Query(sorted(self.rows, key=lambda row: row.data[field]))

    def limit(self, n):
        return _Query(self.rows[:n])

    def stream(self, **_kwargs):
        return iter(self.rows)

    def count(self):
        return SimpleNamespace(get=lambda **_kwargs: [[SimpleNamespace(value=len(self.rows))]])


def test_backlog_census_is_exact_and_ages_the_oldest_rows():
    now = COMMIT + timedelta(hours=30)
    rows = [_Intent({'due_at': now - timedelta(minutes=minutes)}) for minutes in (1, 7)]
    rows += [_Intent({'due_at': now + timedelta(minutes=1)})]  # not yet due
    rows += [
        _Intent({'reason': 'account_deleted', 'execute_at': now - timedelta(minutes=3), 'changed_at': COMMIT}),
        _Intent({'reason': 'account_deleted', 'dead_lettered_at': now, 'changed_at': COMMIT - timedelta(days=9)}),
        _Intent({'proof_unresolved_at': now, 'proof_unresolved_cause': 'scope_history_ambiguous'}),
    ]
    client = SimpleNamespace(collection=lambda _name: _Query(rows))
    census = late_sweeps.late_sweep_backlog(now=now, firestore_client=client)
    assert census == {
        'proof_due': 2,
        'proof_oldest_due_age_seconds': 420.0,
        'execution_due': 1,
        'execution_oldest_due_age_seconds': 180.0,
        'unresolved_proofs': 1,
        # The dead-lettered deletion is not pending; dead-letter stock alerts on it.
        'account_deleted_oldest_age_seconds': 30 * 3600.0,
    }


@pytest.mark.parametrize(
    'decision,data,expected',
    [
        ('retry', {}, 'due_at'),
        ('retry', {'scope_verified': True}, 'execute_at'),
        ('erase', {}, 'execute_at'),
    ],
)
def test_unresolved_proofs_can_be_re_driven(decision, data, expected):
    row = _Intent({**data, 'proof_unresolved_at': COMMIT, 'proof_unresolved_cause': 'scope_history_ambiguous'})
    client = SimpleNamespace(collection=lambda _name: _Query([row]))
    kwargs = {'cause': 'scope_history_ambiguous', 'decision': decision, 'firestore_client': client}
    assert late_sweeps.resolve_unresolved_proofs(**kwargs) == 1
    assert row.updates == []  # dry run by default
    assert late_sweeps.resolve_unresolved_proofs(**kwargs, dry_run=False) == 1
    (changes,) = row.updates
    assert expected in changes
    if decision == 'erase':
        assert changes['scope_verified'] is True and changes['scope_proof'] == 'operator'
