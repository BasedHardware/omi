"""#28410: parked, never-attempted language holds go back to ordinary language recovery."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from prometheus_client import REGISTRY

from config.batch_language_recovery import parked_recovery_scope
from database.batch_pipeline_quarantine_recovery import RECOVERY_PARKED_LANGUAGE_CURSOR, parked_language_candidates
from tests.unit.test_batch_language_recovery import WORDS, guarded
from tests.unit.test_batch_pipeline_quarantine_recovery import legacy_dependencies, row, setup  # noqa: F401
from utils.batch_pipeline import quarantine_recovery as module

DAY = 86400.0
NOW = 100 * DAY
STAGED = 'gs://based-hardware-batch-pipeline-staging/synthetic.enc#1'
SESSION_STAGED = 'gs://based-hardware-batch-pipeline-staging/session-staging/synthetic.enc#1'
GUARD = {'stage': 'validation', 'reason': 'unsupported_language'}
SWITCH = 'BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_ENABLED'
OWNERS = 'BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_OWNERS'
UNITS = 'BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_UNITS'
SPENT = {'epoch': 1, 'token': 'a' * 32, 'privacy_generation': 0}


def parked_job(job, *, staged_days=12.0, reason=GUARD, audio_uri=STAGED):
    job.update(
        audio_uri=audio_uri,
        enqueued_at=NOW - staged_days * DAY,
        quarantined_at=NOW - 11 * DAY,
        state='quarantine_parked',
        recovery_state='parked',
        quarantine_parked_at=NOW - 6 * DAY,
        held_deadline_at=NOW - 3 * DAY,
        worker_failure=dict(reason),
    )
    return job


def jobs_page(client, namespace, owner_id, limit, *, after_id=None):
    """The real query's filters, document order, cursor and limit over the strict fake's rows."""
    rows = sorted(
        (key[1], job)
        for key, job in client.rows.items()
        if key[:1] == (f'{namespace}_jobs',)
        and job.get('state') == 'quarantine_parked'
        and (owner_id is None or job.get('owner_id') == owner_id)
        and (after_id is None or key[1] > after_id)
    )
    return [(sid, job.get('owner_id')) for sid, job in rows[:limit]]


@pytest.fixture
def parked(setup, monkeypatch):  # noqa: F811
    client, _, binding, _, stt, recovery = setup
    for name in (SWITCH, OWNERS, UNITS, 'BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', raising=False)
    parked_job(row(client))
    recovery.clock = lambda: NOW
    query = Mock(
        side_effect=lambda _client, namespace, owner, limit, *, after_id=None: jobs_page(
            client, namespace, owner, limit, after_id=after_id
        )
    )
    monkeypatch.setattr(module, 'parked_language_candidates', query)
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[]))
    monkeypatch.setattr(module, 'fresh_recovery_candidates', Mock(return_value=[]))
    recovery.dispatch = Mock(return_value='queued')
    return SimpleNamespace(client=client, owner=binding.owner_id, recovery=recovery, query=query, stt=stt)


def switch_on(monkeypatch, *, owners='', units=''):
    monkeypatch.setenv(SWITCH, 'true')
    monkeypatch.setenv(OWNERS, owners)
    monkeypatch.setenv(UNITS, units)


def counted(lane, outcome):
    return (
        REGISTRY.get_sample_value(
            'omi_batch_pipeline_parked_language_recovery_total', {'lane': lane, 'outcome': outcome}
        )
        or 0.0
    )


def test_parked_language_unit_without_an_attempt_goes_to_recovery(parked, monkeypatch):
    switch_on(monkeypatch, owners=parked.owner)
    before = counted('parked', 'queued')
    parked.recovery.sweep()
    job = row(parked.client)
    assert (job['state'], job['recovery_state']) == ('quarantined', 'held')
    assert job['language_unparked_at'] == NOW and 'quarantine_parked_at' not in job
    assert job['service_recovery'] is True
    # A full window before the held dead letter can take it, and the audio stays where it was.
    assert job['held_deadline_at'] == NOW + 7 * DAY and job['audio_uri'] == STAGED
    parked.recovery.dispatch.assert_called_once_with('bad', parked.owner)
    assert counted('parked', 'queued') - before == 1
    # Back in recovery, the ordinary intent fence takes over: no Parakeet requeue, no new state.
    assert parked.recovery.protocol.prepare('bad', parked.owner, NOW)['recovery_state'] == 'prepared'
    assert 'held_requeued_at' not in row(parked.client)
    parked.stt.assert_not_called()


@pytest.mark.parametrize('modulate_words', [True, False])
def test_unparked_unit_runs_the_existing_language_recovery(
    setup, monkeypatch, legacy_dependencies, modulate_words  # noqa: F811
):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies)
    parked_job(row(client))
    recovery.clock = lambda: NOW
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[]))
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', 'false')
    switch_on(monkeypatch, units='bad')
    if modulate_words:
        modulate.return_value = (WORDS, 'ja')
    else:
        soniox.return_value = (WORDS, 'ja')
    recovery.sweep()
    # Modulate on the whole unit, then Soniox only after an empty answer on this 5 s unit; no GPU requeue.
    job = row(client)
    assert job['state'] == 'result_ready' and 'held_requeued_at' not in job
    assert job['recovery']['provider'] == 'modulate'
    assert job['recovery']['recognizers']['modulate']['word_count'] == (1 if modulate_words else 0)
    assert ('soniox' in job['recovery']['recognizers']) is not modulate_words
    modulate.assert_called_once()
    assert soniox.call_count == (0 if modulate_words else 1)


def test_scope_is_the_listed_owner_only(parked, monkeypatch):
    switch_on(monkeypatch, owners='synthetic-other')
    parked.recovery.sweep()
    # Only the listed owner's parked rows are read; this owner's unit stays parked.
    assert parked.query.call_args.args[2] == 'synthetic-other'
    assert row(parked.client)['state'] == 'quarantine_parked'
    parked.recovery.dispatch.assert_not_called()
    # A row that reached the pass under another owner is refused before any write.
    assert parked.recovery._recover_parked('bad', 'synthetic-other', NOW) == 'ineligible'
    assert row(parked.client)['state'] == 'quarantine_parked'


def test_unit_scope_takes_only_the_listed_unit(parked, monkeypatch):
    switch_on(monkeypatch, units='bad')
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantined'
    parked.query.assert_not_called()
    parked.recovery.dispatch.assert_called_once_with('bad', parked.owner)


@pytest.mark.parametrize(
    'marker',
    [
        {**SPENT, 'started_at': 1.0, 'provider': 'modulate', 'settled_at': 2.0},
        {**SPENT, 'recognizers': {'soniox': {'provider': 'soniox', 'outcome': 'empty', 'word_count': 0}}},
        {**SPENT, 'refusal': {'reason': 'independent_duration_limit'}, 'settled_at': 2.0},
    ],
)
def test_parked_unit_that_already_had_an_attempt_is_untouched(parked, monkeypatch, marker):
    switch_on(monkeypatch, owners=parked.owner)
    row(parked.client)['recovery'] = marker
    before = dict(row(parked.client))
    parked.recovery.sweep()
    assert row(parked.client) == before
    parked.recovery.dispatch.assert_not_called()


def test_parked_unit_with_a_paid_redrive_is_untouched(parked, monkeypatch):
    switch_on(monkeypatch, owners=parked.owner)
    row(parked.client)['speech_redrive'] = {'state': 'failed_held', 'provider': 'soniox'}
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantine_parked'
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize('reason', ['empty_asr', 'word_clock', 'no_owned_words'])
def test_other_parked_reasons_are_untouched(parked, monkeypatch, reason):
    switch_on(monkeypatch, owners=parked.owner)
    parked_job(row(parked.client), reason={'stage': 'validation', 'reason': reason})
    before = dict(row(parked.client))
    parked.recovery.sweep()
    assert row(parked.client) == before
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize(
    'env',
    [{}, {SWITCH: 'false', OWNERS: 'synthetic-owner'}, {SWITCH: 'yes', OWNERS: 'synthetic-owner'}, {SWITCH: 'true'}],
)
def test_kill_switch_and_empty_scope_read_and_change_nothing(parked, monkeypatch, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert parked_recovery_scope() is None
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantine_parked'
    parked.query.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize(
    'audio_uri,staged_days,revived',
    [
        # Kept owners/ input has no age limit (#27930).
        (STAGED, 58.99, True),
        (STAGED, 59.0, True),
        (STAGED, 61.0, True),
        # session-staging/ is the one prefix the bucket still deletes by age.
        (SESSION_STAGED, 58.99, True),
        (SESSION_STAGED, 59.0, False),
        (SESSION_STAGED, 61.0, False),
    ],
)
def test_only_age_deleted_inputs_at_day_59_are_skipped(parked, monkeypatch, audio_uri, staged_days, revived):
    switch_on(monkeypatch, owners=parked.owner)
    parked_job(row(parked.client), staged_days=staged_days, audio_uri=audio_uri)
    parked.recovery.sweep()
    assert row(parked.client)['state'] == ('quarantined' if revived else 'quarantine_parked')
    assert parked.recovery.dispatch.called is revived


def test_pass_takes_an_eighth_of_the_dispatch_batch_and_continues_after_its_last_row(parked, monkeypatch):
    template = dict(row(parked.client))
    for index in range(5):
        sid = f'unit-{index}'
        parked.client.rows[('batch_pipeline_prod_jobs', sid)] = {**template, 'segment_id': sid}
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    switch_on(monkeypatch, owners=parked.owner)
    parked.recovery.sweep()
    assert parked.query.call_args.kwargs == {'limit': 2, 'after_id': None}
    parked.recovery.sweep()
    assert parked.query.call_args.kwargs == {'limit': 2, 'after_id': 'unit-1'}


def test_a_failed_page_leaves_the_walk_alone(parked, monkeypatch):
    switch_on(monkeypatch, owners=parked.owner)
    parked.query.side_effect = RuntimeError('synthetic')
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantine_parked'
    assert ('batch_pipeline_prod_control', RECOVERY_PARKED_LANGUAGE_CURSOR) not in parked.client.rows


def other_parked_rows(parked, count):
    """Parked rows of the owner that are not language holds: every pass reads them as ineligible."""
    template = dict(row(parked.client))
    for index in range(count):
        sid = f'a-other-{index}'
        parked.client.rows[('batch_pipeline_prod_jobs', sid)] = parked_job(
            {**template, 'segment_id': sid}, reason={'stage': 'validation', 'reason': 'empty_asr'}
        )


def new_leader(parked):
    """The sweep moving to a fresh instance: same store, nothing kept in memory."""
    leader = module.QuarantineRecovery(
        parked.recovery.store, parked.recovery.artifacts, stt=parked.stt, clock=lambda: NOW
    )
    leader.dispatch = Mock(return_value='queued')
    return leader


def test_a_new_leader_resumes_the_owner_page_after_the_rows_already_walked(parked, monkeypatch):
    other_parked_rows(parked, 4)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    switch_on(monkeypatch, owners=parked.owner)
    parked.recovery.sweep()
    assert parked.query.call_args.kwargs == {'limit': 2, 'after_id': None}
    leader = new_leader(parked)
    leader.sweep()
    assert parked.query.call_args.kwargs == {'limit': 2, 'after_id': 'a-other-1'}
    new_leader(parked).sweep()
    assert parked.query.call_args.kwargs == {'limit': 2, 'after_id': 'a-other-3'}
    assert row(parked.client)['state'] == 'quarantined'


def test_a_changed_owner_scope_starts_its_page_from_the_first_row(parked, monkeypatch):
    other_parked_rows(parked, 4)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    switch_on(monkeypatch, owners=parked.owner)
    parked.recovery.sweep()
    assert stored_position(parked) == (0, 'a-other-1')
    switch_on(monkeypatch, owners=f'{parked.owner},another-owner')
    parked.query.reset_mock()
    new_leader(parked).sweep()
    # The stale position (index 0, 'a-other-1') would otherwise apply to the new scope's first owner.
    assert pages(parked)[0] == ('another-owner', None)


def pages(parked):
    """(owner, after_id) of every page read since the last reset."""
    return [(call.args[2], call.kwargs['after_id']) for call in parked.query.call_args_list]


def parked_rows_of(parked, owner, *ids):
    """Parked rows of another owner that every pass reads as ineligible."""
    template = dict(row(parked.client))
    for sid in ids:
        parked.client.rows[('batch_pipeline_prod_jobs', sid)] = parked_job(
            {**template, 'segment_id': sid, 'owner_id': owner}, reason={'stage': 'validation', 'reason': 'empty_asr'}
        )


def handoff(parked, monkeypatch, owners):
    """One pass on a fresh leader with ``owners`` listed: the pages it read and the rows they returned."""
    switch_on(monkeypatch, owners=owners)
    parked.query.reset_mock()
    read, inner = [], parked.query.side_effect
    parked.query.side_effect = lambda *args, **kwargs: read.append(inner(*args, **kwargs)) or read[-1]
    try:
        new_leader(parked).sweep()
    finally:
        parked.query.side_effect = inner
    return pages(parked), [sid for page in read for sid, _ in page]


def stored_position(parked):
    after = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_LANGUAGE_CURSOR)]['after']
    return after['index'], after['id']


def test_leaders_walk_owner_by_owner_and_wrap_to_reach_rows_behind_the_cursor(parked, monkeypatch):
    parked_rows_of(parked, 'a-owner', 'p-a-0', 'p-a-1')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    both = f'{parked.owner},a-owner'
    assert handoff(parked, monkeypatch, both) == ([('a-owner', None)], ['p-a-0', 'p-a-1'])
    assert stored_position(parked) == (0, 'p-a-1')
    # A reordered list is the same scope: the next leader resumes after owner 0's last row, then owner 1.
    read = handoff(parked, monkeypatch, f'a-owner,{parked.owner}')
    assert read == ([('a-owner', 'p-a-1'), (parked.owner, None)], ['bad'])
    assert row(parked.client)['state'] == 'quarantined'
    # After the last owner the walk wraps to owner 0's first row, so a row added behind the cursor is read.
    assert stored_position(parked) == (0, None)
    parked_rows_of(parked, 'a-owner', 'p-a-00')
    assert handoff(parked, monkeypatch, both) == ([('a-owner', None)], ['p-a-0', 'p-a-00'])


def test_an_all_owner_scope_resumes_its_document_order_on_a_new_leader(parked, monkeypatch):
    parked_rows_of(parked, 'a-owner', 'p-a-0', 'p-a-1')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    assert handoff(parked, monkeypatch, '*') == ([(None, None)], ['bad', 'p-a-0'])
    # '*' takes every owner, so a list that also names an owner is the same scope.
    assert handoff(parked, monkeypatch, '*,a-owner') == ([(None, 'p-a-0')], ['p-a-1'])


def test_an_empty_stored_row_id_starts_the_owner_over(parked, monkeypatch):
    other_parked_rows(parked, 4)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')
    switch_on(monkeypatch, owners=parked.owner)
    parked.recovery.sweep()
    key = ('batch_pipeline_prod_control', RECOVERY_PARKED_LANGUAGE_CURSOR)
    stored = parked.client.rows[key]
    parked.client.rows[key] = {**stored, 'after': {**stored['after'], 'id': ''}}
    assert handoff(parked, monkeypatch, parked.owner)[0] == [(parked.owner, None)]


def held_language_unit(client, **changes):
    job = parked_job(row(client))
    job.update(state='quarantined', recovery_state='held', **changes)
    job.pop('quarantine_parked_at')
    return job


@pytest.fixture
def walk(parked, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '600')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', '172800')
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[('bad', parked.owner)]))
    return parked


def test_walk_sends_an_aged_unattempted_language_hold_to_recovery_instead_of_parking(walk):
    held_language_unit(walk.client)
    before = counted('walk', 'queued')
    assert walk.recovery.sweep() == {'queued': 1}
    walk.recovery.dispatch.assert_called_once_with('bad', walk.owner)
    assert row(walk.client)['state'] == 'quarantined'
    assert counted('walk', 'queued') - before == 1


@pytest.mark.parametrize(
    'change',
    [
        {'worker_failure': {'stage': 'validation', 'reason': 'empty_asr'}},
        {'recovery': {**SPENT, 'started_at': 1.0, 'provider': 'modulate', 'settled_at': 2.0}},
        {'audio_uri': SESSION_STAGED, 'enqueued_at': NOW - 59 * DAY},
    ],
)
def test_walk_still_parks_every_other_aged_hold(walk, change):
    held_language_unit(walk.client, **change)
    outcome = walk.recovery.sweep()
    walk.recovery.dispatch.assert_not_called()
    # A day-59 session-staging input cannot be parked either: it stays held for the input-expiry rule.
    expected = 'held' if 'enqueued_at' in change else 'parked'
    assert outcome == {expected: 1}


def test_walk_sends_a_kept_input_past_day_59_to_recovery(walk):
    held_language_unit(walk.client, enqueued_at=NOW - 61 * DAY)
    assert walk.recovery.sweep() == {'queued': 1}
    walk.recovery.dispatch.assert_called_once_with('bad', walk.owner)


def test_walk_parks_a_language_hold_whose_recorded_recovery_is_off(walk, monkeypatch):
    held_language_unit(walk.client)
    policy = SimpleNamespace(recovery_enabled=False, policy_id='synthetic')
    monkeypatch.setattr(module, 'load_stage_policy', lambda *_: (row(walk.client), policy))
    assert walk.recovery.sweep() == {'parked': 1}
    walk.recovery.dispatch.assert_not_called()


class _ParkedQuery:
    """Evaluates the equality filters, __name__ order, cursor, projection and limit of the parked page."""

    def __init__(self, docs, filters=(), after=None, count=None, fields=None):
        self.docs, self.filters, self.after, self.count, self.fields = docs, filters, after, count, fields

    def _with(self, **changes):
        state = dict(filters=self.filters, after=self.after, count=self.count, fields=self.fields)
        return _ParkedQuery(self.docs, **{**state, **changes})

    def collection(self, _name):
        return self

    def where(self, field, op, value):
        assert op == '=='
        return self._with(filters=(*self.filters, (field, value)))

    def order_by(self, field):
        assert field == '__name__'
        return self

    def document(self, doc_id):
        return doc_id

    def start_after(self, cursor):
        return self._with(after=cursor['__name__'])

    def select(self, fields):
        return self._with(fields=tuple(fields))

    def limit(self, count):
        return self._with(count=count)

    def stream(self):
        rows = [
            SimpleNamespace(id=doc_id, to_dict=lambda data=data: {key: data[key] for key in self.fields})
            for doc_id, data in sorted(self.docs.items())
            if (self.after is None or doc_id > self.after) and all(data.get(f) == v for f, v in self.filters)
        ]
        return iter(rows[: self.count])


def test_parked_page_reads_parked_rows_of_one_owner_or_all_in_document_order():
    docs = {
        'a': {'owner_id': 'one', 'state': 'quarantine_parked'},
        'b': {'owner_id': 'two', 'state': 'quarantine_parked'},
        'c': {'owner_id': 'one', 'state': 'quarantined'},
        'd': {'owner_id': 'one', 'state': 'quarantine_parked'},
    }
    client = _ParkedQuery(docs)
    assert parked_language_candidates(client, 'ns', 'one', limit=8) == [('a', 'one'), ('d', 'one')]
    assert parked_language_candidates(client, 'ns', 'one', limit=8, after_id='a') == [('d', 'one')]
    assert parked_language_candidates(client, 'ns', None, limit=2) == [('a', 'one'), ('b', 'two')]


@pytest.mark.parametrize(
    'owners,units,expected',
    [
        (' a , b ,a', '', (('a', 'b'), ())),
        ('*', '', (('*',), ())),
        ('', 'u1,u2', ((), ('u1', 'u2'))),
        ('', ' , ', None),
    ],
)
def test_scope_parsing(monkeypatch, owners, units, expected):
    switch_on(monkeypatch, owners=owners, units=units)
    assert parked_recovery_scope() == expected
