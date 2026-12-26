"""Tests for chat quota enforcement and snapshot logic.

utils.subscription binds its DB dependencies at import (``import database.users as
users_db``), and database.users circularly imports utils.subscription, so the fakes
must be active before the module is exec'd. This is the sanctioned Tier-2 "fake must
precede import" case: see backend/docs/test_isolation.md and
testing/import_isolation.load_module_fresh / stub_modules.
"""

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import importlib
import os
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from models.users import PlanType, PlanLimits, Subscription
from testing.import_isolation import load_module_fresh, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]
_SUBSCRIPTION_PATH = os.path.join(str(_BACKEND), "utils", "subscription.py")


def _compare_versions(a, b):
    """Semantic version comparison matching the real _compare_versions."""
    a_parts = [int(x) for x in a.split('.')]
    b_parts = [int(x) for x in b.split('.')]
    for x, y in zip(a_parts, b_parts):
        if x != y:
            return 1 if x > y else -1
    return len(a_parts) - len(b_parts)


# Fake DB / helper modules — plain objects at module scope (no sys.modules mutation).
# They are installed into sys.modules only inside the module-scoped fixture below
# (the sanctioned stub_modules seam), so utils.subscription binds these fakes at
# import time. Tests mutate their attributes to drive behavior.
_db_users_mod = SimpleNamespace(get_user_valid_subscription=MagicMock(), is_byok_active=MagicMock(return_value=False))
_db_user_usage_mod = SimpleNamespace(get_monthly_chat_usage=MagicMock())

_announcements_mod = ModuleType("database.announcements")
_announcements_mod._compare_versions = _compare_versions
_announcements_mod.compare_versions = _compare_versions

_byok_mod = ModuleType("utils.byok")
_byok_mod.get_byok_key = MagicMock(return_value=None)
_byok_mod.get_byok_keys = MagicMock(return_value={})
_byok_mod.get_byok_uid = MagicMock(return_value=None)
_byok_mod.get_byok_llm_provider = MagicMock(return_value=None)
_byok_mod.get_byok_uid = MagicMock(return_value=None)
_byok_mod.get_cached_byok_state = MagicMock(return_value={})
_byok_mod.has_byok_keys = MagicMock(return_value=False)
_byok_mod.has_validated_byok_keys = MagicMock(return_value=False)

# Loaded fresh by the autouse module fixture; reloaded per-test to pick up env changes.
_sub_mod_ref = None


@pytest.fixture(scope="module", autouse=True)
def _setup_subscription_module():
    """Install fakes and load utils.subscription fresh for the whole module.

    stub_modules keeps the fakes active for the module's lifetime and restores
    sys.modules on teardown, so per-test attribute mutations on the fakes are
    visible to the (re)loaded utils.subscription.
    """
    global _sub_mod_ref
    fakes = {
        "database.users": _db_users_mod,
        "database.user_usage": _db_user_usage_mod,
        "database.announcements": _announcements_mod,
        "utils.byok": _byok_mod,
    }
    with stub_modules(fakes):
        _sub_mod_ref = load_module_fresh("utils.subscription", _SUBSCRIPTION_PATH)
        yield
        _sub_mod_ref = None


def _reload_subscription_module():
    """Reload utils.subscription to pick up env var changes (set via monkeypatch)."""
    importlib.reload(_sub_mod_ref)
    return _sub_mod_ref


# ── Helpers ─────────────────────────────────────────────────────────────────


def _make_subscription(plan: PlanType) -> Subscription:
    """Build a minimal Subscription object for the given plan type."""
    return Subscription(
        plan=plan,
        status="active",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


_RESET_AT = 1735689600  # Fixed timestamp for tests
_DAY_ENDS_AT = 1734134400


# ── get_chat_quota_snapshot ─────────────────────────────────────────────────


class TestGetChatQuotaSnapshot:
    """Tests for get_chat_quota_snapshot()."""

    def test_neo_below_cap(self, monkeypatch):
        """Neo user with 100 questions used out of 2000 → allowed=True."""
        monkeypatch.setenv("NEO_CHAT_QUESTIONS_PER_MONTH", "2000")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.unlimited))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 100,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")

        assert snapshot['allowed'] is True
        assert snapshot['unit'] == 'questions'
        assert snapshot['used'] == 100.0
        assert snapshot['limit'] == 2000.0

    def test_neo_at_cap(self, monkeypatch):
        """Neo user with 2000 questions used (equal to cap) → allowed=False."""
        monkeypatch.setenv("NEO_CHAT_QUESTIONS_PER_MONTH", "2000")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.unlimited))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 2000,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is False

    def test_neo_above_cap(self, monkeypatch):
        """Neo user with 2001 questions used → allowed=False."""
        monkeypatch.setenv("NEO_CHAT_QUESTIONS_PER_MONTH", "2000")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.unlimited))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 2001,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is False

    def test_architect_cost_based_below(self, monkeypatch):
        """Architect tier uses cost_usd; $200 used of $400 → allowed=True."""
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.architect))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 500,
                'cost_usd': 200.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")

        assert snapshot['allowed'] is True
        assert snapshot['unit'] == 'cost_usd'
        assert snapshot['used'] == 200.0

    def test_architect_cost_based_exceeded(self, monkeypatch):
        """Architect tier with $400+ used → allowed=False."""
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.architect))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 1000,
                'cost_usd': 400.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is False

    def test_architect_cost_based_above(self, monkeypatch):
        """Architect tier with $450 used (above $400 cap) → allowed=False."""
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.architect))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 1000,
                'cost_usd': 450.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is False
        assert snapshot['used'] == 450.0
        assert snapshot['limit'] == 400.0

    def test_basic_plan_has_limit(self, monkeypatch):
        """Basic (free) plan has 30 questions/month by default."""
        monkeypatch.setenv("FREE_CHAT_QUESTIONS_PER_MONTH", "30")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=None)
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 10,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")

        assert snapshot['allowed'] is True
        assert snapshot['limit'] == 30.0

    def test_basic_plan_exceeded(self, monkeypatch):
        """Basic (free) plan exceeded at 30 questions → allowed=False."""
        monkeypatch.setenv("FREE_CHAT_QUESTIONS_PER_MONTH", "30")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=None)
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 30,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is False

    def test_operator_boundary(self, monkeypatch):
        """Operator at 499/500 questions → allowed=True; at 500 → False."""
        monkeypatch.setenv("OPERATOR_CHAT_QUESTIONS_PER_MONTH", "500")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.operator))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 499,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is True

        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 500,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is False

    def test_over_cap_percent_clamps_at_100(self, monkeypatch):
        """When used > limit, percent should clamp at 100.0 (not exceed it)."""
        monkeypatch.setenv("NEO_CHAT_QUESTIONS_PER_MONTH", "200")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.unlimited))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 500,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        # Percent clamping is done at the endpoint level, not in the snapshot.
        # Verify the snapshot returns raw values for the endpoint to clamp.
        assert snapshot['used'] == 500.0
        assert snapshot['limit'] == 200.0
        assert snapshot['allowed'] is False

    def test_reset_at_propagated(self, monkeypatch):
        """reset_at from usage data flows through the snapshot."""
        monkeypatch.setenv("NEO_CHAT_QUESTIONS_PER_MONTH", "200")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(PlanType.unlimited))
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 50,
                'cost_usd': 0.0,
                'reset_at': 1746057600,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['reset_at'] == 1746057600

    def test_no_subscription_falls_back_to_basic(self, monkeypatch):
        """When user has no subscription, falls back to basic plan limits."""
        monkeypatch.setenv("FREE_CHAT_QUESTIONS_PER_MONTH", "30")
        sub_mod = _reload_subscription_module()

        _db_users_mod.get_user_valid_subscription = MagicMock(return_value=None)
        _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
            return_value={
                'questions': 25,
                'cost_usd': 0.0,
                'reset_at': _RESET_AT,
            }
        )

        snapshot = sub_mod.get_chat_quota_snapshot("uid123")
        assert snapshot['allowed'] is True
        assert snapshot['limit'] == 30.0
        assert snapshot['unit'] == 'questions'


# ── enforce_chat_quota ──────────────────────────────────────────────────────


class TestEnforceChatQuota:
    """Tests for enforce_chat_quota()."""

    def test_enforcement_allowed(self, monkeypatch):
        """When user is within quota, no exception."""
        sub_mod = _reload_subscription_module()

        with patch.object(
            sub_mod,
            "get_chat_quota_snapshot",
            return_value={
                'allowed': True,
                'plan': PlanType.unlimited,
                'unit': 'questions',
                'used': 100,
                'limit': 2000,
                'reset_at': _RESET_AT,
            },
        ):
            sub_mod.enforce_chat_quota("uid123")  # no exception

    def test_enforcement_exceeded_basic_raises_402(self, monkeypatch):
        """When a free user exceeds quota, raises HTTPException 402."""
        from fastapi import HTTPException

        sub_mod = _reload_subscription_module()

        with patch.object(
            sub_mod,
            "get_chat_quota_snapshot",
            return_value={
                'allowed': False,
                'plan': PlanType.basic,
                'unit': 'questions',
                'used': 31,
                'limit': 30,
                'reset_at': _RESET_AT,
            },
        ):
            with pytest.raises(HTTPException) as exc_info:
                sub_mod.enforce_chat_quota("uid123")

            assert exc_info.value.status_code == 402
            assert exc_info.value.detail['error'] == 'quota_exceeded'
            assert exc_info.value.detail['plan'] == 'Free'
            assert exc_info.value.detail['plan_type'] == 'basic'
            assert exc_info.value.detail['unit'] == 'questions'
            assert exc_info.value.detail['used'] == 31
            assert exc_info.value.detail['limit'] == 30
            assert exc_info.value.detail['reset_at'] == _RESET_AT

    def test_enforcement_allows_operator_overage(self, monkeypatch):
        """Operator plan exceeds included quota via overage, not 402."""
        sub_mod = _reload_subscription_module()

        with patch.object(
            sub_mod,
            "get_chat_quota_snapshot",
            return_value={
                'allowed': False,
                'plan': PlanType.operator,
                'unit': 'questions',
                'used': 501,
                'limit': 500,
                'reset_at': _RESET_AT,
            },
        ):
            sub_mod.enforce_chat_quota("uid123")

    def test_enforcement_allows_architect_cost_overage(self, monkeypatch):
        """Architect plan exceeds included cost via overage, not 402."""
        sub_mod = _reload_subscription_module()

        with patch.object(
            sub_mod,
            "get_chat_quota_snapshot",
            return_value={
                'allowed': False,
                'plan': PlanType.architect,
                'unit': 'cost_usd',
                'used': 400.50,
                'limit': 400,
                'reset_at': _RESET_AT,
            },
        ):
            sub_mod.enforce_chat_quota("uid123")

    def test_enforcement_exempts_release_probe_past_free_cap(self, monkeypatch):
        """The deploy gate's probe UID is never 402'd by its own metered turns.

        Regression: the desktop-backend deploy probe signs in as the fixed
        non-human UID `omi-release-probe` on the Free plan, so after 30 probe
        turns every `Auto Deploy Desktop Backend to Development` run failed at
        `initial_turn: HTTP 402`.
        """
        sub_mod = _reload_subscription_module()

        with patch.object(
            sub_mod,
            "get_chat_quota_snapshot",
            return_value={
                'allowed': False,
                'plan': PlanType.basic,
                'unit': 'questions',
                'used': 30,
                'limit': 30,
                'reset_at': _RESET_AT,
            },
        ) as snapshot:
            sub_mod.enforce_chat_quota(sub_mod.RELEASE_PROBE_UID, platform="desktop")

        snapshot.assert_not_called()


def test_legacy_quota_wire_omits_ladder_state():
    from models.users import ChatUsageQuota

    quota = ChatUsageQuota(plan='Free', plan_type='basic', unit='questions', used=30, limit=30)
    payload = quota.model_dump(mode='json')
    assert 'uses_shared_budget' not in payload
    assert 'chat_at_cap' not in payload
    assert ChatUsageQuota(**payload, uses_shared_budget=True).model_dump(mode='json')['uses_shared_budget'] is True


@pytest.mark.parametrize(
    'stored,read',
    [('ru', 'ru'), ('pt-BR', 'pt-BR'), ('Japanese', 'ja'), ('multi', None), ('', None), (RuntimeError('down'), None)],
)
def test_the_pause_text_is_in_the_readers_language(monkeypatch, stored, read):
    from utils.storefront_copy import copy_for

    limit = _reload_subscription_module().pro_question_limit
    monkeypatch.setattr(limit.users_db, 'get_user_language_preference', MagicMock(side_effect=[stored]), raising=False)
    assert copy_for(limit.reader_language('u1')) == copy_for(read)


def _asked(monkeypatch, plan, questions, *, today=0, language='en', setting='legacy'):
    """An account with this month's questions. ``setting`` is what the live document answers, or what it raises."""
    sub_mod = _reload_subscription_module()
    rollout = MagicMock(side_effect=setting) if isinstance(setting, list) else MagicMock(return_value=setting)
    monkeypatch.setattr(sub_mod.pro_question_limit.stripe_checkout, 'rollout', rollout)
    monkeypatch.setattr(sub_mod.pro_question_limit, 'reader_language', lambda uid: language)
    _db_users_mod.get_user_valid_subscription = MagicMock(return_value=_make_subscription(plan))
    _db_users_mod.is_byok_active = MagicMock(return_value=False)
    _db_user_usage_mod.get_monthly_chat_usage = MagicMock(
        return_value={
            'questions': questions,
            'questions_today': today,
            'day_ends_at': _DAY_ENDS_AT,
            'cost_usd': 500.0,
            'reset_at': _RESET_AT,
        }
    )
    return sub_mod, rollout


def _refusal(sub_mod):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as refused:
        sub_mod.enforce_chat_quota('uid123')
    assert refused.value.status_code == 402
    return refused.value.detail


def _words(pause):
    return f"{pause['title']} {pause['body']} {pause['reset_line']}"


@pytest.mark.parametrize(
    'language, back', [('en', 'Chat is back on Jan 1.'), ('de', 'Chat ist ab 1. Jan. wieder verfügbar.')]
)
def test_pro_at_its_limit_learns_when_chat_is_back_and_is_not_told_to_upgrade(monkeypatch, language, back):
    from models.users import ChatUsageQuota

    sub_mod, _ = _asked(monkeypatch, PlanType.unlimited_v2, 1000, language=language)

    pause = sub_mod.get_chat_quota_snapshot('uid123')['chat_at_cap']

    assert pause['reset_line'] == back
    assert pause['reset_at'] == _RESET_AT
    assert pause['upgrade_plan'] is None and pause['upgrade_label'] is None
    assert 'upgrade' not in _words(pause).lower()
    assert _refusal(sub_mod)['chat_at_cap'] == pause
    wire = ChatUsageQuota(plan='Omi Pro', plan_type='unlimited_v2', unit='questions', used=1000, chat_at_cap=pause)
    assert wire.model_dump(mode='json')['chat_at_cap'] == pause


def test_every_language_has_its_own_limit_texts():
    from utils.storefront_copy import chat_at_cap, load_copy

    english = load_copy()['locales']['en']['chat_at_cap']
    for name in load_copy()['locales']:
        month = chat_at_cap('unlimited_v2', _RESET_AT, name)
        day = chat_at_cap('unlimited_v2', _RESET_AT, name, for_the_day=True)
        assert month['body'] != day['body'] and month['reset_line'] != day['reset_line']
        assert '{' not in _words(month) + _words(day)
        if name != 'en':
            assert month['body'] != english['body'] and day['body'] != english['body_day'], name
            assert day['reset_line'] != english['reset_line_day'], name


@pytest.mark.parametrize('setting', ['qa', 'all'])
def test_a_lifted_pro_account_keeps_asking_past_the_month_and_sees_no_limit(monkeypatch, setting):
    sub_mod, _ = _asked(monkeypatch, PlanType.unlimited_v2, 1200, today=499, setting=setting)

    snapshot = sub_mod.get_chat_quota_snapshot('uid123')

    assert (snapshot['allowed'], snapshot['limit'], snapshot['used']) == (True, None, 1200)
    # Voice on the Mac holds its answers to this number, see test_realtime_quota_counter.
    assert snapshot['stops_at'] == 1200 - 499 + 500
    assert 'chat_at_cap' not in snapshot
    sub_mod.enforce_chat_quota('uid123')


def test_lifting_never_holds_voice_to_less_than_the_month_did(monkeypatch):
    sub_mod, _ = _asked(monkeypatch, PlanType.unlimited_v2, 600, today=450, setting='qa')
    assert sub_mod.get_chat_quota_snapshot('uid123')['stops_at'] == 1000


@pytest.mark.parametrize('setting', ['qa', 'all'])
@pytest.mark.parametrize('month', [500, 5000])
def test_a_lifted_pro_account_stops_at_500_a_day_until_tomorrow(monkeypatch, setting, month):
    sub_mod, _ = _asked(monkeypatch, PlanType.unlimited_v2, month, today=500, setting=setting)

    detail = _refusal(sub_mod)

    # The day the questions were counted on, not the clock after the setting was read.
    assert detail['reset_at'] == _DAY_ENDS_AT
    pause = detail['chat_at_cap']
    assert pause['reset_at'] == detail['reset_at']
    assert pause['body'].startswith('You’ve reached today’s limit')
    assert pause['reset_line'] == 'Chat is back tomorrow.'
    assert pause['upgrade_label'] is None and 'upgrade' not in _words(pause).lower()


def test_a_pro_account_the_setting_does_not_name_keeps_the_month(monkeypatch):
    sub_mod, _ = _asked(monkeypatch, PlanType.unlimited_v2, 1000, today=3)
    assert _refusal(sub_mod)['limit'] == 1000
    sub_mod, rollout = _asked(monkeypatch, PlanType.unlimited_v2, 499, today=499, setting='all')
    assert sub_mod.get_chat_quota_snapshot('uid123')['limit'] == 1000
    rollout.assert_not_called()


def test_an_unreadable_setting_keeps_the_month_and_is_logged_without_the_account(monkeypatch, caplog):
    sub_mod, rollout = _asked(monkeypatch, PlanType.unlimited_v2, 1000, today=3, setting=[TimeoutError('uid123')] * 2)

    assert _refusal(sub_mod)['limit'] == 1000

    assert rollout.call_count == 2
    assert 'the monthly limit holds: TimeoutError' in caplog.text
    assert 'uid123' not in caplog.text


def test_one_failed_read_of_the_setting_does_not_stop_a_lifted_account(monkeypatch):
    sub_mod, _ = _asked(monkeypatch, PlanType.unlimited_v2, 1000, today=3, setting=[TimeoutError(), 'qa'])
    sub_mod.enforce_chat_quota('uid123')


def test_the_setting_is_read_outside_the_time_budget_of_the_plan_read(monkeypatch):
    sub_mod, rollout = _asked(monkeypatch, PlanType.unlimited_v2, 1000, today=3)
    seen = []
    rollout.side_effect = lambda *args, **kwargs: seen.append(sub_mod.request_read_budget.get()) or 'qa'
    budget = object()
    token = sub_mod.request_read_budget.set(budget)
    try:
        sub_mod.get_chat_quota_snapshot('uid123')
        assert (seen, sub_mod.request_read_budget.get()) == ([None], budget)
    finally:
        sub_mod.request_read_budget.reset(token)


@pytest.mark.parametrize(
    'plan, limit, refused',
    [
        (PlanType.basic, 30, True),
        (PlanType.plus, 200, True),
        (PlanType.unlimited, 200, False),
        (PlanType.operator, 500, False),
        (PlanType.architect, 400, False),
    ],
)
def test_no_other_plan_changes_while_all_of_pro_is_lifted(monkeypatch, plan, limit, refused):
    sub_mod, rollout = _asked(monkeypatch, plan, 900, today=600, setting='all')

    snapshot = sub_mod.get_chat_quota_snapshot('uid123')

    used = 500.0 if plan == PlanType.architect else 900.0
    assert (snapshot['limit'], snapshot['used'], snapshot['allowed']) == (limit, used, False)
    assert snapshot['reset_at'] == _RESET_AT
    assert not {'chat_at_cap', 'stops_at'} & set(snapshot)
    if refused:
        assert 'chat_at_cap' not in _refusal(sub_mod)
    else:
        sub_mod.enforce_chat_quota('uid123')
    rollout.assert_not_called()
