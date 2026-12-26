"""Tests for current-date grounding in insight + memory generation.

The proactive insight notifications and the memory extractors asked the model to reason
about whether dated content is upcoming or in the future, but never told it what "today"
is. With no anchor the model fell back to its training-cutoff year and flagged correctly
recorded future-year dates as wrong ("your clock is wrong", "this date is in the future").
These tests cover the fix: a shared current-date helper and the two memory-extraction
templates now requiring a current_date.
"""

import importlib.util
import os
import re
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from utils.llm.model_config import LUNA_MODEL

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)


def _pkg(name):
    mod = sys.modules.get(name)
    if mod is None or not hasattr(mod, "__path__"):
        mod = types.ModuleType(name)
        mod.__path__ = []
        sys.modules[name] = mod
    return mod


def _mod(name):
    mod = types.ModuleType(name)
    sys.modules[name] = mod
    return mod


def _load(module_name, rel_path):
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, str(BACKEND_DIR / rel_path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


# Stub the heavy leaves the modules under test import; langchain_core is used for real.
for _p in ["database", "utils", "utils.llm"]:
    _pkg(_p)
_nb = _mod("database.notifications")
_nb.get_user_time_zone = MagicMock(return_value="UTC")
_clients = _mod("utils.llm.clients")
_clients.get_llm = MagicMock(return_value=MagicMock())
_byok = _mod("utils.byok")
_byok.has_byok_keys = MagicMock(return_value=False)
_gw = _mod("utils.llm.gateway_client")
_gw.should_route_features_through_gateway = MagicMock(return_value=False)
_mc = _mod("utils.llm.model_config")
_mc.get_model_config = MagicMock(return_value=(LUNA_MODEL, "openai"))
_mc.uses_explicit_cache_and_chat_sanitizer = lambda model: bool(model) and (
    str(model).startswith("gpt-5.6") or model == LUNA_MODEL
)
_pc = _mod("utils.llm.prompt_cache")
_pc.EXPLICIT_CACHE_BREAKPOINT = {"mode": "explicit"}
_pc.EXPLICIT_CACHE_OPTIONS = {"mode": "explicit", "ttl": "30m"}
_pc.has_cacheable_prefix = MagicMock(return_value=False)
_pc.bind_explicit_cache = MagicMock(side_effect=lambda runnable, **_: runnable)

temporal = _load("utils.llm.temporal", "utils/llm/temporal.py")
prompts = _load("utils.prompts", "utils/prompts.py")

_FIXED = datetime(2026, 5, 21, 12, 0)


class TestCurrentDate:
    def test_formats_date_in_given_tz(self):
        with patch.object(temporal, "datetime") as md:
            md.now.return_value = _FIXED
            assert temporal.current_date_in_tz("America/Los_Angeles") == "2026-05-21"

    def test_missing_or_invalid_tz_falls_back_to_utc(self):
        with patch.object(temporal, "datetime") as md:
            md.now.return_value = _FIXED
            assert temporal.current_date_in_tz(None) == "2026-05-21"
            assert temporal.current_date_in_tz("Not/AZone") == "2026-05-21"

    def test_for_uid_reads_user_timezone(self):
        # database.notifications is imported lazily inside current_date_for_uid, so patch the
        # stubbed module that the lazy import resolves to.
        with patch.object(temporal, "datetime") as md:
            md.now.return_value = _FIXED
            with patch.object(_nb, "get_user_time_zone", return_value="UTC"):
                assert temporal.current_date_for_uid("u1") == "2026-05-21"

    def test_for_uid_falls_back_when_lookup_raises(self):
        with patch.object(temporal, "datetime") as md:
            md.now.return_value = _FIXED
            with patch.object(_nb, "get_user_time_zone", side_effect=RuntimeError("down")):
                assert temporal.current_date_for_uid("u1") == "2026-05-21"

    def test_real_call_returns_iso_date(self):
        # Smoke test with no mock: a real YYYY-MM-DD string.
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", temporal.current_date_in_tz("UTC"))


class TestDateInTz:
    def test_renders_content_datetime_date(self):
        dt = datetime(2026, 5, 21, 12, 0, tzinfo=timezone.utc)
        assert temporal.date_in_tz(dt, "UTC") == "2026-05-21"

    def test_naive_datetime_treated_as_utc(self):
        assert temporal.date_in_tz(datetime(2026, 5, 21, 12, 0), "UTC") == "2026-05-21"

    def test_converts_into_offset_zone_crossing_day_boundary(self):
        # 02:00 UTC is the previous day at UTC-7. Patch the zone resolver so the assertion does
        # not depend on host tzdata.
        with patch.object(temporal, "_zone", return_value=timezone(timedelta(hours=-7))):
            dt = datetime(2026, 5, 21, 2, 0, tzinfo=timezone.utc)
            assert temporal.date_in_tz(dt, "America/Los_Angeles") == "2026-05-20"

    def test_invalid_tz_falls_back_to_utc(self):
        dt = datetime(2026, 5, 21, 12, 0, tzinfo=timezone.utc)
        assert temporal.date_in_tz(dt, "Not/AZone") == "2026-05-21"


class TestMemoryPromptsRequireDate:
    def test_conversation_memory_prompt_requires_current_date(self):
        assert "current_date" in prompts.extract_memories_prompt.input_variables

    def test_text_memory_prompt_requires_current_date(self):
        assert "current_date" in prompts.extract_memories_text_content_prompt.input_variables
