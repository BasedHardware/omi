"""URL-only saves and legacy migration preserve explicit webhook delivery choices."""

import fakeredis
import pytest

from database import redis_db
from models.users import WebhookType
from utils import webhooks


@pytest.fixture(autouse=True)
def isolated_redis(monkeypatch):
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())


def test_first_url_save_stays_off_after_status_migration():
    kind = WebhookType.memory_created
    redis_db.set_user_webhook_url_only_db('qa', kind, 'https://example.com/new')
    assert redis_db.user_webhook_status_db('qa', kind) is False
    assert webhooks.webhook_first_time_setup('qa', kind) is False


@pytest.mark.parametrize('enabled', [True, False])
def test_url_change_preserves_existing_switch(enabled):
    kind = WebhookType.memory_created
    switch = redis_db.enable_user_webhook_db if enabled else redis_db.disable_user_webhook_db
    switch('qa', kind)
    redis_db.set_user_webhook_url_only_db('qa', kind, 'https://example.com/new')
    assert redis_db.get_user_webhook_db('qa', kind) == 'https://example.com/new'
    assert webhooks.webhook_first_time_setup('qa', kind) is enabled


@pytest.mark.parametrize('url,enabled', [('https://example.com/legacy', True), ('', False)])
def test_untouched_legacy_settings_keep_migration_behavior(url, enabled):
    kind = WebhookType.memory_created
    redis_db.set_user_webhook_db('qa', kind, url)
    assert redis_db.user_webhook_status_db('qa', kind) is None
    assert webhooks.webhook_first_time_setup('qa', kind) is enabled


def test_stale_legacy_migration_cannot_enable_a_concurrent_url_only_save(monkeypatch):
    kind = WebhookType.memory_created
    redis_db.set_user_webhook_db('qa', kind, 'https://example.com/legacy')

    def read_before_concurrent_save(uid, wtype):
        old = redis_db.get_user_webhook_db(uid, wtype)
        redis_db.set_user_webhook_url_only_db(uid, wtype, 'https://example.com/new')
        return old

    monkeypatch.setattr(webhooks, 'get_user_webhook_db', read_before_concurrent_save)
    assert webhooks.webhook_first_time_setup('qa', kind) is False
    assert redis_db.user_webhook_status_db('qa', kind) is False


def test_stale_blank_migration_cannot_override_a_concurrent_explicit_enable(monkeypatch):
    kind = WebhookType.memory_created

    def read_before_enable(uid, wtype):
        redis_db.enable_user_webhook_db(uid, wtype)
        return ''

    monkeypatch.setattr(webhooks, 'get_user_webhook_db', read_before_enable)
    assert webhooks.webhook_first_time_setup('qa', kind) is True
