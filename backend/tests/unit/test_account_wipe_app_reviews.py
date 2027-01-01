"""Account wipe erases the user's reviews of other creators' apps (DEL-02).

Before this, the wipe deleted `reviews` only under apps the user created; a review the user
left on someone else's app stayed in Firestore and in that app's cached review set, still
counted in its rating and still showing the user's text and display name.
"""

import json
from unittest.mock import MagicMock

import pytest

fakeredis = pytest.importorskip("fakeredis")

from database import apps as apps_db  # noqa: E402
from database import redis_db  # noqa: E402
from database import user_data_deletion  # noqa: E402

UID = "uid-a"
OTHER = "uid-b"


class _Snapshot:
    def __init__(self, ref, exists):
        self.reference = ref
        self.id = ref.id
        self.exists = exists


class _Ref:
    def __init__(self, store, path):
        self._store = store
        self.path = path
        self.id = path[-1]

    @property
    def parent(self):
        return _Ref(self._store, self.path[:-1])

    def collection(self, name):
        return _Ref(self._store, (*self.path, name))

    def document(self, doc_id):
        return _Ref(self._store, (*self.path, doc_id))


class _Reviews:
    """The `reviews` collection group, ordered and bounded by full document path as Firestore does."""

    def __init__(self, store):
        self._store = store
        self._bounds = []

    def where(self, *, filter):
        assert filter.field_path == "__name__"
        self._bounds.append((filter.op_string, filter.value.path))
        return self

    def select(self, fields):
        assert fields == []
        return self

    def stream(self):
        for path in sorted(p for p in self._store.docs if len(p) > 2 and p[-2] == "reviews"):
            if all(path > bound if op == ">" else path < bound for op, bound in self._bounds):
                self._store.reads.append(path)
                yield _Snapshot(_Ref(self._store, path), True)


class _Batch:
    def __init__(self, store):
        self._store = store
        self._deletes = []

    def delete(self, ref):
        self._deletes.append(ref.path)

    def commit(self):
        self._store.log.append("firestore.delete")
        for path in self._deletes:
            self._store.docs.pop(path, None)


class _Firestore:
    """plugins_data and its reviews, plus a Dream reviews row; users/{uid} has nothing left."""

    def __init__(self):
        self.docs = {}
        self.log = []
        self.reads = []
        self.users = MagicMock(name="users")
        user_ref = self.users.document.return_value
        user_ref.get.return_value.exists = False
        user_ref.collections.return_value = []

    def collection(self, name):
        return _Ref(self, (name,)) if name == "plugins_data" else self.users

    def collection_group(self, name):
        assert name == "reviews"
        return _Reviews(self)

    def document(self, path):
        return _Ref(self, tuple(path.split("/")))

    def batch(self):
        return _Batch(self)


@pytest.fixture
def stores(monkeypatch):
    fake = fakeredis.FakeRedis()
    try:
        fake.eval("return cjson.encode({})", 0)
    except Exception:
        pytest.skip("fakeredis with Lua support unavailable under this runner")
    monkeypatch.setattr(redis_db, "r", fake)
    script = fake.register_script(redis_db._REMOVE_APP_REVIEW_UID_LUA.script)

    firestore = _Firestore()

    def remove(keys, args):
        firestore.log.append("redis.remove")
        return script(keys=keys, args=args)

    monkeypatch.setattr(redis_db, "_REMOVE_APP_REVIEW_UID_LUA", remove)
    firestore.docs[("plugins_data", "app-other")] = {"uid": "creator"}
    firestore.docs[("plugins_data", "app-other", "reviews", UID)] = {"uid": UID, "score": 1}
    firestore.docs[("plugins_data", "app-other", "reviews", OTHER)] = {"uid": OTHER, "score": 5}
    firestore.docs[("plugins_data", "app-unreviewed")] = {"uid": "creator"}
    firestore.docs[("dream_users", UID, "reviews", "r1")] = {"deferred_until": 1}
    fake.set(
        "plugins:app-other:reviews",
        json.dumps({UID: {"uid": UID, "score": 1}, OTHER: {"uid": OTHER, "score": 5}}),
    )
    return fake, firestore


def _wipe(monkeypatch, firestore):
    monkeypatch.setattr("database.batch_pipeline_purge.purge_batch_owner", lambda _uid: None)
    monkeypatch.setattr(user_data_deletion, "_creator_owned_apps", lambda _uid, _client: [])
    monkeypatch.setattr(user_data_deletion, "get_data_plane_firestore_client", lambda: MagicMock())
    monkeypatch.setattr(user_data_deletion, "read_preserved_plugin_app_ids", lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(user_data_deletion, "purge_plugin_user_state", lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, "purge_finalization_jobs", lambda *_a, **_kw: None)
    return user_data_deletion.purge_user_subtree(UID, firestore, MagicMock())


def test_the_wipe_removes_the_users_review_of_another_creators_app(monkeypatch, stores):
    fake, firestore = stores

    _wipe(monkeypatch, firestore)

    assert ("plugins_data", "app-other", "reviews", UID) not in firestore.docs
    assert ("plugins_data", "app-other", "reviews", OTHER) in firestore.docs
    assert json.loads(fake.get("plugins:app-other:reviews")) == {OTHER: {"uid": OTHER, "score": 5}}
    erased = "plugins:app-other:reviews:erased"
    assert fake.smembers(erased) == {UID.encode()}
    assert fake.ttl(erased) == -1
    assert not fake.exists("plugins:app-unreviewed:reviews:erased")
    # Dream's unrelated reviews subcollection is not this kind of review.
    assert ("dream_users", UID, "reviews", "r1") in firestore.docs
    # Redis before Firestore, so a failed Redis call retries while Firestore still lists the app.
    assert firestore.log == ["redis.remove", "firestore.delete", "redis.remove"]


def test_a_redis_failure_fails_the_wipe_before_firestore_forgets_the_review(monkeypatch, stores):
    _fake, firestore = stores

    def down(keys, args):
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_db, "_REMOVE_APP_REVIEW_UID_LUA", down)

    with pytest.raises(ConnectionError):
        _wipe(monkeypatch, firestore)
    assert ("plugins_data", "app-other", "reviews", UID) in firestore.docs


def test_reviewed_app_ids_read_the_reviews_and_not_the_apps(stores):
    _fake, firestore = stores
    for i in range(50):
        firestore.docs[("plugins_data", f"app-{i}")] = {"uid": "creator"}
    # An app whose own document is gone, and ids at both ends of the key order.
    for app_id in ("app-gone", "!", "01JZX4K7M8N9P0QRSTVWXYZABC", "~zz", "\u5e94\u7528"):
        firestore.docs[("plugins_data", app_id, "reviews", UID)] = {"uid": UID}

    found = apps_db.reviewed_app_ids_by_uid(UID, firestore)

    assert sorted(found) == sorted(["app-other", "app-gone", "!", "01JZX4K7M8N9P0QRSTVWXYZABC", "~zz", "\u5e94\u7528"])
    # One read per marketplace review: this user's six and the other reviewer's one. No app, no Dream row.
    assert len(firestore.reads) == 7 and all(path[0] == "plugins_data" for path in firestore.reads)
    assert apps_db.reviewed_app_ids_by_uid("uid-nobody", firestore) == []
