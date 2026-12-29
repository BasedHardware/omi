"""The delayed erasure queue: who goes next, how many go at once, and what never goes."""

import random
from datetime import timedelta

import pytest
from prometheus_client import REGISTRY

from config import conversation_purge_switches as limits
from database import conversation_batch_purge_jobs as jobs
from database import delayed_purge_queue, legal_holds
from tests.support.delayed_purge_world import delayed_world  # noqa: F401 - fixture
from utils.conversations import delayed_purges


@pytest.fixture
def world(delayed_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv(limits.DELAYED_MAX_RUNNING, '4')
    monkeypatch.setenv(limits.DELAYED_STARTS_PER_PASS, '2')
    return delayed_world


def _owners(tasks):
    return [job.rsplit('-', 1)[0] for job, _ in tasks]


def _overdue_hours():
    return REGISTRY.get_sample_value('omi_batch_pipeline_privacy_post_window_overdue_seconds') / 3600


def _first_pass(world, uid, *, minutes_ago, **row):
    """A delete a person asked for whose first erasure is still owed."""
    job = f'{uid}-now'
    asked = world.now - timedelta(minutes=minutes_ago)
    world.client.docs[f'{jobs.COLLECTION}/{job}'] = {**jobs.arm_fields(uid, 'now', asked), 'due_at': asked, **row}
    return job


# --- order ---


def test_the_job_nearest_its_30th_day_goes_first_wherever_its_schedule_was_moved(world):
    for n in range(60):  # Newer deletes that have waited longer by their schedule.
        world.add(f'new-{n:02}', 'c', days=5)
    for days in (21, 22, 20, 23):
        world.add(f'old-{days}', 'c', days=days, post_window_due_at=world.now)
    assert _owners(world.tick() + world.tick()) == ['old-23', 'old-22', 'old-21', 'old-20']


def test_the_order_holds_when_the_backlog_is_longer_than_one_scan(world, monkeypatch):
    monkeypatch.setattr(delayed_purge_queue, 'SCAN_ROWS', 10)
    monkeypatch.setattr(delayed_purge_queue, 'PAGE_ROWS', 3)
    for n in range(40):
        world.add(f'p{n:02}', 'c', days=25 - n / 4)
    assert _owners(world.tick() + world.tick()) == ['p00', 'p01', 'p02', 'p03']


def test_one_owner_goes_from_the_oldest_delete_to_the_newest(world, monkeypatch):
    monkeypatch.setattr(jobs, 'OWNER_BATCH', 1)
    for days in (7, 12, 9, 14, 8, 11):
        world.add('p', f'd{days:02}', days=days)
    assert world.work(3) == ['purged'] * 3
    assert [set(world.erased[n : n + 2]) for n in (0, 2, 4)] == [
        {('p', a), ('p', b)} for a, b in (('d14', 'd12'), ('d11', 'd09'), ('d08', 'd07'))
    ]


# --- one traversal per owner ---


def test_a_heavy_owner_finishes_one_traversal_at_a_time_while_others_go_on(world):
    names = {f'c{n:03}' for n in range(450)}
    for n, cid in enumerate(sorted(names)):
        world.add('heavy', cid, days=20 - n / 100)
    for n in range(8):
        world.add(f'light-{n}', 'c', days=5)
    world.pages['heavy'] = 3
    pages, light_done = [], []

    def on_page(uid, page):
        if uid == 'heavy':
            pages.append(page)
        else:
            light_done.append(len(pages))

    world.on_page = on_page
    outcomes = world.work(10)
    assert outcomes.count('checkpointed') == 6
    # 201 jobs, 201 and 48: each traversal ends before the next begins, from its own cursor.
    assert pages == [0, 1, 2] * 3
    assert max(light_done) < 9  # Nobody waited for the heavy owner to finish.
    erased = [cid for uid, cid in world.erased if uid == 'heavy']
    assert sorted(erased) == sorted(names)
    assert world.left('heavy') == []


def test_a_saved_cursor_waiting_for_its_retry_keeps_the_owners_other_jobs_back(world):
    later = world.now + timedelta(hours=1)
    lead = world.half_done('p', 'c0', days=15, post_window_due_at=later)
    world.row(lead)['last_outcome'] = 'failed'
    world.add('p', 'c1', days=19)
    world.add('q', 'c', days=5)
    [other] = world.tick()
    assert other[0] == 'q-c' and world.run(other) == 'purged'
    world.now = later
    assert world.tick() == [(lead, world.row(lead)['generation'])]


@pytest.mark.parametrize('peer', ['running', 'half done'])
def test_a_second_task_of_an_owner_gives_way(world, peer):
    """Such as one an older server sent."""
    first, second = world.add('p', 'c0', days=9), world.add('p', 'c1', days=8)
    claimed = jobs.claim_dispatch(second)
    if peer == 'running':
        jobs.begin_run(first, jobs.claim_dispatch(first)[0])
    else:
        world.half_done('p', 'c0', days=9)
    assert world.run((second, claimed[0])) == 'busy'
    assert world.erased == [] and not world.traversals
    assert 'owner_batch' not in world.row(second) and world.left('p') == ['c0', 'c1']


def test_traversals_begun_side_by_side_before_the_fix_become_one(world):
    """The heaviest owner had 98 half-done leaders, most of them with the same batch."""
    members = [world.add('p', f'm{n}', days=9, post_window_due_at=world.now + timedelta(hours=6)) for n in range(5)]
    leads = [world.half_done('p', f'lead{n}', days=19 - n, batch=members) for n in range(6)]
    world.pages['p'] = 3
    outcomes = world.work(8)
    assert outcomes[:2] == ['checkpointed', 'purged']  # The oldest goes on from its cursor.
    assert world.traversals['p'] == 1  # One more covers the other five.
    assert sorted(cid for _, cid in world.erased) == sorted(f'lead{n}' for n in range(6)) + [f'm{n}' for n in range(5)]
    assert world.left('p') == [] and len(leads) == 6


# --- nothing is stranded ---


def test_a_leader_that_died_in_its_run_is_taken_up_again_with_its_batch(world):
    for n in range(5):
        world.add('p', f'c{n}', days=15 - n)
    [(leader, generation)] = world.tick()
    _, row, token = jobs.begin_run(leader, generation)
    assert len(jobs.owner_batch(leader, token, row, firestore_client=world.client)) == 4
    assert world.tick() == []  # Its worker may still live.
    outcomes = world.work(1, minutes=11)
    assert outcomes == ['purged'] and world.left('p') == []


def test_a_lost_task_is_sent_again_and_frees_its_place(world, monkeypatch):
    monkeypatch.setenv(limits.DELAYED_MAX_RUNNING, '1')
    lost = world.add('p', 'c', days=15)
    world.add('q', 'c', days=5)
    assert [job for job, _ in world.tick()] == [lost]
    assert world.tick() == []
    assert [job for job, _ in world.tick(minutes=11)] == [lost]


def test_a_job_that_keeps_failing_waits_longer_each_time_and_lets_others_go(world, monkeypatch):
    monkeypatch.setenv(limits.DELAYED_MAX_RUNNING, '1')
    bad = world.add('bad', 'c', days=20)
    for n in range(3):
        world.add(f'p{n}', 'c', days=5)

    def fails(uid, page):
        if uid == 'bad':
            raise ConnectionError('synthetic')

    world.on_page = fails
    waits = []
    for _ in range(2):
        [task] = world.tick(minutes=60)
        with pytest.raises(ConnectionError):
            world.run(task)
        waits.append(world.row(bad)['post_window_due_at'] - world.now)
    assert waits == [timedelta(minutes=10), timedelta(minutes=20)]
    assert world.work(3) == ['purged'] * 3
    assert world.left('bad') == ['c']


def test_a_leader_whose_tombstone_is_gone_releases_the_batch_it_only_half_covered(world):
    member = world.add('p', 'c1', days=8, post_window_due_at=world.now + timedelta(hours=6))
    lead = world.half_done('p', 'c0', days=29, batch=[member])
    world.client.docs.pop(f'users/p/{jobs.TOMBSTONES}/c0')
    assert world.work(1) == ['no_tombstone']
    assert world.row(lead) is None and world.left('p') == ['c1'] and world.erased == []
    assert world.work(1) == ['purged'] and world.erased == [('p', 'c1')]


# --- protections ---


def test_people_under_a_hold_lose_nothing_and_hold_nobody_up(world, monkeypatch):
    monkeypatch.setattr(delayed_purge_queue, 'SCAN_ROWS', 6)
    monkeypatch.setattr(delayed_purge_queue, 'PAGE_ROWS', 3)
    monkeypatch.setattr(random, 'random', random.Random(1).random)
    held = {}
    for n in range(30):  # More of the oldest rows than one scan reads.
        job = world.add(f'held-{n % 3}', f'c{n}', days=24 - n / 100)
        held[job] = dict(world.row(job))
    for n in range(3):
        world.hold(f'held-{n}')
    for n in range(12):
        world.add(f'free-{n}', 'c', days=12 - n / 2)
    world.work(60)
    assert sorted(world.erased) == sorted((f'free-{n}', 'c') for n in range(12))
    assert {job: world.row(job) for job in held} == held  # Not even their schedule moved.
    assert not any(uid.startswith('held') for uid in world.traversals)


def test_a_hold_placed_while_a_batch_runs_stops_it_and_keeps_every_job(world):
    for n in range(4):
        world.add('p', f'c{n}', days=9 - n)
    world.pages['p'] = 3
    world.on_page = lambda uid, page: page == 1 and world.hold('p')
    assert world.work(2) == ['checkpointed', 'held']
    assert world.work(3, minutes=61) == []
    assert world.erased == [] and world.left('p') == ['c0', 'c1', 'c2', 'c3']
    world.hold('p', active=False)
    world.on_page = lambda uid, page: None
    assert world.work(2) == ['checkpointed', 'purged']
    assert world.left('p') == [] and world.traversals['p'] == 1


def test_an_unreadable_hold_starts_nothing(world):
    world.add('p', 'c', days=9)
    world.hold('p')
    world.client.docs['legal_holds/p'].pop('active')
    assert world.tick() == [] and world.left('p') == ['c']


@pytest.mark.parametrize('again', ['c0', 'c1'], ids=['the leader', 'a member'])
def test_a_conversation_deleted_again_during_the_run_keeps_its_own_job(world, again):
    for n in range(3):
        world.add('p', f'c{n}', days=9 - n)

    def rearm(uid, page):
        world.row(f'p-{again}').update(
            armed_at=world.now, arm_revision='again', post_window_started_at=world.now - timedelta(hours=1)
        )

    world.on_page = rearm
    world.work(1)
    assert again in world.left('p')
    assert world.row(f'p-{again}')['arm_revision'] == 'again'
    world.on_page = lambda uid, page: None
    assert world.work(1) in ([], ['purged'])
    assert again in world.left('p')  # Its new pass is due within a day of the new delete.
    world.work(3, minutes=24 * 60)
    assert world.left('p') == [] and ('p', again) in world.erased


def test_a_living_conversation_is_never_erased(world):
    world.add('p', 'gone', days=9)
    world.add('p', 'alive', days=8, tombstone=False)
    world.add('q', 'alive', days=7, tombstone=False)
    assert sorted(world.work(2)) == ['no_tombstone', 'purged']
    assert world.erased == [('p', 'gone')]


# --- load ---


def test_no_more_than_the_limits_go_at_once(world):
    for n in range(12):
        world.add(f'p{n:02}', 'c', days=20 - n)
    sent = [world.tick() for _ in range(4)]
    assert [len(tasks) for tasks in sent] == [2, 2, 0, 0]
    assert world.counts['delayed_running'] == 4
    for task in sent[0]:
        assert world.run(task) == 'purged'
    assert len(world.tick()) == 2


def test_runs_that_an_older_server_sent_count_too(world):
    for n in range(4):
        world.half_done(f'old-{n}', 'c', days=9, lease_until=world.now + timedelta(minutes=5))
    world.add('p', 'c', days=20)
    assert world.tick() == [] and world.counts['delayed_running'] == 4
    assert len(world.tick(minutes=6)) == 2


@pytest.mark.parametrize('name', [limits.DELAYED_MAX_RUNNING, limits.DELAYED_STARTS_PER_PASS])
def test_zero_stops_new_delayed_runs_and_never_a_users_delete(world, monkeypatch, name):
    world.add('p', 'c', days=20)
    [running] = world.tick()
    world.add('q', 'c', days=20)
    asked = _first_pass(world, 'r', minutes_ago=1)
    monkeypatch.setenv(name, '0')
    assert [job for job, _ in world.tick()] == [asked]
    assert world.run(running) == 'purged'  # What was sent still ends.
    assert _overdue_hours() > 24  # And the age is still measured.


def test_the_limits_default_to_the_slow_setting_and_stay_in_bounds(monkeypatch):
    for name in (limits.DELAYED_MAX_RUNNING, limits.DELAYED_STARTS_PER_PASS):
        monkeypatch.delenv(name, raising=False)
    assert (limits.delayed_max_running(), limits.delayed_starts_per_pass()) == (4, 2)
    for value, expected in (('12', 12), ('500', 16), ('-3', 0), ('many', 4), ('', 4)):
        monkeypatch.setenv(limits.DELAYED_MAX_RUNNING, value)
        assert limits.delayed_max_running() == expected


@pytest.mark.parametrize(
    'waiting,braked',
    [
        ([], 0),
        ([{'minutes_ago': 8}], 0),
        ([{'minutes_ago': 11}], 1),
        ([{'minutes_ago': 900, 'last_outcome': 'failed'}], 0),
        ([{'minutes_ago': 900, 'last_outcome': 'held'}], 0),
        ([{'minutes_ago': 900, 'last_outcome': 'held'}] * 50, 0),
        ([{'minutes_ago': 1}] * 50, 1),
        ([{'minutes_ago': 900, 'last_outcome': 'held'}] * 49 + [{'minutes_ago': 1}], 1),
    ],
    ids=[
        'none',
        'fresh',
        'old and never run',
        'ran and failed',
        'held',
        'a page of held',
        'a full page',
        'held and one',
    ],
)
def test_no_delayed_run_starts_while_a_users_delete_waits(world, waiting, braked):
    world.add('p', 'c', days=20)
    asked = {_first_pass(world, f'r{n}', **row) for n, row in enumerate(waiting)}
    sent = {job for job, _ in world.tick()}
    assert world.counts['delayed_braked'] == braked
    assert sent == asked | (set() if braked else {'p-c'})
    if braked:  # It goes on by itself once they are done.
        for job in asked:
            world.client.docs.pop(f'{jobs.COLLECTION}/{job}')
        assert _owners(world.tick()) == ['p']


def test_a_users_delete_that_runs_now_does_not_wait(world):
    world.add('p', 'c', days=20)
    running = {'lease_until': world.now + timedelta(minutes=4)}
    _first_pass(world, 'r', minutes_ago=30, **running)
    assert 'p-c' in {job for job, _ in world.tick()}
    assert world.counts['delayed_braked'] == 0


def test_an_accepted_delete_that_never_ran_brakes_as_well(world):
    world.add('p', 'c', days=20)
    asked = world.now - timedelta(minutes=30)
    world.client.docs[f'{jobs.ERASURE_COLLECTION}/e'] = {'uid': 'r', 'accepted_at': asked, 'due_at': asked}
    assert 'p-c' not in {job for job, _ in world.tick()}
    assert world.counts['delayed_braked'] == 1


def test_the_log_says_which_brake_it_was(world, caplog):
    caplog.set_level('INFO')
    asked = _first_pass(world, 'r', minutes_ago=30)
    world.tick()
    assert 'delayed erasure braked cause=deletes_waiting' in caplog.text
    world.client.docs.pop(f'{jobs.COLLECTION}/{asked}')
    world.read_seconds = [0.6]
    world.tick()
    assert 'delayed erasure braked cause=slow_reads read_ms=600' in caplog.text
    caplog.clear()
    world.read_seconds = [0.02]
    world.tick()
    assert 'braked' not in caplog.text


def test_slow_reads_start_no_delayed_run_until_they_are_normal_again(world):
    for n in range(3):
        world.add(f'p{n}', 'c', days=20 - n)
    asked = _first_pass(world, 'r', minutes_ago=1)
    world.read_seconds = [0.6]
    assert [job for job, _ in world.tick()] == [asked]
    assert (world.counts['delayed_braked'], world.counts['delayed_read_ms']) == (1, 600)
    assert _overdue_hours() > 24  # The age is still measured.
    world.read_seconds = [0.02]
    assert _owners(world.tick()) == ['p0', 'p1']
    assert world.counts['delayed_braked'] == 0


@pytest.mark.parametrize(
    'seconds,braked',
    [([0.49], 0), ([0.5], 1), ([9.0, 0.02, 0.02], 0), ([0.02, 0.7, 0.7], 1)],
    ids=['just normal', 'at the limit', 'one cold connection', 'two of three'],
)
def test_the_middle_one_of_the_three_reads_decides(world, seconds, braked):
    world.add('p', 'c', days=20)
    world.read_seconds = seconds
    world.tick()
    assert world.counts['delayed_braked'] == braked


def test_a_run_whose_steps_are_slow_lets_nobody_else_start(world):
    slow = world.add('slow', 'c', days=20)
    world.add('p', 'c', days=5)
    jobs.begin_run(slow, jobs.claim_dispatch(slow)[0])
    assert world.tick(minutes=2) == [] and world.counts['delayed_braked'] == 1
    world.row(slow)['lease_until'] = world.now + timedelta(seconds=jobs.LEASE_SECONDS)  # It saved a step.
    assert _owners(world.tick()) == ['p']


def test_a_dead_run_holds_the_others_back_only_until_its_lease_ends(world):
    dead = world.add('dead', 'c', days=20)
    jobs.begin_run(dead, jobs.claim_dispatch(dead)[0])
    braked = []
    for _ in range(5):
        world.tick()
        braked.append(world.counts['delayed_braked'])
    assert braked == [0, 1, 1, 1, 0]
    world.add('p', 'c', days=5)
    assert _owners(world.tick()) == ['p']


def test_a_broken_delayed_queue_never_stops_a_users_delete(world, monkeypatch, caplog):
    def breaks(*args, **options):
        raise ConnectionError('synthetic')

    monkeypatch.setattr(delayed_purges, 'choose', breaks)
    asked = _first_pass(world, 'r', minutes_ago=1)
    assert [job for job, _ in world.tick()] == [asked]
    assert 'delayed erasure pass skipped error_type=ConnectionError' in caplog.text


# --- the age ---


def test_the_age_is_that_of_the_oldest_job_past_its_plan(world):
    world.tick()
    assert _overdue_hours() == 0
    old = world.add('p', 'c', days=20, post_window_due_at=world.now)  # Moved, but not planned later.
    slot = jobs.delayed_slot(world.row(old))
    world.add('q', 'c', days=3)
    for _ in range(2):  # Also while its run is out.
        world.tick()
        assert _overdue_hours() == pytest.approx((world.now - slot).total_seconds() / 3600)


def test_people_under_a_hold_do_not_raise_the_age(world):
    world.add('held', 'c', days=25)
    world.hold('held')
    world.tick()
    assert _overdue_hours() == 0
    free = world.add('p', 'c', days=4)
    world.tick()
    assert _overdue_hours() == pytest.approx((world.now - jobs.delayed_slot(world.row(free))).total_seconds() / 3600)


def test_an_age_that_no_hold_check_confirmed_is_not_published(world, monkeypatch):
    world.add('p', 'c', days=20)
    world.tick()
    known = _overdue_hours()
    assert known > 24

    def fails(uid):
        raise legal_holds.LegalHoldAuthorityUnavailable('synthetic')

    with monkeypatch.context() as patch:
        patch.setattr(delayed_purges, 'assert_account_deletion_permitted', fails)
        assert world.tick() == []
        assert _overdue_hours() == known  # Neither zero nor the age of somebody younger.


def test_a_pass_reads_no_more_with_a_long_backlog(world, monkeypatch):
    monkeypatch.setattr(delayed_purge_queue, 'SCAN_ROWS', 60)
    monkeypatch.setattr(delayed_purge_queue, 'PAGE_ROWS', 30)
    read = []
    for size in (100, 900):
        for n in range(size):
            world.add(f'b{size}-{n}', 'c', days=3 + n / size)
        world.client.reads.clear()
        world.tick()
        read.append(world.client.reads[jobs.COLLECTION])
    assert read[1] <= read[0] + 4  # The runs in progress.


def test_future_starts_use_a_strict_ten_minute_cutoff(world, monkeypatch):
    monkeypatch.setattr(delayed_purges, '_next_future_start_check', 0)
    cutoff = world.now + timedelta(minutes=10)
    world.add('boundary', 'c', days=0, post_window_started_at=cutoff)
    world.add('later', 'c', days=0, post_window_started_at=cutoff + timedelta(seconds=1))
    world.tick(minutes=0)
    name = 'omi_batch_pipeline_privacy_post_window_future_starts'
    assert REGISTRY.get_sample_value(name) == 1
    assert REGISTRY.get_sample_value(name + '_observed_at_seconds') > 0
    monkeypatch.setattr(delayed_purges, '_next_future_start_check', 0)
    world.tick()
    assert REGISTRY.get_sample_value(name) == 0


def test_failed_future_count_preserves_observation_and_dispatch_and_waits_ten_minutes(world, monkeypatch):
    from unittest.mock import Mock

    count = Mock(side_effect=[2, TimeoutError(), 0])
    monkeypatch.setattr(delayed_purge_queue, 'future_start_count', count)
    monkeypatch.setattr(delayed_purges, '_next_future_start_check', 0)
    clock = Mock()
    monkeypatch.setattr(delayed_purges, 'time', clock)
    clock.monotonic.side_effect = [0, 599, 600, 1199, 1200]
    world.tick()
    name = 'omi_batch_pipeline_privacy_post_window_future_starts'
    observed = REGISTRY.get_sample_value(name + '_observed_at_seconds')
    world.tick()
    assert count.call_count == 1
    world.add('due', 'c', days=10)
    assert _owners(world.tick()) == ['due']
    world.tick()
    assert count.call_count == 2
    assert REGISTRY.get_sample_value(name) == 2
    assert REGISTRY.get_sample_value(name + '_observed_at_seconds') == observed
    world.tick()
    assert count.call_count == 3
    assert REGISTRY.get_sample_value(name) == 0
