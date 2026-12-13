"""PUT /v1/users/time-zone reports a failed write so the phone retries; chat keeps going."""

from unittest.mock import MagicMock

import pytest

import database.notifications as notification_db


@pytest.fixture
def failing_write(monkeypatch):
    monkeypatch.setattr(notification_db, 'is_schedulable_time_zone', lambda zone: True)
    monkeypatch.setattr(notification_db, 'get_user_time_zone', lambda uid: 'Asia/Ho_Chi_Minh')
    monkeypatch.setattr(notification_db, 'set_user_time_zone', MagicMock(side_effect=RuntimeError('firestore down')))


def test_strict_write_failure_raises(failing_write):
    with pytest.raises(RuntimeError):
        notification_db.sync_user_time_zone_from_client('u1', 'America/New_York', strict=True)


def test_lenient_write_failure_returns_the_request_zone(failing_write):
    assert notification_db.sync_user_time_zone_from_client('u1', 'America/New_York') == 'America/New_York'
