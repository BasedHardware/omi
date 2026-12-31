"""The goal store rejects aliases that contradict stored metric bounds."""

import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "***")

import pytest

import database.goals as goals_db

_STORED = {
    "id": "goal_1",
    "title": "Lose weight",
    "metric": {"type": "numeric", "current": 3.0, "target": 10.0, "min": 0.0, "max": 20.0, "unit": "kg"},
}


def _fake_client(stored=None):
    client = MagicMock()
    chain = client.collection.return_value.document.return_value.collection.return_value.document.return_value
    chain.get.return_value = MagicMock(exists=True, to_dict=lambda: dict(stored or _STORED))
    return client


# ---------------------------------------------------------------------------
# database seam: a contradiction raises the typed error, not a raw ValidationError
# ---------------------------------------------------------------------------
def test_update_goal_min_above_stored_max_raises_goal_validation_error():
    body = {"min_value": 30}
    with pytest.raises(goals_db.GoalValidationError) as exc:
        goals_db.update_goal("u1", "goal_1", body, firestore_client=_fake_client())
    assert "min must not exceed max" in str(exc.value)


def test_update_goal_negative_max_below_stored_min_raises_goal_validation_error():
    body = {"max_value": -1}
    with pytest.raises(goals_db.GoalValidationError):
        goals_db.update_goal("u1", "goal_1", body, firestore_client=_fake_client())


def test_update_goal_valid_alias_patch_still_writes():
    body = {"min_value": 1}
    with patch.object(goals_db, "get_goal_by_id", return_value=dict(_STORED)):
        result = goals_db.update_goal("u1", "goal_1", body, firestore_client=_fake_client())
    assert result is not None
