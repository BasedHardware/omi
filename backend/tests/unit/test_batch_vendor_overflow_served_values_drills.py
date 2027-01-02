"""Drills for the vendor overflow values production serves: 10 minutes and 64/20 slots against the
code defaults of 20 minutes and 16/6 (2026-12-01).

Owns the old-against-new comparison only. Each drill serves the shipped route table and reads the
overflow settings from the production overlay itself, then runs the real admission, slice C health,
overflow pump, provider stage, GPU scheduler and ordered merge on SimStore with scripted fake vendors
(``testing/vendor_drill.py``). Synthetic owners and audio; no vendor is called and nothing leaves the
process. The outage drills for the routing itself stay in ``test_batch_vendor_outage_drills.py``; these
live apart so that file keeps its own per-file wall budget.
"""

import json
from pathlib import Path
import random

import pytest
import yaml

from database import sync_ledger  # noqa: F401  # warm legacy_dark's lazy ledger import outside the call budget
from testing.vendor_drill import EPOCH, DrillWorld, VendorScript, assert_invariants
from utils.batch_pipeline import admission  # noqa: F401  # warm its fair-use/backfill imports
from utils.batch_pipeline import provider_stt
from utils.observability.reasons import VendorAttemptOutcome

pytestmark = pytest.mark.slow

PROBE_INTERVAL = 30.0  # slice C: one fleet-wide half-open probe per interval while open


def calls(world, service):
    return sum(1 for post in world.posts if post.service == service)


BACKEND = Path(__file__).resolve().parents[2]
PROD_TABLE = json.loads((BACKEND / 'deploy' / 'batch-pipeline' / 'vendor_route_table.prod.json').read_text())
OVERFLOW_SETTINGS = ('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS', 'BATCH_VENDOR_HEALTH_THRESHOLDS')
# Both unset: the code defaults production ran until this change (1200 s; 16 Modulate and 6 Soniox slots).
BEFORE = dict.fromkeys(OVERFLOW_SETTINGS)
VENDOR_SECONDS = 14.0  # production 2026-12-01: a slot is held about 14 s from mint to settle


def served_values() -> dict:
    """What the production overlay serves where the pump and the vendor calls run."""
    overlay = yaml.safe_load((BACKEND / 'deploy' / 'runtime_env' / 'prod.overlay.yaml').read_text())
    env = overlay['overlay']['cloud_run']['services']['backend-integration']['env']
    return {name: env[name]['value'] for name in OVERFLOW_SETTINGS}


def production_world(monkeypatch, values, *, modulate=None, soniox=None):
    """The shipped route table (English: GPU, then Modulate, then Soniox; other languages Soniox
    first), no GPU worker, the production provider-stt queue size and the given overflow values."""
    monkeypatch.setattr(provider_stt, 'random', random.Random(7))  # the slot-wait jitter, fixed
    world = DrillWorld(
        monkeypatch,
        table=PROD_TABLE,
        gpu_workers=0,
        overflow=True,
        queue_concurrency=96,  # deploy/ops/prod.yaml provider-stt
        queue_rate=20.0,
        modulate=modulate or VendorScript(latency=VENDOR_SECONDS),
        soniox=soniox or VendorScript(latency=VENDOR_SECONDS),
    )
    for name, value in values.items():
        world.set_env(name, value)
    return world


def english_backlog(world, *, owners=40, each=10):
    """``owners * each`` English units admitted in the first minute: far more than any slot bound."""
    names = [f'owner-{index:03d}' for index in range(owners)]
    for name in names:
        world.add_owner(name)
    for round_ in range(each):
        for index, name in enumerate(names):
            world.upload(name, 'en', round_ * 6.0 + index * 0.1)
    return world


def calls_at_once(world, service) -> int:
    """Most requests the fake vendor had open at one time (each stays open VENDOR_SECONDS)."""
    edges = sorted(
        edge
        for post in world.posts
        if post.service == service
        for edge in ((post.at, 1), (post.at + VENDOR_SECONDS, -1))
    )
    open_now = most = 0
    for _, step in edges:
        open_now += step
        most = max(most, open_now)
    return most


def moved_at(world, segment_id):
    """Drill second of the unit's move, or None; whole seconds (a resumed run ticks 1e-6 s late)."""
    return next((round(when, 3) for when, moved, _ in world.overflow_moves if moved == segment_id), None)


@pytest.mark.parametrize('values,enter', [(BEFORE, 1200.0), (None, 600.0)], ids=['before-1200', 'served-600'])
def test_a_unit_moves_after_the_served_wait_and_never_sooner(monkeypatch, values, enter):
    """A unit that has waited 700 s stays on the GPU under 1200 and has moved under 600; one that has
    waited 500 s is on the GPU under both. Each then moves exactly at its own threshold."""
    world = production_world(monkeypatch, served_values() if values is None else values)
    for owner in ('owner-700', 'owner-500'):
        world.add_owner(owner)
    world.upload('owner-700', 'en', 0.0)
    world.upload('owner-500', 'en', 200.0)
    waited_700, waited_500 = 'u0000', 'u0001'
    world.run(700.0)
    assert world.job(waited_500)['state'] == 'ready' and moved_at(world, waited_500) is None
    if enter == 600.0:
        assert moved_at(world, waited_700) == 600.0
        assert world.job(waited_700)['state'] == 'committed' and world.units[waited_700].route == 'modulate'
    else:
        assert world.job(waited_700)['state'] == 'ready' and world.overflow_moves == []
    assert_invariants(world.run(enter + 300.0))
    assert (moved_at(world, waited_700), moved_at(world, waited_500)) == (enter, 200.0 + enter)
    assert set(world.billed_posts().values()) == {1}


def test_a_unit_stamped_under_the_old_wait_keeps_its_twenty_minutes(monkeypatch):
    """The due time is written at admission. A unit admitted while 1200 was served is first read by
    the pump at 1200 s, also after the setting drops to 600: the change acts on new admissions."""
    world = production_world(monkeypatch, BEFORE)
    world.add_owner('owner-a')
    world.upload('owner-a', 'en', 0.0)
    world.at(60.0, lambda w: [w.set_env(name, value) for name, value in served_values().items()])
    world.run(1190.0)
    assert world.overflow_moves == [] and world.job('u0000')['state'] == 'ready'
    assert_invariants(world.run(1300.0))
    assert moved_at(world, 'u0000') == 1200.0


def backlog_run(monkeypatch, values, *, horizon=1800.0):
    """400 English units with no GPU, and a Japanese unit every 20 s that only a vendor can serve."""
    world = english_backlog(production_world(monkeypatch, values))
    world.add_owner('owner-ja')
    for index in range(int((horizon - 300.0) // 20)):
        world.upload('owner-ja', 'ja', index * 20.0 + 0.05)
    assert_invariants(world.run(horizon))
    committed = {segment_id: when for when, segment_id in world.commits}
    english = [committed[s] - EPOCH for s, unit in world.units.items() if unit.language == 'en']
    japanese = [committed[s] - unit.admitted_at for s, unit in world.units.items() if unit.language == 'ja']
    minutes = {}
    for post in world.posts:
        if post.mode == 'ok':
            minutes[int((post.at - EPOCH) // 60)] = minutes.get(int((post.at - EPOCH) // 60), 0) + 1
    return {
        'world': world,
        'first_move': round(min(when for when, _, _ in world.overflow_moves), 3),
        'moved': len(world.overflow_moves),
        'slots': dict(world.slots_seen),
        'calls_at_once': {service: calls_at_once(world, service) for service in ('modulate', 'soniox')},
        'calls_a_minute': max(minutes.values()),
        'backlog_cleared': max(english),
        'japanese_wait': max(japanese),
    }


def test_the_served_slots_fill_and_are_never_exceeded_and_the_backlog_clears_sooner(monkeypatch):
    """Old values against the served ones on the same backlog. The pump fills exactly the slot bound
    of each vendor (16 and 6 before, 64 and 20 served) and the fake vendors never see more requests
    open than that; every unit moved had waited the threshold; Japanese units, which are vendor
    traffic the pump does not carry, keep getting slots while the backlog drains."""
    before = backlog_run(monkeypatch, BEFORE)
    served = backlog_run(monkeypatch, served_values())
    for result, enter, limits in ((before, 1200.0, (16, 6)), (served, 600.0, (64, 20))):
        world = result['world']
        assert result['slots'] == {'modulate': limits[0], 'soniox': limits[1]}
        assert result['calls_at_once'] == {'modulate': limits[0], 'soniox': limits[1]}
        assert result['moved'] == 400 and result['first_move'] == enter
        for when, segment_id, _ in world.overflow_moves:
            assert when >= world.units[segment_id].admitted_at - EPOCH + enter
        admitted = [world.units[segment_id].admitted_at for _, segment_id, _ in world.overflow_moves]
        assert admitted == sorted(admitted)  # oldest first
        assert {world.units[s].route for s in world.units if world.units[s].language == 'ja'} == {'modulate'}
        assert result['japanese_wait'] <= 60.0  # a Japanese unit never waits a minute for its slot
        assert set(world.billed_posts().values()) == {1}
    # About four times the vendor calls a minute, and the same backlog is transcribed much sooner.
    assert served['calls_a_minute'] >= 3.5 * before['calls_a_minute']
    assert served['backlog_cleared'] <= before['backlog_cleared'] - 600.0
    assert served['japanese_wait'] <= before['japanese_wait']


def out_of_credits(*services):
    """Open the breaker of each vendor as three credit refusals do (Modulate, 2026-12-01 15:00Z)."""

    def record(world):
        for service in services:
            for _ in range(3):
                world.health.record_attempt(service, VendorAttemptOutcome.CREDIT_REFUSAL)

    return record


def test_no_unit_moves_to_a_vendor_whose_breaker_is_open(monkeypatch):
    """Modulate out of credits before any unit is due. The pump moves nothing to it: waiting English
    goes to Soniox only, inside Soniox's 20 slots, while the rest waits in the GPU ring. Modulate
    sees at most the fleet's half-open probes and bills nothing; no unit is held or lost."""
    refusing = VendorScript([(0.0, 7200.0, '402')], latency=VENDOR_SECONDS)
    world = english_backlog(production_world(monkeypatch, served_values(), modulate=refusing))
    world.at(590.0, out_of_credits('modulate'))
    world.run(700.0)
    summary = assert_invariants(world, all_committed=False)
    assert set(summary['states']) <= {'committed', 'ready', 'provider_pending', 'provider_running'}
    assert summary['states']['ready'] > 200  # most of the backlog still waits for the GPU, with its audio
    assert world.overflow_moves and world.slots_seen == {'modulate': 0, 'soniox': 20}
    assert_invariants(world.run(1500.0))
    assert len(world.overflow_moves) == 400 and {vendor for _, _, vendor in world.overflow_moves} == {'soniox'}
    assert world.slots_seen == {'modulate': 0, 'soniox': 20} and calls_at_once(world, 'soniox') == 20
    assert not [post for post in world.posts if post.service == 'modulate' and post.billed]
    assert calls(world, 'modulate') <= (1500.0 - 590.0) / PROBE_INTERVAL + 1
    assert set(world.billed_posts().values()) == {1}


def test_with_every_vendor_breaker_open_units_stay_in_the_gpu_ring(monkeypatch):
    """Both vendors out of credits: nothing moves, nothing is held or failed, and every unit commits
    on the GPU when workers return. Known limit, pinned: a due unit read while no vendor is healthy
    loses its overflow stamp, so it stays a GPU unit after the vendors recover."""
    refusing = [VendorScript([(0.0, 7200.0, '402')], latency=VENDOR_SECONDS) for _ in range(2)]
    world = english_backlog(production_world(monkeypatch, served_values(), modulate=refusing[0], soniox=refusing[1]))
    world.at(590.0, out_of_credits('modulate', 'soniox'))
    world.run(1500.0)
    assert world.overflow_moves == [] and world.posts == []
    assert world.states() == {'ready': 400}
    assert world.slots_seen == {'modulate': 0, 'soniox': 0}
    assert not [s for s in world.units if 'overflow_language' in world.job(s)]
    world.set_gpu_workers(8)
    assert_invariants(world.run(3 * 3600.0))
    assert world.gpu_completions == 400 and world.overflow_moves == []
