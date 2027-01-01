"""The account wipe's Redis keys, checked against the real writers so a renamed key fails here."""

from time import time
from types import SimpleNamespace

import fakeredis
import pytest

from database import account_redis_keys, redis_db, sync_record_wait_cache as cache, waiting_uploads, webhook_health
from database.stuck_people import owner_key
from models.users import WebhookType
from utils import stripe as stripe_utils

UID, OTHER = 'gone', 'stays'


class _Firestore:
    """``users/{uid}`` with purchase receipts and recaps."""

    def __init__(self, purchases=None, recaps=()):
        self._data, self._recaps = purchases and {'paid_app_subscription_ids': purchases}, recaps

    def collection(self, name):
        assert name in ('users', 'daily_summaries')
        return self

    def document(self, uid):
        assert uid == UID
        return self

    def get(self, field_paths):
        assert field_paths == ['paid_app_subscription_ids']
        return SimpleNamespace(to_dict=lambda: self._data)

    def list_documents(self):
        return [SimpleNamespace(id=recap) for recap in self._recaps]


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    monkeypatch.setattr(webhook_health, 'r', client)
    monkeypatch.setattr(waiting_uploads, '_client', client)
    monkeypatch.setattr(redis_db, '_cache_set_fail_open', lambda key, value, ttl: client.set(key, value, ex=ttl))
    return client


def _write_everything(client, uid):
    for kind in WebhookType:
        redis_db.set_user_webhook_db(uid, kind, 'https://example.com/hook')
        redis_db.enable_user_webhook_db(uid, kind)
        redis_db.set_user_webhook_url_only_db(uid, kind.value, 'https://example.com/hook')
    for app_id in ('installed', 'receipt', 'removed-app'):
        redis_db.set_user_app_subscription_customer_id(app_id, uid, 'cus_1')
    redis_db.cache_user_geolocation(uid, {'latitude': 1.0, 'longitude': 2.0})
    redis_db.enable_app(uid, 'installed')
    redis_db.set_user_preferred_app(uid, 'installed')
    redis_db.set_user_data_protection_level(uid, 'enhanced')
    redis_db.set_speech_profile_duration(uid, 12.5)
    redis_db.store_daily_summary_to_uid(f'recap-{uid}', uid)
    client.sadd(f'uid:{uid}:usernames', f'name-{uid}')
    webhook_health.enqueue_dev_webhook_dlq(
        webhook_name='memory_created_webhook', webhook_url='https://example.com', status_code=500, error='', uid=uid
    )
    waiting_uploads.remember(uid, {'audio.bin': 1.0}, oldest=0, keep_seconds=60)
    client.set(f'username:name-{uid}:uid', uid)


def test_every_key_without_an_expiry_goes_and_another_account_keeps_all_of_its_own(redis):
    _write_everything(redis, OTHER)
    kept = set(redis.keys())
    _write_everything(redis, UID)

    account_redis_keys.delete_account_keys(
        UID,
        bought_app_ids={'removed-app'},
        firestore_client=_Firestore({'receipt': ['sub_1']}, [f'recap-{UID}']),
    )

    assert set(redis.keys()) == kept
    assert account_redis_keys.remaining_account_keys(UID) == []


def test_a_lookup_that_now_names_another_account_is_kept(redis):
    redis.sadd(f'uid:{UID}:usernames', 'renamed')
    redis.set('username:renamed:uid', OTHER)
    redis_db.store_daily_summary_to_uid('recap', OTHER)

    account_redis_keys.delete_account_keys(UID, firestore_client=_Firestore(recaps=['recap']))

    assert set(redis.keys()) == {b'username:renamed:uid', b'daily-summary:recap'}


def test_a_repeated_wipe_with_the_user_document_gone_is_a_no_op(redis):
    account_redis_keys.delete_account_keys(UID, firestore_client=_Firestore())
    assert redis.keys() == []


def test_the_recheck_names_what_is_left_without_the_account_id(redis):
    redis_db.set_user_webhook_db(UID, WebhookType.day_summary, 'https://example.com/hook')
    redis_db.enable_app(OTHER, 'installed')

    assert account_redis_keys.remaining_account_keys(UID) == ['users:{uid}:developer:webhook:WebhookType.day_summary']


def test_the_recheck_names_waiting_uploads_without_the_hash_of_the_account_id(redis):
    waiting_uploads.remember(UID, {'audio.bin': 1.0}, oldest=0, keep_seconds=60)

    assert account_redis_keys.remaining_account_keys(UID) == ['waiting_uploads:v1:{owner_key}']


def test_the_recheck_finds_a_customer_id_for_an_app_that_no_longer_exists(redis):
    redis_db.set_user_app_subscription_customer_id('removed-app', UID, 'cus_1')

    assert account_redis_keys.remaining_account_keys(UID, bought_app_ids={'removed-app'}) == [
        'users:{uid}:app_subs:removed-app:customer_id'
    ]


def test_bought_apps_come_from_every_subscription_whatever_its_status(monkeypatch):
    subscriptions = [
        {'status': 'canceled', 'metadata': {'uid': UID, 'app_id': 'removed-app'}},
        {'status': 'active', 'metadata': {'uid': UID, 'app_id': 'installed'}},
        {'status': 'active', 'metadata': {'uid': UID}},
    ]
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', 'test')
    monkeypatch.setattr(
        stripe_utils.stripe.Subscription,
        'search',
        lambda **_kwargs: SimpleNamespace(auto_paging_iter=lambda: iter(subscriptions)),
    )

    assert stripe_utils.find_bought_app_ids(UID) == {'removed-app', 'installed'}


def test_erase_and_recheck_existing_sums_with_measurement_off(redis, monkeypatch):
    monkeypatch.setenv('RECORD_REFUSED_SPEECH_MEASURE_ENABLED', 'false')
    sums = [
        f'sync:refused_speech:accounts:v1:{phone}:{kind}'
        for phone in ('same', 'changed')
        for kind in ('audio', 'speech')
    ]
    for key in sums:
        redis.hset(key, mapping={owner_key(UID): 20, owner_key(OTHER): 30})
        redis.expire(key, 90)
    ends = [redis.pexpiretime(key) for key in sums]
    assert account_redis_keys.remaining_account_keys(UID) == sorted(sums)
    for _ in range(2):
        account_redis_keys.delete_account_keys(UID, firestore_client=_Firestore())
        assert account_redis_keys.remaining_account_keys(UID) == []
        assert [redis.pexpiretime(key) for key in sums] == ends
        for key in sums:
            assert redis.hgetall(key) == {owner_key(OTHER).encode(): b'30'}
    redis.hset(sums[1], owner_key(UID), 5)
    assert account_redis_keys.remaining_account_keys(UID) == [sums[1]]


def test_late_measurement_cannot_restore_fields_after_wipe(redis, monkeypatch):
    monkeypatch.setattr(cache, '_marker_redis', redis)
    monkeypatch.setattr(cache, 'GO_ENDS_AT', int(time()) + 86400)
    old = cache.claim_refused_speech_marker('first', phone_sums=True)
    assert isinstance(old, bytes)
    for phone in ('same', 'changed'):
        cache.refused_speech_accounts(UID, phone, 30, 2, old)
    assert len(account_redis_keys.remaining_account_keys(UID)) == 4
    account_redis_keys.delete_account_keys(UID, firestore_client=_Firestore())
    new = cache.claim_refused_speech_marker('second', phone_sums=True)
    assert isinstance(new, bytes) and old != new
    for phone in ('same', 'changed'):
        cache.refused_speech_accounts(OTHER, phone, 20, 3, new)
        cache.refused_speech_accounts(UID, phone, 30, 2, old)
    assert account_redis_keys.remaining_account_keys(UID) == []
    assert len(account_redis_keys.remaining_account_keys(OTHER)) == 4


def test_shared_sum_errors_cannot_confirm_erasure_or_expose_an_owner(redis):
    redis.set('sync:refused_speech:accounts:v1:same:speech', 'wrong type')
    with pytest.raises(RuntimeError) as caught:
        account_redis_keys.delete_account_keys(UID, firestore_client=_Firestore())
    assert str(caught.value) == 'refused speech erasure could not be verified'
    with pytest.raises(RuntimeError, match='could not be verified'):
        account_redis_keys.remaining_account_keys(UID)
