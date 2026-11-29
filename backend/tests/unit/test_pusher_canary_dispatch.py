"""Exercise protected Pusher dispatch timing and exact restoration without a cluster."""

from dataclasses import replace
import json

import pytest

from scripts.canary_statistics import Population
from scripts.pusher_canary_dispatch import dispatch
from scripts.pusher_canary_guard import CUSTODY_COUNTERS, STAGES, Minute, PodMinute, StageEvidence
from scripts.pusher_canary_routes import Route, RouteIdentity, RouteSnapshot
from scripts.pusher_canary_transaction import Incumbent, Journal, restore


class FakePlatform:
    def __init__(self, route, *, trip=False, cancel=False, rate=100):
        self.current = route
        self.clock = 0
        self.trip = trip
        self.cancel = cancel
        self.rate = rate
        self.receipts = []
        self.acknowledged = []

    def wait(self, seconds):
        self.clock += seconds

    def read(self, identity):
        assert self.current.identity == identity
        return self.current

    def patch(self, identity, operations):
        assert self.current.identity == identity
        assert operations[1]['value'] == self.current.version
        assert operations[2]['value'] == self.current.encoded
        encoded = operations[-1]['value']
        self.current = replace(
            self.current,
            version=str(int(self.current.version) + 1),
            encoded=encoded,
            route=Route(**json.loads(encoded)),
        )

    def preflight(self, journal):
        assert journal.saved == self.current
        return self.rate

    def acknowledge(self, route):
        self.acknowledged.append(route)

    def collect(self, route, start, deadline):
        if self.cancel:
            raise KeyboardInterrupt
        awake = max(0, (self.clock - start) // 60 - 1)
        end = start + awake * 60
        pod = PodMinute('a', 15, 10, 0, 0.2, dict.fromkeys(CUSTODY_COUNTERS, 0))
        candidate = replace(pod, uid='b')
        if self.trip:
            candidate = replace(candidate, custody_deltas=dict.fromkeys(CUSTODY_COUNTERS, 1))
        minutes = tuple(Minute(ts, (pod,), (candidate,), True) for ts in range(start + 60, end + 1, 60))
        return StageEvidence(
            route.route.share,
            start,
            end,
            self.clock,
            frozenset({'a'}),
            frozenset({'b'}),
            minutes,
            Population(0, 200),
            Population(0, 200),
            True,
        )

    def verify_full_load(self, route):
        assert route.route.share == 90

    def monitor(self, route):
        assert route.route.share == 100


@pytest.fixture
def journal():
    route = RouteSnapshot(RouteIdentity('dev', 'route', 'config-uid'), '10', '{"stable":"a"}', Route('a'))
    incumbent = Incumbent('pusher', 'deployment-uid', 2, 'example.net/pusher@sha256:' + 'a' * 64, 'pusher', 5)
    return Journal('dispatch', route, incumbent)


def run(platform, journal, path):
    dispatch(platform, journal, path, 0, lambda: platform.clock, platform.wait, platform.receipts.append)


def test_all_stages_finalize_only_after_monitor_and_keep_drain_pending(journal, tmp_path):
    path = tmp_path / 'journal.json'
    platform = FakePlatform(journal.saved)
    run(platform, journal, path)

    assert [event['stage'] for event in platform.receipts if event.get('verdict') == 'PASS'] == [
        'rollback-readiness',
        *STAGES,
        'promotion',
    ]
    assert platform.current.route == Route('b')
    assert platform.receipts[-1]['drain'] == 'PENDING'
    assert Journal.read(path) == journal
    with pytest.raises(ValueError, match='outside the journaled dispatch'):
        restore(platform, journal)


@pytest.mark.parametrize(('failure', 'flags'), [(ValueError, {'trip': True}), (KeyboardInterrupt, {'cancel': True})])
def test_trip_and_interruption_restore_original_bytes(journal, tmp_path, failure, flags):
    platform = FakePlatform(journal.saved, **flags)
    with pytest.raises(failure):
        run(platform, journal, tmp_path / 'journal.json')
    assert platform.current.encoded == journal.saved.encoded
    assert platform.acknowledged[-1] == platform.current
    assert platform.receipts[-1]['verdict'] == 'RESTORED'
    assert restore(platform, journal) == platform.current


def test_infeasible_admission_refuses_before_journaling_or_patching(journal, tmp_path):
    path = tmp_path / 'journal.json'
    platform = FakePlatform(journal.saved, rate=20)
    with pytest.raises(ValueError, match='budget'):
        run(platform, journal, path)
    assert platform.current == journal.saved
    assert not path.exists()
