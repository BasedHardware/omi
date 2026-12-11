"""Write the given/when halves of the updates parity cases.

Run from backend-go/:  python3 docs/ports/updates/corpus/gen_cases.py

Every fixture is synthetic and comes from the vector file's release sets and manifests
(internal/api/updates/rules/testdata/vectors.json). This script never writes a "then": the
expected values come only from the Python recorder (make parity-record UNIT=updates).
A case file that already has a recorded "then" is left untouched.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[4]
VECTORS = json.loads((ROOT / "internal/api/updates/rules/testdata/vectors.json").read_text())
OUT = ROOT / "parity/corpus/updates"

CLOCK = "2026-12-13T21:00:00Z"
# apitest.TestAdminKey: the admin key both runtimes are started with under the harness.
ADMIN_KEY = "apitest-admin-key-0123456789abcdef"
UID = "uid-test-1"
GITHUB = "github.releases"
RELEASES_PATH = "/repos/BasedHardware/omi/releases"

FIRMWARE = copy.deepcopy(VECTORS["release_sets"][0])
for release in FIRMWARE:
    # The allow-listed account of the fixture is the corpus's synthetic uid.
    if "allow_uid_sha256" in (release.get("body") or ""):
        head, _, tail = release["body"].partition("allow_uid_sha256: ")
        release["body"] = head + "allow_uid_sha256: " + hashlib.sha256(UID.encode()).hexdigest() + tail[64:]
MACOS = VECTORS["release_sets"][4]
WINDOWS = VECTORS["release_sets"][6]
WINDOWS_STABLE_ONLY = VECTORS["release_sets"][7]
POINTERS = next(c["pointers"] for c in VECTORS["desktop"] if set(c["pointers"]) == {"stable", "beta"})
PREVIEW = VECTORS["previews"]["cases"][0]["doc"]
POLICY = next(d for d in VECTORS["policy_docs"] if d and d.get("active") is True)


def cache_key(path: str) -> str:
    return "cache:" + base64.b64encode(path.encode()).decode()


def value(v):
    """Firestore REST Value encoding."""
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, str):
        return {"stringValue": v}
    if isinstance(v, list):
        return {"arrayValue": {"values": [value(item) for item in v]}}
    if isinstance(v, dict):
        if set(v) == {"timestampValue"}:
            return v
        return {"mapValue": {"fields": {k: value(item) for k, item in v.items()}}}
    raise TypeError(type(v))


def document(fields: dict) -> dict:
    return {"fields": {k: value(v) for k, v in fields.items()}}


def github(releases, status=200, page=None):
    row = {"lane": GITHUB, "match": {"path": RELEASES_PATH}, "respond": {"status": status, "json": releases}}
    if page is not None:
        row["match"]["query"] = {"page": str(page)}
    return row


def pointer_docs(channels) -> dict:
    docs = {}
    for channel in channels:
        manifest = POINTERS[channel]
        docs["desktop_release_manifests/" + manifest["release_id"]] = document(manifest)
        docs["desktop_update_channels/macos-" + channel] = document(
            {
                "platform": "macos",
                "channel": channel,
                "release_id": manifest["release_id"],
                "version": manifest["version"],
                "build_number": manifest["build_number"],
                "generation": 3,
                "updated_at": {"timestampValue": "2026-12-09T18:30:00Z"},
            }
        )
    return docs


CASES: list[dict] = []


def case(slug, rules, method, path, *, query=(), headers=(), body=None, firestore=None, redis=None, providers=()):
    when = {
        "method": method,
        "path": path,
        "query": [list(pair) for pair in query],
        "headers": [list(h) for h in headers],
    }
    if body is not None:
        when["json"] = body
    CASES.append(
        {
            "schema": "parity-case/v1",
            "unit": "updates",
            "id": "updates-" + slug,
            "rules": rules,
            "given": {
                "clock": CLOCK,
                "id_seed": 1,
                "firestore": firestore or {},
                "redis": redis or {},
                "objects": {},
                "providers": list(providers),
                "faults": [],
            },
            "when": when,
            "then": None,
            "normalize": [],
            "expect_go": None,
            "python": None,
        }
    )


def latest(**extra):
    query = {
        "device_model": "Omi CV 1",
        "firmware_revision": "3.0.10",
        "hardware_revision": "rev-4",
        "manufacturer_name": "Omi",
    }
    query.update(extra)
    return [(k, v) for k, v in query.items() if v is not None]


FW = [github(FIRMWARE)]
ADMIN = [("secret-key", ADMIN_KEY)]

# Firmware: the candidate table, from one release fixture.
case(
    "firmware-latest-newer-available",
    ["firmware-candidate", "firmware-order"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    providers=FW,
)
case(
    "firmware-latest-already-current",
    ["firmware-candidate", "U3"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.23"),
    providers=FW,
)
case(
    "firmware-latest-below-minimum-required",
    ["firmware-candidate"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.9"),
    providers=FW,
)
case(
    "firmware-latest-unparseable-current-version",
    ["firmware-version", "U3"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="unknown"),
)
case(
    "firmware-latest-build-suffix-version",
    ["firmware-version"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="v3.0.15+7"),
    providers=FW,
)
case(
    "firmware-latest-unknown-device",
    ["firmware-device", "U3"],
    "GET",
    "/v2/firmware/latest",
    query=latest(device_model="Toaster"),
)
case(
    "firmware-latest-missing-parameters",
    ["firmware-decode"],
    "GET",
    "/v2/firmware/latest",
    query=[("firmware_revision", "3.0.10")],
)
case(
    "firmware-latest-rollout-by-device-id",
    ["firmware-eligibility", "firmware-cohort"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.16", device_id="a" * 64),
    providers=FW,
)
case(
    "firmware-latest-rollout-other-device-id",
    ["firmware-eligibility", "firmware-cohort"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.16", device_id="b" * 64),
    providers=FW,
)
case(
    "firmware-latest-rollout-without-identity",
    ["firmware-eligibility"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.16"),
    providers=FW,
)
case(
    "firmware-latest-allow-listed-account",
    ["firmware-audience"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.18"),
    headers=[("authorization", "Bearer " + ADMIN_KEY + UID)],
    providers=FW,
)
case(
    "firmware-latest-unverifiable-token-is-anonymous",
    ["firmware-audience"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.18"),
    headers=[("authorization", "Bearer not-a-token")],
    providers=FW,
)
case(
    "firmware-latest-beta-app-channel",
    ["firmware-audience"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.17", device_id="c" * 64),
    headers=[("x-omi-app-channel", " BETA ")],
    providers=FW,
)
case(
    "firmware-latest-store-app-channel",
    ["firmware-audience"],
    "GET",
    "/v2/firmware/latest",
    query=latest(firmware_revision="3.0.17", device_id="c" * 64),
    headers=[("x-omi-app-channel", "store")],
    providers=FW,
)
case(
    "firmware-latest-glass-takes-bin",
    ["firmware-asset"],
    "GET",
    "/v2/firmware/latest",
    query=latest(device_model="OMI Glass", firmware_revision="2.0.0"),
    providers=FW,
)
case(
    "firmware-latest-release-without-ota-zip",
    ["firmware-asset", "U3"],
    "GET",
    "/v2/firmware/latest",
    query=latest(device_model="Friend", firmware_revision="1.0.0"),
    providers=FW,
)
case(
    "firmware-stable-newest-eligible",
    ["firmware-candidate"],
    "GET",
    "/v2/firmware/stable",
    query=[("device_model", "Omi CV 1")],
    providers=FW,
)
case(
    "firmware-stable-devkit",
    ["firmware-device"],
    "GET",
    "/v2/firmware/stable",
    query=[("device_model", "Omi DevKit 2")],
    providers=FW,
)
case(
    "firmware-version-named-build",
    ["firmware-explicit"],
    "GET",
    "/v2/firmware/version",
    query=[("device_model", "Omi CV 1"), ("version", "3.0.17")],
    providers=FW,
)
case(
    "firmware-version-blocked-build",
    ["firmware-explicit", "U3"],
    "GET",
    "/v2/firmware/version",
    query=[("device_model", "Omi CV 1"), ("version", "3.0.20")],
    providers=FW,
)
case(
    "firmware-version-unparseable",
    ["firmware-version", "U3"],
    "GET",
    "/v2/firmware/version",
    query=[("device_model", "Omi CV 1"), ("version", "latest")],
)
case(
    "firmware-latest-no-releases",
    ["release-list", "U3"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    providers=[github([])],
)

# Release list: cache hit, miss, and what is served when GitHub fails.
case(
    "firmware-latest-cache-hit-no-github-call",
    ["release-list"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    redis={cache_key("github_releases_omi"): json.dumps(FIRMWARE)},
)
case(
    "u1-firmware-latest-upstream-down-no-lkg",
    ["U1", "release-list"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    providers=[github({"message": "Service Unavailable"}, status=503)],
)
case(
    "u1-appcast-upstream-down-no-lkg",
    ["U1", "release-list"],
    "GET",
    "/v2/desktop/appcast.xml",
    providers=[github({"message": "Service Unavailable"}, status=503)],
)
case(
    "firmware-latest-rate-limited-serves-lkg",
    ["release-list"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    redis={cache_key("github_releases_omi:lkg"): json.dumps(FIRMWARE)},
    providers=[github({"message": "API rate limit exceeded"}, status=403)],
)
full_page = [dict(FIRMWARE[0], tag_name="Omi_DK2_v1.0.%d" % n) for n in range(100)]
case(
    "u2-firmware-page2-fails-serves-lkg",
    ["U2", "release-list"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    redis={cache_key("github_releases_omi:lkg"): json.dumps(FIRMWARE)},
    providers=[github(full_page, page=1), github({"message": "Bad Gateway"}, status=502, page=2)],
)
case(
    "u2-firmware-non-list-page-not-cached",
    ["U2", "release-list"],
    "GET",
    "/v2/firmware/latest",
    query=latest(),
    providers=[github(full_page, page=1), github({"message": "Moved"}, page=2)],
)

# Desktop: live releases by pointer and by legacy scan.
MAC = [github(MACOS)]
WIN = [github(WINDOWS)]
case("appcast-macos-legacy-stable", ["desktop-live", "appcast"], "GET", "/v2/desktop/appcast.xml", providers=MAC)
case(
    "appcast-macos-legacy-beta-identity",
    ["desktop-live", "appcast"],
    "GET",
    "/v2/desktop/appcast.xml",
    query=[("identity", "beta")],
    providers=MAC,
)
case(
    "u6-appcast-pointer-hit-no-github-call",
    ["U6", "desktop-pointer"],
    "GET",
    "/v2/desktop/appcast.xml",
    firestore=pointer_docs(["stable", "beta"]),
)
case(
    "appcast-stable-pointer-beta-legacy",
    ["desktop-pointer", "desktop-live"],
    "GET",
    "/v2/desktop/appcast.xml",
    query=[("identity", "beta")],
    firestore=pointer_docs(["stable"]),
    providers=MAC,
)
no_published = pointer_docs(["stable", "beta"])
for name, doc in no_published.items():
    if name.startswith("desktop_release_manifests/"):
        doc["fields"].pop("published_at", None)
case(
    "u10-appcast-pointer-without-published-at",
    ["U10", "desktop-pointer"],
    "GET",
    "/v2/desktop/appcast.xml",
    firestore=no_published,
)
case(
    "appcast-pointer-cached-by-python",
    ["desktop-pointer"],
    "GET",
    "/v2/desktop/appcast.xml",
    redis={
        cache_key("desktop_update_pointer:macos:" + channel): json.dumps(
            {
                "pointer": {
                    "platform": "macos",
                    "channel": channel,
                    "release_id": POINTERS[channel]["release_id"],
                    "version": POINTERS[channel]["version"],
                    "build_number": POINTERS[channel]["build_number"],
                    "generation": 3,
                    "updated_at": "2026-12-09 18:30:00+00:00",
                },
                "manifest": POINTERS[channel],
                "cached_at": "2026-12-13T20:58:00+00:00",
            }
        )
        for channel in ("stable", "beta")
    },
)
case(
    "appcast-windows",
    ["desktop-live", "appcast"],
    "GET",
    "/v2/desktop/appcast.xml",
    query=[("platform", "windows")],
    providers=WIN,
)
case("appcast-invalid-platform", ["desktop-decode"], "GET", "/v2/desktop/appcast.xml", query=[("platform", "ios")])
case(
    "u11-platform-trailing-newline",
    ["U11", "desktop-decode"],
    "GET",
    "/v2/desktop/appcast.xml",
    query=[("platform", "macos\n")],
    providers=MAC,
)
case("download-latest-macos-stable", ["download"], "GET", "/v2/desktop/download/latest", providers=MAC)
case(
    "download-latest-beta-channel-implies-beta-identity",
    ["download"],
    "GET",
    "/v2/desktop/download/latest",
    query=[("channel", "beta")],
    providers=MAC,
)
case(
    "download-latest-stable-identity-of-beta-channel",
    ["download"],
    "GET",
    "/v2/desktop/download/latest",
    query=[("channel", "beta"), ("identity", "stable")],
    providers=MAC,
)
case(
    "download-latest-linux-no-installer",
    ["download", "U3"],
    "GET",
    "/v2/desktop/download/latest",
    query=[("platform", "linux")],
    providers=MAC,
)
case("download-beta-macos", ["download"], "GET", "/v2/desktop/download/beta", providers=MAC)
case(
    "download-latest-from-pointer",
    ["download", "desktop-pointer"],
    "GET",
    "/v2/desktop/download/latest",
    firestore=pointer_docs(["stable", "beta"]),
)
case("download-windows-stable", ["download-windows"], "GET", "/v2/desktop/download/windows", providers=WIN)
case(
    "download-windows-beta-falls-back-with-notice",
    ["download-windows"],
    "GET",
    "/v2/desktop/download/windows",
    query=[("channel", "beta")],
    providers=[github(WINDOWS_STABLE_ONLY)],
)
case(
    "u7-windows-feed-no-pointer-reads",
    ["U7", "windows-feed"],
    "GET",
    "/v2/desktop/update-feed/windows",
    firestore=pointer_docs(["stable", "beta"]),
    providers=WIN,
)
case(
    "windows-feed-beta-falls-back-to-stable",
    ["windows-feed"],
    "GET",
    "/v2/desktop/update-feed/windows",
    query=[("channel", "beta")],
    providers=[github(WINDOWS_STABLE_ONLY)],
)
case("windows-feed-none", ["windows-feed", "U3"], "GET", "/v2/desktop/update-feed/windows", providers=MAC)

# Update policy and previews.
case("update-policy-absent-is-default", ["policy"], "GET", "/v2/desktop/update-policy")
case(
    "update-policy-active-for-old-build",
    ["policy"],
    "GET",
    "/v2/desktop/update-policy",
    query=[("current_build", "10900")],
    firestore={"desktop_update_policy/current": document(POLICY)},
)
case(
    "update-policy-build-above-maximum",
    ["policy"],
    "GET",
    "/v2/desktop/update-policy",
    query=[("current_build", "11200")],
    firestore={"desktop_update_policy/current": document(POLICY)},
)
case(
    "update-policy-other-platform",
    ["policy"],
    "GET",
    "/v2/desktop/update-policy",
    query=[("platform", "linux"), ("current_build", "1")],
    firestore={"desktop_update_policy/current": document(POLICY)},
)
case(
    "update-policy-negative-build",
    ["policy", "desktop-decode"],
    "GET",
    "/v2/desktop/update-policy",
    query=[("current_build", "-1")],
)
preview_docs = {
    "desktop_preview_manifests/%s:%s" % (PREVIEW["slug"], PREVIEW["source_sha"]): document(PREVIEW),
    "desktop_preview_pointers/"
    + PREVIEW["slug"]: document(
        {
            "slug": PREVIEW["slug"],
            "source_sha": PREVIEW["source_sha"],
            "generation": 1,
            "updated_at": {"timestampValue": "2026-12-09T18:30:00Z"},
        }
    ),
}
case("preview-current", ["preview"], "GET", "/v2/desktop/previews/" + PREVIEW["slug"], firestore=preview_docs)
case(
    "preview-immutable",
    ["preview"],
    "GET",
    "/v2/desktop/previews/%s/%s" % (PREVIEW["slug"], PREVIEW["source_sha"]),
    firestore=preview_docs,
)
case("preview-unknown-slug", ["preview", "U3"], "GET", "/v2/desktop/previews/no-such-preview", firestore=preview_docs)
case(
    "preview-malformed-source-sha",
    ["preview"],
    "GET",
    "/v2/desktop/previews/%s/abab" % PREVIEW["slug"],
    firestore=preview_docs,
)

# Admin routes, with and without the key.
live_keys = {
    cache_key("github_releases_desktop"): "[]",
    cache_key("desktop_update_pointer:macos:stable"): "{}",
    cache_key("desktop_update_pointer:macos:stable:lkg"): "{}",
    cache_key("github_releases_desktop:lkg"): "[]",
}
case(
    "clear-cache-with-key",
    ["admin-key", "clear-cache"],
    "POST",
    "/v2/desktop/clear-cache",
    headers=ADMIN,
    redis=live_keys,
)
case(
    "clear-cache-wrong-key",
    ["admin-key"],
    "POST",
    "/v2/desktop/clear-cache",
    headers=[("secret-key", "not-the-key")],
    redis=live_keys,
)
case("u4-clear-cache-missing-header", ["U4", "admin-key"], "POST", "/v2/desktop/clear-cache", redis=live_keys)
MANIFEST = POINTERS["stable"]
case(
    "register-release-with-key", ["manifest", "admin-key"], "POST", "/v2/desktop/releases", headers=ADMIN, body=MANIFEST
)
case(
    "u8-register-twice-identical",
    ["U8", "manifest"],
    "POST",
    "/v2/desktop/releases",
    headers=ADMIN,
    body=MANIFEST,
    firestore={"desktop_release_manifests/" + MANIFEST["release_id"]: document(MANIFEST)},
)
case(
    "register-release-conflicting-content",
    ["manifest", "U9"],
    "POST",
    "/v2/desktop/releases",
    headers=ADMIN,
    body=dict(MANIFEST, ed_signature="other=="),
    firestore={"desktop_release_manifests/" + MANIFEST["release_id"]: document(MANIFEST)},
)
case("u4-releases-no-key-bad-body", ["U4", "admin-key"], "POST", "/v2/desktop/releases", body={"schema_version": "one"})
case(
    "get-release-with-key",
    ["manifest", "admin-key"],
    "GET",
    "/v2/desktop/releases/" + MANIFEST["release_id"],
    headers=ADMIN,
    firestore={"desktop_release_manifests/" + MANIFEST["release_id"]: document(MANIFEST)},
)
case(
    "get-release-wrong-key",
    ["admin-key"],
    "GET",
    "/v2/desktop/releases/" + MANIFEST["release_id"],
    headers=[("secret-key", "not-the-key")],
)
promote = {"platform": "macos", "channel": "stable", "release_id": MANIFEST["release_id"], "expected_generation": 0}
case(
    "u5-promote-rewrites-lkg",
    ["U5", "pointer-transition"],
    "POST",
    "/v2/desktop/channels/promote",
    headers=ADMIN,
    body=promote,
    firestore={"desktop_release_manifests/" + MANIFEST["release_id"]: document(MANIFEST)},
    redis={cache_key("desktop_update_pointer:macos:stable"): "{}"},
)
case(
    "promote-beta-through-generic-route-refused",
    ["pointer-transition"],
    "POST",
    "/v2/desktop/channels/promote",
    headers=ADMIN,
    body=dict(promote, channel="beta"),
)
case(
    "promote-stale-generation-refused",
    ["pointer-transition", "U9"],
    "POST",
    "/v2/desktop/channels/promote",
    headers=ADMIN,
    body=dict(promote, expected_generation=7),
    firestore={"desktop_release_manifests/" + MANIFEST["release_id"]: document(MANIFEST)},
)
case(
    "u4-promote-candidate-no-token-bad-body",
    ["U4", "beta-token"],
    "POST",
    "/v2/desktop/beta/promote-candidate",
    body={"tag": 7},
)
case(
    "reserve-candidate-no-token",
    ["beta-token"],
    "POST",
    "/v2/desktop/beta/candidates/reserve",
    body={"tag": "v0.11.300+11300-macos"},
)
case(
    "beta-admission-wrong-key",
    ["admin-key"],
    "PUT",
    "/v2/desktop/beta/admission",
    headers=[("secret-key", "not-the-key")],
    body={"promotion_enabled": False},
)
case(
    "beta-admission-pause-with-key",
    ["admission"],
    "PUT",
    "/v2/desktop/beta/admission",
    headers=ADMIN,
    body={"promotion_enabled": False},
)
breakglass = {
    "operation": "rollback",
    "current_release_id": POINTERS["beta"]["release_id"],
    "target_release_id": MANIFEST["release_id"],
    "expected_generation": 3,
    "actor": "release-operator",
    "reason": "beta build crashes at launch",
    "incident_url": "https://github.com/BasedHardware/omi/issues/1",
    "request_id": "https://github.com/BasedHardware/omi/actions/runs/1/attempts/1",
}
case(
    "breakglass-wrong-key",
    ["admin-key", "breakglass"],
    "POST",
    "/v2/desktop/beta/breakglass",
    headers=[("secret-key", "not-the-key")],
    body=breakglass,
)
case(
    "preview-publish-wrong-key",
    ["preview-key"],
    "POST",
    "/v2/desktop/previews/publish",
    headers=[("secret-key", "not-the-key")],
    body=PREVIEW,
)
case(
    "preview-delist-wrong-key",
    ["preview-key"],
    "DELETE",
    "/v2/desktop/previews/" + PREVIEW["slug"],
    headers=[("secret-key", "not-the-key")],
    body={"expected_generation": 1},
)

PREVIEW_KEY = [("secret-key", "apitest-preview-publish-key-0123456789abcdef")]
BETA_KEY = [("authorization", "Bearer apitest-beta-promotion-token-0123456789abcdef")]
CANDIDATE = POINTERS["beta"]["release_id"]
CONTROL_PATH = "desktop_beta_admission/control"
PREVIEW_PATH = "/v2/desktop/previews/" + PREVIEW["slug"]
PREVIEW_POINTER = "desktop_preview_pointers/" + PREVIEW["slug"]
PREVIEW_ARTIFACT = "desktop_preview_manifests/" + PREVIEW["slug"] + ":" + PREVIEW["source_sha"]
TIMESTAMP = {"timestampValue": "2026-12-09T18:30:00Z"}
CONTROL = {
    "schema_version": 1,
    "promotion_enabled": True,
    "latest_reserved_tag": CANDIDATE,
    "latest_reserved_build_number": POINTERS["beta"]["build_number"],
    "control_generation": 4,
    "latest_reserved_at": TIMESTAMP,
    "admission_updated_at": TIMESTAMP,
}
PREVIEW_DOCS = {
    PREVIEW_ARTIFACT: document(dict(PREVIEW, created_at=TIMESTAMP)),
    PREVIEW_POINTER: document(
        {"slug": PREVIEW["slug"], "source_sha": PREVIEW["source_sha"], "generation": 1, "updated_at": TIMESTAMP}
    ),
}

for slug, fields, seed in (
    ("preview-publish-creates", PREVIEW, {}),
    ("preview-publish-stale", dict(PREVIEW, expected_generation=0), PREVIEW_DOCS),
    ("preview-publish-exact-retry", dict(PREVIEW, expected_generation=1), PREVIEW_DOCS),
    ("preview-publish-immutable-conflict", dict(PREVIEW, notes="Changed"), PREVIEW_DOCS),
):
    case(
        slug, ["preview-key", "preview"], "POST", "/v2/desktop/previews/publish",
        headers=PREVIEW_KEY, body=fields, firestore=seed,
    )

for slug, generation, seed in (
    ("preview-delist-retains-artifact", 1, PREVIEW_DOCS),
    ("preview-delist-stale", 0, PREVIEW_DOCS),
    ("preview-delist-missing", 1, {PREVIEW_ARTIFACT: PREVIEW_DOCS[PREVIEW_ARTIFACT]}),
):
    case(
        slug, ["preview-key", "preview"], "DELETE", PREVIEW_PATH,
        headers=PREVIEW_KEY, body={"expected_generation": generation}, firestore=seed,
    )

for slug, tag, seed in (
    ("reserve-candidate-creates", CANDIDATE, {}),
    ("reserve-candidate-exact-retry", CANDIDATE, {CONTROL_PATH: document(CONTROL)}),
    ("reserve-candidate-cannot-go-backward", MANIFEST["release_id"], {CONTROL_PATH: document(CONTROL)}),
):
    case(
        slug, ["beta-token", "admission"], "POST", "/v2/desktop/beta/candidates/reserve",
        headers=BETA_KEY, body={"tag": tag}, firestore=seed,
    )

case(
    "beta-admission-resumes-reserved", ["admin-key", "admission"], "PUT", "/v2/desktop/beta/admission",
    headers=ADMIN, body={"promotion_enabled": True},
    firestore={CONTROL_PATH: document(dict(CONTROL, promotion_enabled=False))},
)
case(
    "promote-candidate-paused", ["beta-token", "admission"], "POST", "/v2/desktop/beta/promote-candidate",
    headers=BETA_KEY, body={"tag": CANDIDATE},
    firestore={CONTROL_PATH: document(dict(CONTROL, promotion_enabled=False))},
)
case(
    "promote-candidate-wrong-reservation", ["beta-token", "admission"], "POST", "/v2/desktop/beta/promote-candidate",
    headers=BETA_KEY, body={"tag": MANIFEST["release_id"]},
    firestore={CONTROL_PATH: document(CONTROL)},
)
case(
    "breakglass-rollback-pauses-admission", ["admin-key", "breakglass", "U5"], "POST", "/v2/desktop/beta/breakglass",
    headers=ADMIN, body=breakglass, firestore={**pointer_docs(["stable", "beta"]), CONTROL_PATH: document(CONTROL)},
)
case(
    "stable-repoint-can-go-backward", ["admin-key", "pointer-transition"], "POST", "/v2/desktop/channels/promote",
    headers=ADMIN,
    body=dict(promote, operation="repoint", expected_generation=3, expected_current_release_id=CANDIDATE),
    firestore={
        **pointer_docs(["stable", "beta"]),
        "desktop_update_channels/macos-stable": document({
            "platform": "macos", "channel": "stable", "release_id": CANDIDATE,
            "version": POINTERS["beta"]["version"], "build_number": POINTERS["beta"]["build_number"],
            "generation": 3, "updated_at": TIMESTAMP,
        }),
    },
)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)), "duplicate case id"
    written = kept = 0
    for c in CASES:
        target = OUT / (c["id"] + ".json")
        if target.exists() and json.loads(target.read_text()).get("then") is not None:
            kept += 1
            continue
        target.write_text(json.dumps(c, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        written += 1
    print("cases=%d written=%d kept_recorded=%d" % (len(CASES), written, kept))


if __name__ == "__main__":
    main()
