"""A missing username latch is unknown, not free (V-005).

`username:{name}:uid` used to be the only record of who holds a persona username. After
a cold Valkey or an eviction, a second account got the same generated handle, and an
explicit rename overwrote the owner. The persona docs are the record now; the Redis key
is a 24h latch that serializes two claims.
"""

import pytest

fakeredis = pytest.importorskip("fakeredis")

from database import apps as apps_db  # noqa: E402
from database import redis_db  # noqa: E402
from utils import apps as apps_utils  # noqa: E402


@pytest.fixture
def stores(monkeypatch):
    fake = fakeredis.FakeRedis()
    try:
        fake.eval("return 1", 0)
    except Exception:
        pytest.skip("fakeredis with Lua support unavailable under this runner")
    monkeypatch.setattr(redis_db, "r", fake)
    monkeypatch.setattr(redis_db, "_CLAIM_USERNAME_LUA", fake.register_script(redis_db._CLAIM_USERNAME_LUA.script))
    personas = []

    def owners(username):
        # Only persona docs hold a persona username; an ordinary app with the field does not.
        return {p["uid"] for p in personas if p["username"] == username and "persona" in p.get("capabilities", [])}

    monkeypatch.setattr(apps_db, "persona_username_owners_db", owners)
    return fake, personas


def _latch(fake, name):
    raw = fake.get(f"username:{name}:uid")
    return None if raw is None else raw.decode()


def test_a_persona_without_a_latch_still_holds_its_name(stores):
    fake, personas = stores
    personas.append({"username": "alice", "uid": "A", "capabilities": ["persona"]})

    assert apps_utils.increment_username("alice") == "alice1"
    # The probe restored the owner's latch.
    assert _latch(fake, "alice") == "A"
    assert 0 < fake.ttl("username:alice:uid") <= redis_db.USERNAME_LATCH_TTL_SECONDS

    fake.delete("username:alice:uid")
    with pytest.raises(ValueError, match="username_taken"):
        apps_db.claim_username("alice", "B")
    assert _latch(fake, "alice") is None


def test_a_latch_held_by_another_account_refuses_the_claim(stores):
    fake, _personas = stores
    fake.set("username:alice:uid", "A")

    apps_db.claim_username("alice", "A")
    with pytest.raises(ValueError, match="username_taken"):
        apps_db.claim_username("alice", "B")

    assert _latch(fake, "alice") == "A"
    assert fake.smembers("uid:A:usernames") == {b"alice"}
    assert fake.smembers("uid:B:usernames") == set()


def test_a_free_name_is_claimed_with_a_ttl(stores):
    fake, _personas = stores

    assert apps_utils.increment_username("bob") == "bob"
    apps_db.claim_username("bob", "B")

    assert _latch(fake, "bob") == "B"
    assert 0 < fake.ttl("username:bob:uid") <= redis_db.USERNAME_LATCH_TTL_SECONDS
    assert fake.smembers("uid:B:usernames") == {b"bob"}


def test_the_owner_reclaims_its_own_name(stores):
    fake, personas = stores
    personas.append({"username": "alice", "uid": "A", "capabilities": ["persona"]})

    apps_db.claim_username("alice", "A")

    assert _latch(fake, "alice") == "A"


def test_an_ordinary_apps_username_field_does_not_hold_a_persona_name(stores):
    fake, personas = stores
    personas.append({"username": "carol", "uid": "A", "capabilities": ["chat"]})

    apps_db.claim_username("carol", "B")

    assert _latch(fake, "carol") == "B"
