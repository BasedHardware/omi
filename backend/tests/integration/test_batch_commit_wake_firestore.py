"""Commit wake over the real walk, owner claim and assignment transaction; loopback emulator only.

The unit tests script what a walk returns. These drive the product's own ``Projector.walk_owner`` and
``Serving.drain_settled_async`` against the Firestore emulator, with the owner claim on a private fake
Redis, through each way a wake can go wrong: a busy claim, a duplicate, a row the sweep reached first,
and a wake whose process is gone.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import fakeredis
import pytest

from tests.integration.test_batch_pipeline_projection_firestore import active_rows, lane  # noqa: F401

pytestmark = pytest.mark.integration


class ClaimRedis(fakeredis.FakeRedis):
    """fakeredis without a Lua runtime cannot run the claim's release script; this is that script."""

    def eval(self, script, numkeys, key, token):
        held = self.get(key)
        return self.delete(key) if held is not None and held.decode() == token else 0


@pytest.fixture
def wake_lane(lane, monkeypatch):  # noqa: F811
    from config import reliability_experiments
    from database import batch_pipeline_projection_claim as claims
    from utils.batch_pipeline import commit_to_text, commit_wake

    monkeypatch.setenv('BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED', 'true')
    monkeypatch.setenv(reliability_experiments.ENV, 'commit_wake')
    redis = ClaimRedis()
    monkeypatch.setattr(claims, '_redis_client', lambda: redis)
    monkeypatch.setattr(commit_wake, '_wakes', None)
    monkeypatch.setattr(commit_wake, '_received', {})
    monkeypatch.setattr(commit_wake, '_busy', {})
    lane.claims, lane.redis, lane.commit_wake, lane.commit_to_text = claims, redis, commit_wake, commit_to_text
    return lane


def written(lane, path, cohort='on'):
    """Speech writes observed so far for one path of the commit-to-text series."""
    for metric in lane.commit_to_text.COMMIT_TO_TEXT.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count') and sample.labels == {'path': path, 'cohort': cohort}:
                return int(sample.value)
    return 0


def wake_outcomes(lane):
    counter = lane.commit_wake.COMMIT_WAKE
    return {outcome: int(counter.labels(outcome)._value.get()) for outcome in lane.commit_wake.OUTCOMES}


def moved(before, after):
    return {name: after[name] - before[name] for name in after if after[name] != before[name]}


def claim_key(lane):
    from utils.batch_pipeline.scheduler import owner_key

    return f'batch_projection:{lane.store.namespace}:{owner_key(lane.uid)}'


def state(lane, segment_id):
    return lane.projector.store.ref('results', segment_id).get().to_dict()['projection_state']


def test_a_wake_walk_writes_the_committed_row_and_is_timed_as_wake(wake_lane):
    lane = wake_lane
    batch = lane.seed()
    lane.finish(batch)
    before = written(lane, 'wake')
    walk = lane.projector.walk_owner(lane.uid, origin='wake')
    assert walk.advanced == [batch.ids[0]] and walk.stop == 'end'
    assert state(lane, batch.ids[0]) == 'persisted'
    assert active_rows(lane)[0]['transcript_segments'][0]['text'] == 'We discussed the project.'
    assert written(lane, 'wake') == before + 1


def test_a_walk_that_meets_the_owner_claim_says_so_and_writes_nothing(wake_lane):
    lane = wake_lane
    batch = lane.seed()
    lane.finish(batch)
    from utils.batch_pipeline.scheduler import owner_key

    with lane.claims.projection_claim(lane.store.namespace, owner_key(lane.uid)) as acquired:
        assert acquired
        busy = lane.projector.walk_owner(lane.uid, origin='wake')
        assert busy.stop == 'claim_busy' and busy.advanced == [] and busy.followups == []
        assert state(lane, batch.ids[0]) == 'pending' and not active_rows(lane)
    retried = lane.projector.walk_owner(lane.uid, origin='wake')
    assert retried.advanced == [batch.ids[0]] and len(active_rows(lane)) == 1


def test_a_row_no_wake_carried_is_written_by_the_sweep_and_a_late_wake_changes_nothing(wake_lane):
    lane = wake_lane
    batch = lane.seed()
    lane.finish(batch)  # the wake for this commit is lost: nothing durable was left behind to repair
    swept, woken = written(lane, 'sweep'), written(lane, 'wake')
    lane.projector.sweep()
    assert state(lane, batch.ids[0]) == 'persisted'
    assert written(lane, 'sweep') == swept + 1
    late = lane.projector.walk_owner(lane.uid, origin='wake')
    assert late.advanced == [] and late.stop == 'end'
    assert written(lane, 'wake') == woken
    rows = active_rows(lane)
    assert len(rows) == 1 and len(rows[0]['transcript_segments']) == 1 and rows[0]['sync_content_revision'] == 1


def test_two_wakes_at_once_write_the_row_once(wake_lane):
    lane = wake_lane
    batch = lane.seed(('a', 'b'))
    assert lane.finish(batch, 0)['segment_id'] == batch.ids[0]
    assert lane.finish(batch, 1)['segment_id'] == batch.ids[1]
    with ThreadPoolExecutor(max_workers=2) as pool:
        walks = list(pool.map(lambda _: lane.projector.walk_owner(lane.uid, origin='wake'), range(2)))
    advanced = [segment for walk in walks for segment in walk.advanced]
    assert sorted(advanced) == sorted(batch.ids), 'each row advanced by exactly one walker'
    assert {walk.stop for walk in walks} <= {'end', 'claim_busy'}
    rows = active_rows(lane)
    assert len(rows) == 1 and len(rows[0]['transcript_segments']) == 2


def test_the_serving_wake_retries_a_busy_claim_and_then_writes(wake_lane, monkeypatch):
    from utils.batch_pipeline import provider_drain, serving as serving_module
    from utils.batch_pipeline.serving import Serving

    lane = wake_lane
    batch = lane.seed()
    lane.finish(batch)
    service = Serving(lane.store, projector=lane.projector)
    monkeypatch.setattr(serving_module, 'serving_for_stage', lambda stage: service)
    lane.redis.set(claim_key(lane), 'another-instance', ex=300)  # a sweep elsewhere holds the owner
    sleeps = []
    before, woken = wake_outcomes(lane), written(lane, 'wake')

    async def scenario():
        async def sleep(seconds):
            sleeps.append(seconds)
            if seconds:
                lane.redis.delete(claim_key(lane))  # the other walker finished during the wait
            await asyncio.sleep(0)

        coalescer = provider_drain.OwnerDrainCoalescer(
            lane.commit_wake._project_owner,
            head_wait=lambda: 0.0,
            delay=0.0,
            retry_delays=lane.commit_wake.BUSY_RETRY_DELAYS,
            task_name=lane.commit_wake.TASK_NAME,
            sleep=sleep,
        )
        monkeypatch.setattr(lane.commit_wake, '_wakes', coalescer)
        assert lane.commit_wake.request([lane.uid]) == 1
        for _ in range(3000):
            if coalescer.pending() == 0:
                break
            await asyncio.sleep(0.01)
        assert coalescer.pending() == 0

    asyncio.run(scenario())
    assert sleeps == [0.0, lane.commit_wake.BUSY_RETRY_DELAYS[0]]
    assert moved(before, wake_outcomes(lane)) == {
        'received': 1,
        'accepted': 1,
        'walk_started': 1,
        'walk_busy': 1,
        'walk_retried': 1,
        'walk_wrote': 1,
    }
    assert state(lane, batch.ids[0]) in {'persisted', 'ready', 'completed'}
    assert written(lane, 'wake') == woken + 1
    assert len(active_rows(lane)) == 1


def test_a_claim_held_past_every_retry_leaves_the_row_for_the_sweep(wake_lane, monkeypatch):
    from utils.batch_pipeline import provider_drain, serving as serving_module
    from utils.batch_pipeline.serving import Serving

    lane = wake_lane
    batch = lane.seed()
    lane.finish(batch)
    service = Serving(lane.store, projector=lane.projector)
    monkeypatch.setattr(serving_module, 'serving_for_stage', lambda stage: service)
    lane.redis.set(claim_key(lane), 'another-instance', ex=300)
    before = wake_outcomes(lane)

    async def scenario():
        async def sleep(seconds):
            await asyncio.sleep(0)

        coalescer = provider_drain.OwnerDrainCoalescer(
            lane.commit_wake._project_owner,
            head_wait=lambda: 0.0,
            delay=0.0,
            retry_delays=lane.commit_wake.BUSY_RETRY_DELAYS,
            sleep=sleep,
        )
        monkeypatch.setattr(lane.commit_wake, '_wakes', coalescer)
        lane.commit_wake.request([lane.uid])
        for _ in range(3000):
            if coalescer.pending() == 0:
                break
            await asyncio.sleep(0.01)
        assert coalescer.pending() == 0

    asyncio.run(scenario())
    tries = len(lane.commit_wake.BUSY_RETRY_DELAYS) + 1
    assert moved(before, wake_outcomes(lane)) == {
        'received': 1,
        'accepted': 1,
        'walk_started': 1,
        'walk_busy': tries,
        'walk_retried': tries - 1,
        'walk_gave_up': 1,
    }
    assert state(lane, batch.ids[0]) == 'pending' and not active_rows(lane)
    lane.redis.delete(claim_key(lane))
    swept = written(lane, 'sweep')
    lane.projector.sweep()
    assert state(lane, batch.ids[0]) == 'persisted' and written(lane, 'sweep') == swept + 1
