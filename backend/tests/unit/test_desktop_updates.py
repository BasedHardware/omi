from unittest.mock import AsyncMock, call, patch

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


def _preview_manifest(**overrides):
    manifest = {
        "slug": PREVIEW_SLUG,
        "source_sha": PREVIEW_SHA,
        "dmg_url": f"https://storage.googleapis.com/omi_macos_updates/previews/{PREVIEW_SLUG}/{PREVIEW_SHA}/Omi-Preview.dmg",
        "dmg_sha256": "b" * 64,
        "app_name": "Omi Preview – new-onboarding",
        "bundle_id": "com.omi.preview.p04a26d265d",
        "url_scheme": "omi-preview-p04a26d265d",
        "built_at": "2026-07-15T12:00:00Z",
        "signer": "Developer ID Application: Omi, Inc.",
        "notarization": "stapled",
        "notes": "Try the redesigned onboarding.",
        "backend_url": "https://api.omi.me",
    }
    manifest.update(overrides)
    return manifest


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
    async def test_beta_reservation_and_promotion_share_only_the_narrow_bearer_capability(self):
        with (
            patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token", "ADMIN_KEY": "admin-key"}),
            patch(
                "routers.updates.reserve_beta_candidate",
                return_value={"control_generation": 1, "latest_reserved_tag": "v0.12.93+12093-macos"},
            ) as reserve,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                admin = await client.post(
                    "/v2/desktop/beta/candidates/reserve",
                    headers={"secret-key": "admin-key"},
                    json={"tag": "v0.12.93+12093-macos"},
                )
                accepted = await client.post(
                    "/v2/desktop/beta/candidates/reserve",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"tag": "v0.12.93+12093-macos"},
                )
                extra = await client.post(
                    "/v2/desktop/beta/candidates/reserve",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"tag": "v0.12.93+12093-macos", "generation": 3},
                )

        assert admin.status_code == 401
        assert accepted.status_code == 200
        assert extra.status_code == 422
        reserve.assert_called_once_with("v0.12.93+12093-macos")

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
    async def test_beta_candidate_promotion_requires_the_narrow_bearer_capability(self):
        """The promotion capability is endpoint-scoped and accepts only a tag."""
        with patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token"}):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                missing = await client.post(
                    "/v2/desktop/beta/promote-candidate",
                    json={"tag": "v0.12.93+12093-macos"},
                )
                wrong = await client.post(
                    "/v2/desktop/beta/promote-candidate",
                    headers={"Authorization": "Bearer wrong-token"},
                    json={"tag": "v0.12.93+12093-macos"},
                )

        assert missing.status_code == wrong.status_code == 401
        assert missing.json() == wrong.json() == {"detail": "Unauthorized"}

    @pytest.mark.asyncio
    async def test_beta_candidate_rejects_extra_mutation_controls_before_reads_or_writes(self):
        with (
            patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token"}),
            patch("routers.updates.build_signed_beta_manifest", new_callable=AsyncMock) as read_candidate,
            patch("routers.updates.admit_qualified_beta_manifest") as write_candidate,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                response = await client.post(
                    "/v2/desktop/beta/promote-candidate",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"tag": "v0.12.93+12093-macos", "channel": "stable"},
                )

        assert response.status_code == 422
        read_candidate.assert_not_awaited()
        write_candidate.assert_not_called()

    @pytest.mark.asyncio
    async def test_signed_beta_candidate_success_advances_only_beta_and_returns_a_retry_receipt(self):
        manifest = {"release_id": "v0.12.93+12093-macos"}
        receipt = {
            "manifest": manifest,
            "pointer": {"release_id": manifest["release_id"], "generation": 7},
            "idempotent": False,
        }
        with (
            patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token"}),
            patch("routers.updates.capture_beta_admission", return_value={"control_generation": 7}),
            patch("routers.updates.build_signed_beta_manifest", new_callable=AsyncMock, return_value=manifest),
            patch("routers.updates.admit_qualified_beta_manifest", return_value=receipt) as admit,
            patch("routers.updates.delete_generic_cache") as invalidate,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                response = await client.post(
                    "/v2/desktop/beta/promote-candidate",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"tag": manifest["release_id"]},
                )

        assert response.status_code == 200
        assert response.json() == {
            "tag": manifest["release_id"],
            "release_id": manifest["release_id"],
            "generation": 7,
            "idempotent": False,
        }
        admit.assert_called_once_with(manifest, control_generation=7)
        assert invalidate.call_args_list == [
            call("github_releases_desktop"),
            call("desktop_update_pointer:macos:beta"),
        ]

    @pytest.mark.asyncio
    async def test_signed_beta_candidate_rejection_writes_nothing_and_never_invalidates_stable(self):
        from utils.beta_candidate_evidence import BetaCandidateAdmissionError

        with (
            patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token"}),
            patch("routers.updates.capture_beta_admission", return_value={"control_generation": 7}),
            patch(
                "routers.updates.build_signed_beta_manifest",
                new_callable=AsyncMock,
                side_effect=BetaCandidateAdmissionError("missing release"),
            ),
            patch("routers.updates.admit_qualified_beta_manifest") as admit,
            patch("routers.updates.delete_generic_cache") as invalidate,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                response = await client.post(
                    "/v2/desktop/beta/promote-candidate",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"tag": "v0.12.93+12093-macos"},
                )

        assert response.status_code == 422
        admit.assert_not_called()
        invalidate.assert_not_called()

    @pytest.mark.asyncio
    async def test_signed_beta_candidate_idempotent_receipt_repairs_release_and_beta_caches_after_transaction(self):
        manifest = {"release_id": "v0.12.93+12093-macos"}
        receipt = {"manifest": manifest, "pointer": {"generation": 7}, "idempotent": True}
        with (
            patch.dict("os.environ", {"BETA_PROMOTION_TOKEN": "promotion-token"}),
            patch("routers.updates.capture_beta_admission", return_value={"control_generation": 7}),
            patch("routers.updates.build_signed_beta_manifest", new_callable=AsyncMock, return_value=manifest),
            patch("routers.updates.admit_qualified_beta_manifest", return_value=receipt),
            patch("routers.updates.delete_generic_cache") as invalidate,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                response = await client.post(
                    "/v2/desktop/beta/promote-candidate",
                    headers={"Authorization": "Bearer promotion-token"},
                    json={"tag": manifest["release_id"]},
                )

        assert response.status_code == 200
        assert invalidate.call_args_list == [
            call("github_releases_desktop"),
            call("desktop_update_pointer:macos:beta"),
        ]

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
            patch("routers.updates.os.getenv", return_value="real-secret"),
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
            past_beta_generation=None,
        )
        delete_cache.assert_called_once_with("desktop_update_pointer:macos:stable")

    @pytest.mark.asyncio
    async def test_past_beta_generation_reaches_the_stable_write_and_only_as_a_real_number(self):
        body = {"platform": "macos", "channel": "stable", "release_id": "v0.12.73+12073-macos"}
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.promote_channel", return_value={"generation": 10}) as promote,
            patch("routers.updates.delete_generic_cache"),
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                codes = [
                    (
                        await client.post(
                            "/v2/desktop/channels/promote",
                            headers={"secret-key": "real-secret"},
                            json={**body, "past_beta_generation": value},
                        )
                    ).status_code
                    for value in (426, 0, "426", True, 426.0)
                ]

        assert codes == [200, 422, 422, 422, 422]
        assert promote.call_args.kwargs["past_beta_generation"] == 426
        promote.assert_called_once()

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


class TestDesktopPreviewEndpoints:
    @pytest.mark.asyncio
    async def test_preview_publish_rejects_admin_key_and_accepts_preview_only_key(self):
        payload = _preview_manifest(expected_generation=0)
        published = {"manifest": _preview_manifest(), "pointer": {"generation": 1}}
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "admin-key", "DESKTOP_PREVIEW_PUBLISH_KEY": "preview-key"}),
            patch("routers.updates.publish_preview", return_value=published) as publish,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                rejected = await client.post(
                    "/v2/desktop/previews/publish",
                    headers={"secret-key": "admin-key"},
                    json=payload,
                )
                accepted = await client.post(
                    "/v2/desktop/previews/publish",
                    headers={"secret-key": "preview-key"},
                    json=payload,
                )

        assert rejected.status_code == 403
        assert accepted.status_code == 201
        assert accepted.json()["pointer"]["generation"] == 1
        publish.assert_called_once_with(_preview_manifest(), expected_generation=0)

    @pytest.mark.asyncio
    async def test_preview_delist_requires_preview_key_and_current_generation(self):
        delisted = {"slug": PREVIEW_SLUG, "deleted": True, "generation": 2}
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "admin-key", "DESKTOP_PREVIEW_PUBLISH_KEY": "preview-key"}),
            patch("routers.updates.delist_preview", return_value=delisted) as delist,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                rejected = await client.request(
                    "DELETE",
                    f"/v2/desktop/previews/{PREVIEW_SLUG}",
                    headers={"secret-key": "admin-key"},
                    json={"expected_generation": 2},
                )
                accepted = await client.request(
                    "DELETE",
                    f"/v2/desktop/previews/{PREVIEW_SLUG}",
                    headers={"secret-key": "preview-key"},
                    json={"expected_generation": 2},
                )

        assert rejected.status_code == 403
        assert accepted.status_code == 200
        assert accepted.json() == {"success": True, **delisted}
        delist.assert_called_once_with(PREVIEW_SLUG, expected_generation=2)
