"""Check vendor outage custody across worker restarts, duplicate deliveries, and late results."""

from testing.vendor_drill import DrillWorld, VendorScript, assert_invariants, route_table
from tests.unit.test_batch_vendor_outage_drills import attempts, populate


def test_worker_restart_mid_vendor_call_reconciles_then_fails_over(monkeypatch):
    world = populate(DrillWorld(monkeypatch), until=200.0)
    world.crash_first_calls()
    assert_invariants(world.run(3 * 3600))
    for segment_id in world.provider_units():
        assert attempts(world, segment_id) == [('modulate', 'abandoned'), ('soniox', 'ok')]


def test_worker_restart_mid_vendor_call_without_a_second_vendor_is_terminal(monkeypatch):
    """Paid-once: an abandoned call is presumed billed, so with no second vendor the unit ends
    failed_held. Pinned until the paid-once rule for abandoned calls is decided."""
    world = populate(DrillWorld(monkeypatch, table=route_table(soniox=False)), until=200.0)
    world.crash_first_calls()
    summary = assert_invariants(world.run(3 * 3600), all_committed=False, allow_failed_held=len(world.units))
    assert sorted(summary['failed_held_vendor']) == sorted(world.provider_units())


def test_duplicate_delivery_outside_the_outbox_fence_calls_the_vendor_once(monkeypatch):
    world = populate(DrillWorld(monkeypatch), until=200.0)
    world.duplicate_first_deliveries()
    assert_invariants(world.run(3600))
    assert set(world.billed_posts().values()) == {1}


def test_a_late_result_after_the_unit_moved_on_is_never_written(monkeypatch):
    """The first call outlives the outbox lease; the watchdog's redelivery abandons it and fails the
    unit over to Soniox, which commits; the late Modulate answer then settles as superseded."""
    world = DrillWorld(monkeypatch, modulate=VendorScript([(0.0, 400.0, 'slow')], slow_seconds=2000.0))
    world.add_owner('owner-a')
    world.upload('owner-a', 'ja', 10.0)
    assert_invariants(world.run(3 * 3600))
    (segment_id,) = world.units
    assert attempts(world, segment_id) == [('modulate', 'abandoned'), ('soniox', 'ok')]
    assert 'soniox' in world.job(segment_id)['result']['result_uri'] or world.artifacts.writes[segment_id] == 2
    assert world.stale_settles == 1
