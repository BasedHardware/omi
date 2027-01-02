from datetime import datetime, timedelta, timezone
import json

import pytest
from pydantic import ValidationError

from models.chat import (
    ChatLocationContext,
    SendMessageRequest,
    parse_chat_location_form,
    parse_optional_time_zone,
)
from utils.llm.chat import get_current_datetime_block
from utils.messaging.context import assemble
from utils.retrieval.chat_mount import chat_mount


def test_chat_location_context_validates_bounds_and_quantizes_coordinates():
    loc = ChatLocationContext(
        status="available",
        latitude=30.267153,
        longitude=-97.743061,
        label="  Austin,   TX, US  ",
    )
    assert loc.latitude == 30.2672
    assert loc.longitude == -97.7431
    assert loc.label == "Austin, TX, US"

    for bad in (
        {"status": "available"},
        {"status": "available", "latitude": 91.0, "longitude": 0.0},
        {"status": "available", "latitude": 0.0, "longitude": -181.0},
        {"status": "available", "latitude": float("nan"), "longitude": 0.0},
    ):
        with pytest.raises(ValidationError):
            ChatLocationContext(**bad)


def test_non_available_statuses_strip_coordinates_and_label():
    for status in ("off", "permission_needed", "unavailable"):
        loc = ChatLocationContext(
            status=status,
            latitude=30.2672,
            longitude=-97.7431,
            label="Austin",
            observed_at=datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc),
        )
        assert loc.latitude is None
        assert loc.longitude is None
        assert loc.label is None
        assert loc.observed_at is None


def test_send_message_request_and_voice_form_parsing():
    req = SendMessageRequest(
        text="What's the weather?",
        time_zone="America/Chicago",
        location={
            "status": "available",
            "latitude": 30.26719,
            "longitude": -97.74312,
            "label": "Austin, TX",
        },
    )
    assert req.location is not None
    assert req.location.latitude == 30.2672
    assert req.location.longitude == -97.7431

    parsed = parse_chat_location_form(
        json.dumps({"status": "available", "latitude": 37.77494, "longitude": -122.41944, "label": "San Francisco"})
    )
    assert parsed is not None
    assert parsed.latitude == 37.7749
    assert parsed.longitude == -122.4194
    assert parse_chat_location_form("{bad json") is None
    assert parse_chat_location_form('{"status":"available","latitude":999,"longitude":0}') is None
    assert parse_optional_time_zone("America/New_York") == "America/New_York"
    assert parse_optional_time_zone("Not/A_Zone") is None
    assert parse_optional_time_zone("   ") is None


def test_datetime_block_renders_location_statuses_and_stale_observed_at():
    fresh = ChatLocationContext(
        status="available",
        latitude=30.2672,
        longitude=-97.7431,
        label="Austin, TX",
        observed_at=datetime.now(timezone.utc) - timedelta(minutes=2),
    )
    fresh_block = get_current_datetime_block("uid1", tz="America/Chicago", location=fresh)
    assert "Current user location: Austin, TX (30.2672, -97.7431)\n" in fresh_block
    assert "(as of " not in fresh_block

    stale = ChatLocationContext(
        status="available",
        latitude=30.2672,
        longitude=-97.7431,
        observed_at=datetime.now(timezone.utc) - timedelta(hours=2),
    )
    stale_block = get_current_datetime_block("uid1", tz="America/Chicago", location=stale)
    assert "Current user location: 30.2672, -97.7431 (as of " in stale_block

    perm_block = get_current_datetime_block("uid1", tz="UTC", location=ChatLocationContext(status="permission_needed"))
    assert "Current user location: permission_needed" in perm_block

    off_block = get_current_datetime_block("uid1", tz="UTC", location=ChatLocationContext(status="off"))
    assert "Current user location: off" in off_block

    unavail_block = get_current_datetime_block("uid1", tz="UTC", location=ChatLocationContext(status="unavailable"))
    assert "Current user location: unavailable" in unavail_block

    absent_block = get_current_datetime_block("uid1", tz="UTC", location=None)
    assert "Current user location:" not in absent_block


def test_prompt_cache_breakpoints_stay_byte_identical_across_location_changes():
    """Varying location across turns must never mutate Breakpoint 1 (mount/tools) or Breakpoint 2 (history)."""
    mount_a = chat_mount([])
    mount_b = chat_mount([])
    assert mount_a.prefix() == mount_b.prefix()
    assert mount_a.tools == mount_b.tools

    history = [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello!"},
    ]
    loc_a = ChatLocationContext(status="available", latitude=30.2672, longitude=-97.7431, label="Austin, TX")
    loc_b = ChatLocationContext(status="off")

    block_a = get_current_datetime_block("uid1", tz="UTC", location=loc_a)
    block_b = get_current_datetime_block("uid1", tz="UTC", location=loc_b)

    assembled_a = assemble(
        [*history, {"role": "user", "content": f"{block_a}\n\nWhat's the weather?"}],
        explicit_cache=True,
        stable_prefix=mount_a.prefix(),
    )
    assembled_b = assemble(
        [*history, {"role": "user", "content": f"{block_b}\n\nWhat's the weather?"}],
        explicit_cache=True,
        stable_prefix=mount_b.prefix(),
    )

    # Historical prefix (before the volatile final turn) is byte-identical.
    assert assembled_a[:-1] == assembled_b[:-1]
    assert "30.2672" not in json.dumps(assembled_a[:-1])
    assert "30.2672" in str(assembled_a[-1]["content"])
    assert "Current user location: off" in str(assembled_b[-1]["content"])
