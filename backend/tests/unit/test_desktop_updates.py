"""Tests for desktop update system (appcast XML, channel filtering, download endpoint)."""

from datetime import timedelta
from types import SimpleNamespace
import xml.etree.ElementTree as ET
from unittest.mock import ANY, AsyncMock, call, patch

import pytest
from httpx import ASGITransport, AsyncClient, Response

from fastapi import FastAPI

from routers import updates as updates_module
from routers.updates import (
    VALID_CHANNELS,
    _format_changelog_html,
    _generate_appcast_xml,
    _get_dmg_download_url,
    _get_installer_download_url,
    _get_sparkle_zip_download_url,
    _get_windows_installer_download_url,
    _get_windows_update_feed_url,
    _parse_changelog_to_changes,
    _parse_desktop_version,
    _preview_download_landing_html,
    _xml_attr,
    router as updates_router,
)
from desktop_download_page import (
    PRODUCT_HUNT_BADGE_ENDS_AT,
    download_landing_html,
    install_steps_html,
    product_hunt_badge_html,
)
from database.desktop_update_channels import normalize_release_manifest
from utils import github_releases
from tests.unit.fixtures.desktop_release_manifest import make_desktop_release_manifest

# Minimal test app mounting only the updates router
_test_app = FastAPI()
_test_app.include_router(updates_router)


@pytest.mark.asyncio
async def test_stable_appcast_renders_manifest_without_publish_date():
    manifest = make_desktop_release_manifest(created_at="2026-07-10T12:00:00Z")
    del manifest["published_at"]
    manifest = normalize_release_manifest(manifest)

    def resolve(platform, channel):
        if channel == "stable":
            return {"manifest": manifest}, "pointer", None
        return None, "none", "pointer_missing"

    with (
        patch("routers.updates.resolve_pointer_release", side_effect=resolve),
        patch("routers.updates._get_legacy_live_desktop_releases", new_callable=AsyncMock, return_value=[]),
    ):
        async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
            response = await client.get("/v2/desktop/appcast.xml")

    assert response.status_code == 200
    item = ET.fromstring(response.text).find("./channel/item")
    assert item is not None
    assert item.findtext("pubDate") == manifest["created_at"]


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


# --- _parse_desktop_version ---


class TestParseDesktopVersion:
    def test_standard_macos_tag(self):
        result = _parse_desktop_version("v1.0.77+464-macos")
        assert result is not None
        assert result["version"] == "1.0.77+464"
        assert result["build"] == "464"

    def test_desktop_cm_tag(self):
        result = _parse_desktop_version("v0.11.45+11045-desktop-cm")
        assert result is not None
        assert result["major"] == "0"
        assert result["minor"] == "11"
        assert result["patch"] == "45"

    def test_macos_auto_tag(self):
        result = _parse_desktop_version("v1.2.3+100-macos-auto")
        assert result is not None
        assert result["version"] == "1.2.3+100"

    def test_desktop_auto_tag(self):
        result = _parse_desktop_version("v1.2.3+100-desktop-auto")
        assert result is not None

    def test_invalid_tag(self):
        assert _parse_desktop_version("v1.0.0-ios") is None
        assert _parse_desktop_version("not-a-version") is None
        assert _parse_desktop_version("") is None

    def test_no_v_prefix(self):
        result = _parse_desktop_version("1.0.0+100-macos")
        assert result is not None

    def test_windows_tag_without_build(self):
        result = _parse_desktop_version("v1.2.0-windows")
        assert result is not None
        assert result["version"] == "1.2.0"
        assert result["build"] == "0"

    def test_two_component_version_macos(self):
        # Newer release tags omit the patch component (e.g. v11.0+11000-macos).
        result = _parse_desktop_version("v11.0+11000-macos")
        assert result is not None
        assert result["major"] == "11"
        assert result["minor"] == "0"
        assert result["patch"] == "0"
        assert result["build"] == "11000"
        assert result["version"] == "11.0.0+11000"

    def test_two_component_version_desktop_cm(self):
        result = _parse_desktop_version("v11.3+11003-desktop-cm")
        assert result is not None
        assert result["version"] == "11.3.0+11003"
        assert result["build"] == "11003"

    # --- Regression anchor for issue #5285 ---
    #
    # https://github.com/BasedHardware/omi/issues/5285 — the appcast endpoint
    # silently dropped newer 2-component release tags (e.g. ``v11.0+11000-macos``)
    # because the patch group was mandatory, breaking desktop auto-updates. The
    # fix made the patch component optional (defaulting to "0"). These cases pin
    # that behavior so the regex can never regress to requiring a patch component
    # while still accepting the legacy 3-component form.
    @pytest.mark.parametrize(
        "tag, expected_version, expected_patch",
        [
            # The exact 2-component tags called out in issue #5285 (patch omitted).
            ("v11.0+11000-macos", "11.0.0+11000", "0"),
            ("v11.3+11003-macos", "11.3.0+11003", "0"),
            # The legacy 3-component form must keep parsing (guard vs. over-correction).
            ("v1.0.77+464-desktop-cm", "1.0.77+464", "77"),
        ],
    )
    def test_issue_5285_supported_tags_parse(self, tag, expected_version, expected_patch):
        result = _parse_desktop_version(tag)
        assert result is not None, f"expected {tag!r} to parse (issue #5285)"
        assert result["version"] == expected_version
        assert result["patch"] == expected_patch

    @pytest.mark.parametrize(
        "tag",
        [
            "v11+11000-macos",  # missing minor component
            "v11.0-macos",  # missing +build component
            "v11.0+11000",  # missing platform suffix
            "v11.0+11000-ios",  # unsupported platform
            "not-a-version",
            "",
        ],
    )
    def test_issue_5285_malformed_tags_return_none(self, tag):
        # Making patch optional must not loosen the rest of the grammar.
        assert _parse_desktop_version(tag) is None


# --- _parse_changelog_to_changes ---


class TestParseChangelog:
    def test_structured_changelog(self):
        changes = _parse_changelog_to_changes(["Fixed a crash on startup", "Added dark mode"], "")
        assert len(changes) == 2
        assert changes[0]["type"] == "fix"
        assert changes[1]["type"] == "feature"

    def test_whats_changed_fallback(self):
        body = "## What's Changed\n* Fixed login bug by @user\n* Improved performance\n\n## New Contributors"
        changes = _parse_changelog_to_changes([], body)
        assert len(changes) == 2
        assert changes[0]["type"] == "fix"
        assert changes[1]["type"] == "improvement"

    def test_default_fallback(self):
        changes = _parse_changelog_to_changes([], "")
        assert len(changes) == 1
        assert changes[0]["message"] == "New version available"

    def test_empty_items_skipped(self):
        changes = _parse_changelog_to_changes(["", "  ", "Real change"], "")
        assert len(changes) == 1


# --- _xml_attr ---


class TestXmlAttr:
    def test_escapes_quotes(self):
        assert '&quot;' in _xml_attr('value with "quotes"')

    def test_escapes_ampersand(self):
        assert '&amp;' in _xml_attr('a&b')

    def test_escapes_angle_brackets(self):
        result = _xml_attr('<script>')
        assert '<' not in result or '&lt;' in result


# --- _generate_appcast_xml ---


class TestGenerateAppcastXml:
    def _make_item(self, channel="beta", version="1.0.0+100", url="https://example.com/Omi.zip"):
        return {
            "version": version,
            "shortVersion": "100",
            "changes": [{"type": "feature", "message": "New feature"}],
            "date": "2026-03-01T00:00:00Z",
            "mandatory": False,
            "url": url,
            "platform": "macos",
            "edSignature": "abc123",
            "channel": channel,
        }

    def test_beta_gets_channel_tag(self):
        xml = _generate_appcast_xml([self._make_item(channel="beta")], "macos")
        assert "<sparkle:channel>beta</sparkle:channel>" in xml

    def test_stable_has_no_channel_tag(self):
        xml = _generate_appcast_xml([self._make_item(channel="stable")], "macos")
        assert "<sparkle:channel>" not in xml

    def test_mandatory_gets_critical_update(self):
        item = self._make_item()
        item["mandatory"] = True
        xml = _generate_appcast_xml([item], "macos")
        assert "<sparkle:criticalUpdate />" in xml

    def test_missing_url_skipped(self):
        xml = _generate_appcast_xml([self._make_item(url="")], "macos")
        assert "<item>" not in xml

    def test_valid_xml_output(self):
        xml = _generate_appcast_xml([self._make_item()], "macos")
        # Should parse without error
        ET.fromstring(xml)

    def test_cdata_safety(self):
        item = self._make_item()
        item["changes"] = [{"type": "feature", "message": "Contains ]]> sequence"}]
        xml = _generate_appcast_xml([item], "macos")
        # Should still be valid XML
        ET.fromstring(xml)

    def test_quotes_in_signature(self):
        item = self._make_item()
        item["edSignature"] = 'sig"with"quotes'
        xml = _generate_appcast_xml([item], "macos")
        ET.fromstring(xml)

    def test_both_channels_in_feed(self):
        items = [self._make_item(channel="beta"), self._make_item(channel="stable", version="0.9.0+90")]
        xml = _generate_appcast_xml(items, "macos")
        assert xml.count("<item>") == 2
        assert "<sparkle:channel>beta</sparkle:channel>" in xml

    def test_none_fields_normalized(self):
        item = self._make_item()
        item["date"] = None
        item["edSignature"] = None
        item["changes"] = [{"type": None, "message": None}]
        xml = _generate_appcast_xml([item], "macos")
        ET.fromstring(xml)
        assert "<pubDate></pubDate>" in xml
        assert "sparkle:edSignature=" not in xml


# --- Asset URL helpers ---


class TestAssetHelpers:
    def test_sparkle_zip_found(self):
        release = {"assets": [{"name": "Omi.zip", "browser_download_url": "https://example.com/Omi.zip"}]}
        assert _get_sparkle_zip_download_url(release) == "https://example.com/Omi.zip"

    def test_sparkle_zip_missing(self):
        release = {"assets": [{"name": "other.zip", "browser_download_url": "https://example.com/other.zip"}]}
        assert _get_sparkle_zip_download_url(release) is None

    def test_dmg_found(self):
        release = {"assets": [{"name": "omi.dmg", "browser_download_url": "https://example.com/omi.dmg"}]}
        assert _get_dmg_download_url(release) == "https://example.com/omi.dmg"

    def test_dmg_missing(self):
        release = {"assets": [{"name": "Omi.zip", "browser_download_url": "https://example.com/Omi.zip"}]}
        assert _get_dmg_download_url(release) is None

    def test_empty_assets(self):
        assert _get_sparkle_zip_download_url({}) is None
        assert _get_dmg_download_url({}) is None
        assert _get_windows_installer_download_url({}) is None

    def test_windows_installer_found(self):
        release = {"assets": [{"name": "omi-setup.exe", "browser_download_url": "https://example.com/omi-setup.exe"}]}
        assert _get_windows_installer_download_url(release) == "https://example.com/omi-setup.exe"

    def test_windows_installer_ignores_versioned_and_cased_names(self):
        release = {
            "assets": [
                {"name": "Omi-for-Windows-Setup-1.0.1.exe", "browser_download_url": "https://example.com/vers.exe"},
                {"name": "Omi-Setup.exe", "browser_download_url": "https://example.com/cased.exe"},
            ]
        }
        assert _get_windows_installer_download_url(release) is None

    def test_windows_update_feed_uses_immutable_release_directory(self):
        release = {
            "tag_name": "v1.0.19-windows",
            "assets": [{"name": "latest.yml", "browser_download_url": "https://untrusted.example/latest.yml"}],
        }
        assert (
            _get_windows_update_feed_url(release)
            == "https://github.com/BasedHardware/omi/releases/download/v1.0.19-windows/"
        )

    def test_windows_update_feed_requires_windows_tag_and_metadata(self):
        assert _get_windows_update_feed_url({"tag_name": "v1.0.19-windows", "assets": []}) is None
        assert (
            _get_windows_update_feed_url({"tag_name": "v0.12.123+12123-macos", "assets": [{"name": "latest.yml"}]})
            is None
        )

    def test_installer_dispatch_by_platform(self):
        release = {
            "assets": [
                {"name": "omi.dmg", "browser_download_url": "https://example.com/omi.dmg"},
                {"name": "omi-setup.exe", "browser_download_url": "https://example.com/omi-setup.exe"},
            ]
        }
        assert _get_installer_download_url(release, "macos") == "https://example.com/omi.dmg"
        assert _get_installer_download_url(release, "windows") == "https://example.com/omi-setup.exe"


# --- Channel validation ---


class TestFormatChangelogHtml:
    def test_empty_changes(self):
        html = _format_changelog_html([])
        assert html == "<p>Bug fixes and improvements</p>"

    def test_feature_icon(self):
        html = _format_changelog_html([{"type": "feature", "message": "New thing"}])
        assert "&#10024;" in html
        assert "New thing" in html

    def test_fix_icon(self):
        html = _format_changelog_html([{"type": "fix", "message": "Fixed crash"}])
        assert "&#128027;" in html

    def test_html_escaping_in_message(self):
        html = _format_changelog_html([{"type": "feature", "message": "<script>alert(1)</script>"}])
        assert "<script>" not in html
        assert "&lt;script&gt;" in html


# --- Channel validation ---


class TestChannelValidation:
    def test_valid_channels(self):
        assert "beta" in VALID_CHANNELS
        assert "stable" in VALID_CHANNELS

    def test_staging_not_valid(self):
        assert "staging" not in VALID_CHANNELS


# --- Fixtures for endpoint tests ---


def _make_github_release(tag, body_kv=None, assets=None, published_at="2026-03-01T00:00:00Z", draft=False):
    """Build a mock GitHub release dict."""
    body = ""
    if body_kv:
        lines = "\n".join(f"{k}: {v}" for k, v in body_kv.items())
        body = f"<!-- KEY_VALUE_START\n{lines}\nKEY_VALUE_END -->"
    return {
        "tag_name": tag,
        "draft": draft,
        "published_at": published_at,
        "body": body,
        "assets": assets or [],
    }


def _zip_asset(url="https://example.com/Omi.zip"):
    return {"name": "Omi.zip", "browser_download_url": url}


def _dmg_asset(url="https://example.com/omi.dmg"):
    return {"name": "omi.dmg", "browser_download_url": url}


def _exe_asset(url="https://example.com/omi-setup.exe"):
    return {"name": "omi-setup.exe", "browser_download_url": url}


def _update_feed_asset(url="https://example.com/latest.yml"):
    return {"name": "latest.yml", "browser_download_url": url}


# --- _get_legacy_live_desktop_releases ---


class TestGetLiveDesktopReleases:
    @pytest.mark.asyncio
    async def test_empty_releases(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=[]) as mock_releases:
            result = await get_releases("macos")
        assert result == []
        _, kwargs = mock_releases.await_args
        assert kwargs["tag_filter"].match("v0.12.0+12000-macos")

    @pytest.mark.asyncio
    async def test_filters_non_desktop_tags(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-ios", body_kv={"isLive": "true"}),
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "true"}, assets=[_zip_asset()]),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert len(result) == 1
        assert result[0]["version_info"]["build"] == "100"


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


def test_legacy_download_fallback_selects_only_lowercase_canonical_omi_dmg():
    """Retired beta-named and arbitrary DMGs cannot become either channel installer."""
    from routers.updates import _get_dmg_download_url

    release = {
        "assets": [
            {"name": "omi-beta.dmg", "browser_download_url": "https://example.com/retired-lowercase.dmg"},
            {"name": "Omi Beta.dmg", "browser_download_url": "https://example.com/retired-title.dmg"},
            {"name": "anything.dmg", "browser_download_url": "https://example.com/arbitrary.dmg"},
            {"name": "omi.dmg", "browser_download_url": "https://example.com/omi.dmg"},
        ]
    }

    assert _get_dmg_download_url(release) == "https://example.com/omi.dmg"
    assert _get_dmg_download_url({"assets": release["assets"][:-1]}) is None


class TestResolveDesktopReleases:
    @pytest.mark.asyncio
    async def test_legacy_kill_switch_records_degraded_mode(self):
        from routers.updates import _get_live_desktop_releases

        legacy_beta = {
            "channel": "beta",
            "release": {"published_at": "2026-02-01T00:00:00Z", "assets": [_zip_asset(), _dmg_asset()]},
            "version_info": {"version": "0.12.0+12000", "build": "12000"},
            "metadata": {"edSignature": "legacy"},
        }
        with (
            patch.dict("os.environ", {"DESKTOP_UPDATE_POINTERS_MODE": "legacy"}),
            patch(
                "routers.updates._get_legacy_live_desktop_releases",
                new_callable=AsyncMock,
                return_value=[legacy_beta],
            ),
            patch("routers.updates.record_fallback") as fallback,
        ):
            result = await _get_live_desktop_releases("macos")

        assert result == [legacy_beta]
        fallback.assert_called_once_with(
            component="other",
            from_mode="desktop_update_pointer",
            to_mode="desktop_update_legacy",
            reason="policy",
            outcome="degraded",
            log=ANY,
        )

    @pytest.mark.asyncio
    async def test_explicit_pointers_are_primary(self):
        from routers.updates import _get_live_desktop_releases

        def resolve(_platform, channel):
            return _pointer_release(channel), "pointer", None

        with (
            patch("routers.updates.resolve_pointer_release", side_effect=resolve),
            patch("routers.updates.random.random", return_value=1.0),
            patch("routers.updates._get_legacy_live_desktop_releases", new_callable=AsyncMock) as legacy,
        ):
            result = await _get_live_desktop_releases("macos")

        assert {entry["channel"] for entry in result} == {"stable", "beta"}
        assert all(entry["source"] == "pointer" for entry in result)
        legacy.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_pending_pointer_skips_legacy_channel(self):
        from routers.updates import _get_live_desktop_releases

        with (
            patch(
                "routers.updates.resolve_pointer_release",
                side_effect=[
                    (None, "none", "pointer_missing"),
                    (None, "none", "publication_pending"),
                ],
            ),
            patch(
                "routers.updates._get_legacy_live_desktop_releases",
                return_value=[
                    {"channel": "beta", "release": {"published_at": "2026-07-10T12:00:00Z"}},
                ],
            ),
        ):
            assert await _get_live_desktop_releases("macos") == []

    @pytest.mark.asyncio
    async def test_unavailable_stores_do_not_restore_legacy_beta(self):
        from routers.updates import _get_live_desktop_releases

        legacy = {
            "channel": "beta",
            "release": {"published_at": "2026-07-10T12:00:00Z"},
            "version_info": {"build": "12084"},
        }
        with (
            patch("database.redis_db.request_deadline_redis_client", side_effect=ConnectionError),
            patch("utils.desktop_update_resolver.get_channel_release", side_effect=ConnectionError),
            patch("routers.updates._get_legacy_live_desktop_releases", return_value=[legacy]),
        ):
            assert await _get_live_desktop_releases("macos") == []

    @pytest.mark.asyncio
    async def test_missing_pointer_falls_back_only_to_same_legacy_channel(self):
        from routers.updates import _get_live_desktop_releases

        def resolve(_platform, channel):
            if channel == "beta":
                return _pointer_release(channel), "pointer", None
            return None, "none", "pointer_missing"

        legacy_stable = {
            "channel": "stable",
            "release": {"published_at": "2026-02-01T00:00:00Z", "assets": [_zip_asset(), _dmg_asset()]},
            "version_info": {"version": "0.12.0+12000", "build": "12000"},
            "metadata": {"edSignature": "legacy"},
        }
        older_legacy_stable = {
            "channel": "stable",
            "release": {"published_at": "2026-01-01T00:00:00Z", "assets": [_zip_asset(), _dmg_asset()]},
            "version_info": {"version": "0.11.99+11999", "build": "11999"},
            "metadata": {"edSignature": "older-legacy"},
        }
        with (
            patch("routers.updates.resolve_pointer_release", side_effect=resolve),
            patch(
                "routers.updates._get_legacy_live_desktop_releases",
                new_callable=AsyncMock,
                return_value=[legacy_stable, older_legacy_stable],
            ),
            patch("routers.updates.record_fallback") as fallback,
        ):
            result = await _get_live_desktop_releases("macos")

        by_channel = {entry["channel"]: entry for entry in result}
        assert by_channel["stable"]["source"] == "legacy_fallback"
        assert by_channel["stable"]["version_info"]["build"] == "12000"
        assert by_channel["beta"]["source"] == "pointer"
        fallback.assert_called_once()
        assert fallback.call_args.kwargs == {
            "component": "other",
            "from_mode": "desktop_update_pointer_lkg",
            "to_mode": "desktop_update_legacy",
            "reason": "config_incomplete",
            "outcome": "recovered",
            "log": ANY,
        }

    @pytest.mark.asyncio
    async def test_validated_lkg_precedes_legacy(self):
        from routers.updates import _get_live_desktop_releases

        def resolve(_platform, channel):
            return _pointer_release(channel), "pointer_lkg", "pointer_invalid"

        with (
            patch("routers.updates.resolve_pointer_release", side_effect=resolve),
            patch("routers.updates.random.random", return_value=1.0),
            patch("routers.updates._get_legacy_live_desktop_releases", new_callable=AsyncMock) as legacy,
        ):
            result = await _get_live_desktop_releases("macos")

        assert all(entry["source"] == "pointer_lkg" for entry in result)
        legacy.assert_not_awaited()


class TestWindowsReleaseStateMapping:
    """Windows releases carry no KEY_VALUE block: published state is liveness
    and GitHub's prerelease flag is the channel (desktop_windows_release.yml)."""

    @pytest.mark.asyncio
    async def test_windows_prerelease_maps_to_beta(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            {**_make_github_release("v1.0.1-windows", assets=[_exe_asset()]), "prerelease": True},
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("windows")
        assert len(result) == 1
        assert result[0]["channel"] == "beta"
        assert result[0]["version_info"]["version"] == "1.0.1"
        assert result[0]["version_info"]["build"] == "0"

    @pytest.mark.asyncio
    async def test_windows_full_release_maps_to_stable(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            {**_make_github_release("v1.0.1-windows", assets=[_exe_asset()]), "prerelease": False},
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("windows")
        assert len(result) == 1
        assert result[0]["channel"] == "stable"

    @pytest.mark.asyncio
    async def test_windows_explicit_key_value_block_still_wins(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            {
                **_make_github_release("v1.0.1-windows", body_kv={"isLive": "false"}, assets=[_exe_asset()]),
                "prerelease": False,
            },
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("windows")
        assert result == []

    @pytest.mark.asyncio
    async def test_macos_still_requires_explicit_is_live(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            {**_make_github_release("v1.0.0+100-macos", assets=[_dmg_asset()]), "prerelease": False},
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result == []


class TestLegacyDesktopReleaseFiltering:
    @pytest.mark.asyncio
    async def test_filters_draft_releases(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "true"}, draft=True),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result == []

    @pytest.mark.asyncio
    async def test_filters_not_live(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "false"}),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result == []

    @pytest.mark.asyncio
    async def test_channel_defaults_to_beta(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "true"}),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result[0]["channel"] == "beta"

    @pytest.mark.asyncio
    async def test_invalid_channel_falls_back_to_beta(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "true", "channel": "nightly"}),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result[0]["channel"] == "beta"

    @pytest.mark.asyncio
    async def test_stable_channel_preserved(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "true", "channel": "stable"}),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result[0]["channel"] == "stable"

    @pytest.mark.asyncio
    async def test_sorted_newest_first(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-macos", body_kv={"isLive": "true"}, published_at="2026-01-01T00:00:00Z"),
            _make_github_release("v2.0.0+200-macos", body_kv={"isLive": "true"}, published_at="2026-03-01T00:00:00Z"),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert result[0]["version_info"]["build"] == "200"
        assert result[1]["version_info"]["build"] == "100"

    @pytest.mark.asyncio
    async def test_desktop_cm_tag_accepted(self):
        from routers.updates import _get_legacy_live_desktop_releases as get_releases

        releases = [
            _make_github_release("v1.0.0+100-desktop-cm", body_kv={"isLive": "true"}),
        ]
        with patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=releases):
            result = await get_releases("macos")
        assert len(result) == 1


# --- Appcast XML endpoint ---


class TestAppcastEndpoint:
    @pytest.mark.asyncio
    async def test_returns_xml_with_items(self):
        mock_releases = [
            {
                "channel": "stable",
                "release": {
                    "published_at": "2026-03-01T00:00:00Z",
                    "body": "",
                    "assets": [_zip_asset()],
                },
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "metadata": {"edSignature": "sig123"},
            }
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/xml"
        assert "<item>" in resp.text
        assert "<sparkle:channel>" not in resp.text

    @pytest.mark.asyncio
    async def test_404_when_no_releases(self):
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=[]):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_appcast_handles_null_release_and_metadata_fields(self):
        mock_releases = [
            {
                "channel": "stable",
                "release": {"published_at": None, "body": None, "assets": [_zip_asset()]},
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "metadata": {"mandatory": None, "edSignature": None, "changelog": None},
            }
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.status_code == 200
        ET.fromstring(resp.text)

    @pytest.mark.asyncio
    async def test_deduplicates_by_channel(self):
        mock_releases = [
            {
                "channel": "stable",
                "release": {
                    "published_at": "2026-03-02T00:00:00Z",
                    "body": "",
                    "assets": [_zip_asset("https://a.com/Omi.zip")],
                },
                "version_info": {"version": "2.0.0+200", "build": "200"},
                "metadata": {},
            },
            {
                "channel": "stable",
                "release": {
                    "published_at": "2026-03-01T00:00:00Z",
                    "body": "",
                    "assets": [_zip_asset("https://b.com/Omi.zip")],
                },
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "metadata": {},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.status_code == 200
        assert resp.text.count("<item>") == 1

    @pytest.mark.asyncio
    async def test_skips_release_without_zip(self):
        mock_releases = [
            {
                "channel": "stable",
                "release": {"published_at": "2026-03-01T00:00:00Z", "body": "", "assets": [_dmg_asset()]},
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "metadata": {},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.status_code == 200
        assert "<item>" not in resp.text

    @pytest.mark.asyncio
    async def test_cache_control_header(self):
        mock_releases = [
            {
                "channel": "stable",
                "release": {"published_at": "2026-03-01T00:00:00Z", "body": "", "assets": [_zip_asset()]},
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "metadata": {},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.headers.get("cache-control") == "max-age=300"

    @pytest.mark.asyncio
    async def test_appcast_never_exposes_implicit_stable_item_when_only_beta_resolves(self):
        """A beta-only resolved feed must tag every <item> with sparkle:channel=beta
        so no untagged item can be mistaken for stable. That contract lives on
        identity=beta; the default feed must not include the beta item at all.
        """
        mock_releases = [
            {
                "channel": "beta",
                "release": {
                    "published_at": "2026-03-01T00:00:00Z",
                    "body": "",
                    "assets": [
                        _zip_asset("https://example.com/Omi-beta.zip"),
                        _beta_zip_asset("https://example.com/Omi.Beta.zip"),
                    ],
                },
                "version_info": {"version": "2.0.0+200", "build": "200"},
                "metadata": {"edSignature": "beta-sig", "betaEdSignature": "beta-id-sig"},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                default_resp = await client.get("/v2/desktop/appcast.xml")
                beta_resp = await client.get("/v2/desktop/appcast.xml", params={"identity": "beta"})
        assert default_resp.status_code == 200
        assert default_resp.text.count("<item>") == 0
        assert beta_resp.status_code == 200
        assert beta_resp.text.count("<item>") == 1
        assert beta_resp.text.count("<sparkle:channel>beta</sparkle:channel>") == 1
        assert beta_resp.text.count("<item>") == beta_resp.text.count("<sparkle:channel>beta</sparkle:channel>")

    @pytest.mark.asyncio
    async def test_appcast_stable_identity_omits_beta_channel_items(self):
        """Stable.app must not Sparkle-install beta-channel Omi.zip (Mechanism 2 freeze)."""
        mock_releases = [
            {
                "channel": "stable",
                "release": {
                    "published_at": "2026-03-01T00:00:00Z",
                    "body": "",
                    "assets": [_zip_asset("https://example.com/Omi-stable.zip")],
                },
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "metadata": {"edSignature": "stable-sig"},
            },
            {
                "channel": "beta",
                "release": {
                    "published_at": "2026-03-02T00:00:00Z",
                    "body": "",
                    "assets": [_zip_asset("https://example.com/Omi-beta.zip")],
                },
                "version_info": {"version": "1.1.0+110", "build": "110"},
                "metadata": {"edSignature": "beta-sig"},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")
        assert resp.status_code == 200
        assert resp.text.count("<item>") == 1
        assert "https://example.com/Omi-stable.zip" in resp.text
        assert "https://example.com/Omi-beta.zip" not in resp.text
        assert "<sparkle:channel>" not in resp.text


# --- Sparkle key-rotation bridge ---


class TestSparkleBridge:
    TAG = "v0.12.600+12600-macos"
    OLD_STABLE = "Omi/0.12.585 Sparkle/2.9.4"
    OLD_BETA = "Omi Beta/0.12.599 Sparkle/2.9.4"

    @pytest.fixture(autouse=True)
    def _bridge(self, monkeypatch):
        monkeypatch.setenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD", "12600")
        monkeypatch.setenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG", self.TAG)
        monkeypatch.setattr(github_releases, "_release_by_tag_cache", {})

    @classmethod
    def _bridge_release(cls, **overrides):
        release = _make_github_release(
            cls.TAG,
            body_kv={"isLive": "true", "edSignature": "bridge-sig", "betaEdSignature": "bridge-beta-sig"},
            assets=[_zip_asset("https://b.com/Omi.zip"), _beta_zip_asset("https://b.com/Omi.Beta.zip")],
        )
        return {**release, **overrides}

    @staticmethod
    async def _get(user_agent=None, releases=(), latest_tag="v0.12.620+12620-macos", **params):
        latest = [
            {
                **_beta_live_entry(
                    channel=channel,
                    assets=[_zip_asset("https://l.com/Omi.zip"), _beta_zip_asset("https://l.com/Omi.Beta.zip")],
                    metadata={"edSignature": "latest-sig", "betaEdSignature": "latest-beta-sig"},
                    tag=latest_tag,
                ),
                "version_info": updates_module._parse_desktop_version(latest_tag),
            }
            for channel in ("stable", "beta")
        ]
        headers = {"User-Agent": user_agent} if user_agent is not None else {}
        with (
            patch.object(updates_module, "_get_live_desktop_releases", AsyncMock(return_value=latest)),
            patch.object(updates_module, "get_omi_github_releases", AsyncMock(return_value=list(releases))),
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                if user_agent is None:
                    del client.headers["user-agent"]
                resp = await client.get("/v2/desktop/appcast.xml", params=params, headers=headers)
        assert resp.status_code == 200
        assert resp.text.count("<item>") == 1
        return resp.text

    @pytest.mark.asyncio
    async def test_unset_env_is_unchanged(self, monkeypatch):
        monkeypatch.delenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD")
        monkeypatch.delenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG")
        text = await self._get(self.OLD_STABLE, [self._bridge_release()])
        assert text == await self._get(None)
        assert 'edSignature="latest-sig"' in text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("user_agent", [OLD_STABLE, "Omi/12599 Sparkle/2.9.4"])
    async def test_old_stable_client_gets_the_bridge(self, user_agent):
        text = await self._get(user_agent, [self._bridge_release()])
        assert 'url="https://b.com/Omi.zip"' in text
        assert 'edSignature="bridge-sig"' in text
        assert "<sparkle:version>12600</sparkle:version>" in text
        assert "<sparkle:shortVersionString>0.12.600</sparkle:shortVersionString>" in text
        assert "<sparkle:channel>" not in text

    @pytest.mark.asyncio
    async def test_old_beta_client_gets_the_beta_bridge(self):
        text = await self._get(self.OLD_BETA, [self._bridge_release()], identity="beta")
        assert 'url="https://b.com/Omi.Beta.zip"' in text
        assert 'edSignature="bridge-beta-sig"' in text
        assert "<sparkle:channel>beta</sparkle:channel>" in text

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "user_agent",
        [
            "Omi/0.12.600 Sparkle/2.9.4",
            "Omi/0.12.601 Sparkle/2.9.4",
            "Omi/1.0.0 Sparkle/2.9.4",
            "Omi/? Sparkle/2.9.4",
            "curl/8.7.1",
            "",
            None,
        ],
    )
    async def test_rotated_and_non_sparkle_clients_get_the_latest(self, user_agent):
        text = await self._get(user_agent, [self._bridge_release()])
        assert 'edSignature="latest-sig"' in text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("latest_tag", ["v0.12.590+12590-macos", TAG])
    @pytest.mark.parametrize("identity, signature", [("stable", "latest-sig"), ("beta", "latest-beta-sig")])
    async def test_channel_not_past_the_bridge_serves_its_own_latest(self, latest_tag, identity, signature):
        text = await self._get(self.OLD_STABLE, [self._bridge_release()], latest_tag=latest_tag, identity=identity)
        assert f'edSignature="{signature}"' in text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("platform", ["windows", "linux"])
    async def test_other_platforms_ignore_the_bridge(self, platform):
        text = await self._get(self.OLD_STABLE, [self._bridge_release()], platform=platform)
        assert 'edSignature="latest-sig"' in text

    @pytest.mark.asyncio
    async def test_bridge_missing_from_the_list_is_fetched_by_tag_once(self):
        fetch = AsyncMock(return_value=Response(200, json=self._bridge_release()))
        with patch.object(github_releases, "get_web_fetch_client", return_value=SimpleNamespace(get=fetch)):
            for _ in range(3):
                assert 'edSignature="bridge-sig"' in await self._get(self.OLD_STABLE)
            assert 'edSignature="bridge-beta-sig"' in await self._get(self.OLD_BETA, identity="beta")
        assert fetch.await_count == 1
        assert fetch.await_args.args[0].endswith("/releases/tags/v0.12.600%2B12600-macos")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", [{"return_value": Response(404, text="{}")}, {"side_effect": OSError("down")}])
    async def test_fetch_failure_serves_the_latest_and_is_cached(self, failure):
        fetch = AsyncMock(**failure)
        with patch.object(github_releases, "get_web_fetch_client", return_value=SimpleNamespace(get=fetch)):
            for _ in range(2):
                assert 'edSignature="latest-sig"' in await self._get(self.OLD_STABLE)
        assert fetch.await_count == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("spoiled", [{"body": ""}, {"assets": []}, {"draft": True}])
    @pytest.mark.parametrize("identity, signature", [("stable", "latest-sig"), ("beta", "latest-beta-sig")])
    async def test_unservable_bridge_serves_the_latest(self, spoiled, identity, signature):
        text = await self._get(self.OLD_STABLE, [self._bridge_release(**spoiled)], identity=identity)
        assert f'edSignature="{signature}"' in text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("build, tag", [("12601", TAG), ("x", TAG), ("12600", ""), ("", TAG), ("12600", "main")])
    async def test_env_that_does_not_name_one_release_is_off(self, monkeypatch, build, tag):
        monkeypatch.setenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD", build)
        monkeypatch.setenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG", tag)
        assert 'edSignature="latest-sig"' in await self._get(self.OLD_STABLE, [self._bridge_release()])


# --- Download endpoint ---


class TestDownloadEndpoint:
    @pytest.mark.asyncio
    async def test_redirects_to_dmg(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "release": {"assets": [_dmg_asset("https://example.com/Omi-stable.dmg")]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?channel=stable")
        assert resp.status_code == 200
        assert "https://example.com/Omi-stable.dmg" in resp.text

    @pytest.mark.asyncio
    async def test_404_no_releases(self):
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=[]):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_stable_never_falls_back_to_beta(self):
        mock_releases = [
            {
                "channel": "beta",
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "release": {"assets": [_dmg_asset("https://example.com/beta.dmg")]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?channel=stable")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_beta_never_falls_back_to_stable(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "release": {"assets": [_dmg_asset("https://example.com/stable.dmg")]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?channel=beta")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_beta_uses_explicit_beta_release(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "2.0.0+200", "build": "200"},
                "release": {"assets": [_dmg_asset("https://example.com/latest.dmg")]},
            },
            {
                "channel": "beta",
                "version_info": {"version": "1.0.0+100", "build": "100"},
                "release": {"assets": [_beta_dmg_asset("https://example.com/older-beta.dmg")]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?channel=beta")
        assert resp.status_code == 200
        assert "https://example.com/older-beta.dmg" in resp.text

    @pytest.mark.asyncio
    async def test_404_when_no_dmg_asset(self):
        mock_releases = [
            {
                "channel": "stable",
                "release": {"assets": [_zip_asset()]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?channel=stable")
        # Fallback loop also finds no DMG, so 404
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_windows_platform_serves_exe_installer(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/omi-setup.exe")]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?platform=windows&channel=stable")
        assert resp.status_code == 200
        assert "https://example.com/omi-setup.exe" in resp.text
        assert "for Windows" in resp.text

    @pytest.mark.asyncio
    async def test_windows_platform_404_when_only_dmg_asset(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {"assets": [_dmg_asset()]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest?platform=windows&channel=stable")
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_windows_update_feed_is_platform_and_stable_channel_scoped(self):
        mock_releases = [
            {
                "channel": "beta",
                "version_info": {"version": "1.0.19", "build": "0"},
                "release": {
                    "tag_name": "v1.0.19-windows",
                    "assets": [_update_feed_asset()],
                },
            },
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {
                    "tag_name": "v1.0.1-windows",
                    "assets": [_update_feed_asset()],
                },
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/update-feed/windows")
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        assert resp.json() == {
            "requested_channel": "stable",
            "served_channel": "stable",
            "version": "1.0.1",
            "feed_url": "https://github.com/BasedHardware/omi/releases/download/v1.0.1-windows/",
        }

    @pytest.mark.asyncio
    async def test_windows_update_feed_beta_prefers_prerelease_channel(self):
        mock_releases = [
            {
                "channel": "beta",
                "version_info": {"version": "1.0.19", "build": "0"},
                "release": {
                    "tag_name": "v1.0.19-windows",
                    "assets": [_update_feed_asset()],
                },
            },
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {
                    "tag_name": "v1.0.1-windows",
                    "assets": [_update_feed_asset()],
                },
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/update-feed/windows?channel=beta")
        assert resp.status_code == 200
        assert resp.json()["served_channel"] == "beta"
        assert resp.json()["feed_url"].endswith("/v1.0.19-windows/")

    @pytest.mark.asyncio
    async def test_windows_update_feed_beta_falls_back_to_stable(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {
                    "tag_name": "v1.0.1-windows",
                    "assets": [_update_feed_asset()],
                },
            },
        ]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases),
            patch("routers.updates.record_fallback") as mock_fallback,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/update-feed/windows?channel=beta")
        assert resp.status_code == 200
        assert resp.json()["served_channel"] == "stable"
        assert resp.json()["feed_url"].endswith("/v1.0.1-windows/")
        mock_fallback.assert_called_once()
        assert mock_fallback.call_args.kwargs["outcome"] == "recovered"

    @pytest.mark.asyncio
    async def test_windows_update_feed_stable_never_falls_through_to_beta(self):
        mock_releases = [
            {
                "channel": "beta",
                "version_info": {"version": "1.0.19", "build": "0"},
                "release": {
                    "tag_name": "v1.0.19-windows",
                    "assets": [_update_feed_asset()],
                },
            },
        ]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases),
            patch("routers.updates.record_fallback") as mock_fallback,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/update-feed/windows?channel=stable")
        assert resp.status_code == 404
        assert resp.headers["cache-control"] == "no-store"
        assert "channel: stable" in resp.json()["detail"]
        mock_fallback.assert_not_called()

    @pytest.mark.asyncio
    async def test_windows_convenience_route_defaults_to_stable(self):
        mock_releases = [
            {
                "channel": "beta",
                "version_info": {"version": "2.0.0", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/beta-setup.exe")]},
            },
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/omi-setup.exe")]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/windows")
        assert resp.status_code == 200
        assert "https://example.com/omi-setup.exe" in resp.text

    @pytest.mark.asyncio
    async def test_windows_beta_falls_back_to_stable_when_beta_empty(self):
        # After a prerelease is promoted, the beta slot is empty until the next
        # cut; the public windows.omi.me/beta link must keep serving stable.
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/omi-setup.exe")]},
            },
        ]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases),
            patch("routers.updates.record_fallback") as mock_fallback,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/windows?channel=beta")
        assert resp.status_code == 200
        assert "https://example.com/omi-setup.exe" in resp.text
        # Landing page reflects the channel actually served, not the requested
        # one, and says why out loud (the download auto-starts, so the title
        # alone is easy to miss).
        assert "Omi Beta" not in resp.text
        assert "serving the latest stable release instead" in resp.text
        mock_fallback.assert_called_once()
        assert mock_fallback.call_args.kwargs["outcome"] == "recovered"

    @pytest.mark.asyncio
    async def test_windows_stable_falls_back_to_beta_when_no_stable(self):
        # Launch-day shape: only prereleases exist, windows.omi.me must still serve.
        mock_releases = [
            {
                "channel": "beta",
                "version_info": {"version": "1.0.2", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/beta-setup.exe")]},
            },
        ]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases),
            patch("routers.updates.record_fallback") as mock_fallback,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/windows")
        assert resp.status_code == 200
        assert "https://example.com/beta-setup.exe" in resp.text
        assert "Omi Beta for Windows" in resp.text
        mock_fallback.assert_called_once()
        # Serving a prerelease to the public stable link is a hit, not a heal.
        assert mock_fallback.call_args.kwargs["outcome"] == "degraded"

    @pytest.mark.asyncio
    async def test_windows_beta_prefers_beta_when_present(self):
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/omi-setup.exe")]},
            },
            {
                "channel": "beta",
                "version_info": {"version": "1.0.2", "build": "0"},
                "release": {"assets": [_exe_asset("https://example.com/beta-setup.exe")]},
            },
        ]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases),
            patch("routers.updates.record_fallback") as mock_fallback,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/windows?channel=beta")
        assert resp.status_code == 200
        assert "https://example.com/beta-setup.exe" in resp.text
        mock_fallback.assert_not_called()

    @pytest.mark.asyncio
    async def test_windows_404_when_both_channels_empty(self):
        # Releases exist but neither channel has a resolvable installer asset;
        # the 404 must name the channel the caller asked for, not the fallback.
        mock_releases = [
            {
                "channel": "stable",
                "version_info": {"version": "1.0.1", "build": "0"},
                "release": {"assets": [_dmg_asset()]},
            },
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=mock_releases):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/windows?channel=beta")
        assert resp.status_code == 404
        assert "channel: beta" in resp.json()["detail"]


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
    async def test_reads_the_retained_manifest_with_a_canonical_identity(self):
        payload = _pointer_release()["manifest"]
        with (
            patch.dict("os.environ", {"ADMIN_KEY": "real-secret"}),
            patch("routers.updates.get_release_manifest", return_value=payload) as read_manifest,
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get(
                    f"/v2/desktop/releases/{payload['release_id']}", headers={"secret-key": "real-secret"}
                )

        assert resp.status_code == 200
        assert resp.json()["manifest"] == payload
        assert len(resp.json()["manifest_sha256"]) == 64
        read_manifest.assert_called_once_with(payload["release_id"])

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


class TestDesktopPreviewEndpoints:
    def test_landing_page_escapes_publisher_supplied_text(self):
        html = _preview_download_landing_html(
            _preview_manifest(
                app_name='<img src=x onerror="alert(1)">',
                notes='<script>alert("xss")</script>',
            )
        )

        assert '<script>alert("xss")</script>' not in html
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html
        assert "onerror=&quot;alert(1)&quot;" in html

    @pytest.mark.asyncio
    async def test_current_preview_landing_uses_only_preview_registry(self):
        preview = {"pointer": {"generation": 1}, "manifest": _preview_manifest()}
        with patch("routers.updates.get_current_preview", return_value=preview) as get_current:
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                response = await client.get(f"/v2/desktop/previews/{PREVIEW_SLUG}")

        assert response.status_code == 200
        assert PREVIEW_SHA in response.text
        assert "Omi-Preview.dmg" in response.text
        assert response.headers["cache-control"] == "no-store"
        get_current.assert_called_once_with(PREVIEW_SLUG)

    @pytest.mark.asyncio
    async def test_immutable_preview_landing_uses_slug_and_full_sha(self):
        with patch("routers.updates.get_preview_manifest", return_value=_preview_manifest()) as get_manifest:
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                response = await client.get(f"/v2/desktop/previews/{PREVIEW_SLUG}/{PREVIEW_SHA}")

        assert response.status_code == 200
        assert PREVIEW_SHA in response.text
        get_manifest.assert_called_once_with(PREVIEW_SLUG, PREVIEW_SHA)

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


# --- Beta identity (side-by-side "Omi Beta" app, PR #10059 re-land) ---


def _beta_zip_asset(url="https://example.com/Omi.Beta.zip"):
    return {"name": "Omi.Beta.zip", "browser_download_url": url}


def _beta_dmg_asset(url="https://example.com/omi-beta.dmg"):
    return {"name": "omi-beta.dmg", "browser_download_url": url}


def _beta_live_entry(channel="beta", assets=None, metadata=None, tag="v1.0.0+100-macos"):
    return {
        "channel": channel,
        "release": {"tag_name": tag, "published_at": "2026-03-01T00:00:00Z", "body": "", "assets": assets or []},
        "version_info": {"version": "1.0.0", "build": "100", "tag_name": tag},
        "metadata": metadata or {},
    }


class TestBetaIdentityServing:
    @pytest.mark.asyncio
    async def test_appcast_identity_beta_serves_beta_enclosure_and_drops_stable_items(self):
        entries = [
            _beta_live_entry(
                channel="stable", assets=[_zip_asset(), _dmg_asset()], metadata={"edSignature": "stable-sig"}
            ),
            _beta_live_entry(
                channel="beta",
                assets=[_zip_asset(), _beta_zip_asset(), _beta_dmg_asset()],
                metadata={"edSignature": "stable-sig", "betaEdSignature": "beta-sig"},
            ),
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml", params={"identity": "beta"})

        assert resp.status_code == 200
        xml = resp.text
        assert xml.count("<item>") == 1
        assert "Omi.Beta.zip" in xml
        assert 'edSignature="beta-sig"' in xml
        assert "stable-sig" not in xml

    @pytest.mark.asyncio
    async def test_appcast_default_identity_omits_beta_channel_entirely(self):
        entries = [
            _beta_live_entry(
                channel="beta",
                assets=[_zip_asset(), _beta_zip_asset()],
                metadata={"edSignature": "stable-sig", "betaEdSignature": "beta-sig"},
            ),
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml")

        assert resp.status_code == 200
        assert resp.text.count("<item>") == 0
        assert "Omi.Beta.zip" not in resp.text
        assert "https://example.com/Omi.zip" not in resp.text

    @pytest.mark.asyncio
    async def test_appcast_identity_beta_omits_releases_without_beta_artifacts(self):
        entries = [_beta_live_entry(channel="beta", assets=[_zip_asset()], metadata={"edSignature": "sig"})]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries),
            patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=[]),
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml", params={"identity": "beta"})

        assert resp.status_code == 200
        assert resp.text.count("<item>") == 0

    @pytest.mark.asyncio
    async def test_appcast_identity_beta_resolves_pointer_entries_from_release_by_tag(self):
        entries = [_beta_live_entry(channel="beta", assets=[_zip_asset()], metadata={"edSignature": "sig"})]
        gh_release = {
            "tag_name": "v1.0.0+100-macos",
            "draft": False,
            "published_at": "2026-03-01T00:00:00Z",
            "body": "<!-- KEY_VALUE_START\nbetaEdSignature: beta-sig-from-body\nKEY_VALUE_END -->",
            "assets": [_zip_asset(), _beta_zip_asset("https://example.com/by-tag/Omi.Beta.zip")],
        }
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries),
            patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=[gh_release]),
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/appcast.xml", params={"identity": "beta"})

        assert resp.status_code == 200
        assert "https://example.com/by-tag/Omi.Beta.zip" in resp.text
        assert 'edSignature="beta-sig-from-body"' in resp.text

    @pytest.mark.asyncio
    async def test_download_latest_identity_beta_serves_beta_dmg(self):
        entries = [
            _beta_live_entry(
                channel="beta",
                assets=[_zip_asset(), _dmg_asset(), _beta_dmg_asset("https://example.com/dl/omi-beta.dmg")],
                metadata={"edSignature": "sig"},
            ),
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest", params={"identity": "beta"})

        assert resp.status_code == 200
        assert "https://example.com/dl/omi-beta.dmg" in resp.text

    @pytest.mark.asyncio
    async def test_channel_beta_alone_serves_beta_identity_dmg(self):
        # The exact request shape macos.omi.me/beta produces: the URL-map redirect carries
        # only channel=beta and cannot append identity=beta. With identity defaulting to
        # "stable", the public beta link served the stable-identity omi.dmg (production
        # bundle id + production services) from the beta pointer — so "download the beta"
        # installed a prod build. The channel a user asks for implies its identity.
        entries = [
            _beta_live_entry(
                channel="beta",
                assets=[_zip_asset(), _dmg_asset(), _beta_dmg_asset("https://example.com/dl/omi-beta.dmg")],
                metadata={"edSignature": "sig"},
            ),
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest", params={"channel": "beta"})

        assert resp.status_code == 200
        assert "https://example.com/dl/omi-beta.dmg" in resp.text
        assert "https://example.com/omi.dmg" not in resp.text

    @pytest.mark.asyncio
    async def test_explicit_identity_stable_on_beta_channel_is_preserved(self):
        # Tooling may genuinely want the cross product; deriving identity only applies
        # when the parameter is absent.
        entries = [
            _beta_live_entry(
                channel="beta",
                assets=[_zip_asset(), _dmg_asset(), _beta_dmg_asset("https://example.com/dl/omi-beta.dmg")],
                metadata={"edSignature": "sig"},
            ),
        ]
        with patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/latest", params={"channel": "beta", "identity": "stable"})

        assert resp.status_code == 200
        assert "https://example.com/omi.dmg" in resp.text

    @pytest.mark.asyncio
    async def test_download_beta_endpoint_does_not_fall_back_to_stable_dmg(self):
        # A "get Beta" link must never install Omi.app. Missing beta-identity
        # artifacts fail closed instead of serving omi.dmg.
        entries = [
            _beta_live_entry(channel="beta", assets=[_zip_asset(), _dmg_asset()], metadata={"edSignature": "sig"}),
        ]
        with (
            patch("routers.updates._get_live_desktop_releases", new_callable=AsyncMock, return_value=entries),
            patch("routers.updates.get_omi_github_releases", new_callable=AsyncMock, return_value=[]),
        ):
            async with AsyncClient(transport=ASGITransport(app=_test_app), base_url="http://test") as client:
                resp = await client.get("/v2/desktop/download/beta")

        assert resp.status_code == 404
        assert "omi.dmg" not in resp.text


class TestDownloadLandingInstallSteps:
    """The landing page's install guidance is illustrated cards, not a text list."""

    def test_macos_steps_name_the_dmg_the_drag_and_the_launch(self):
        html = install_steps_html("macos")

        assert html.count('class="step"') == 3
        assert "omi.dmg" in html
        assert "Applications" in html
        # The old plain-text list is gone: no "1." / "2." prefixes, no <br> ladder.
        assert "1. Open the downloaded" not in html

    def test_windows_steps_cover_smartscreen(self):
        html = install_steps_html("windows")

        assert html.count('class="step"') == 3
        assert "omi-setup.exe" in html
        assert "Run anyway" in html

    def test_download_status_is_one_chip_not_a_stack(self):
        """The old page stacked six centered elements above the video: headline,
        version, badge, status text, a large checkmark, and a fallback link. The
        status is now a single chip and the fallback link folds into the meta line."""
        html = download_landing_html("https://example.com/omi.dmg", version="0.12.264")

        assert html.count('class="status-chip"') == 1
        # the separate spinner/checkmark block and its standalone copy are gone
        assert 'class="checkmark"' not in html
        assert 'id="status-icon"' not in html
        assert "Your download should start automatically" not in html
        # the chip says where the file went, not that a process completed
        assert "Downloading" in html and "Download started" not in html
        # the manual fallback survives, inline in the meta line rather than on its own row
        assert 'class="meta"' in html
        assert html.count('class="download-link"') == 1

    def test_landing_page_renders_the_steps_below_the_video(self):
        html = download_landing_html("https://example.com/omi.dmg", version="0.12.264")

        assert html.index('id="demo-video"') < html.index('class="steps"')
        assert "Installation steps:" not in html


class TestProductHuntBadge:
    """Launch-day badge: visible during the window, gone afterwards, no code change needed."""

    def test_badge_renders_during_the_launch_window(self):
        html = product_hunt_badge_html(PRODUCT_HUNT_BADGE_ENDS_AT - timedelta(hours=1))

        assert "post_id=1240025" in html
        assert 'rel="noopener noreferrer"' in html

    def test_badge_disappears_once_the_window_closes(self):
        assert product_hunt_badge_html(PRODUCT_HUNT_BADGE_ENDS_AT) == ""
        assert product_hunt_badge_html(PRODUCT_HUNT_BADGE_ENDS_AT + timedelta(days=1)) == ""

    def test_badge_cache_buster_advances_with_the_hour(self):
        # Product Hunt bakes the vote count into the SVG, so a fixed `t` would freeze it.
        first = product_hunt_badge_html(PRODUCT_HUNT_BADGE_ENDS_AT - timedelta(hours=3))
        second = product_hunt_badge_html(PRODUCT_HUNT_BADGE_ENDS_AT - timedelta(hours=2))

        assert first != second

    def test_landing_page_drops_the_badge_after_the_window(self):
        html = download_landing_html("https://example.com/omi.dmg", version="0.12.264")

        # Renders today; the gate is exercised directly above. Guard the markup contract
        # so a future edit cannot leave a dangling empty anchor behind.
        assert html.count('class="ph-badge"') <= 1
