"""#28410: bounded, default-off recovery of parked never-attempted non-language empty_asr units."""

from copy import deepcopy
import time
from types import SimpleNamespace
from unittest.mock import ANY, Mock

import pytest
from google.api_core.exceptions import Aborted
from prometheus_client import REGISTRY

from config.batch_pipeline_empty_asr import (
    parked_empty_asr_max_per_hour,
    parked_empty_asr_owner_tag,
    parked_empty_asr_recovery_scope,
)
from database.batch_pipeline_legacy_period import LEGACY_ENQUEUED_BEFORE
from database.batch_pipeline_quarantine_recovery import (
    PARKED_EMPTY_ASR_SELECT_FIELDS,
    RECOVERY_PARKED_EMPTY_ASR_CURSOR,
    empty_asr_recovery_unattempted,
    parked_empty_asr_candidates,
)
from database.batch_pipeline_store import FirestoreTransaction
from tests.unit.test_batch_pipeline_quarantine_recovery import (
    row,
    setup,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from utils import play_billing
from utils.batch_pipeline import quarantine_recovery as module
from utils.batch_pipeline import upload_entitlement
from utils.batch_pipeline.contracts import vad_receipt
from utils.batch_pipeline.input_retention import TERMINAL_SECONDS
from utils.batch_pipeline.quarantine_recovery import QuarantineRecovery
from utils.observability.stt_cap_dispatch import DispatchPath

DAY = 86400.0
REAL_CLASSIFY = upload_entitlement.classify
NOW = 200 * DAY
SESSION_URI = 'gs://based-hardware-batch-pipeline-staging/session-staging/synthetic.enc#1'
KEPT_URI = 'gs://based-hardware-batch-pipeline-staging/owners/synthetic/unit/audio.enc#1'
EMPTY_ASR_FAILURE = {'stage': 'validation', 'reason': 'empty_asr'}
SWITCH = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED'
OWNERS = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_OWNERS'
UNITS = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_UNITS'
MAX_PER_HOUR = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_MAX_PER_HOUR'
CONTROL = ('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)
SPENT = {'epoch': 1, 'token': 'a' * 32, 'privacy_generation': 0}


def parked_empty_job(
    job, *, staged_days=12.0, uri=SESSION_URI, reason=EMPTY_ASR_FAILURE, vad_seconds: float | None = 1.5
):
    job.update(
        audio_uri=uri,
        enqueued_at=NOW - staged_days * DAY,
        quarantined_at=NOW - 11 * DAY,
        state='quarantine_parked',
        recovery_state='parked',
        quarantine_parked_at=NOW - 6 * DAY,
        held_deadline_at=NOW - 3 * DAY,
        worker_failure=dict(reason),
    )
    if vad_seconds is not None:
        duration = job.get('duration_seconds', 5)
        job['worker_vad_receipt'] = vad_receipt(uri, round(duration * 16000), vad_seconds)
    else:
        job.pop('worker_vad_receipt', None)
    return job


def jobs_page(client, namespace, limit, *, after_id=None):
    """Exact replica of parked_empty_asr_candidates over StrictFirestore's rows."""
    rows = sorted(
        (key[1], job)
        for key, job in client.rows.items()
        if key[:1] == (f'{namespace}_jobs',)
        and job.get('state') == 'quarantine_parked'
        and (after_id is None or key[1] > after_id)
    )
    return [
        (sid, {field: job[field] for field in PARKED_EMPTY_ASR_SELECT_FIELDS if field in job})
        for sid, job in rows[:limit]
    ]


@pytest.fixture
def parked(setup, monkeypatch):  # noqa: F811
    client, store, binding, artifacts, stt, recovery = setup
    for name in (
        SWITCH,
        OWNERS,
        UNITS,
        MAX_PER_HOUR,
        'BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS',
        'BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS',
        'BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED',
        'OMI_RELIABILITY_EXPERIMENTS',
    ):
        monkeypatch.delenv(name, raising=False)
    parked_empty_job(row(client))
    recovery.clock = lambda: NOW
    query = Mock(
        side_effect=lambda _client, namespace, limit=64, *, after_id=None: jobs_page(
            client, namespace, limit, after_id=after_id
        )
    )
    monkeypatch.setattr(module, 'parked_empty_asr_candidates', query)
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[]))
    monkeypatch.setattr(module, 'fresh_recovery_candidates', Mock(return_value=[]))
    monkeypatch.setattr(module, 'sync_allowed', Mock(return_value=True))
    monkeypatch.setattr(module.upload_entitlement, 'classify', Mock(return_value='paid'))
    recovery.dispatch = Mock(return_value='queued')
    return SimpleNamespace(
        client=client,
        store=store,
        owner=binding.owner_id,
        owner_tag=parked_empty_asr_owner_tag(binding.owner_id),
        artifacts=artifacts,
        stt=stt,
        recovery=recovery,
        query=query,
    )


def switch_on(monkeypatch, *, owners='', units='', max_per_hour=None):
    monkeypatch.setenv(SWITCH, 'true')
    monkeypatch.setenv(OWNERS, owners)
    monkeypatch.setenv(UNITS, units)
    if max_per_hour is not None:
        monkeypatch.setenv(MAX_PER_HOUR, str(max_per_hour))


def counted(outcome):
    return REGISTRY.get_sample_value('omi_batch_pipeline_parked_empty_asr_recovery_total', {'outcome': outcome}) or 0.0


@pytest.mark.parametrize(
    'env',
    [
        {},
        {SWITCH: 'false', OWNERS: '*'},
        {SWITCH: 'yes', OWNERS: '*'},
        {SWITCH: 'true'},
        {SWITCH: 'true', OWNERS: 'raw-uid-not-a-12char-tag'},
        {SWITCH: 'true', OWNERS: '*', MAX_PER_HOUR: '0'},
        {SWITCH: 'true', OWNERS: '*', MAX_PER_HOUR: '-5'},
        {SWITCH: 'true', OWNERS: '*', MAX_PER_HOUR: 'bad'},
    ],
)
def test_default_off_and_invalid_scope_perform_zero_reads_and_writes(parked, monkeypatch, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert parked_empty_asr_recovery_scope() is None
    before_rows = deepcopy(parked.client.rows)
    seen_reads = []
    orig_run = parked.store.run

    def spy_run(body):
        seen_reads.append('run')
        return orig_run(body)

    monkeypatch.setattr(parked.store, 'run', spy_run)
    assert parked.recovery._recover_parked_empty_asr(NOW, 16) == {}
    assert seen_reads == []
    parked.recovery.sweep()
    assert parked.client.rows == before_rows
    # Only the single ordinary recovery_walk_cursor read from _sweep(), zero from _recover_parked_empty_asr.
    assert seen_reads == ['run']
    parked.query.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize(
    'raw,expected',
    [
        ('', 200),
        ('  ', 200),
        ('1', 1),
        ('500', 500),
        ('2000', 2000),
        ('9999', 2000),
        ('0', 0),
        ('-1', 0),
        ('abc', 0),
    ],
)
def test_max_per_hour_parsing_and_clamping(monkeypatch, raw, expected):
    if raw:
        monkeypatch.setenv(MAX_PER_HOUR, raw)
    else:
        monkeypatch.delenv(MAX_PER_HOUR, raising=False)
    assert parked_empty_asr_max_per_hour() == expected


def test_scope_parsing_normalizes_owner_tags_and_rejects_raw_uids(monkeypatch):
    tag1 = parked_empty_asr_owner_tag('owner-a')
    tag2 = parked_empty_asr_owner_tag('owner-b')
    switch_on(monkeypatch, owners=f' {tag1.upper()} , raw_uid_ignored , {tag2} , {tag1} ', units=' u1 , u2 , u1 ')
    assert parked_empty_asr_recovery_scope() == ((tag1, tag2), ('u1', 'u2'))
    switch_on(monkeypatch, owners=f'{tag1}, *', units='u1')
    assert parked_empty_asr_recovery_scope() == (('*',), ('u1',))


def test_parked_empty_asr_unit_unparks_and_dispatches(parked, monkeypatch):
    switch_on(monkeypatch, owners=parked.owner_tag)
    before = counted('queued')
    parked.recovery.sweep()
    job = row(parked.client)
    assert (job['state'], job['recovery_state']) == ('quarantined', 'held')
    assert job['empty_asr_unparked_at'] == NOW and 'quarantine_parked_at' not in job
    assert job['held_deadline_at'] == NOW + 7 * DAY and job['audio_uri'] == SESSION_URI
    parked.recovery.dispatch.assert_called_once_with('bad', parked.owner)
    assert counted('queued') - before == 1
    assert parked.recovery.protocol.prepare('bad', parked.owner, NOW)['recovery_state'] == 'prepared'
    assert 'held_requeued_at' not in row(parked.client)
    parked.stt.assert_not_called()


def test_unparked_unit_runs_ordinary_recovery_pipeline(parked, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASKS_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'true')
    monkeypatch.setattr(module, 'sync_allowed', lambda *a, **kw: True)
    monkeypatch.setattr(module, 'transcribe', lambda *a, **kw: {'words': ['hello'], 'language': 'en'})
    # setup fixture constructs recovery with a mock stt; bind ordinary recovery stt + dispatch=real.
    real_recovery = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: NOW)
    parked.stt.return_value = {'words': [{'word': 'hello', 'start': 0.1, 'end': 0.5}], 'outcome': 'success'}
    switch_on(monkeypatch, units='bad')
    real_recovery.sweep()
    job = row(parked.client)
    assert job['state'] == 'result_ready'
    assert job['empty_asr_unparked_at'] == NOW
    assert 'quarantine_parked_at' not in job
    assert 'held_requeued_at' not in job
    parked.stt.assert_called_once()


@pytest.mark.parametrize(
    'mutation',
    [
        {'quarantine_reason': 'other_reason'},
        {'worker_failure': {'stage': 'validation', 'reason': 'unsupported_language'}},
        {'stt_route': {'provider_reason': 'unsupported_language'}},
        {'worker_failure': {'stage': 'validation', 'reason': 'no_owned_words'}},
        {'worker_failure': {'stage': 'validation', 'reason': 'vad_bounds'}},
        {'worker_failure': {'stage': 'validation', 'reason': 'word_clock'}},
        {'worker_failure': None},
        {'recovery': {**SPENT, 'started_at': 1.0}},
        {'recovery': {**SPENT, 'settled_at': 2.0}},
        {'recovery': {**SPENT, 'recognizers': {'soniox': {'outcome': 'empty'}}}},
        {'recovery': {**SPENT, 'provider': 'modulate'}},
        {'recovery': {**SPENT, 'paid_attempt': {'state': 'settled'}}},
        {'recovery': {**SPENT, 'missing_result_history': [{'token': 'x'}]}},
        {'silence_disposition': {'state': 'completed'}},
        {'terminal_disposition': {'state': 'completed'}},
        {'speech_redrive': {'state': 'failed_held', 'provider': 'soniox'}},
    ],
)
def test_ineligible_parked_rows_stay_untouched_with_zero_tx_or_writes(parked, monkeypatch, mutation):
    switch_on(monkeypatch, owners='*')
    row(parked.client).update(mutation)
    before = deepcopy(row(parked.client))
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)
    parked.recovery.sweep()
    assert row(parked.client) == before
    unpark_spy.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


def test_kept_owners_audio_eligible_past_day_59_and_session_staging_refused_at_day_59(parked, monkeypatch):
    switch_on(monkeypatch, owners=parked.owner_tag)
    # 28519 alignment: kept owners/ objects remain eligible at 60d and 90d.
    for age_days in (59.0, 60.0, 90.0):
        parked_empty_job(row(parked.client), staged_days=age_days, uri=KEPT_URI)
        assert empty_asr_recovery_unattempted(row(parked.client), NOW) is True
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantined'
    assert row(parked.client)['audio_uri'] == KEPT_URI

    # session-staging/ objects are refused at or past day 59 (TERMINAL_SECONDS), accepted before day 59.
    for age_seconds, allowed in ((TERMINAL_SECONDS - 1, True), (TERMINAL_SECONDS, False), (65 * DAY, False)):
        parked_empty_job(row(parked.client), staged_days=age_seconds / DAY, uri=SESSION_URI)
        assert empty_asr_recovery_unattempted(row(parked.client), NOW) is allowed

    parked_empty_job(row(parked.client), staged_days=TERMINAL_SECONDS / DAY, uri=SESSION_URI)
    before = deepcopy(row(parked.client))
    parked.recovery.sweep()
    assert row(parked.client) == before


def test_anti_repark_guard_prevents_immediate_repark_by_sweep_and_park_quarantined(parked, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '600')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', '172800')
    switch_on(monkeypatch, owners=parked.owner_tag)
    # Step 1: unpark the unit (which has quarantined_at = NOW - 11d < cutoff = NOW - 2d).
    parked.recovery.sweep()
    job = row(parked.client)
    assert job['state'] == 'quarantined' and job['recovery_state'] == 'held'
    assert job['empty_asr_unparked_at'] == NOW
    assert job['quarantined_at'] == NOW - 11 * DAY

    # Step 2: even if the unit re-appears in recovery_candidates while still 'held' (e.g. dispatch returned 'held'),
    # _sweep() dispatches it and MUST NOT re-park it, and park_quarantined() refuses to re-park it directly.
    parked.recovery.dispatch.reset_mock()
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[('bad', parked.owner)]))
    outcome = parked.recovery.sweep()
    assert outcome == {'queued': 1}
    parked.recovery.dispatch.assert_called_once_with('bad', parked.owner)
    assert row(parked.client)['state'] == 'quarantined'
    assert not parked.recovery.protocol.park_quarantined('bad', NOW + 60, before=NOW - 2 * DAY)
    assert row(parked.client)['state'] == 'quarantined'


def test_ordinary_aged_empty_asr_never_unparked_still_parks(parked, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS', '600')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS', '172800')
    row(parked.client).update(
        audio_uri=SESSION_URI,
        enqueued_at=NOW - 12 * DAY,
        quarantined_at=NOW - 11 * DAY,
        state='quarantined',
        recovery_state='held',
        worker_failure=dict(EMPTY_ASR_FAILURE),
    )
    row(parked.client).pop('quarantine_parked_at', None)
    monkeypatch.setattr(module, 'recovery_candidates', Mock(return_value=[('bad', parked.owner)]))
    assert parked.recovery.sweep() == {'parked': 1}
    assert row(parked.client)['state'] == 'quarantine_parked'


def _clone_unit(client, template, sid, *, owner_id=None):
    job = deepcopy(template)
    owner = owner_id or job['owner_id']
    content_id = f'content-{sid}'
    job['segment_id'] = sid
    job['owner_id'] = owner
    binding = dict(job['projection_binding'], owner_id=owner, content_id=content_id, segment_ids=(sid,))
    job['projection_binding'] = binding
    client.rows[('batch_pipeline_prod_jobs', sid)] = job
    client.rows.setdefault(('users', owner), {'data_protection_level': 'standard'})
    client.rows[('users', owner, 'sync_content_ledger', content_id)] = {
        'dispatch_protocol': 'batch_v1',
        'status': 'processing',
        'job_id': binding['job_id'],
        'batch_pipeline': {
            'protocol_version': 1,
            'namespace': 'batch_pipeline_prod',
            'segment_ids': [sid],
        },
    }


def test_hourly_cap_enforced_across_restarts_and_resets_next_hour(parked, monkeypatch):
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    for idx in range(5):
        _clone_unit(parked.client, template, f'u-{idx:02d}')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '16')  # per_pass_cap = 16 // 8 = 2
    switch_on(monkeypatch, owners='*', max_per_hour=3)

    # Pass 1: unparks 2 (u-00, u-01)
    parked.recovery.sweep()
    assert parked.recovery.dispatch.call_count == 2
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['hour_count'] == 2 and control['after'] == 'u-01'

    # Pass 2: remaining_hour = 1 -> unparks 1 (u-02) and stops!
    parked.recovery.sweep()
    assert parked.recovery.dispatch.call_count == 3
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['hour_count'] == 3 and control['after'] == 'u-02'

    # Pass 3 (new instance simulating restart in same hour): sees durable hour_count == 3 -> 0 scans, 0 unparks!
    parked.query.reset_mock()
    restarted = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: NOW + 60)
    restarted.dispatch = Mock(return_value='queued')
    before_limited = counted('rate_limited')
    restarted.sweep()
    parked.query.assert_not_called()
    restarted.dispatch.assert_not_called()
    assert counted('rate_limited') - before_limited == 1

    # Pass 4 (next hour): resumes from after='u-02' and unparks u-03, u-04!
    restarted.clock = lambda: NOW + 3600
    restarted.sweep()
    assert [call.args[0] for call in restarted.dispatch.call_args_list] == ['u-03', 'u-04']


def test_overlapping_sweepers_cannot_both_spend_the_last_slot(parked, monkeypatch):
    _clone_unit(parked.client, row(parked.client), 'next')
    switch_on(monkeypatch, owners='*', max_per_hour=200)
    parked.client.rows[CONTROL] = {'hour_bucket': int(NOW // 3600), 'hour_count': 199}
    other = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: NOW)
    other.dispatch = Mock(return_value='queued')
    unpark = parked.recovery.protocol.unpark_empty_asr

    def lose_race(segment_id, *args, **kwargs):
        # Both sweeps saw 199. The second finishes while the first is about to take the same job.
        if segment_id == 'bad':
            other.sweep()
        return unpark(segment_id, *args, **kwargs)

    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', lose_race)
    parked.recovery.sweep()
    other.dispatch.assert_called_once_with('bad', parked.owner)
    parked.recovery.dispatch.assert_not_called()
    assert row(parked.client, sid='next')['state'] == 'quarantine_parked'
    assert parked.client.rows[CONTROL]['hour_count'] == 200
    assert parked.client.rows[CONTROL]['after'] == 'bad'


def test_lost_page_checkpoint_cannot_refund_an_unpark(parked, monkeypatch):
    _clone_unit(parked.client, row(parked.client), 'next')
    switch_on(monkeypatch, owners='*', max_per_hour=1)
    checkpoint = Mock(side_effect=RuntimeError('interrupted after commit'))
    monkeypatch.setattr(module, 'checkpoint_empty_asr_parked_walk', checkpoint)
    parked.recovery.dispatch.side_effect = RuntimeError('dispatch failed')
    parked.recovery.sweep()
    checkpoint.assert_called_once()
    assert row(parked.client)['state'] == 'quarantined'

    restarted = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: NOW + 1)
    restarted.dispatch = Mock(return_value='queued')
    restarted.sweep()
    restarted.dispatch.assert_not_called()
    assert parked.client.rows[CONTROL]['hour_count'] == 1
    assert row(parked.client, sid='next')['state'] == 'quarantine_parked'


def test_delayed_checkpoint_cannot_replace_the_next_hours_charges(parked, monkeypatch):
    for sid in ('next', 'remaining'):
        _clone_unit(parked.client, row(parked.client), sid)
    switch_on(monkeypatch, owners='*', max_per_hour=1)
    parked.recovery.clock = lambda: NOW + 3494  # 58:14 into the hour
    newer = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: NOW + 3601)
    newer.dispatch = Mock(return_value='queued')

    def delayed_dispatch(*args):
        # The first pass has committed its job but has not checkpointed its owner page.
        with monkeypatch.context() as patch:
            switch_on(patch, units='next')
            newer.sweep()
        return 'queued'

    parked.recovery.dispatch.side_effect = delayed_dispatch
    parked.recovery.sweep()
    newer.dispatch.assert_called_once_with('next', parked.owner)
    control = parked.client.rows[CONTROL]
    assert control['hour_bucket'] == int(NOW // 3600) + 1
    assert control['hour_count'] == 1
    assert control['after'] == 'bad'
    newer.sweep()
    assert row(parked.client, sid='remaining')['state'] == 'quarantine_parked'


def test_lowered_limit_stops_in_flight_pass_before_advancing_past_blocked_unit(parked, monkeypatch):
    switch_on(monkeypatch, owners='*', max_per_hour=200)
    parked.client.rows[CONTROL] = {'hour_bucket': int(NOW // 3600), 'hour_count': 50}
    parked.client.rows[('batch_pipeline_prod_jobs', 'a')] = {'state': 'quarantine_parked'}

    def lower_limit(*args, **kwargs):
        monkeypatch.setenv(MAX_PER_HOUR, '50')
        return True

    monkeypatch.setattr(module, 'sync_allowed', lower_limit)
    parked.recovery.sweep()
    parked.recovery.dispatch.assert_not_called()
    assert parked.client.rows[CONTROL]['hour_count'] == 50
    assert parked.client.rows[CONTROL]['after'] == 'a'
    parked.recovery.clock = lambda: NOW + 3600
    parked.recovery.sweep()
    parked.recovery.dispatch.assert_called_once_with('bad', parked.owner)
    assert parked.client.rows[CONTROL]['hour_count'] == 1


def test_unpark_retry_uses_new_hour_and_stale_sweeper_cannot_reopen_old_hour(parked, monkeypatch):
    _clone_unit(parked.client, row(parked.client), 'next')
    switch_on(monkeypatch, units='bad,next', max_per_hour=1)
    flush = FirestoreTransaction.flush
    attempts = []
    parked.recovery.clock = lambda: NOW + (3600 if attempts else 0)

    def abort_first_unpark(tx):
        if tx.writes.get(('jobs', 'bad'), {}).get('state') == 'quarantined':
            attempts.append(tx)
            if len(attempts) == 1:
                raise Aborted('synthetic conflict at rollover')
        return flush(tx)

    monkeypatch.setattr(FirestoreTransaction, 'flush', abort_first_unpark)
    parked.recovery.sweep()
    assert len(attempts) == 2
    assert row(parked.client)['empty_asr_unparked_at'] == NOW + 3600
    assert row(parked.client)['held_deadline_at'] == NOW + 3600 + 7 * DAY
    stale = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: NOW)
    stale.dispatch = Mock(return_value='queued')
    stale.sweep()
    stale.dispatch.assert_not_called()
    assert parked.client.rows[CONTROL]['hour_bucket'] == int(NOW // 3600) + 1
    assert parked.client.rows[CONTROL]['hour_count'] == 1


def test_bounded_scan_pages_and_cursor_wrap_around(parked, monkeypatch):
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    # 300 parked unsupported_language rows -> 4 pages * 64 = 256 reads max on pass 1, wraps on pass 2.
    for idx in range(300):
        sid = f'lang-{idx:04d}'
        parked.client.rows[('batch_pipeline_prod_jobs', sid)] = {
            **deepcopy(template),
            'segment_id': sid,
            'worker_failure': {'stage': 'validation', 'reason': 'unsupported_language'},
        }
    switch_on(monkeypatch, owners='*')
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)

    parked.recovery.sweep()
    assert parked.query.call_count == 4
    assert [call.kwargs['after_id'] for call in parked.query.call_args_list] == [
        None,
        'lang-0063',
        'lang-0127',
        'lang-0191',
    ]
    unpark_spy.assert_not_called()
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['after'] == 'lang-0255'

    # Pass 2 reads remaining 44 rows (< 64) and wraps cursor back to None.
    parked.query.reset_mock()
    parked.recovery.sweep()
    assert parked.query.call_count == 1
    assert parked.query.call_args.kwargs['after_id'] == 'lang-0255'
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['after'] is None


def test_scope_change_resets_walk_cursor_while_preserving_hourly_count(parked, monkeypatch):
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    other_owner = 'other-owner'
    other_tag = parked_empty_asr_owner_tag(other_owner)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', f'{parked.owner},{other_owner}')
    _clone_unit(parked.client, template, 'a-first')
    _clone_unit(parked.client, template, 'b-second', owner_id=other_owner)
    switch_on(monkeypatch, owners=parked.owner_tag)
    parked.recovery.sweep()
    assert parked.recovery.dispatch.call_count == 1

    # Manually pin a non-None cursor to simulate mid-walk scope switch.
    parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]['after'] = 'b-second'
    switch_on(monkeypatch, owners=other_tag)
    parked.recovery.sweep()
    assert parked.query.call_args.kwargs['after_id'] is None
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['hour_count'] == 2


def test_owner_tag_scoping_ignores_other_owners_and_raw_uids(parked, monkeypatch):
    other_tag = parked_empty_asr_owner_tag('synthetic-other')
    switch_on(monkeypatch, owners=other_tag)
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantine_parked'
    parked.recovery.dispatch.assert_not_called()

    # Raw UID in OWNERS never matches.
    switch_on(monkeypatch, owners=parked.owner)
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantine_parked'
    parked.recovery.dispatch.assert_not_called()


def test_privacy_content_and_held_requeue_blocks_fail_closed_without_mutation(parked, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.batch_pipeline_projection_protocol import ProjectionBlocked

    switch_on(monkeypatch, units='bad')
    # 1. Privacy blocked (deleted conversation in user's deleted_conversations).
    row(parked.client)['conversation_id'] = 'conv-1'
    parked.client.rows[('users', parked.owner, 'deleted_conversations', 'conv-1')] = {'deleted_at': 1.0}
    before = deepcopy(row(parked.client))
    before_cancelled = counted('cancelled')
    with pytest.raises(BatchPrivacyBlocked):
        parked.recovery.protocol.unpark_empty_asr('bad', parked.owner, clock=parked.recovery.clock)
    assert row(parked.client) == before
    parked.recovery.sweep()
    assert row(parked.client) == before
    assert counted('cancelled') - before_cancelled == 1
    del parked.client.rows[('users', parked.owner, 'deleted_conversations', 'conv-1')]

    # 2. Content CAS blocked (ledger job_id mismatch).
    ledger_key = ('users', parked.owner, 'sync_content_ledger', 'content')
    parked.client.rows[ledger_key]['job_id'] = 'other-job'
    before_refused = counted('refused')
    with pytest.raises(ProjectionBlocked):
        parked.recovery.protocol.unpark_empty_asr('bad', parked.owner, clock=parked.recovery.clock)
    assert row(parked.client) == before
    parked.recovery.sweep()
    assert row(parked.client)['state'] == 'quarantine_parked'
    assert row(parked.client)['recovery_state'] == 'parked'
    assert 'empty_asr_unparked_at' not in row(parked.client)
    assert counted('refused') - before_refused == 1
    parked.client.rows[ledger_key]['job_id'] = 'bp_upload'

    # 3. held_requeue_eligible false (results doc already exists).
    parked.client.rows[('batch_pipeline_prod_results', 'bad')] = {'segment_id': 'bad'}
    before = deepcopy(row(parked.client))
    assert parked.recovery.protocol.unpark_empty_asr('bad', parked.owner, clock=parked.recovery.clock) == 'refused'
    assert row(parked.client) == before
    parked.recovery.sweep()
    assert row(parked.client) == before
    parked.recovery.dispatch.assert_not_called()


def test_page_query_failure_does_not_raise_into_sweep(parked, monkeypatch):
    switch_on(monkeypatch, owners='*')
    parked.query.side_effect = RuntimeError('synthetic firestore failure')
    assert parked.recovery.sweep() == {}
    assert row(parked.client)['state'] == 'quarantine_parked'


class _ParkedQuery:
    """Evaluates filters, __name__ order, cursor, projection and limit of parked_empty_asr_candidates."""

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
        assert tuple(fields) == PARKED_EMPTY_ASR_SELECT_FIELDS
        return self._with(fields=tuple(fields))

    def limit(self, count):
        return self._with(count=count)

    def stream(self):
        rows = [
            SimpleNamespace(id=doc_id, to_dict=lambda data=data: {k: data[k] for k in (self.fields or ()) if k in data})
            for doc_id, data in sorted(self.docs.items())
            if (self.after is None or doc_id > self.after) and all(data.get(f) == v for f, v in self.filters)
        ]
        return iter(rows[: self.count])


def test_parked_empty_asr_candidates_projects_and_paginates():
    docs = {
        'a': {'owner_id': 'one', 'state': 'quarantine_parked', 'quarantine_reason': 'worker_failed'},
        'b': {'owner_id': 'two', 'state': 'quarantined', 'quarantine_reason': 'worker_failed'},
        'c': {'owner_id': 'three', 'state': 'quarantine_parked', 'worker_failure': {'reason': 'empty_asr'}},
    }
    client = _ParkedQuery(docs)
    assert parked_empty_asr_candidates(client, 'ns', limit=64) == [
        ('a', {'owner_id': 'one', 'quarantine_reason': 'worker_failed'}),
        ('c', {'owner_id': 'three', 'worker_failure': {'reason': 'empty_asr'}}),
    ]
    assert parked_empty_asr_candidates(client, 'ns', limit=64, after_id='a') == [
        ('c', {'owner_id': 'three', 'worker_failure': {'reason': 'empty_asr'}}),
    ]
    assert len(parked_empty_asr_candidates(client, 'ns', limit=1)) == 1


def test_over_cap_basic_with_speech_at_or_above_floor_holds_without_unpark_or_writes(parked, monkeypatch):
    # Stage 1 canary regression: over-cap basic owner with >= 1.0s VAD stays parked with 0 writes.
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'true')
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'speech_first_lid')
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    funded_owner = 'funded-owner'
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', f'{parked.owner},{funded_owner}')
    _clone_unit(parked.client, template, 'u-00', owner_id=parked.owner)
    _clone_unit(parked.client, template, 'u-01', owner_id=funded_owner)
    parked_empty_job(parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')], vad_seconds=1.0)
    parked_empty_job(parked.client.rows[('batch_pipeline_prod_jobs', 'u-01')], vad_seconds=1.5)
    # Remove policy_parts if present to verify load_stage_policy does not write on allowance_held rows.
    parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')].pop('policy_parts', None)
    before_u00 = deepcopy(parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')])

    monkeypatch.setattr(module, 'sync_allowed', Mock(side_effect=lambda uid, *_a, **_kw: uid == funded_owner))
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '8')  # per_pass_cap = 1
    switch_on(monkeypatch, owners='*', max_per_hour=10)

    before_held = counted('allowance_held')
    # Pass 1: u-00 is allowance_held (0 unparks), advances past u-00 and unparks u-01 in same pass.
    summary = parked.recovery._recover_parked_empty_asr(NOW, 8)
    assert summary == {'allowance_held': 1, 'queued': 1}
    assert counted('allowance_held') - before_held == 1
    assert parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')] == before_u00
    assert parked.client.rows[('batch_pipeline_prod_jobs', 'u-01')]['state'] == 'quarantined'
    unpark_spy.assert_called_once_with('u-01', funded_owner, clock=parked.recovery.clock)
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['hour_count'] == 1
    assert control['after'] == 'u-01'

    # Single-unit allowance_held pass does not increment hour_count and still advances cursor past it.
    del parked.client.rows[('batch_pipeline_prod_jobs', 'u-01')]
    parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]['after'] = None
    unpark_spy.reset_mock()
    summary2 = parked.recovery._recover_parked_empty_asr(NOW, 8)
    assert summary2 == {'allowance_held': 1}
    assert counted('allowance_held') - before_held == 2
    assert parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')] == before_u00
    unpark_spy.assert_not_called()
    control = parked.client.rows[('batch_pipeline_prod_control', RECOVERY_PARKED_EMPTY_ASR_CURSOR)]
    assert control['hour_count'] == 1
    assert control['after'] is None  # Page had <64 rows, wrapped cleanly after scanning u-00.


@pytest.mark.parametrize('disposition_mode', ['disposition_flag', 'safety_net_transcribe'])
@pytest.mark.parametrize('measured_prior', [None, 0.4])
def test_over_cap_basic_with_subfloor_vad_and_speech_first_lid_unparks_for_free_close(
    parked, monkeypatch, disposition_mode, measured_prior
):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'speech_first_lid')
    if disposition_mode == 'disposition_flag':
        monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'true')
        recovery = parked.recovery
        dispatch_mock = parked.recovery.dispatch
    else:
        monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'false')
        monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'true')
        recovery = QuarantineRecovery(parked.store, parked.artifacts, stt=module.transcribe, clock=lambda: NOW)
        dispatch_mock = Mock(return_value='queued')
        recovery.dispatch = dispatch_mock
    job = parked_empty_job(row(parked.client), vad_seconds=0.4)
    if measured_prior is None:
        job.pop('measured_held_vad_speech_seconds', None)
    else:
        job['measured_held_vad_speech_seconds'] = measured_prior

    sync_mock = Mock(return_value=False)
    monkeypatch.setattr(module, 'sync_allowed', sync_mock)
    switch_on(monkeypatch, units='bad')
    before_queued = counted('queued')
    recovery.sweep()
    assert row(parked.client)['state'] == 'quarantined'
    assert row(parked.client)['recovery_state'] == 'held'
    dispatch_mock.assert_called_once_with('bad', parked.owner)
    sync_mock.assert_not_called()
    assert counted('queued') - before_queued == 1


@pytest.mark.parametrize('bad_measured', [1.0, 1.5, -0.1, float('nan'), float('inf'), True, '0.4'])
def test_over_cap_basic_with_subfloor_worker_vad_but_high_or_invalid_measured_holds(parked, monkeypatch, bad_measured):
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'true')
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'speech_first_lid')
    job = parked_empty_job(row(parked.client), vad_seconds=0.4)
    job['measured_held_vad_speech_seconds'] = bad_measured
    before = deepcopy(job)

    monkeypatch.setattr(module, 'sync_allowed', Mock(return_value=False))
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)
    switch_on(monkeypatch, units='bad')

    before_held = counted('allowance_held')
    assert parked.recovery._recover_parked_empty_asr(NOW, 8) == {'allowance_held': 1}
    assert counted('allowance_held') - before_held == 1
    assert row(parked.client) == before
    unpark_spy.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize('blocker', ['flag_off', 'missing_receipt', 'subframe_receipt', 'disposition_off'])
def test_over_cap_basic_subfloor_vad_fails_closed_without_flag_receipt_or_disposition(parked, monkeypatch, blocker):
    monkeypatch.setenv(
        'BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'false' if blocker == 'disposition_off' else 'true'
    )
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', '' if blocker == 'flag_off' else 'speech_first_lid')
    vad = None if blocker == 'missing_receipt' else (0.01 if blocker == 'subframe_receipt' else 0.4)
    job = parked_empty_job(row(parked.client), vad_seconds=vad)
    before = deepcopy(job)

    monkeypatch.setattr(module, 'sync_allowed', Mock(return_value=False))
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)
    switch_on(monkeypatch, units='bad')

    before_held = counted('allowance_held')
    assert parked.recovery._recover_parked_empty_asr(NOW, 8) == {'allowance_held': 1}
    assert counted('allowance_held') - before_held == 1
    assert row(parked.client) == before
    unpark_spy.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize('funding_mode', ['sync_allowed', 'byok', 'legacy_waiver'])
def test_funded_byok_and_legacy_waiver_with_speech_at_or_above_floor_unpark(parked, monkeypatch, funding_mode):
    job = parked_empty_job(row(parked.client), vad_seconds=1.5)
    now = NOW
    if funding_mode == 'byok':
        job['policy'] = {'provider_reason': 'byok'}
        sync_mock = Mock(return_value=False)
    elif funding_mode == 'legacy_waiver':
        now = LEGACY_ENQUEUED_BEFORE + 12 * DAY
        job['enqueued_at'] = LEGACY_ENQUEUED_BEFORE - 5 * DAY
        job['capture_at'] = LEGACY_ENQUEUED_BEFORE - 5 * DAY
        parked.recovery.clock = lambda: now
        sync_mock = Mock(return_value=False)
    else:
        sync_mock = Mock(return_value=True)

    monkeypatch.setattr(module, 'sync_allowed', sync_mock)
    switch_on(monkeypatch, units='bad')
    assert parked.recovery._recover_parked_empty_asr(now, 8) == {'queued': 1}
    assert row(parked.client)['state'] == 'quarantined'
    assert row(parked.client)['recovery_state'] == 'held'
    parked.recovery.dispatch.assert_called_once_with('bad', parked.owner)
    if funding_mode == 'sync_allowed':
        sync_mock.assert_called_once_with(
            parked.owner, 5.0, lane='batch', path=DispatchPath.QUARANTINE, on_exhausted=ANY
        )
    else:
        sync_mock.assert_not_called()


@pytest.mark.parametrize('bad_duration', ['missing', None, -1, True, False, '5', float('nan'), float('inf')])
def test_invalid_or_missing_duration_seconds_fails_closed_to_allowance_held(parked, monkeypatch, bad_duration):
    job = parked_empty_job(row(parked.client), vad_seconds=1.5)
    if bad_duration == 'missing':
        job.pop('duration_seconds', None)
    else:
        job['duration_seconds'] = bad_duration
    before = deepcopy(job)

    sync_mock = Mock(return_value=True)
    monkeypatch.setattr(module, 'sync_allowed', sync_mock)
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)
    switch_on(monkeypatch, units='bad')

    before_held = counted('allowance_held')
    assert parked.recovery._recover_parked_empty_asr(NOW, 8) == {'allowance_held': 1}
    assert counted('allowance_held') - before_held == 1
    assert row(parked.client) == before
    sync_mock.assert_not_called()
    unpark_spy.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


def test_sync_allowed_exception_leaves_parked_and_returns_held(parked, monkeypatch):
    job = parked_empty_job(row(parked.client), vad_seconds=1.5)
    before = deepcopy(job)
    monkeypatch.setattr(module, 'sync_allowed', Mock(side_effect=RuntimeError('synthetic allowance outage')))
    unpark_spy = Mock(wraps=parked.recovery.protocol.unpark_empty_asr)
    monkeypatch.setattr(parked.recovery.protocol, 'unpark_empty_asr', unpark_spy)
    switch_on(monkeypatch, units='bad')

    before_held = counted('held')
    assert parked.recovery._recover_parked_empty_asr(NOW, 8) == {'held': 1}
    assert counted('held') - before_held == 1
    assert row(parked.client) == before
    unpark_spy.assert_not_called()
    parked.recovery.dispatch.assert_not_called()


@pytest.mark.parametrize('plan', ['free', 'trial', 'unknown'])
def test_only_a_paid_owner_is_retried_and_others_stay_untouched_at_no_hourly_cost(parked, monkeypatch, plan):
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_UID_ALLOWLIST', f'{parked.owner},paid-owner')
    for sid, owner in (('u-00', parked.owner), ('u-01', parked.owner), ('u-02', 'paid-owner')):
        _clone_unit(parked.client, template, sid, owner_id=owner)
        parked_empty_job(parked.client.rows[('batch_pipeline_prod_jobs', sid)])
    before = deepcopy(parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')])
    classify = Mock(side_effect=lambda uid: 'paid' if uid == 'paid-owner' else plan)
    monkeypatch.setattr(module.upload_entitlement, 'classify', classify)
    switch_on(monkeypatch, owners='*', max_per_hour=1)
    before_unpaid = counted('unpaid')

    summary = parked.recovery._recover_parked_empty_asr(NOW, 8)

    assert summary == {'unpaid': 2, 'queued': 1}
    assert counted('unpaid') - before_unpaid == 2
    assert parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')] == before
    assert parked.client.rows[('batch_pipeline_prod_jobs', 'u-02')]['state'] == 'quarantined'
    # The one hourly slot went to the paid row, and one owner costs one plan lookup.
    control = parked.client.rows[CONTROL]
    assert control['hour_count'] == 1 and control['after'] == 'u-02'
    assert [c.args[0] for c in classify.call_args_list] == [parked.owner, 'paid-owner']


@pytest.mark.parametrize('phase,outcome', [('freeTrial', 'unpaid'), ('basePrice', 'queued')])
def test_a_live_play_trial_is_not_a_paid_owner(parked, monkeypatch, phase, outcome):
    """The row Play billing stores, through the real classifier: active paid plan, trial named only by its end."""
    parked_empty_job(row(parked.client))
    before = deepcopy(row(parked.client))
    now = int(time.time())
    state = play_billing.PlayState(
        state=play_billing.STATE_ACTIVE,
        product_id='omi_pro',
        base_plan_id='monthly',
        offer_id='trial',
        expiry=now + 3 * 86400,
        start=now - 86400,
        auto_renewing=True,
        acknowledged=True,
        obfuscated_account_id=None,
        linked_token=None,
        test_purchase=False,
        offer_phase=phase,
    )
    stored = Mock(return_value=play_billing.play_subscription(state, now))
    _, policy = upload_entitlement.subscription_policy()
    monkeypatch.setattr(upload_entitlement, 'classify', REAL_CLASSIFY)
    monkeypatch.setattr(
        upload_entitlement,
        'subscription_policy',
        lambda: (SimpleNamespace(get_user_valid_subscription=stored), policy),
    )
    switch_on(monkeypatch, owners='*')

    assert parked.recovery._recover_parked_empty_asr(NOW, 8) == {outcome: 1}
    if outcome == 'unpaid':
        assert row(parked.client) == before
        assert parked.client.rows[CONTROL].get('hour_count') is None


def test_plan_lookup_error_leaves_the_row_parked_and_moves_the_cursor_past_it(parked, monkeypatch):
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    for index in range(70):
        sid = f'u-{index:02d}'
        _clone_unit(parked.client, template, sid, owner_id=parked.owner)
        parked_empty_job(parked.client.rows[('batch_pipeline_prod_jobs', sid)])
    before = deepcopy(parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')])
    # The real classifier, with its entitlement source failing.
    monkeypatch.setattr(upload_entitlement, 'classify', REAL_CLASSIFY)
    monkeypatch.setattr(upload_entitlement, 'subscription_policy', Mock(side_effect=RuntimeError('unavailable')))
    switch_on(monkeypatch, owners='*')

    summary = parked.recovery._recover_parked_empty_asr(NOW, 8)

    assert summary == {'unpaid': 16}
    assert parked.client.rows[('batch_pipeline_prod_jobs', 'u-00')] == before
    control = parked.client.rows[CONTROL]
    assert control['after'] == 'u-15' and control.get('hour_count') is None
    assert parked.recovery._recover_parked_empty_asr(NOW, 8) == {'unpaid': 16}
    assert parked.client.rows[CONTROL]['after'] == 'u-31'


def parked_walk(parked, at):
    """One pass of a freshly elected leader at ``at``; returns how many parked pages it read."""
    leader = QuarantineRecovery(parked.store, parked.artifacts, stt=parked.stt, clock=lambda: at)
    leader.dispatch = Mock(return_value='queued')
    parked.query.reset_mock()
    leader.sweep()
    return parked.query.call_count


def many_unpaid(parked, monkeypatch, count):
    template = deepcopy(row(parked.client))
    del parked.client.rows[('batch_pipeline_prod_jobs', 'bad')]
    for idx in range(count):
        _clone_unit(parked.client, template, f'u-{idx:04d}')
    monkeypatch.setattr(module.upload_entitlement, 'classify', Mock(return_value='free'))
    switch_on(monkeypatch, owners='*')


def test_finished_walk_waits_a_day_from_its_start_across_leaders(parked, monkeypatch):
    many_unpaid(parked, monkeypatch, 3)
    assert parked_walk(parked, NOW) == 1
    assert parked.client.rows[CONTROL]['walk_complete'] is True
    stored = deepcopy(parked.client.rows[CONTROL])
    assert parked_walk(parked, NOW + 5) == 0
    assert parked_walk(parked, NOW + DAY - 1) == 0
    assert parked.client.rows[CONTROL] == stored
    assert parked_walk(parked, NOW + DAY) == 1
    assert parked.client.rows[CONTROL]['walk_started_at'] == NOW + DAY


def test_walk_in_progress_carries_on_past_a_day_and_keeps_its_start(parked, monkeypatch):
    many_unpaid(parked, monkeypatch, 40)  # 16 attempts a pass: three passes
    assert parked_walk(parked, NOW) == 1
    assert parked.client.rows[CONTROL]['walk_complete'] is False
    assert parked_walk(parked, NOW + 2 * DAY) == 1
    assert parked.query.call_args.kwargs['after_id'] == 'u-0015'
    assert parked_walk(parked, NOW + 2 * DAY + 5) == 1
    assert parked.client.rows[CONTROL]['walk_complete'] is True
    assert parked.client.rows[CONTROL]['walk_started_at'] == NOW
    assert parked_walk(parked, NOW + 2 * DAY + 10) == 1  # that walk started over a day ago


@pytest.mark.parametrize('bad', [None, 'yesterday', True, float('nan'), float('inf'), NOW + 30 * DAY])
def test_unreadable_walk_start_walks_once_and_records_it(parked, monkeypatch, bad):
    many_unpaid(parked, monkeypatch, 3)
    parked_walk(parked, NOW)
    parked.client.rows[CONTROL]['walk_started_at'] = bad
    assert parked_walk(parked, NOW + 5) == 1
    assert parked.client.rows[CONTROL]['walk_started_at'] == NOW + 5
    assert parked_walk(parked, NOW + 10) == 0


def test_unpark_and_hourly_count_survive_the_walk_state(parked, monkeypatch):
    switch_on(monkeypatch, owners='*')
    assert parked_walk(parked, NOW) == 1
    assert parked.client.rows[CONTROL]['hour_count'] == 1
    _clone_unit(parked.client, row(parked.client), 'later')
    parked_empty_job(parked.client.rows[('batch_pipeline_prod_jobs', 'later')])
    assert parked.recovery.protocol.unpark_empty_asr('later', parked.owner, clock=lambda: NOW) == 'unparked'
    control = parked.client.rows[CONTROL]
    assert (control['walk_started_at'], control['walk_complete'], control['hour_count']) == (NOW, True, 2)
    assert parked_walk(parked, NOW + 5) == 0
