"""Hermetic unit tests for server-driven app review config."""

import logging
from unittest.mock import MagicMock
import pytest

import database.app_review_config as arc


class _MemoryCache:
    def __init__(self):
        self._store = {}

    def get_or_fetch(self, key, fetch, ttl=None):
        if key not in self._store:
            self._store[key] = fetch()
        return self._store[key]


@pytest.fixture(autouse=True)
def mock_memory_cache(monkeypatch):
    cache = _MemoryCache()
    monkeypatch.setattr(arc, "get_memory_cache", lambda: cache)
    return cache


def test_unsupported_platform():
    assert arc.should_hide_subscription_ui("user-1", "windows", "1.0.0") is False
    assert arc.should_hide_subscription_ui("user-1", None, "1.0.0") is False
    assert arc.should_hide_subscription_ui("user-1", "", "1.0.0") is False


def test_reviewer_uid_hides_ui(monkeypatch):
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {
        "reviewer_uids": ["apple_reviewer_1", "  apple_reviewer_2  "],
        "hidden_versions": ["2.0.0"],
    }
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value.get.return_value = mock_doc
    monkeypatch.setattr(arc, "db", mock_client)

    assert arc.should_hide_subscription_ui("apple_reviewer_1", "ios", "1.5.0") is True
    assert arc.should_hide_subscription_ui("apple_reviewer_2", "ios", "1.5.0") is True
    assert arc.should_hide_subscription_ui("normal_user", "ios", "1.5.0") is False


def test_hidden_version_comparison(monkeypatch):
    mock_doc = MagicMock()
    mock_doc.exists = True
    mock_doc.to_dict.return_value = {
        "reviewer_uids": [],
        "hidden_versions": ["1.0.531", "2.1.0+999"],
    }
    mock_client = MagicMock()
    mock_client.collection.return_value.document.return_value.get.return_value = mock_doc
    monkeypatch.setattr(arc, "db", mock_client)

    assert arc.should_hide_subscription_ui("user_xyz", "ios", "1.0.531+607") is True
    assert arc.should_hide_subscription_ui("user_xyz", "macos", "2.1.0+999") is True
    assert arc.should_hide_subscription_ui("user_xyz", "ios", "1.0.532") is False


def test_firestore_exception_fails_open(monkeypatch, caplog):
    mock_client = MagicMock()
    mock_client.collection.side_effect = Exception("Firestore unavailable with sensitive db url")
    monkeypatch.setattr(arc, "db", mock_client)

    with caplog.at_level(logging.WARNING):
        res = arc.should_hide_subscription_ui("user-1", "ios", "1.0.0")
    assert res is False
    assert "Firestore unavailable with sensitive db url" not in caplog.text
    assert "Failed to fetch review config for platform ios: Exception" in caplog.text
