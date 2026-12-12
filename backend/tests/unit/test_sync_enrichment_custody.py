"""Incident regression: normal callbacks retain debt without poisoning dispatch."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core.exceptions import PermissionDenied
import pytest

from tests.unit.test_sync_reprocess_coalesce import state, pipeline, sweep_query  # noqa: F401
from utils.sync import reprocess


@pytest.fixture
def admitted(state, monkeypatch):
    monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')
    monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
    reprocess.mark('u', 'c', 'en', now=0)
    return state


def callback(pipeline, monkeypatch, data):
    monkeypatch.setattr(pipeline.conversations_db, 'get_conversation', lambda *_, **_kwargs: deepcopy(data))
    monkeypatch.setattr(pipeline, 'repair_fenced', lambda *_: False)
    return pipeline._reprocess_conversation_after_update


def test_real_deleted_callback_is_terminal_after_percent_rollback(admitted, pipeline, monkeypatch):
    rows, tasks = admitted
    process = callback(pipeline, monkeypatch, {'deleted': True})
    assert reprocess.run(reprocess.key('u', 'c'), tasks[0]['task_token'], process, now=120) == 'processed'
    assert not rows  # No callback-pending exception, empty failure or model work.


def test_open_live_callback_durably_defers_before_ack_and_then_completes(admitted, pipeline, monkeypatch):
    rows, tasks = admitted
    key = reprocess.key('u', 'c')
    process = callback(pipeline, monkeypatch, {'sync_live_target': True, 'status': 'in_progress'})
    token = tasks[0]['task_token']
    assert reprocess.run(key, token, process, now=120) == 'deferred'
    assert rows[key]['deferred_reason'] == 'open_live_target'
    assert rows[key]['summary_deadline_at'] == 120 and rows[key]['first_pending_at'] == 0
    assert rows[key]['due_at'] == 240 and rows[key]['lease_until'] == 0
    assert not rows[key].get('summary_seen') and not rows[key].get('dormant')
    assert tasks[-1] == rows[key] and tasks[-1]['task_token'] != token
    assert reprocess.run(key, token, Mock(), now=121) == 'stale'
    output = SimpleNamespace(structured={'overview': 'Synthetic committed summary'})
    assert reprocess.run(key, tasks[-1]['task_token'], lambda *_: output, now=240) == 'processed'
    assert rows[key]['summary_seen']


def test_lost_deferred_enqueue_ack_keeps_custody_for_watchdog(admitted, pipeline, monkeypatch, sweep_query):
    rows, tasks = admitted
    key = reprocess.key('u', 'c')
    process = callback(pipeline, monkeypatch, {'sync_live_target': True, 'status': 'in_progress'})
    enqueue = Mock(side_effect=RuntimeError('synthetic lost ACK'))
    monkeypatch.setattr(reprocess, '_enqueue', enqueue)
    with pytest.raises(RuntimeError):
        reprocess.run(key, tasks[0]['task_token'], process, now=120)
    persisted = deepcopy(rows[key])
    assert persisted['deferred_reason'] == 'open_live_target'
    assert persisted['summary_deadline_at'] == 120
    # Lost ACK with a live task must not replace its valid wake.
    monkeypatch.setattr(reprocess, '_wake_exists', lambda *_: True)
    assert reprocess.sweep(now=240) == {'repaired': 0, 'error': 0}
    assert rows[key]['task_token'] == persisted['task_token']


def test_unknown_no_output_still_retries_instead_of_forging_completion(admitted):
    rows, tasks = admitted
    with pytest.raises(reprocess.FirstSummaryCallbackPending):
        reprocess.run(reprocess.key('u', 'c'), tasks[0]['task_token'], lambda *_: None, now=120)
    assert rows[reprocess.key('u', 'c')]['summary_deadline_at'] == 120


def test_canonical_callback_still_requires_snapshot_receipt_fence(admitted, pipeline, monkeypatch):
    rows, tasks = admitted
    process = callback(pipeline, monkeypatch, {'status': 'completed', 'transcript_segments': []})
    claim = Mock(return_value=False)
    provider = Mock(side_effect=AssertionError('fenced processing must not start'))
    monkeypatch.setattr(pipeline, 'claim_from_snapshot', claim)
    monkeypatch.setattr(pipeline, 'get_firestore_client', lambda: None)
    monkeypatch.setattr(pipeline, 'process_conversation', provider)
    with pytest.raises(pipeline.SyncConversationPersistenceFenced):
        reprocess.run(reprocess.key('u', 'c'), tasks[0]['task_token'], process, now=120)
    claim.assert_called_once()
    provider.assert_not_called()
    assert rows[reprocess.key('u', 'c')]['summary_deadline_at'] == 120


def test_deleted_merge_donor_signals_canonical_custody_not_processing(admitted, pipeline, monkeypatch):
    process = callback(pipeline, monkeypatch, {'deleted': True, 'sync_merged_into': 'survivor'})
    resolve = Mock(return_value='survivor')
    monkeypatch.setattr(pipeline.conversations_db, 'resolve_sync_conversation_redirect', resolve)
    context = {}
    token = pipeline.PROCESS_CONTEXT.set(context)
    try:
        assert process('u', 'c', 'en') is None
    finally:
        pipeline.PROCESS_CONTEXT.reset(token)
    assert context == {'redirect_to': 'survivor'}
    resolve.assert_called_once_with('u', 'c')


def test_invalid_redirect_retains_deferred_debt_without_processing(admitted, pipeline, monkeypatch):
    rows, tasks = admitted
    process = callback(pipeline, monkeypatch, {'deleted': True, 'sync_merged_into': 'unresolved'})
    monkeypatch.setattr(pipeline.conversations_db, 'resolve_sync_conversation_redirect', lambda *_: None)
    assert reprocess.run(reprocess.key('u', 'c'), tasks[0]['task_token'], process, now=120) == 'deferred'
    assert rows[reprocess.key('u', 'c')]['deferred_reason'] == 'redirect_unresolved'


@pytest.mark.parametrize('error', [RuntimeError('synthetic outage'), PermissionDenied('synthetic denial')])
def test_persistently_failing_redirect_resolver_defers_as_unresolved_custody(admitted, pipeline, monkeypatch, error):
    # synceff 2026-11-05 (lead2 861a86): a resolver failure is unresolved custody on the hourly backoff,
    # never an endless queue-cadence retry. The enrichment callback copy is held identical by the parity test.
    rows, tasks = admitted
    process = callback(pipeline, monkeypatch, {'deleted': True, 'sync_merged_into': 'survivor'})
    monkeypatch.setattr(pipeline.conversations_db, 'resolve_sync_conversation_redirect', Mock(side_effect=error))
    assert reprocess.run(reprocess.key('u', 'c'), tasks[0]['task_token'], process, now=120) == 'deferred'
    assert rows[reprocess.key('u', 'c')]['deferred_reason'] == 'redirect_unresolved'


def test_transient_redirect_resolver_fault_keeps_the_quick_retry(admitted, pipeline, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    process = callback(pipeline, monkeypatch, {'deleted': True, 'sync_merged_into': 'survivor'})
    monkeypatch.setattr(
        pipeline.conversations_db,
        'resolve_sync_conversation_redirect',
        Mock(side_effect=ServiceUnavailable('synthetic blip')),
    )
    context = {}
    token = pipeline.PROCESS_CONTEXT.set(context)
    try:
        with pytest.raises(ServiceUnavailable):
            process('u', 'c', 'en')
    finally:
        pipeline.PROCESS_CONTEXT.reset(token)
    assert 'defer_reason' not in context


def _stuck_redirect(pipeline, monkeypatch):
    process = callback(pipeline, monkeypatch, {'deleted': True, 'sync_merged_into': 'unresolved'})
    monkeypatch.setattr(pipeline.conversations_db, 'resolve_sync_conversation_redirect', lambda *_: None)
    return process


def _defer_with(pipeline, **deferral):
    def process(*_):
        pipeline.PROCESS_CONTEXT.get().update(deferral)

    return process


def test_unresolved_redirect_keeps_its_cadence_fresh_and_polls_hourly_at_the_grace(admitted, pipeline, monkeypatch):
    rows, tasks = admitted
    key, process = reprocess.key('u', 'c'), _stuck_redirect(pipeline, monkeypatch)
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=120) == 'deferred'
    assert rows[key]['due_at'] == 120 + reprocess.LIVE_DEFER_SECONDS and rows[key]['deferred_since'] == 120
    late = 120 + reprocess.STUCK_DEFER_GRACE_SECONDS
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=late) == 'deferred'
    assert rows[key]['due_at'] == rows[key]['task_due_at'] == late + reprocess.STUCK_DEFER_POLL_SECONDS
    assert tasks[-1] == rows[key] and rows[key]['deferred_reason'] == 'redirect_unresolved'
    assert rows[key]['deferred_since'] == 120 and not rows[key].get('dormant')


@pytest.mark.parametrize('progressive', ['false', 'true'])
def test_new_deferral_reason_on_an_old_obligation_restarts_the_grace(admitted, pipeline, monkeypatch, progressive):
    monkeypatch.setenv('ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF', progressive)
    rows, tasks = admitted
    key = reprocess.key('u', 'c')
    assert reprocess.run(key, tasks[-1]['task_token'], _stuck_redirect(pipeline, monkeypatch), now=120) == 'deferred'
    late = 120 + reprocess.STUCK_DEFER_GRACE_SECONDS
    bridge = _defer_with(pipeline, defer_reason='pending_live_bridge', defer_until=late + 30)
    assert reprocess.run(key, tasks[-1]['task_token'], bridge, now=late) == 'deferred'
    assert rows[key]['due_at'] == late + 30 and rows[key]['deferred_since'] == late
    assert rows[key]['deferred_reason'] == 'pending_live_bridge'


@pytest.mark.parametrize('progressive', ['false', 'true'])
def test_completed_callback_ends_the_deferral_episode(admitted, pipeline, monkeypatch, progressive):
    monkeypatch.setenv('ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF', progressive)
    rows, tasks = admitted
    key = reprocess.key('u', 'c')
    assert reprocess.run(key, tasks[-1]['task_token'], _stuck_redirect(pipeline, monkeypatch), now=120) == 'deferred'

    def processed_while_appended(*_):
        rows[key]['version'] += 1  # an append landed during processing, so the obligation stays open
        return SimpleNamespace(structured={'overview': 'Synthetic committed summary'})

    assert reprocess.run(key, tasks[-1]['task_token'], processed_while_appended, now=240) == 'processed'
    assert not rows[key].get('dormant') and 'deferred_since' not in rows[key]


BACKOFF_ENV = 'ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF'
HOUR, DAY = 3600, 86400


def _episode_windows(ages):
    """Deliveries by episode age: inside the 6 h grace, 6-24 h, and 24 h up to the 72 h age gate."""
    grace = reprocess.STUCK_DEFER_GRACE_SECONDS
    return sum(a < grace for a in ages), sum(grace <= a < DAY for a in ages), sum(DAY <= a for a in ages)


def test_open_live_target_backs_off_only_when_switched_on(admitted, pipeline, monkeypatch):
    monkeypatch.delenv(BACKOFF_ENV, raising=False)  # unset is the default: off
    rows, tasks = admitted
    key, process = reprocess.key('u', 'c'), _defer_with(pipeline, defer_reason='open_live_target')
    initial = deepcopy(rows[key]), list(tasks)

    def episode_ages():  # The sync handler path (run), up to the 72 h age gate on first_pending_at=0.
        now, times = 120, []
        while now < 72 * HOUR:
            assert reprocess.run(key, tasks[-1]['task_token'], process, now=now) == 'deferred'
            assert rows[key]['deferred_since'] == 120 and rows[key]['task_due_at'] == rows[key]['due_at']
            times.append(now - 120)
            now = rows[key]['due_at']
        return times

    default = episode_ages()  # The switch starts off: the old cliff, exactly.
    rows[key], tasks[:] = deepcopy(initial[0]), initial[1]
    monkeypatch.setenv(BACKOFF_ENV, 'true')
    progressive = episode_ages()
    assert _episode_windows(default) == (180, 18, 48)
    assert _episode_windows(progressive) == (22, 18, 48)  # past the grace both poll hourly
    # A fresh episode resumes as fast as today: identical polls while a quarter of its age is under 120 s.
    assert progressive[:6] == default[:6] == [0, 120, 240, 360, 480, 600]
    # The added resume delay is bounded: today's cadence, or a quarter of the time waited, never over an hour.
    live, poll = reprocess.LIVE_DEFER_SECONDS, reprocess.STUCK_DEFER_POLL_SECONDS
    assert all(b - a <= max(live, min(a / 4, poll)) for a, b in zip(progressive, progressive[1:]))


def _schedule(base, reason='open_live_target', end=72 * HOUR):
    now, ages = 0.0, []
    while now < end:
        ages.append(now)
        now = reprocess.custody_defer_until({'defer_reason': reason, 'defer_until': now + base}, 0.0, now)
    return ages


@pytest.mark.parametrize(
    ('reason', 'base', 'progressive'),
    [
        ('open_live_target', reprocess.LIVE_DEFER_SECONDS, (22, 18, 48)),
        ('pending_live_bridge', 30, (28, 18, 48)),  # the bridge asks for now + 30
        ('redirect_unresolved', reprocess.LIVE_DEFER_SECONDS, (180, 18, 48)),  # keeps the cliff (SCA-7791)
        ('conversation_missing', reprocess.LIVE_DEFER_SECONDS, (180, 18, 48)),
    ],
)
def test_stuck_deliveries_per_row_up_to_the_age_gate(monkeypatch, reason, base, progressive):
    cliff = (6 * HOUR // base, 18, 48)
    monkeypatch.delenv(BACKOFF_ENV, raising=False)
    assert _episode_windows(_schedule(base, reason)) == cliff  # default off
    monkeypatch.setenv(BACKOFF_ENV, 'true')
    assert _episode_windows(_schedule(base, reason)) == progressive


def test_custody_defer_until_waits_a_quarter_of_the_episode_age(monkeypatch):
    monkeypatch.setenv(BACKOFF_ENV, 'true')
    defer_until, live = reprocess.custody_defer_until, reprocess.LIVE_DEFER_SECONDS
    poll = reprocess.STUCK_DEFER_POLL_SECONDS
    live_target = {'defer_reason': 'open_live_target'}
    assert defer_until(live_target, 0, 0) == live
    assert defer_until(live_target, 0, 479) == 479 + live  # under 8 min the caller's 120 s wins
    assert defer_until(live_target, 0, 2 * HOUR) == 2 * HOUR + HOUR / 2
    for age in (4 * HOUR, 5 * HOUR, DAY, 3 * DAY - 60):  # the hourly ceiling holds at every age
        assert defer_until(live_target, 0, age) == age + poll
    assert defer_until(live_target, 10 * HOUR, 10 * HOUR + 60) == 10 * HOUR + 60 + live  # the episode clock
    # Never earlier than the caller's own wake; a 30 s bridge keeps 30 s for its first two minutes.
    assert defer_until({**live_target, 'defer_until': 3 * HOUR}, 0, 2 * HOUR) == 3 * HOUR
    assert defer_until({'defer_reason': 'pending_live_bridge', 'defer_until': 100 + 30}, 0, 100) == 130
    # The other stuck causes keep the cliff; causes outside the set keep the caller's cadence.
    for reason in ('redirect_unresolved', 'conversation_missing'):
        assert defer_until({'defer_reason': reason}, 0, 2 * HOUR) == 2 * HOUR + live
        assert defer_until({'defer_reason': reason}, 0, 6 * HOUR) == 6 * HOUR + poll
    for reason in ('quiet_wait', 'empty_output', 'v3_custody_conflict', 'not_due'):
        assert defer_until({'defer_reason': reason, 'defer_until': 2 * HOUR + 30}, 0, 2 * HOUR) == 2 * HOUR + 30
    assert defer_until({}, 0, 2 * HOUR) == 2 * HOUR + live


def test_progressive_backoff_switch_defaults_off_and_is_read_per_call(monkeypatch):
    defer_until, live = reprocess.custody_defer_until, reprocess.LIVE_DEFER_SECONDS
    grace, poll = reprocess.STUCK_DEFER_GRACE_SECONDS, reprocess.STUCK_DEFER_POLL_SECONDS
    bridge = {'defer_reason': 'pending_live_bridge'}
    monkeypatch.delenv(BACKOFF_ENV, raising=False)
    assert defer_until(bridge, 0, 2 * HOUR) == 2 * HOUR + live
    assert defer_until(bridge, 0, grace) == grace + poll
    monkeypatch.setenv(BACKOFF_ENV, 'true')
    assert defer_until(bridge, 0, 2 * HOUR) == 2 * HOUR + HOUR / 2
    monkeypatch.setenv(BACKOFF_ENV, 'false')
    assert defer_until(bridge, 0, 2 * HOUR) == 2 * HOUR + live


def test_age_gate_decision_near_72h_is_unchanged(monkeypatch):
    # Past the grace the progressive wait equals today's hourly poll at every age, so the delivery that
    # meets the 72 h age gate comes at most one hour after it, as today.
    for reason in ('open_live_target', 'pending_live_bridge'):
        context = {'defer_reason': reason, 'defer_until': 0}
        for age in range(6 * HOUR, 74 * HOUR, 599):
            monkeypatch.setenv(BACKOFF_ENV, 'false')
            off = reprocess.custody_defer_until({**context, 'defer_until': age + 30}, 0, age)
            monkeypatch.setenv(BACKOFF_ENV, 'true')
            assert reprocess.custody_defer_until({**context, 'defer_until': age + 30}, 0, age) == off


@pytest.mark.parametrize('progressive', ['false', 'true'])
def test_row_near_the_age_gate_parks_as_today(admitted, pipeline, monkeypatch, progressive):
    monkeypatch.setenv(BACKOFF_ENV, progressive)
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    rows, tasks = admitted
    key, process = reprocess.key('u', 'c'), _defer_with(pipeline, defer_reason='open_live_target')
    since = 1000
    rows[key].update(deferred_reason='open_live_target', deferred_since=since, first_pending_at=since)
    now = since + 71.5 * HOUR
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=now) == 'deferred'
    assert rows[key]['due_at'] == now + reprocess.STUCK_DEFER_POLL_SECONDS and rows[key]['deferred_since'] == since
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=rows[key]['due_at']) == 'parked'


def test_row_mid_episode_when_the_switch_turns_on_keeps_its_episode(admitted, pipeline, monkeypatch):
    monkeypatch.setenv(BACKOFF_ENV, 'false')
    rows, tasks = admitted
    key, process = reprocess.key('u', 'c'), _defer_with(pipeline, defer_reason='open_live_target')
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=120) == 'deferred'
    now = 120 + 2 * HOUR
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=now) == 'deferred'
    assert rows[key]['due_at'] == now + reprocess.LIVE_DEFER_SECONDS  # off: the old cadence
    monkeypatch.setenv(BACKOFF_ENV, 'true')
    now = rows[key]['due_at']  # its persisted wake is honoured; only the next calculation changes
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=now) == 'deferred'
    assert rows[key]['deferred_since'] == 120 and rows[key]['due_at'] == now + (now - 120) / 4
    monkeypatch.setenv(BACKOFF_ENV, 'false')  # rollback: the persisted due stays, the next poll is 120 s again
    now = rows[key]['due_at']
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=now) == 'deferred'
    assert rows[key]['due_at'] == now + reprocess.LIVE_DEFER_SECONDS and rows[key]['deferred_since'] == 120


def test_sweep_neither_wakes_a_backed_off_row_early_nor_strands_a_lost_wake(
    admitted, pipeline, sweep_query, monkeypatch
):
    monkeypatch.setenv(BACKOFF_ENV, 'true')
    rows, tasks = admitted
    key, process = reprocess.key('u', 'c'), _defer_with(pipeline, defer_reason='open_live_target')
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=120) == 'deferred'
    now = 120 + 2 * HOUR
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=now) == 'deferred'
    due, token, created = rows[key]['due_at'], rows[key]['task_token'], len(tasks)
    assert due == now + HOUR / 2 and rows[key]['wake_check_after'] == now + reprocess.LIVE_DEFER_SECONDS
    monkeypatch.setattr(reprocess, '_wake_exists', Mock(return_value=False))  # the Cloud Task was lost
    for at in (now + 300, now + 1200, due - 1):  # past wake_check_after, before due: the sweep leaves it
        assert reprocess.sweep(now=at) == {'repaired': 0, 'error': 0}
    assert rows[key]['task_token'] == token and len(tasks) == created
    assert reprocess.sweep(now=due + 60) == {'repaired': 1, 'error': 0}  # once due, the safety net re-wakes it
    assert len(tasks) == created + 1 and rows[key]['task_token'] != token


def test_custody_defer_until_extends_only_stuck_reasons_past_the_grace():
    late = reprocess.STUCK_DEFER_GRACE_SECONDS + 10
    poll, live = reprocess.STUCK_DEFER_POLL_SECONDS, reprocess.LIVE_DEFER_SECONDS
    defer_until = reprocess.custody_defer_until
    assert defer_until({'defer_reason': 'pending_live_bridge', 'defer_until': 40}, 0, 10) == 40
    assert defer_until({'defer_reason': 'pending_live_bridge', 'defer_until': late + 30}, 0, late) == late + poll
    assert defer_until({'defer_reason': 'conversation_missing'}, 0, late) == late + poll
    assert defer_until({'defer_reason': 'open_live_target'}, late - 60, late) == late + live
    assert defer_until({'defer_reason': 'quiet_wait', 'defer_until': late + 30}, 0, late) == late + 30
    far = late + 2 * poll
    assert defer_until({'defer_reason': 'redirect_unresolved', 'defer_until': far}, 0, late) == far


def test_deferral_episode_belongs_to_one_reason_and_the_current_obligation():
    since = reprocess.custody_deferred_since
    open_row = {'deferred_reason': 'redirect_unresolved', 'deferred_since': 100, 'first_pending_at': 0}
    assert since(open_row, 'redirect_unresolved', 9000) == 100
    assert since(open_row, 'pending_live_bridge', 9000) == 9000
    assert since({'deferred_reason': 'redirect_unresolved', 'first_pending_at': 0}, 'redirect_unresolved', 9000) == 9000
    # A dormant receipt reopened at 5000 keeps its old episode fields but not their age.
    assert since({**open_row, 'first_pending_at': 5000}, 'redirect_unresolved', 9000) == 5000


def test_watchdog_replaces_only_absent_exhausted_wake(admitted, sweep_query, monkeypatch):
    rows, tasks = admitted
    key, original = reprocess.key('u', 'c'), tasks[0]['task_token']
    exists = Mock(return_value=True)
    monkeypatch.setattr(reprocess, '_wake_exists', exists)
    for now in (240, 360, 480, 600):
        assert reprocess.sweep(now=now) == {'repaired': 0, 'error': 0}
    assert len(tasks) == 1 and rows[key]['task_token'] == original
    exists.return_value = False
    assert reprocess.sweep(now=900) == {'repaired': 1, 'error': 0}
    assert rows[key]['task_token'] != original and len(tasks) == 2
    assert rows[key]['summary_deadline_at'] == 120
    assert reprocess.run(key, original, Mock(), now=901) == 'stale'


def test_probe_permission_failure_retains_original_wake_and_debt(admitted, sweep_query, monkeypatch):
    rows, tasks = admitted
    original = tasks[0]['task_token']
    monkeypatch.setattr(reprocess, '_wake_exists', Mock(side_effect=PermissionDenied('synthetic')))
    assert reprocess.sweep(now=240) == {'repaired': 0, 'error': 1}
    assert rows[reprocess.key('u', 'c')]['task_token'] == original and len(tasks) == 1


def test_probe_racing_active_lease_cannot_rotate_its_token(admitted, sweep_query, monkeypatch):
    rows, tasks = admitted
    key, original = reprocess.key('u', 'c'), tasks[0]['task_token']

    def exhausted(*_):
        rows[key].update(owner='winner', lease_until=1000)
        return False

    monkeypatch.setattr(reprocess, '_wake_exists', exhausted)
    assert reprocess.sweep(now=240) == {'repaired': 0, 'error': 0}
    assert rows[key]['task_token'] == original and len(tasks) == 1


def _completed_go_notes_row():
    return {
        'status': 'completed',
        'sync_content_revision': 4,
        'finalization_job_id': 'go-job',
        'finalization_revision': 1,
        'finalization_engine': 'python',
        'finalization_owner_epoch': 3,
        'summary_output_present': True,
        'structured': {'overview': 'Already delivered notes'},
        'go_finalization_custody': {
            'generation': 'conversation_v1',
            'uid': 'u',
            'conversation_id': 'c',
            'job_id': 'go-job',
            'finalization_engine': 'go',
            'finalization_revision': 1,
            'finalization_owner_epoch': 2,
            'processing_trigger': 'sync_update',
            'status': 'completed',
            'terminal_outcome': 'success',
            'fanout_status': 'completed',
            'go_fanout_sync_revision': 4,
            'handed_back_sync_revision': 4,
        },
    }


def test_ordinary_callback_reuses_go_notes_after_completed_handback(admitted, monkeypatch):
    from utils.enrichment import callback as enrichment

    row = _completed_go_notes_row()
    monkeypatch.setattr(enrichment.conversations_db, 'get_conversation', lambda *_, **_kwargs: deepcopy(row))
    deserialize = Mock(return_value=SimpleNamespace(structured=row['structured'], discarded=False))
    monkeypatch.setattr(enrichment, 'deserialize_conversation', deserialize)
    provider = Mock(side_effect=AssertionError('the handed-back revision already has notes'))
    monkeypatch.setattr(enrichment, 'process_conversation', provider)

    rows, tasks = admitted
    key = reprocess.key('u', 'c')
    assert reprocess.run(key, tasks[0]['task_token'], enrichment.enrich_conversation, now=120) == 'processed'
    assert rows[key]['summary_seen']
    deserialize.assert_called_once_with(row)
    provider.assert_not_called()


@pytest.mark.parametrize(
    'change',
    [
        {'sync_content_revision': 5},
        {'finalization_owner_epoch': 4},
        {'finalization_job_id': 'another-job'},
        {'transcript_correction_overlay': {'revision': 1}},
        {'sync_processing_hold': {'held': True}},
        {'structured': {'overview': ''}},
        {'is_deleted': True},
    ],
)
def test_go_notes_reuse_requires_current_settled_handback(change):
    from utils.sync.go_finalization import completed_notes_for_current_revision

    row = _completed_go_notes_row()
    assert completed_notes_for_current_revision('u', 'c', row)
    assert not completed_notes_for_current_revision('u', 'c', {**row, **change})
    assert not completed_notes_for_current_revision('another-owner', 'c', row)


def test_go_notes_reuse_does_not_short_circuit_forced_processing():
    from utils.conversations.summary_delivery import REPAIR_CONTEXT
    from utils.sync.go_finalization import completed_notes_for_current_revision

    row = _completed_go_notes_row()
    assert not completed_notes_for_current_revision('u', 'c', row, force=True)
    token = REPAIR_CONTEXT.set({})
    try:
        assert not completed_notes_for_current_revision('u', 'c', row)
    finally:
        REPAIR_CONTEXT.reset(token)
