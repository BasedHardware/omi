"""Margin 50 row #20: a provider-STT unit that waited for a vendor slot looks again before its fenced read.

Slot waits were ~1.62M/day of 1.70M provider-STT deferrals; each re-ran the privacy walk and the funding
check (~15 Firestore reads) only to find every vendor still full.
"""

import pytest

from tests.unit import test_batch_vendor_overflow_pump as pump_tests
from database.outbox_provider_stt import _claim
from utils.batch_pipeline import slot_precheck
from utils.batch_pipeline import vendor_health as vh
from utils.batch_pipeline.provider_stt import SLOT_RETRY_SECONDS, ProviderSttStage
from utils.batch_pipeline.slot_precheck import SLOT_WAIT_CAUSE

# Shared fixtures and helpers from the overflow pump suite (pytest finds fixtures by module attribute).
_env, store = pump_tests._env, pump_tests.store
NOW, ENTER, OWNERS = pump_tests.NOW, pump_tests.ENTER, pump_tests.OWNERS
Clock, NoAudio, Outbox = pump_tests.Clock, pump_tests.NoAudio, pump_tests.Outbox
gpu_unit, health, run = pump_tests.gpu_unit, pump_tests.health, pump_tests.run


def waiting_unit(store, h):
    """A moved unit whose pump reservation lapsed, with both vendor slots held by other work."""
    gpu_unit(store, 'u', OWNERS[0], enqueued_at=NOW - ENTER - 100)
    assert run(store, Outbox(), h, vendors=('modulate',)).moved == 1
    h.clock.now += vh.SLOT_LEASE_SECONDS
    assert h.reserve_slot('modulate', 'other') and h.reserve_slot('soniox', 'other')


def stage(store, h, *, streak):
    s = ProviderSttStage(store, NoAudio(), allowed=lambda *_: True, health=h, clock=Clock(NOW + 5), armed=lambda: True)
    s.slot_streak = streak
    return s


def fenced_reads(s, monkeypatch):
    calls = []
    original = s.protocol.read
    monkeypatch.setattr(s.protocol, 'read', lambda segment_id: calls.append(segment_id) or original(segment_id))
    return calls


def test_a_slot_wait_records_its_cause(store):
    h = health(limits={'modulate': 1, 'soniox': 1})
    waiting_unit(store, h)
    outcome = stage(store, h, streak=None).run('u')
    assert (outcome.outcome, outcome.reason, outcome.defer_cause) == ('deferred', 'not_due', SLOT_WAIT_CAUSE)


def test_a_repeat_wait_skips_the_fenced_read(store, monkeypatch):
    monkeypatch.delenv(slot_precheck.SLOT_PRECHECK_ENV, raising=False)
    h = health(limits={'modulate': 1, 'soniox': 1})
    waiting_unit(store, h)
    s = stage(store, h, streak=0)
    reads = fenced_reads(s, monkeypatch)
    outcome = s.run('u')
    assert (outcome.outcome, outcome.defer_cause) == ('deferred', 'slot_wait_unfenced_1')
    assert NOW + 5 + SLOT_RETRY_SECONDS <= outcome.available_at <= NOW + 5 + 2 * SLOT_RETRY_SECONDS
    assert reads == []


def test_unfenced_waits_are_capped(store, monkeypatch):
    monkeypatch.delenv(slot_precheck.SLOT_PRECHECK_ENV, raising=False)
    h = health(limits={'modulate': 1, 'soniox': 1})
    waiting_unit(store, h)
    s = stage(store, h, streak=slot_precheck.MAX_UNFENCED - 1)
    reads = fenced_reads(s, monkeypatch)
    assert s.run('u').defer_cause == f'slot_wait_unfenced_{slot_precheck.MAX_UNFENCED}'
    assert reads == []
    s.slot_streak = slot_precheck.MAX_UNFENCED  # the cap: this delivery runs the privacy fence again
    assert s.run('u').defer_cause == SLOT_WAIT_CAUSE
    assert reads == ['u']


def test_a_free_slot_takes_the_full_path(store, monkeypatch):
    monkeypatch.delenv(slot_precheck.SLOT_PRECHECK_ENV, raising=False)
    h = health(limits={'modulate': 2, 'soniox': 1})
    waiting_unit(store, h)
    s = stage(store, h, streak=0)
    reads = fenced_reads(s, monkeypatch)
    with pytest.raises(AssertionError, match='must not read its audio'):
        s.run('u')  # the precheck found a free slot: fenced read, funding, slot taken, then the audio
    assert reads == ['u']


def test_kill_switch_restores_the_fenced_read(store, monkeypatch):
    monkeypatch.setenv(slot_precheck.SLOT_PRECHECK_ENV, 'off')
    h = health(limits={'modulate': 1, 'soniox': 1})
    waiting_unit(store, h)
    s = stage(store, h, streak=0)
    reads = fenced_reads(s, monkeypatch)
    assert s.run('u').defer_cause == SLOT_WAIT_CAUSE
    assert reads == ['u']


def test_a_first_delivery_keeps_the_fenced_read(store, monkeypatch):
    monkeypatch.delenv(slot_precheck.SLOT_PRECHECK_ENV, raising=False)
    h = health(limits={'modulate': 1, 'soniox': 1})
    waiting_unit(store, h)
    s = stage(store, h, streak=None)
    reads = fenced_reads(s, monkeypatch)
    s.run('u')
    assert reads == ['u']


def test_slots_full_answers_false_on_any_doubt():
    h = health(limits={'modulate': 1})
    assert not h.slots_full('modulate', 'u')  # free
    assert h.reserve_slot('modulate', 'other')
    assert h.slots_full('modulate', 'u')
    assert not h.slots_full('modulate', 'other')  # the holder may adopt its own slot
    assert not health(limits={'modulate': 1}, enabled=False).slots_full('modulate', 'u')

    class Broken(vh.MemoryStore):
        def slots_in_use(self, service, now):
            raise RuntimeError('store down')

    assert not health(shared=Broken(), limits={'modulate': 1}).slots_full('modulate', 'u')


def test_the_claim_carries_the_previous_defer_cause():
    row = {
        'segment_id': 's',
        'lease_token': 't',
        'task_token': 'w',
        'attempts': 1,
        'lease_until': 0.0,
        'owner_id': 'synthetic-owner',
        'deferred_reason': SLOT_WAIT_CAUSE,
    }
    assert slot_precheck.unfenced_streak(_claim(row)) == 0
    assert slot_precheck.unfenced_streak(_claim({**row, 'deferred_reason': 'slot_wait_unfenced_3'})) == 3
    assert slot_precheck.unfenced_streak(_claim({**row, 'deferred_reason': 'not_due'})) is None
    assert slot_precheck.unfenced_streak(_claim({**row, 'deferred_reason': 'slot_wait_unfenced_x'})) is None
    fresh = _claim({**row, 'deferred_reason': None})
    assert fresh.payload == {'segment_id': 's'}  # a fresh row's claim keeps its old shape
    assert slot_precheck.unfenced_streak(fresh) is None
