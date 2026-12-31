import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")

from unittest.mock import patch

import database.redis_db as rd


# ---------------------------------------------------------------------------
# redis getter: get_speech_profile_duration
# ---------------------------------------------------------------------------
def test_getter_parses_bytes_value():
    with patch.object(rd, "r") as r:
        r.get.return_value = b"42.5"
        assert rd.get_speech_profile_duration("u1") == 42.5
    assert r.get.call_args[0][0] == "users:u1:speech_profile_duration"


def test_getter_parses_str_value():
    with patch.object(rd, "r") as r:
        r.get.return_value = "7"
        assert rd.get_speech_profile_duration("u1") == 7.0


def test_getter_unset_returns_zero():
    with patch.object(rd, "r") as r:
        r.get.return_value = None
        assert rd.get_speech_profile_duration("u1") == 0.0


def test_getter_fail_open_returns_none():
    # try_catch_decorator swallows the error and returns None; the endpoint coerces it to 0.0.
    with patch.object(rd, "r") as r:
        r.get.side_effect = RuntimeError("redis down")
        assert rd.get_speech_profile_duration("u1") is None
