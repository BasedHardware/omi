"""Unit tests for lazy desktop conversation processing (freemium cost cut).

Validates `should_defer_desktop_processing`: desktop users on a non-desktop-entitled plan
(basic / Neo) without BYOK are deferred (raw transcript on capture, enriched on first open);
Operator/Architect and BYOK users are processed normally; lookups fail safe to "process".

Only the user lookups are replaced. Import the real subscription helpers in isolation and in the suite.
"""

from unittest.mock import MagicMock

import pytest

from utils import subscription


@pytest.fixture(scope='module')
def conversations_db():
    import database.conversations as cdb

    return cdb


class TestShouldDeferDesktopProcessing:
    @pytest.fixture(autouse=True)
    def _setup_subscription(self, monkeypatch):
        self._sub = subscription
        self._users = subscription.users_db
        monkeypatch.setattr(self._users, 'get_user_valid_subscription', MagicMock(return_value=None))
        monkeypatch.setattr(self._users, 'is_byok_active', MagicMock(return_value=False))

    def _sub_with_plan(self, plan):
        s = MagicMock()
        s.plan = plan
        # Model an ordinary post-policy Neo renewal. A missing period-start is
        # intentionally grandfathered by production code for webhook safety.
        s.current_period_start = self._sub.NEO_DESKTOP_GRANDFATHER_CUTOFF + 1
        return s

    def test_basic_plan_is_deferred(self):
        from models.users import PlanType

        self._users.is_byok_active.return_value = False
        self._users.get_user_valid_subscription.return_value = None  # no sub => basic
        assert self._sub.should_defer_desktop_processing('uid') is True

    def test_neo_unlimited_is_deferred(self):
        from models.users import PlanType

        self._users.is_byok_active.return_value = False
        self._users.get_user_valid_subscription.return_value = self._sub_with_plan(PlanType.unlimited)
        assert self._sub.should_defer_desktop_processing('uid') is True

    def test_operator_is_not_deferred(self):
        from models.users import PlanType

        self._users.is_byok_active.return_value = False
        self._users.get_user_valid_subscription.return_value = self._sub_with_plan(PlanType.operator)
        assert self._sub.should_defer_desktop_processing('uid') is False

    def test_architect_is_not_deferred(self):
        from models.users import PlanType

        self._users.is_byok_active.return_value = False
        self._users.get_user_valid_subscription.return_value = self._sub_with_plan(PlanType.architect)
        assert self._sub.should_defer_desktop_processing('uid') is False

    def test_byok_basic_with_openai_is_not_deferred(self, monkeypatch):
        from models.users import PlanType

        self._users.is_byok_active.return_value = True
        self._users.get_user_valid_subscription.return_value = None
        monkeypatch.setattr(self._sub, 'get_byok_key', lambda provider: 'sk-openai' if provider == 'openai' else None)
        assert self._sub.should_defer_desktop_processing('uid') is False

    def test_byok_basic_without_openai_is_deferred(self, monkeypatch):
        self._users.is_byok_active.return_value = True
        self._users.get_user_valid_subscription.return_value = None
        monkeypatch.setattr(self._sub, 'get_byok_key', lambda provider: 'sk-gemini' if provider == 'gemini' else None)
        assert self._sub.should_defer_desktop_processing('uid') is True

    def test_lookup_error_fails_safe_to_not_deferred(self):
        self._users.is_byok_active.side_effect = RuntimeError("firestore down")
        assert self._sub.should_defer_desktop_processing('uid') is False


class TestDeferredNotRequeuedBySweeper:
    """Deferred conversations sit in status=processing until opened — they must NOT be returned by
    get_processing_conversations (the listen-session sweeper re-sends those to pusher, which would
    background-process deferred rows and defeat the cost saving)."""

    def test_get_processing_conversations_excludes_deferred(self, conversations_db):
        def _doc(d):
            m = MagicMock()
            m.to_dict.return_value = d
            return m

        docs = [
            _doc({'id': 'a', 'deferred': True}),  # deferred -> excluded
            _doc({'id': 'b', 'deferred': False}),  # not deferred -> kept
            _doc({'id': 'c'}),  # no deferred field (normal processing) -> kept
        ]
        chain = MagicMock()
        chain.stream.return_value = docs
        mock_db = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value.where.return_value = chain
        with __import__('unittest.mock', fromlist=['patch']).patch.object(conversations_db, 'db', mock_db):
            result = conversations_db.get_processing_conversations('uid-x')
        assert [c['id'] for c in result] == ['b', 'c']
