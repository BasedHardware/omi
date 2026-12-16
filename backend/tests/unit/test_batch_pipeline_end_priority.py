"""Sync tail classification through atomic admission and the existing scheduler."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from config.batch_pipeline import priority_for
from database.batch_pipeline_intake import admit
from database.batch_pipeline_upload_metrics import PRIORITY_ASSIGNED, TAIL_PRIORITY_CANDIDATES
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils import omi_flags
from utils.batch_pipeline import tail_priority_metrics
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, TAIL_PRIORITY_ARM
from utils.batch_pipeline.end_priority import TAIL_PRIORITY_FLAG_KEY, TAIL_PRIORITY_MODE_ENV, tail_arm, tail_to_promote
from utils.batch_pipeline.scheduler import Scheduler

NOW = 1_800_000_000


def unit(segment, start_age, duration, **changes):
    return replace(
        item(segment, capture=NOW - start_age, duration=duration, priority=Priority.RECENT),
        requires_compute_admission=True,
        privacy_generation=0,
        **changes,
    )


@pytest.mark.parametrize(
    'start_age,duration,admission_delay,promoted',
    [
        (1850, 1800, 0, 'tail'),
        (2400, 1800, 0, 'tail'),
        (2401, 1800, 0, None),
        (3600, 1800, 0, None),
        (1700, 1800, 200, None),
        (2350, 1800, 51, None),
    ],
)
def test_only_a_recent_decoded_end_at_or_before_receipt_qualifies(start_age, duration, admission_delay, promoted):
    assert tail_to_promote([unit('tail', start_age, duration)], received_at=NOW, now=NOW + admission_delay) == promoted


def test_untrusted_or_already_covered_latest_unit_does_not_promote_a_sibling():
    earlier = unit('earlier', 650, 350)
    tail = unit('tail', 750, 700)
    assert tail_to_promote([tail, earlier], received_at=NOW, now=NOW) == 'tail'
    for unavailable in (
        replace(tail, capture_time_trust='untrusted'),
        replace(tail, priority=Priority.DEEP),
        replace(tail, priority=Priority.FRESH),
    ):
        assert tail_to_promote([earlier, unavailable], received_at=NOW, now=NOW) is None
    assert tail_to_promote([earlier, tail], received_at=NOW, now=NOW, source_aliases={'tail': True}) is None


def set_rule(monkeypatch, *, percent=0, allowed=()):
    rule = omi_flags.FlagRule(
        TAIL_PRIORITY_FLAG_KEY, active=True, rollout_percentage=percent, allow_uids=frozenset(allowed)
    )
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, {TAIL_PRIORITY_FLAG_KEY: rule}))
    return rule


def test_cohort_uses_the_same_stable_owner_split_as_the_flag_store(monkeypatch):
    monkeypatch.delenv(TAIL_PRIORITY_MODE_ENV, raising=False)
    rule = set_rule(monkeypatch, percent=50)
    owners = [f'owner-{i}' for i in range(20)]
    assignments = {uid: tail_arm(uid) for uid in owners}
    assert set(assignments.values()) == {'control', 'served'}
    for uid in owners:
        assert (assignments[uid] == 'served') == omi_flags.evaluate(rule, uid).enabled
        assert tail_arm(uid) == assignments[uid]


@pytest.fixture
def queue(monkeypatch):
    monkeypatch.delenv(TAIL_PRIORITY_MODE_ENV, raising=False)
    set_rule(monkeypatch, allowed=['heavy'])
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', 'heavy')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '0')
    return Scheduler(MemoryStore())


def submit(queue, units, *, received_at=NOW, lane='fresh'):
    return admit(
        queue.store,
        units,
        ProjectionBinding('heavy', 'job', 'content', tuple(unit.segment_id for unit in units)),
        NOW,
        namespace='test',
        intake={'lane': lane},
        tail_capture_received_at=received_at,
    )


@pytest.mark.parametrize('lane,received_at', [('fresh', None), ('backfill', NOW)])
def test_without_qualified_request_provenance_queue_keeps_original_priority(queue, lane, received_at):
    baseline = priority_for(lane, 1850)
    tail = replace(unit('tail', 1850, 1800), priority=baseline)
    submit(queue, [tail], lane=lane, received_at=received_at)
    assert queue.pull(NOW, 1)[0].item.priority == baseline


def test_mixed_upload_respects_strict_lease_order_and_counts_a_tail_once(queue):
    queue.enqueue(item('ordinary-fresh', capture=NOW - 60, priority=Priority.FRESH), NOW - 1)
    queue.enqueue(item('deep', capture=NOW - 60, priority=Priority.DEEP), NOW - 1)
    old, also_recent_end, tail = unit('old', 5000, 1800), unit('near', 1950, 1800), unit('tail', 150, 120)
    fresh = PRIORITY_ASSIGNED.labels('unit_end', 'fresh')
    recent = PRIORITY_ASSIGNED.labels('lane_start', 'recent')
    fresh_before, recent_before = fresh._value.get(), recent._value.get()

    submit(queue, [old, also_recent_end, tail])
    submit(queue, [old, also_recent_end, tail], received_at=None)  # re-ACK after kill
    assert fresh._value.get() - fresh_before == 1
    assert recent._value.get() - recent_before == 1
    assert queue.store.rows['jobs', 'old']['priority'] == Priority.BACKLOG
    assert [queue.pull(NOW, 1)[0].item.segment_id for _ in range(5)] == [
        'ordinary-fresh',
        'tail',
        'near',
        'deep',
        'old',
    ]


def test_kill_switch_stops_new_promotions(queue, monkeypatch):
    monkeypatch.setenv(TAIL_PRIORITY_MODE_ENV, 'off')
    submit(queue, [unit('tail', 1850, 1800)])
    row = queue.store.rows['jobs', 'tail']
    assert row['priority'] == Priority.RECENT
    assert row[TAIL_PRIORITY_ARM] == 'control'


def test_retry_demotes_served_tail_and_preserves_its_arm_and_admission_class(queue):
    submit(queue, [unit('tail', 1850, 1800)])
    [lease] = queue.pull(NOW, 1)
    assert lease.item.priority == Priority.FRESH
    assert queue.fail('tail', lease.token, NOW + 1)
    assert queue.recover(NOW + 551) == 1
    row = queue.store.rows['jobs', 'tail']
    assert row['priority'] == Priority.RECENT
    assert row['admitted_priority'] == Priority.RECENT
    assert row[TAIL_PRIORITY_ARM] == 'served'
    assert queue.pull(NOW + 551, 1)[0].item.priority == Priority.RECENT


@pytest.mark.parametrize('served', [True, False])
def test_admission_stamps_and_counts_only_the_candidate_tail(queue, monkeypatch, served):
    set_rule(monkeypatch, percent=100 if served else 0)
    arm = 'served' if served else 'control'
    counter = TAIL_PRIORITY_CANDIDATES.labels(arm)
    before = counter._value.get()
    units = [unit('earlier', 2000, 30), unit('tail', 1850, 1800)]
    submit(queue, units)
    set_rule(monkeypatch, percent=0 if served else 100)
    submit(queue, units)
    assert counter._value.get() - before == 1
    tail, earlier = (queue.store.rows['jobs', segment] for segment in ('tail', 'earlier'))
    assert tail[TAIL_PRIORITY_ARM] == arm
    assert tail['priority'] == (Priority.FRESH if served else Priority.RECENT)
    assert TAIL_PRIORITY_ARM not in earlier


@pytest.mark.parametrize('arm', ['served', 'control'])
def test_text_observation_uses_the_admitted_arm_and_only_the_first_text_commit(monkeypatch, arm):
    observed = []
    monkeypatch.setattr(
        tail_priority_metrics.ADMITTED_TO_TEXT.labels(arm), 'observe', lambda value: observed.append(('intake', value))
    )
    monkeypatch.setattr(
        tail_priority_metrics.PCM_END_TO_TEXT.labels(arm), 'observe', lambda value: observed.append(('pcm', value))
    )
    tail = unit('tail', 1850, 1800)
    job = {TAIL_PRIORITY_ARM: arm, 'enqueued_at': NOW}
    empty_first_part = SimpleNamespace(entry={'projection_parts': {'0': {'conversation_id': None}}})
    prior_text = SimpleNamespace(entry={'projection_parts': {'1': {'conversation_id': 'output'}}})
    tail_priority_metrics.observe_text(tail, lambda: NOW + 20, job, empty_first_part)
    tail_priority_metrics.observe_text(tail, lambda: NOW + 30, job, prior_text)
    tail_priority_metrics.observe_text(tail, lambda: NOW + 30, {'enqueued_at': NOW}, SimpleNamespace())
    assert observed == [('intake', 20), ('pcm', 70)]


@pytest.mark.parametrize(
    'sibling_ready,expected', [(20, 'before_earlier_sibling'), (10, 'after_or_tied'), (None, 'unknown')]
)
def test_sibling_readiness_uses_already_loaded_jobs(sibling_ready, expected):
    tail = {TAIL_PRIORITY_ARM: 'served', 'capture_at': 5, 'ready_at': 10, 'result': {'outcome': 'success'}}
    sibling = {'capture_at': 1, 'ready_at': sibling_ready}
    assert tail_priority_metrics.sibling_order([sibling, tail]) == expected
    assert tail_priority_metrics.sibling_order([tail]) is None
    assert tail_priority_metrics.sibling_order([sibling, {**tail, TAIL_PRIORITY_ARM: 'control'}]) is None


def test_assignment_label_reports_the_served_class_when_an_experiment_overrides_it(queue):
    """fresh_class_for_new_audio serves a RECENT unit at FRESH: the counter names the class the ring uses."""
    fresh = PRIORITY_ASSIGNED.labels('lane_start', 'fresh')
    recent = PRIORITY_ASSIGNED.labels('lane_start', 'recent')
    fresh_before, recent_before = fresh._value.get(), recent._value.get()
    old = unit('old', 2600, 1800)
    admit(
        queue.store,
        [old],
        ProjectionBinding('heavy', 'job', 'content', ('old',)),
        NOW,
        namespace='test',
        intake={'lane': 'fresh'},
        tail_capture_received_at=NOW,
        service_priority=Priority.FRESH,
    )
    assert queue.store.rows['jobs', 'old']['priority'] == Priority.FRESH
    assert fresh._value.get() - fresh_before == 1
    assert recent._value.get() - recent_before == 0


def test_text_observation_never_raises_after_the_commit(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError('metrics backend unavailable')

    monkeypatch.setattr(tail_priority_metrics, '_observe_text', broken)
    tail = unit('tail', 150, 120)
    tail_priority_metrics.observe_text(tail, lambda: NOW, {TAIL_PRIORITY_ARM: 'served'}, SimpleNamespace())
