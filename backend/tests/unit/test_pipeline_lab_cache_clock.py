"""The scenario lab ages the shared read cache on its own clock: a slow host reads no document twice."""

from contextlib import ExitStack
import datetime as dt
import time

import fakeredis
import pytest

from database import fsr_read_cache as cache
from testing.pipeline_lab.stack.cache_clock import install_cache_clock
from testing.pipeline_lab.stack.clock import LabClock

FAMILY = 'deletion_marker_cache'
T0 = dt.datetime(2026, 3, 14, 9, 0, tzinfo=dt.timezone.utc)


class Lab:
    def __init__(self, client):
        self.client, self.clock, self.fetches, self.fetch_seconds = client, LabClock(T0, tick=False), 0, 0.0

    def read(self, seconds=1):
        def fetch():
            self.fetches += 1
            time.sleep(self.fetch_seconds)

        assert cache.cached_read(FAMILY, 'uid', 'absent', fetch, seconds=seconds) is None
        return self.fetches


@pytest.fixture()
def lab(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(cache, '_redis', lambda: client)
    monkeypatch.setattr(cache, 'lever_enabled', lambda *_: True)
    return Lab(client)


def test_without_the_lab_clock_a_slow_host_reads_again(lab):
    assert lab.read() == 1
    time.sleep(1.1)
    assert lab.read() == 2


def test_a_slow_host_reads_once(lab):
    with ExitStack() as stack:
        install_cache_clock(stack, lab.clock)
        assert lab.read() == 1
        assert {lab.client.pttl(key) for key in lab.client.keys()} == {-1}
        time.sleep(1.1)
        assert lab.read() == 1


def test_a_slow_read_does_not_shorten_the_lifetime(lab):
    lab.fetch_seconds = 1.1
    with ExitStack() as stack:
        install_cache_clock(stack, lab.clock)
        lab.read(seconds=2)
        lab.clock.advance(1.5)
        assert lab.read(seconds=2) == 1


def test_an_entry_leaves_when_the_lab_clock_passes_its_lifetime(lab):
    with ExitStack() as stack:
        install_cache_clock(stack, lab.clock)
        lab.read()
        lab.clock.advance(0.75)
        assert lab.read() == 1
        lab.clock.advance(0.25)
        assert lab.read() == 2


def test_a_write_still_drops_the_entry(lab):
    with ExitStack() as stack:
        install_cache_clock(stack, lab.clock)
        lab.read()
        with cache.writing(FAMILY, 'uid'):
            pass
        assert lab.read() == 2


def test_the_product_function_is_restored(lab):
    original = cache._eval
    with ExitStack() as stack:
        install_cache_clock(stack, lab.clock)
        assert cache._eval is not original
    assert cache._eval is original
