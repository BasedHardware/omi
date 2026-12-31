from unittest.mock import call, patch

import pytest
from httpx import ASGITransport, AsyncClient

from fastapi import FastAPI

from routers.updates import VALID_CHANNELS, router as updates_router
from tests.unit.fixtures.desktop_release_manifest import make_desktop_release_manifest

# Minimal test app mounting only the updates router
_test_app = FastAPI()
_test_app.include_router(updates_router)


@pytest.mark.asyncio
async def test_beta_admin_rollback_waits_for_cache_publication(monkeypatch):
    key = "test-admin-key-value-0123456789"
    monkeypatch.setenv("ADMIN_KEY", key)
    manifest = make_desktop_release_manifest()
    pointer = {"release_id": manifest["release_id"], "generation": 4}
    payload = {
        "operation": "rollback",
        "current_release_id": "v0.12.65+12065-macos",
        "target_release_id": manifest["release_id"],
        "expected_generation": 3,
        "actor": "release-operator",
        "reason": "Example rollback",
        "incident_url": "https://github.com/BasedHardware/omi/issues/12345",
        "request_id": "https://github.com/BasedHardware/omi/actions/runs/12345/attempts/1",
    }
    release = {"pointer": pointer, "manifest": manifest}
    with (
        patch("routers.updates.rollback_beta", return_value=release),
        patch("routers.updates.publish_beta_pointer_release", side_effect=[None, release]) as publish,
    ):
        async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
            pending = await client.post("/v2/desktop/beta/breakglass", json=payload, headers={"secret-key": key})
            applied = await client.post("/v2/desktop/beta/breakglass", json=payload, headers={"secret-key": key})

    assert pending.status_code == 503
    assert applied.status_code == 200
    assert applied.json()["release_id"] == manifest["release_id"]
    assert publish.call_args_list == [call(release), call(release)]


PREVIEW_SLUG = "new-onboarding"
PREVIEW_SHA = "a" * 40


# --- Channel validation ---


class TestChannelValidation:
    def test_valid_channels(self):
        assert "beta" in VALID_CHANNELS
        assert "stable" in VALID_CHANNELS

    def test_staging_not_valid(self):
        assert "staging" not in VALID_CHANNELS


def _pointer_release(channel="beta", build=200):
    return {
        "pointer": {
            "platform": "macos",
            "channel": channel,
            "release_id": f"v1.0.0+{build}-macos",
            "generation": 1,
            "updated_at": "2026-03-01T00:00:00Z",
        },
        "manifest": {
            "release_id": f"v1.0.0+{build}-macos",
            "platform": "macos",
            "version": f"1.0.0+{build}",
            "build_number": build,
            "zip_url": f"https://example.com/{build}/Omi.zip",
            "dmg_url": f"https://example.com/{build}/Omi.dmg",
            "ed_signature": "signature",
            "published_at": "2026-03-01T00:00:00Z",
            "changelog": ["Qualified release"],
            "mandatory": False,
            "app_source_sha": "a" * 40,
            "zip_sha256": None,
            "dmg_sha256": None,
            "qualification": {"tier": "T2", "passed": True},
        },
    }


# --- Clear cache endpoint ---


class TestClearCacheEndpoint:
    @pytest.mark.asyncio
    async def test_forbidden_without_valid_key(self):
        with patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.post("/v2/desktop/clear-cache", headers={"secret-key": "wrong-key"})
        assert resp.status_code == 403

    @pytest.mark.asyncio
    async def test_success_with_valid_key(self):
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.delete_generic_cache") as mock_delete,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.post("/v2/desktop/clear-cache", headers={"secret-key": "real-secret"})
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        # Live caches are cleared; last-known-good entries remain available.
        cleared_keys = {call.args[0] for call in mock_delete.call_args_list}
        assert cleared_keys == {
            "github_releases_desktop",
            "desktop_update_pointer:macos:stable",
            "desktop_update_pointer:macos:beta",
            "desktop_update_pointer:windows:stable",
            "desktop_update_pointer:windows:beta",
            "desktop_update_pointer:linux:stable",
            "desktop_update_pointer:linux:beta",
        }

    @pytest.mark.asyncio
    async def test_missing_header_returns_422(self):
        async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
            resp = await client.post("/v2/desktop/clear-cache")
        assert resp.status_code == 422


class TestDesktopUpdateAdminEndpoints:
    @pytest.mark.asyncio
    async def test_admission_control_is_admin_only_and_strict(self):
        with (
            patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token", "ADMIN_KEY": "admin-key"}),
            patch(
                "routers.updates.set_beta_admission_enabled",
                return_value={"promotion_enabled": False, "control_generation": 2},
            ) as set_enabled,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                beta = await client.put(
                    "/v2/desktop/beta/admission",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"promotion_enabled": False},
                )
                accepted = await client.put(
                    "/v2/desktop/beta/admission",
                    headers={"secret-key": "admin-key"},
                    json={"promotion_enabled": False},
                )
                extra = await client.put(
                    "/v2/desktop/beta/admission",
                    headers={"secret-key": "admin-key"},
                    json={"promotion_enabled": False, "tag": "v0.12.93+12093-macos"},
                )

        assert beta.status_code == 403
        assert accepted.status_code == 200
        assert extra.status_code == 422
        set_enabled.assert_called_once_with(False)

    @pytest.mark.asyncio
    async def test_registers_immutable_manifest(self):
        payload = _pointer_release()["manifest"]
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.register_release_manifest", return_value=payload) as register,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.post(
                    "/v2/desktop/releases",
                    headers={"secret-key": "real-secret"},
                    json=payload,
                )

        assert resp.status_code == 201
        assert resp.json()["manifest"]["release_id"] == payload["release_id"]
        register.assert_called_once()

    @pytest.mark.asyncio
    async def test_manifest_mutation_conflict_is_reported(self):
        payload = _pointer_release()["manifest"]
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.register_release_manifest", side_effect=ValueError("immutable metadata")),
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.post(
                    "/v2/desktop/releases",
                    headers={"secret-key": "real-secret"},
                    json=payload,
                )

        assert resp.status_code == 409
        assert "immutable" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_generic_admin_route_rejects_beta_before_db_or_cache(self):
        pointer = {
            "platform": "macos",
            "channel": "beta",
            "release_id": "v1.0.0+200-macos",
            "generation": 2,
        }
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.promote_channel", return_value=pointer) as promote,
            patch("routers.updates.delete_generic_cache") as delete_cache,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.post(
                    "/v2/desktop/channels/promote",
                    headers={"secret-key": "real-secret"},
                    json={
                        "platform": "macos",
                        "channel": "beta",
                        "release_id": "v1.0.0+200-macos",
                        "expected_generation": 1,
                    },
                )

        assert resp.status_code == 409
        promote.assert_not_called()
        delete_cache.assert_not_called()

    @pytest.mark.asyncio
    async def test_repoint_routes_through_the_shared_pointer_authority(self):
        pointer = {
            "platform": "macos",
            "channel": "stable",
            "release_id": "v0.12.73+12073-macos",
            "generation": 10,
        }
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.promote_channel", return_value=pointer) as promote,
            patch("routers.updates.delete_generic_cache") as delete_cache,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.post(
                    "/v2/desktop/channels/promote",
                    headers={"secret-key": "real-secret"},
                    json={
                        "platform": "macos",
                        "channel": "stable",
                        "release_id": "v0.12.73+12073-macos",
                        "expected_current_release_id": "v0.12.86+12086-macos",
                        "expected_generation": 9,
                        "operation": "repoint",
                    },
                )

        assert resp.status_code == 200
        assert resp.json()["pointer"]["release_id"] == pointer["release_id"]
        promote.assert_called_once_with(
            "macos",
            "stable",
            "v0.12.73+12073-macos",
            expected_generation=9,
            expected_current_release_id="v0.12.86+12086-macos",
            operation="repoint",
            serving_backends=None,
        )
        delete_cache.assert_called_once_with("desktop_update_pointer:macos:stable")

    @pytest.mark.asyncio
    async def test_promote_rejects_unknown_serving_backend_keys_and_malformed_shas(self):
        serving = {
            "desktop_backend": {
                "release_sha": "a" * 40,
                "release_channel": "production",
                "chat_contract_version": "1",
                "health_url": "https://desktop-backend-hhibjajaja-uc.a.run.app/health",
            },
            "api_backend": {"release_sha": "b" * 40, "health_url": "https://api.omi.me/health"},
            "captured_at": "2026-09-01T15:35:00Z",
        }
        with patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                unknown = await client.post(
                    "/v2/desktop/channels/promote",
                    headers={"secret-key": "real-secret"},
                    json={
                        "platform": "macos",
                        "channel": "stable",
                        "release_id": "v0.12.254+12254-macos",
                        "expected_generation": 1,
                        "serving_backends": {**serving, "extra": "nope"},
                    },
                )
                bad_sha = await client.post(
                    "/v2/desktop/channels/promote",
                    headers={"secret-key": "real-secret"},
                    json={
                        "platform": "macos",
                        "channel": "stable",
                        "release_id": "v0.12.254+12254-macos",
                        "expected_generation": 1,
                        "serving_backends": {
                            **serving,
                            "desktop_backend": {**serving["desktop_backend"], "release_sha": "DEADBEEF"},
                        },
                    },
                )

        assert unknown.status_code == 422
        assert bad_sha.status_code == 422


# --- Update policy endpoint ---
