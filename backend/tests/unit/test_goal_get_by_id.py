"""Single-goal storage reads use the injected Firestore client."""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from unittest.mock import MagicMock

import database.goals as goals_db


def _fake_client(doc):
    """Fake Firestore client injected via firestore_client=, the seam _goal_ref honours."""
    client = MagicMock()
    client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = (
        doc
    )
    return client


def test_db_get_goal_by_id_returns_none_when_absent():
    doc = MagicMock()
    doc.exists = False

    assert goals_db.get_goal_by_id("u1", "missing", firestore_client=_fake_client(doc)) is None


def test_db_get_goal_by_id_returns_normalized_goal_with_id():
    doc = MagicMock()
    doc.exists = True
    doc.id = "goal_1"
    doc.to_dict.return_value = {"title": "Read more"}  # no 'id' -> stamped from goal_id

    out = goals_db.get_goal_by_id("u1", "goal_1", firestore_client=_fake_client(doc))

    assert out is not None
    # normalize_goal_storage stamps the id and fills storage defaults. Reusing this helper is
    # what gives the route the same normalization every other goals read already gets; the
    # removed helper returned the raw document instead.
    assert out["id"] == "goal_1"
    assert out["title"] == "Read more"


def test_db_get_goal_by_id_reads_through_the_injected_client():
    """The injected client must be the one actually queried.

    This is the point of the review note: the removed helper reached for the module-level `db`
    proxy, so a test could pass while production read through a different Firestore boundary.
    """
    doc = MagicMock()
    doc.exists = False
    client = _fake_client(doc)

    goals_db.get_goal_by_id("u1", "goal_1", firestore_client=client)

    client.collection.assert_called_once_with(goals_db.users_collection)
    client.collection.return_value.document.assert_called_once_with("u1")
