"""Run the virtual pendant suite in CI, which selects from tests/unit, and hold its server model to production."""

from types import SimpleNamespace

import pytest

from testing.replay_harness.test_virtual_pendant_chaos import *  # noqa: F401,F403
from testing.replay_harness.virtual_pendant_model import DAY, EARLIEST, LOOKBACK, UNSET_CLOCK, Rules, Server
from utils.sync.lanes import classify_sync_lane

NOW = EARLIEST + 700 * DAY  # In the past: the filename parser rejects stamps ahead of the real clock.


@pytest.mark.parametrize(
    'starts,refused',
    [
        ([NOW], False),
        ([NOW - LOOKBACK], False),
        ([NOW - LOOKBACK - 1], True),
        ([NOW, NOW - LOOKBACK - DAY], True),
        ([EARLIEST], True),
        ([EARLIEST - 1], False),
        ([UNSET_CLOCK], False),
        ([UNSET_CLOCK, NOW - LOOKBACK - 1], True),
    ],
)
def test_model_refuses_the_same_uploads_as_production(monkeypatch, starts, refused):
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(LOOKBACK))
    monkeypatch.delenv('SYNC_EARLY_CAPTURE_CLAMP_ENABLED', raising=False)
    lane = classify_sync_lane([f'audio_omi_{start}.bin' for start in starts], client_device_id='pendant', now=NOW)
    assert lane.reason != 'invalid_capture_time'
    batch = [SimpleNamespace(key=start, start=start, tokens=()) for start in starts]
    model = Server(SimpleNamespace(now=NOW, rules=Rules())).receive(batch, None)
    assert (not lane.automatic_recovery_allowed, model == 'too_old') == (refused, refused)
