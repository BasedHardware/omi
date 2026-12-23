"""Run the virtual pendant suite in CI, which selects from tests/unit, and hold its server model to production."""

from types import SimpleNamespace

import pytest

from testing.replay_harness.test_virtual_pendant_chaos import *  # noqa: F401,F403
from testing.replay_harness.virtual_pendant_model import DAY, EARLIEST, LOOKBACK, START, UNSET_CLOCK, Rules, Server
from utils.sync.lanes import classify_sync_lane


@pytest.mark.parametrize(
    'starts,refused',
    [
        ([START], False),
        ([START - LOOKBACK], False),
        ([START - LOOKBACK - 1], True),
        ([START, START - LOOKBACK - DAY], True),
        ([EARLIEST], True),
        ([EARLIEST - 1], False),
        ([UNSET_CLOCK], False),
        ([UNSET_CLOCK, START - LOOKBACK - 1], True),
    ],
)
def test_model_refuses_the_same_uploads_as_production(monkeypatch, starts, refused):
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(LOOKBACK))
    monkeypatch.delenv('SYNC_EARLY_CAPTURE_CLAMP_ENABLED', raising=False)
    lane = classify_sync_lane([f'audio_omi_{start}.bin' for start in starts], client_device_id='pendant', now=START)
    batch = [SimpleNamespace(key=start, start=start, tokens=()) for start in starts]
    model = Server(SimpleNamespace(now=START, rules=Rules())).receive(batch, None)
    assert (not lane.automatic_recovery_allowed, model == 'too_old') == (refused, refused)
