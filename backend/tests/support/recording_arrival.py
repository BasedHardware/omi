"""Pin the arrival clock so recordings dated in October 2026 stay recent."""

import pytest


@pytest.fixture(autouse=True)
def stable_recording_arrival(monkeypatch):
    from datetime import datetime, timezone
    from database import conversation_recorded_time

    class ArrivalType(type):
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class FixedArrival(datetime, metaclass=ArrivalType):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 20, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(conversation_recorded_time, 'datetime', FixedArrival)
    from database import conversations

    monkeypatch.setattr(conversations, 'datetime', FixedArrival)
