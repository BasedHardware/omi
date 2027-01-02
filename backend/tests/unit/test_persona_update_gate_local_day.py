"""The once-a-day persona regeneration gate must expire on the user's midnight.

`set_persona_update_timestamp` set a TTL running to UTC midnight, so west of UTC the
gate cleared in the middle of the afternoon and a user could trigger a second full
persona regeneration, with its LLM calls, inside one of their own days.
"""

import asyncio
from unittest.mock import Mock
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import fakeredis
import pytest

from database import redis_db
from utils import apps


@pytest.fixture
def ttl(monkeypatch):
    captured = {}

    class _Redis:
        @staticmethod
        def set(key, value, ex=None, nx=False):
            captured['key'] = key
            captured['ttl'] = ex

    monkeypatch.setattr(redis_db, 'r', _Redis)
    return captured


def _freeze(monkeypatch, instant):
    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, zone=None):
            return instant.astimezone(zone or timezone.utc)

    monkeypatch.setattr(redis_db, 'datetime', _FrozenDatetime)


def test_the_gate_clears_at_the_users_midnight_not_utcs(ttl, monkeypatch):
    la = ZoneInfo('America/Los_Angeles')
    # 23:00 local is already the next UTC day, so a UTC TTL would be ~25 hours here.
    _freeze(monkeypatch, datetime(2026, 9, 20, 23, 0, tzinfo=la))

    redis_db.set_persona_update_timestamp('uid_1', la)

    assert ttl['ttl'] == pytest.approx(3600, abs=5)


def test_an_afternoon_update_still_holds_the_gate_past_utc_midnight(ttl, monkeypatch):
    la = ZoneInfo('America/Los_Angeles')
    # 16:00 local is 23:00 UTC: a UTC TTL would free the gate one hour later.
    _freeze(monkeypatch, datetime(2026, 9, 20, 16, 0, tzinfo=la))

    redis_db.set_persona_update_timestamp('uid_1', la)

    assert ttl['ttl'] == pytest.approx(8 * 3600, abs=5)


def test_without_a_zone_the_ttl_still_runs_to_utc_midnight(ttl, monkeypatch):
    _freeze(monkeypatch, datetime(2026, 9, 20, 23, 0, tzinfo=timezone.utc))

    redis_db.set_persona_update_timestamp('uid_1')

    assert ttl['ttl'] == pytest.approx(3600, abs=5)


def test_the_ttl_is_never_zero_or_negative(ttl, monkeypatch):
    kiritimati = ZoneInfo('Pacific/Kiritimati')
    _freeze(monkeypatch, datetime(2026, 9, 20, 23, 59, 59, tzinfo=kiritimati))

    redis_db.set_persona_update_timestamp('uid_1', kiritimati)

    assert ttl['ttl'] >= 1


def test_a_refresh_that_failed_frees_only_the_gate_it_closed(monkeypatch):
    server = fakeredis.FakeServer()
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis(server=server))
    monkeypatch.setattr(redis_db, 'request_deadline_redis_client', lambda: fakeredis.FakeRedis(server=server))
    failed = redis_db.set_persona_update_timestamp('uid_1')
    redis_db.clear_persona_update_timestamp('uid_1')
    rebuilt = redis_db.set_persona_update_timestamp('uid_1')

    assert redis_db.set_persona_update_timestamp('uid_1') is None
    redis_db.clear_persona_update_timestamp('uid_1', failed)
    assert not redis_db.can_update_persona('uid_1')

    redis_db.clear_persona_update_timestamp('uid_1', rebuilt)
    assert redis_db.can_update_persona('uid_1')


@pytest.mark.parametrize('failure', [None, 'exception', 'unsaved'])
def test_persona_batch_limits_parallelism_and_keeps_daily_mark_after_read(monkeypatch, failure):
    active = peak = completed = 0
    personas = [{'id': index, 'private_sources': 'public_only'} for index in range(8)]

    async def update(persona, *, recent):
        nonlocal active, peak, completed
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        completed += 1
        if persona['id'] == 0 and failure:
            if failure == 'exception':
                raise RuntimeError('failed refresh')
            return False
        return True

    clear = Mock()
    monkeypatch.setattr(apps, 'generated_compute_allowed', Mock(return_value=True))
    monkeypatch.setattr(apps, 'can_update_persona', lambda uid: True)
    monkeypatch.setattr(apps, '_persona_gate_zone', lambda uid: timezone.utc)
    monkeypatch.setattr(apps, 'get_omi_personas_by_uid_db', lambda uid: personas)
    monkeypatch.setattr(apps, 'set_persona_update_timestamp', Mock(return_value='mark'))
    monkeypatch.setattr(apps, 'clear_persona_update_timestamp', clear)
    monkeypatch.setattr(apps, 'update_persona_prompt', update)
    try:
        previous_loop = asyncio.get_event_loop()
    except RuntimeError:
        previous_loop = None
    try:
        apps.update_personas_async('owner')
    finally:
        asyncio.set_event_loop(previous_loop)
    assert completed == 8
    assert peak == 4
    # A failed persona refresh after the conversation read must not reopen the
    # once-a-day gate, or a persistently failing persona re-runs sibling LLM work
    # on every subsequent memory write.
    clear.assert_not_called()
