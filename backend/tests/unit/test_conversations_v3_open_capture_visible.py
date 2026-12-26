"""A capture still owing its transcript stays visible to the hold (``CONVERSATIONS_V3_OPEN_CAPTURE_HOLD_VISIBLE``).

The builder loads pending recordings and its commit clears their mark. A pass that ran while the next capture was open
therefore hid that capture from the pass that locks the card before it (``pending_hold``): on 2026-12-20 to 22 most
quick splits came from this. Every pass here is the real loader, reconcile and commit. Synthetic rows only.
"""

from datetime import timedelta

import pytest

from utils.conversations.v3 import pending_hold, policy, preview_wakes, service
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, reconcile_at, speech
from tests.unit.test_conversations_v3_successor_hold import cards, land, real_loader, recording_row, seal

SWITCH = 'CONVERSATIONS_V3_OPEN_CAPTURE_HOLD_VISIBLE'
SEGMENTS = speech(10)
END = T0 + timedelta(seconds=SEGMENTS[-1]['end'])
OPENED = END + timedelta(seconds=120)
LANDED = END + timedelta(seconds=150)
HOLD_END = OPENED + policy.TRANSCRIPT_WAIT


@pytest.fixture(autouse=True)
def default_switches(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.delenv('CONVERSATIONS_V3_PENDING_CAPTURE_HOLD', raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')


def opened(cid='b', start=OPENED, **fields):
    """A capture as the create path stores it: open, no transcript, marked pending."""
    row = recording_row(cid, start, status='in_progress', finished_at=start)
    return {**row, 'v3_pending': True, 'v3_pending_since': start, 'v3_speech_landed_at': start, **fields}


@pytest.fixture
def scene(strict, monkeypatch):
    """A's speech ended and its quiet seal came 120 s later, when B opened; A's transcript lands 30 s after that."""
    strict.rows[path('a')] = recording_row('a', T0, status='in_progress', finished_at=END)
    seal(strict, 'a', OPENED)
    land(strict, 'a', SEGMENTS, LANDED)
    strict.rows[path('b')] = opened()
    loader = real_loader(strict, monkeypatch)

    async def run(now):
        assert await reconcile_at(strict, monkeypatch, now, loader=loader) == 'committed'
        return strict.rows[path('b')]

    return run


LOCK_DUE = LANDED + timedelta(seconds=301)


@pytest.mark.asyncio
async def test_an_earlier_pass_does_not_hide_the_open_capture_from_the_locking_pass(scene, strict):
    b = await scene(LANDED + timedelta(seconds=1))
    assert (b['v3_pending'], b['v3_pending_since']) == (True, HOLD_END)
    await scene(LOCK_DUE)
    assert [open_ for _, open_, _ in cards(strict)] == [True]


@pytest.mark.asyncio
async def test_its_speech_joins_the_held_card(scene, strict):
    await scene(LANDED + timedelta(seconds=1))
    await scene(LOCK_DUE)
    landed = LOCK_DUE + timedelta(seconds=120)
    seal(strict, 'b', landed - timedelta(seconds=60))
    land(strict, 'b', [{**s, 'id': 'b' + s['id']} for s in speech(4)], landed)
    b = await scene(landed + timedelta(seconds=1))
    assert [ids for ids, *_ in cards(strict)] == [['a', 'b']]
    assert (b['v3_pending'], b['v3_pending_since']) == (False, None)


@pytest.mark.asyncio
async def test_the_hold_ends_fifteen_minutes_after_the_capture_opened(scene, strict):
    await scene(LANDED + timedelta(seconds=1))
    for seconds in (-600, -300, -1):
        b = await scene(HOLD_END + timedelta(seconds=seconds))
        assert b['v3_pending_since'] == HOLD_END  # an absolute deadline: no pass moves it
        assert [open_ for _, open_, _ in cards(strict)] == [True]
    b = await scene(HOLD_END + timedelta(seconds=1))
    assert (b['v3_pending'], b['v3_pending_since']) == (False, None)
    assert [open_ for _, open_, _ in cards(strict)] == [False]


@pytest.mark.asyncio
async def test_off_clears_the_mark_and_the_card_locks_early(scene, strict, monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    assert (await scene(LANDED + timedelta(seconds=1)))['v3_pending'] is False
    await scene(LOCK_DUE)
    assert [open_ for _, open_, _ in cards(strict)] == [False]


@pytest.mark.asyncio
async def test_a_lone_open_capture_asks_for_no_wake_and_no_second_pass(strict, monkeypatch):
    # Nothing but the open capture: the pass keeps it pending, reports it deferred and schedules nothing. After the
    # hold the sweep's one pass clears it for good.
    strict.rows[path('b')] = opened()
    loader = real_loader(strict, monkeypatch)
    wakes, asked, loads = [], [], []

    def counted(uid, **kwargs):
        loads.append(uid)
        return loader(uid, **kwargs)

    def owed(uid, deferred=(), now=None):
        asked.append(set(deferred))
        return any(p[-1] not in deferred and row.get('v3_pending') for p, row in strict.rows.items() if len(p) == 4)

    async def run(now):
        with monkeypatch.context() as patch:
            # reconcile_at installs its own quiet stubs; these replace them for the pass.
            real = service.reconcile

            async def observed(*args, **kwargs):
                patch.setattr(service, 'has_pending', owed)
                patch.setattr(service, 'enqueue', lambda *a, **kw: wakes.append(kw.get('source')))
                patch.setattr(service, 'reconcile', real)
                return await real(*args, **kwargs)

            patch.setattr(service, 'reconcile', observed)
            await reconcile_at(strict, patch, now, loader=counted)

    await run(OPENED + timedelta(seconds=1))
    assert strict.rows[path('b')]['v3_pending'] is True
    await run(HOLD_END + timedelta(minutes=10))
    assert strict.rows[path('b')]['v3_pending'] is False
    assert wakes == [] and len(loads) == 2 and asked == [{'b'}, set()]


NOW = OPENED + timedelta(seconds=60)


@pytest.mark.parametrize(
    'row,now,kept',
    [
        (opened(), NOW, HOLD_END),
        (opened(), HOLD_END, None),  # abandoned: never sealed
        (opened(v3_pending=False), NOW, None),  # a mark is kept, never made
        (opened(record_lane_owner=None), NOW, None),  # a streaming capture's speech lands as it comes
        (opened(transcript_segments=SEGMENTS), NOW, None),
        (opened(status='completed', v3_manual_end=True), NOW, None),  # its cut's own wait keeps it
        (opened(status='completed', record_projection_revision=1), NOW, None),  # landed, silent
        (opened(status='processing', finalization_status='dead_letter'), NOW, None),
        (
            opened(status='completed', record_sealed_at=NOW.timestamp()),  # sealed, its transcript still to land
            NOW,
            NOW + policy.TRANSCRIPT_WAIT,
        ),
        (
            opened(status='completed', record_sealed_at=NOW.timestamp()),
            NOW + policy.TRANSCRIPT_WAIT,
            None,
        ),
    ],
)
def test_which_captures_stay_visible_and_until_when(row, now, kept):
    pending_hold.keep_visible([row], now)
    assert preview_wakes([], {'b': row}, now=now) == ({'b': kept} if kept else {})
    # Placed on a card by this pass, it owes this mark nothing.
    assert preview_wakes([{'v3_recording_ids': ['b']}], {'b': row}, now=now) == {}


def test_the_hold_switch_off_keeps_nothing_pending(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_PENDING_CAPTURE_HOLD', 'off')
    row = opened()
    pending_hold.keep_visible([row], NOW)
    assert pending_hold.VISIBLE_UNTIL not in row
