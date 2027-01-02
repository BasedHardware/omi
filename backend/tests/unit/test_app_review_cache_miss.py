"""A missing review key is unknown, not empty (DEL-02 / V-005).

`plugins:{app_id}:reviews` is a TTL'd copy of plugins_data/{app_id}/reviews. When it is
missing (expired, evicted, or a cold Valkey), a write must not create a blob holding only
the new reviewer, and a read must rebuild from Firestore instead of answering "no reviews".
"""

import json
import time

import pytest

fakeredis = pytest.importorskip("fakeredis")

from database import redis_db  # noqa: E402
from utils import apps as apps_utils  # noqa: E402

KEY = "plugins:app-1:reviews"


@pytest.fixture
def stores(monkeypatch):
    fake = fakeredis.FakeRedis()
    try:
        fake.eval("return cjson.encode({})", 0)
    except Exception:
        pytest.skip("fakeredis with Lua support unavailable under this runner")
    monkeypatch.setattr(redis_db, "r", fake)
    for name in ("_SET_APP_REVIEW_CACHE_LUA", "_REMOVE_APP_REVIEW_UID_LUA", "_FILL_APP_REVIEWS_LUA"):
        monkeypatch.setattr(redis_db, name, fake.register_script(getattr(redis_db, name).script))
    firestore = {"app-1": {"uid-a": {"score": 5, "review": "a"}, "uid-b": {"score": 3, "review": "b"}}}
    reads = []

    def read(app_id):
        reads.append(app_id)
        return {uid: dict(review) for uid, review in firestore.get(app_id, {}).items()}

    monkeypatch.setattr(apps_utils, "get_app_reviews_from_db", read)
    monkeypatch.setattr(
        apps_utils,
        "set_app_review_in_db",
        lambda app_id, uid, review: firestore.setdefault(app_id, {}).__setitem__(uid, dict(review)),
    )
    return fake, firestore, reads


def _cached(fake, key=KEY):
    raw = fake.get(key)
    return None if raw is None else json.loads(raw)


def test_a_missing_key_is_rebuilt_from_firestore(stores):
    fake, _firestore, _reads = stores

    reviews = apps_utils.get_app_reviews("app-1")

    assert set(reviews) == {"uid-a", "uid-b"}
    assert apps_utils.get_specific_user_review("app-1", "uid-a")["review"] == "a"
    assert set(_cached(fake)) == {"uid-a", "uid-b"}
    assert 0 < fake.ttl(KEY) <= redis_db.APP_REVIEWS_TTL_SECONDS


def test_a_write_to_a_missing_key_keeps_every_other_review(stores):
    fake, _firestore, _reads = stores

    apps_utils.set_app_review("app-1", "uid-c", {"score": 4, "review": "c"})

    assert set(_cached(fake)) == {"uid-a", "uid-b", "uid-c"}
    assert 0 < fake.ttl(KEY) <= redis_db.APP_REVIEWS_TTL_SECONDS


def test_the_merge_script_never_creates_the_key(stores):
    fake, _firestore, _reads = stores

    assert redis_db.set_app_review_cache("app-1", "uid-c", {"score": 4}) == 0
    assert fake.get(KEY) is None


def test_a_present_key_merges_and_gains_a_ttl(stores):
    fake, _firestore, reads = stores
    fake.set(KEY, json.dumps({"uid-a": {"score": 5}}))

    assert redis_db.set_app_review_cache("app-1", "uid-c", {"score": 4}) == 1

    assert _cached(fake) == {"uid-a": {"score": 5}, "uid-c": {"score": 4}}
    assert 0 < fake.ttl(KEY) <= redis_db.APP_REVIEWS_TTL_SECONDS
    assert reads == []


def test_a_writer_that_loses_the_refill_merges_into_the_winner(stores, monkeypatch):
    fake, firestore, _reads = stores

    def read_while_another_writer_fills(app_id):
        fake.set(KEY, json.dumps({"uid-x": {"score": 1}}))
        return dict(firestore[app_id])

    monkeypatch.setattr(apps_utils, "get_app_reviews_from_db", read_while_another_writer_fills)

    apps_utils.set_app_review("app-1", "uid-c", {"score": 4, "review": "c"})

    assert set(_cached(fake)) == {"uid-x", "uid-c"}


def test_an_app_without_reviews_is_cached_empty_and_read_once(stores):
    fake, _firestore, reads = stores

    assert apps_utils.get_app_reviews("app-empty") == {}
    assert apps_utils.get_app_reviews("app-empty") == {}

    assert reads == ["app-empty"]
    assert _cached(fake, "plugins:app-empty:reviews") == {}
    apps_utils.set_app_review("app-empty", "uid-c", {"score": 4, "review": "c"})
    assert set(_cached(fake, "plugins:app-empty:reviews")) == {"uid-c"}


def test_a_batch_read_rebuilds_only_the_missing_keys(stores):
    fake, _firestore, reads = stores
    fake.set("plugins:app-2:reviews", json.dumps({"uid-z": {"score": 2}}))

    reviews = apps_utils.get_apps_reviews(["app-1", "app-2"])

    assert set(reviews["app-1"]) == {"uid-a", "uid-b"}
    assert reviews["app-2"] == {"uid-z": {"score": 2}}
    assert reads == ["app-1"]


def test_removing_a_reviewer(stores):
    fake, _firestore, _reads = stores
    fake.set(KEY, json.dumps({"uid-a": {"score": 5}, "uid-b": {"score": 3}}))

    redis_db.remove_app_review_uid("app-1", "uid-a")
    assert _cached(fake) == {"uid-b": {"score": 3}}
    assert 0 < fake.ttl(KEY) <= redis_db.APP_REVIEWS_TTL_SECONDS

    redis_db.remove_app_review_uid("app-1", "uid-b")
    assert fake.get(KEY) is None

    redis_db.remove_app_review_uid("app-1", "uid-b")
    assert fake.get(KEY) is None


def test_a_rebuild_that_read_firestore_before_a_wipe_is_not_cached(stores, monkeypatch):
    fake, firestore, _reads = stores

    def read_then_wipe(app_id):
        snapshot = {uid: dict(review) for uid, review in firestore[app_id].items()}
        # The wipe deletes uid-a's review and clears its cache entry while this read is in flight.
        del firestore[app_id]["uid-a"]
        redis_db.remove_app_review_uid(app_id, "uid-a")
        return snapshot

    monkeypatch.setattr(apps_utils, "get_app_reviews_from_db", read_then_wipe)

    apps_utils.get_app_reviews("app-1")

    assert fake.get(KEY) is None
    assert 0 < fake.ttl("plugins:app-1:reviews:erasing") <= redis_db.APP_REVIEWS_ERASURE_FENCE_SECONDS


def test_delayed_snapshot_cannot_restore_erased_review_after_fence_expiry(stores, monkeypatch):
    fake, firestore, reads = stores
    snapshot = apps_utils.get_app_reviews_from_db("app-1")
    redis_db.remove_app_review_uid("app-1", "uid-a")
    del firestore["app-1"]["uid-a"]
    redis_db.remove_app_review_uid("app-1", "uid-a")

    later = time.time() + redis_db.APP_REVIEWS_ERASURE_FENCE_SECONDS + 1
    monkeypatch.setattr(time, "time", lambda: later)
    assert not fake.exists(KEY + ":erasing")
    assert not redis_db.fill_app_reviews_cache("app-1", snapshot)
    assert fake.get(KEY) is None

    assert apps_utils.get_app_reviews("app-1") == firestore["app-1"]
    assert apps_utils.get_app_reviews("app-1") == firestore["app-1"]
    assert reads == ["app-1", "app-1"]
