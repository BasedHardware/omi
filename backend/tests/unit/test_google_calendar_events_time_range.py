"""GET /v1/calendar/google/events must reject an inverted time range with a 400.

``list_google_calendar_events`` (routers/google_calendar.py) forwarded ``time_min``
and ``time_max`` straight to the Google Calendar API without checking their order.
Google rejects ``timeMax <= timeMin`` with a 400 ("time range is empty"), and the
router's blanket ``except Exception`` turned that client mistake into an HTTP 500
"Failed to fetch calendar events from provider." It also spent a provider call and
recorded an integration sync failure for what is a malformed request.

The sibling ``get_calendar_capture_gaps`` route in the same file already rejects
``end <= start`` with a 400 before reading the token or calling Google. The events
route now applies the same check (when both bounds are given) before any token read,
telemetry, or provider call.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from routers import google_calendar as gc_routes


def _install_fakes(monkeypatch):
    run_blocking = AsyncMock(return_value=("fake-token", {}))

    async def fake_google_events(**kwargs):
        # Mirror Google: an empty or inverted window is a provider-side 400.
        if kwargs["time_min"] and kwargs["time_max"] and kwargs["time_max"] <= kwargs["time_min"]:
            raise RuntimeError("Google Calendar API error 400: timeRangeEmpty")
        return [], False

    get_events = AsyncMock(side_effect=fake_google_events)
    attempted = []
    monkeypatch.setattr(gc_routes, "run_blocking", run_blocking)
    monkeypatch.setattr(gc_routes, "get_google_calendar_events_with_truncation", get_events)
    monkeypatch.setattr(gc_routes, "emit_sync_attempted", lambda ctx: attempted.append(ctx))
    monkeypatch.setattr(gc_routes, "emit_sync_failed", lambda ctx, err: None)
    monkeypatch.setattr(gc_routes, "emit_sync_succeeded", lambda ctx, item_count: None)
    return run_blocking, get_events, attempted


async def _call(time_min, time_max):
    return await gc_routes.list_google_calendar_events(
        time_min=time_min,
        time_max=time_max,
        q=None,
        max_results=20,
        x_app_platform=None,
        x_app_version=None,
        x_app_build=None,
        uid="uid-1",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "time_min,time_max",
    [
        (datetime(2026, 1, 2, tzinfo=timezone.utc), datetime(2026, 1, 1, tzinfo=timezone.utc)),
        (datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 1, tzinfo=timezone.utc)),
        # Naive bounds are treated as UTC before comparison.
        (datetime(2026, 1, 2), datetime(2026, 1, 1)),
    ],
)
async def test_inverted_or_empty_range_is_400_without_provider_call(monkeypatch, time_min, time_max):
    run_blocking, get_events, attempted = _install_fakes(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        await _call(time_min, time_max)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "time_max must be after time_min"
    get_events.assert_not_awaited()
    run_blocking.assert_not_awaited()
    assert attempted == []


@pytest.mark.asyncio
async def test_valid_range_still_fetches_events(monkeypatch):
    _, get_events, attempted = _install_fakes(monkeypatch)

    result = await _call(datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=timezone.utc))

    assert result == []
    get_events.assert_awaited_once()
    kwargs = get_events.await_args.kwargs
    assert kwargs["time_min"] == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert kwargs["time_max"] == datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert len(attempted) == 1


@pytest.mark.asyncio
async def test_single_bound_is_not_rejected(monkeypatch):
    _, get_events, _ = _install_fakes(monkeypatch)

    await _call(None, datetime(2026, 1, 2, tzinfo=timezone.utc))
    await _call(datetime(2026, 1, 2, tzinfo=timezone.utc), None)

    assert get_events.await_count == 2
