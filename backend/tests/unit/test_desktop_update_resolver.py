from unittest.mock import ANY, patch

from fakeredis import FakeRedis
from database import redis_db
from utils import desktop_update_resolver as resolver
from utils.desktop_update_resolver import resolve_pointer_release


def _release(channel="beta", *, build=12064, generation=3):
    version = f"0.12.{build - 12000}"
    tag = f"v{version}+{build}-macos"
    return {
        "pointer": {
            "platform": "macos",
            "channel": channel,
            "release_id": tag,
            "generation": generation,
            "updated_at": "2026-07-09T12:00:00Z",
        },
        "manifest": {
            "schema_version": 1,
            "release_id": tag,
            "platform": "macos",
            "version": version,
            "build_number": build,
            "app_source_sha": "a" * 40,
            "zip_url": f"https://github.com/BasedHardware/omi/releases/download/{tag}/Omi.zip",
            "dmg_url": f"https://github.com/BasedHardware/omi/releases/download/{tag}/omi.dmg",
            "ed_signature": "signature",
            "qualification_evidence_asset": f"qualification-evidence-{tag}.json",
            "qualification_evidence_sha256": "sha256:" + "d" * 64,
            "qualification_tier": "T2",
            "qualification_passed": True,
            "backend_mode": "app_only",
            "compatibility_contract": {
                "schema_version": 1,
                "app_release_id": tag,
                "app_version": version,
                "app_build_number": build,
                "backend_mode": "app_only",
                "environment_contract_version": "desktop-backend-env-v1",
            },
            "environment_contract_version": "desktop-backend-env-v1",
            "created_at": "2026-07-09T12:00:00Z",
            "published_at": "2026-07-09T12:00:00Z",
            "changelog": ["Qualified beta"],
            "mandatory": False,
            "zip_sha256": "sha256:" + "b" * 64,
            "dmg_sha256": "sha256:" + "c" * 64,
        },
    }


def test_live_pointer_cache_is_primary():
    with (
        patch("utils.desktop_update_resolver.get_generic_cache", return_value=_release()),
        patch("utils.desktop_update_resolver.get_channel_release") as firestore,
    ):
        release, source, reason = resolve_pointer_release("macos", "beta")

    assert release is not None
    assert source == "pointer_cache"
    assert reason is None
    firestore.assert_not_called()


def test_firestore_pointer_refreshes_live_and_lkg_caches():
    with (
        patch.object(redis_db, "request_deadline_redis_client", return_value=FakeRedis()),
        patch.object(resolver, "get_channel_release", return_value=_release()),
    ):
        release, source, reason = resolve_pointer_release("macos", "beta")
        assert redis_db.get_generic_cache(resolver.live_cache_key("macos", "beta"))["pointer"] == release["pointer"]
        assert redis_db.get_generic_cache(resolver.lkg_cache_key("macos", "beta"))["pointer"] == release["pointer"]

    assert release is not None
    assert source == "pointer"
    assert reason is None


def test_rollback_wins_over_an_older_reader_and_remains_the_fallback():
    previous = _release(build=12064, generation=3)
    restored = _release(build=12063, generation=4)
    cache = FakeRedis()
    live = redis_db._generic_cache_key(resolver.live_cache_key("macos", "beta"))

    def read_already_in_flight(*args):
        resolver.publish_beta_pointer_release(restored)
        return previous

    with patch.object(redis_db, "request_deadline_redis_client", return_value=cache):
        resolver.publish_beta_pointer_release(previous)
        cache.delete(live)
        with patch.object(resolver, "get_channel_release", side_effect=read_already_in_flight):
            release, source, _ = resolve_pointer_release("macos", "beta")
        assert release == restored
        assert source == "pointer_cache"
        assert redis_db.get_generic_cache(resolver.live_cache_key("macos", "beta"))["pointer"] == restored["pointer"]

        cache.delete(live)
        with patch.object(resolver, "get_channel_release", side_effect=ConnectionError):
            release, source, _ = resolve_pointer_release("macos", "beta")
        assert release["pointer"] == restored["pointer"]
        assert release["manifest"] == restored["manifest"]
        assert source == "pointer_lkg"


def test_reader_that_outlives_rollback_fence_cannot_republish_old_build():
    with (
        patch.object(redis_db, "request_deadline_redis_client", return_value=FakeRedis()),
        patch.object(resolver, "monotonic", side_effect=[0, 301]),
        patch.object(resolver, "get_channel_release", return_value=_release()),
    ):
        assert resolve_pointer_release("macos", "beta") == (None, "none", "publication_pending")
        assert redis_db.get_generic_cache(resolver.lkg_cache_key("macos", "beta")) is None


def test_wrong_channel_newer_cache_cannot_authorize_stale_beta():
    with (
        patch.object(redis_db, "request_deadline_redis_client", return_value=FakeRedis()),
        patch.object(resolver, "get_channel_release", return_value=_release()),
    ):
        resolver.publish_beta_pointer_release(_release("stable", generation=4))
        assert resolve_pointer_release("macos", "beta")[0] is None


def test_validated_lkg_is_used_when_pointer_is_invalid():
    cache_values = [None, {**_release(), "cached_at": "2026-07-09T12:00:00Z"}]
    with (
        patch("utils.desktop_update_resolver.get_generic_cache", side_effect=cache_values),
        patch("utils.desktop_update_resolver.get_channel_release", side_effect=ValueError("invalid pointer")),
        patch("utils.desktop_update_resolver.record_fallback") as fallback,
    ):
        release, source, reason = resolve_pointer_release("macos", "beta")

    assert release is not None
    assert source == "pointer_lkg"
    assert reason == "pointer_invalid"
    fallback.assert_called_once_with(
        component="other",
        from_mode="desktop_update_pointer",
        to_mode="desktop_update_lkg",
        reason="other",
        outcome="recovered",
        log=ANY,
    )


def test_invalid_lkg_falls_through_for_legacy_resolution():
    with (
        patch("utils.desktop_update_resolver.get_generic_cache", side_effect=[None, {"bad": "cache"}]),
        patch("utils.desktop_update_resolver.get_channel_release", return_value=None),
    ):
        release, source, reason = resolve_pointer_release("macos", "stable")

    assert release is None
    assert source == "none"
    assert reason == "pointer_missing"
