"""Why the delayed erasure queue stood still in December 2026: each of the three causes, through the real queue.

These use only what existed before the fix, so each also runs, and fails, on the code that had the fault.
"""

from datetime import timedelta

from tests.support.delayed_purge_world import delayed_world  # noqa: F401 - fixture

from database import conversation_batch_purge_jobs as jobs


def _batch(world, job):
    return set((world.row(job) or {}).get('owner_batch') or {})


def test_the_next_leader_of_an_owner_takes_the_next_jobs_not_the_same_ones(delayed_world, monkeypatch):
    """Cause 1: a batch postpones its jobs, but the next leader looked only at their first due time."""
    world = delayed_world
    monkeypatch.setattr(jobs, 'OWNER_BATCH', 3)
    names = [world.add('heavy', f'c{n}', days=20 - n) for n in range(9)]

    def dies(uid, page):
        raise ConnectionError('synthetic')

    world.on_page = dies  # Neither leader gets as far as a saved cursor.
    batches = []
    for leader in (names[0], names[8]):
        try:
            world.run((leader, jobs.claim_dispatch(leader)[0]))
        except ConnectionError:
            batches.append(_batch(world, leader))
    assert [len(batch) for batch in batches] == [3, 3]
    assert not batches[0] & batches[1]


def test_an_unfinished_traversal_keeps_its_place_before_newer_deletes(delayed_world):
    """Cause 2: work that did not fit into one run went behind everyone who was already due."""
    world = delayed_world
    world.pages['heavy'] = 3
    leader = world.add('heavy', 'c0', days=19)
    for n in range(60):
        world.add(f'light-{n:02}', 'c0', days=5)
    assert world.run((leader, jobs.claim_dispatch(leader)[0])) == 'checkpointed'
    assert leader in {job for job, _ in world.tick()}
    assert world.traversals['heavy'] == 1


def test_a_running_owner_gets_no_second_traversal_and_others_go_on(delayed_world):
    """Cause 3: every pass sent one more job of the same owner, which began the same traversal again."""
    world = delayed_world
    for n in range(60):
        world.add('heavy', f'c{n}', days=19)
    for n in range(4):
        world.add(f'light-{n}', 'c0', days=5)
    sent = []
    for _ in range(4):  # The heavy owner's run lives through all four passes.
        for job, generation in world.tick():
            sent.append(job)
            if job.startswith('heavy'):
                jobs.begin_run(job, generation)
            else:
                assert world.run((job, generation)) == 'purged'
        for job in filter(lambda job: job.startswith('heavy'), sent):  # It saves a step in every pass.
            world.row(job)['lease_until'] = world.now + timedelta(seconds=jobs.LEASE_SECONDS)
    assert sum(job.startswith('heavy') for job in sent) == 1
    assert sorted(uid for uid, _ in world.erased) == [f'light-{n}' for n in range(4)]
