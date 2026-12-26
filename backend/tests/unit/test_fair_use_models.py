"""Tests for fair-use Pydantic models (models/fair_use.py)."""

from models.fair_use import (
    SoftCapTrigger,
)


class TestEnums:

    def test_soft_cap_triggers(self):
        assert SoftCapTrigger.DAILY.value == 'daily'
        assert SoftCapTrigger.THREE_DAY.value == '3day'
        assert SoftCapTrigger.WEEKLY.value == 'weekly'
