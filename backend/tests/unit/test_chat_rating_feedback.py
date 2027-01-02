"""Released phones can append a typed comment to the chat rating reason."""

import logging
from unittest.mock import Mock

import pytest

from routers import users
from utils import observability


@pytest.mark.parametrize(
    "reason,expected",
    [
        ("too_verbose: synthetic blue comet", "too_verbose"),
        ("unknown: synthetic blue comet", None),
        ("synthetic blue comet", None),
        ("other", "other"),
        (None, None),
    ],
)
def test_mobile_rating_forwards_only_known_codes(monkeypatch, caplog, reason, expected):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(users.chat_db, "update_message_rating", Mock(return_value={"id": "m1"}))
    monkeypatch.setattr(users.chat_db, "get_message", Mock(return_value=({"langsmith_run_id": "run1"}, None)))
    score, ledger, feedback = Mock(), Mock(), Mock()
    monkeypatch.setattr(users, "set_chat_message_rating_score", score)
    monkeypatch.setattr(users, "record_chat_message_feedback", ledger)
    monkeypatch.setattr(observability, "submit_langsmith_feedback", feedback)

    result = users.set_chat_message_analytics("m1", -1, reason, "1.0.1", "10", "test-user")

    assert result == {"status": "ok"}
    assert score.call_args.kwargs["reason"] == ledger.call_args.kwargs["reason"] == expected
    feedback.assert_called_once_with(run_id="run1", score=0.0, key="chat_message_rating", comment=expected)
    assert "synthetic blue comet" not in caplog.text
