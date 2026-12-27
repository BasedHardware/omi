import importlib.util
from pathlib import Path
import runpy

import pytest
from database.desktop_update_channels import _build_pointer, normalize_release_manifest
from tests.unit.fixtures.desktop_release_manifest import make_desktop_release_manifest as _manifest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / ".github" / "scripts"
PROMOTE_BETA_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "desktop_promote_beta.yml"
PROMOTE_PROD_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "desktop_promote_prod.yml"
CODEMAGIC_CONFIG = REPO_ROOT / "codemagic.yaml"
DMGBUILD_SETTINGS = REPO_ROOT / "desktop" / "macos" / "dmg-assets" / "dmgbuild_settings.py"


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


repair_installer = _load("desktop_repair_installer", "desktop_repair_installer.py")
manifest_contract = _load("desktop_release_manifest", "desktop_release_manifest.py")
promotion_policy = _load("desktop_prod_promotion_policy", "check-desktop-prod-promotion-policy.py")


def test_canonical_manifest_is_the_exact_immutable_object_registered_and_promoted():
    """Validation, registration, and promotion share the v1 executable contract."""
    accepted = manifest_contract.validate_manifest(_manifest())
    registered = normalize_release_manifest(accepted)
    pointer = _build_pointer(
        {},
        registered,
        transition="promote",
        platform="macos",
        channel="beta",
        release_id=registered["release_id"],
        expected_generation=0,
    )

    assert registered == accepted
    assert pointer["release_id"] == accepted["release_id"]


# omi-test-quality: source-inspection -- static contract: reusable workflow capability boundary.
def test_beta_workflow_has_only_the_narrow_server_owned_promotion_capability():
    workflow = PROMOTE_BETA_WORKFLOW.read_text(encoding="utf-8")
    assert "/v2/desktop/beta/promote-candidate" in workflow
    assert 'Authorization: Bearer ${BETA_PROMOTION_TOKEN}' in workflow
    assert '--data "{\\"tag\\":\\"${RELEASE_TAG}\\"}"' in workflow
    assert "workflow_call:" in workflow
    assert "workflow_run:" not in workflow
    assert "desktop_qualify_beta.yml" not in workflow
    assert "qualification_run_id" not in workflow
    for forbidden in (
        "gcloud",
        "google-github-actions/auth",
        "GCP_CREDENTIALS",
        "ADMIN_KEY",
        "RELEASE_SECRET",
        "GCS_",
        "stable",
        "rollback",
        "emergency",
    ):
        assert forbidden not in workflow


# omi-test-quality: source-inspection -- static contract: a CI shell publication path cannot be exercised hermetically.
def _canonical_candidate_reservation_contract(workflow: str) -> bool:
    """Recognize only an executable reserve immediately before canonical publication."""
    start = workflow.find("      - name: Create GitHub release\n")
    end = workflow.find("      - name: Promote signed candidate to Omi Beta\n", start)
    if start < 0 or end < 0:
        return False
    publish = workflow[start:end]
    reserve = publish.find("/v2/desktop/beta/candidates/reserve")
    create = publish.find('gh release create "$CM_TAG"')
    guard = publish.rfind("set -euo pipefail", 0, reserve)
    return (
        guard >= 0
        and "set +e" not in publish[guard:reserve]
        and 'Authorization: Bearer ${BETA_PROMOTION_TOKEN}' in publish
        and '--data "{\\"tag\\":\\"${CM_TAG}\\"}"' in publish
        and reserve >= 0
        and create >= 0
        and reserve < create
    )


def test_codemagic_reserves_the_exact_candidate_before_every_canonical_publish_and_rejects_bypasses():
    workflow = CODEMAGIC_CONFIG.read_text(encoding="utf-8")
    assert _canonical_candidate_reservation_contract(workflow)

    publication = 'gh release create "$CM_TAG"'
    reserve = "/v2/desktop/beta/candidates/reserve"
    assert not _canonical_candidate_reservation_contract(
        workflow.replace(reserve, "/v2/desktop/beta/promote-candidate")
    )
    assert not _canonical_candidate_reservation_contract(
        workflow.replace(reserve, "reserve-placeholder").replace(publication, f"{publication}\n{reserve}")
    )
    assert not _canonical_candidate_reservation_contract(
        workflow.replace(
            '            set -euo pipefail\n            test -n "${BETA_PROMOTION_TOKEN:-}"',
            '            set +e\n            test -n "${BETA_PROMOTION_TOKEN:-}"',
        )
    )
    assert not _canonical_candidate_reservation_contract(
        workflow.replace('{\\"tag\\":\\"${CM_TAG}\\"}', '{\\"tag\\":\\"${CM_TAG}\\",\\"channel\\":\\"beta\\"}')
    )


def test_codemagic_produces_canonical_app_and_strictly_verifiable_dmg():
    workflow = CODEMAGIC_CONFIG.read_text(encoding="utf-8")
    dmg_helper = (REPO_ROOT / "desktop/macos/scripts/create-desktop-dmgs.sh").read_text(encoding="utf-8")
    smoke = (REPO_ROOT / "desktop/macos/scripts/smoke-signed-desktop-artifact.sh").read_text(encoding="utf-8")
    assert workflow.count('APP_NAME: "Omi"') == 1
    assert 'APP_NAME: "omi"' not in workflow
    assert "scripts/create-desktop-dmgs.sh" in workflow
    assert "xattr -d com.apple.FinderInfo" in dmg_helper
    assert "xattr -d com.apple.ResourceFork" in dmg_helper
    assert 'codesign --verify --deep --strict --verbose=2 "$staged_app"' in dmg_helper
    assert 'xcrun stapler validate "$staged_app"' in dmg_helper
    assert 'dmg_app_name="$(expected_app_bundle_name)"' in smoke
    assert 'dmg_app="$DMG_MOUNTPOINT/$dmg_app_name"' in smoke
    assert "DMG-contained $dmg_app_name failed deep strict codesign verification" in smoke


def test_dmgbuild_does_not_attach_finder_info_to_the_signed_app():
    settings = runpy.run_path(
        str(DMGBUILD_SETTINGS),
        init_globals={"defines": {"app_name": "Omi", "app_path": "/tmp/Omi.app"}},
    )

    assert settings.get("hide_extensions", []) == []


def test_universal_release_stages_and_smokes_both_sharp_architectures():
    prepare = (REPO_ROOT / "desktop/macos/scripts/prepare-agent-runtime.sh").read_text(encoding="utf-8")
    smoke = (REPO_ROOT / "desktop/macos/scripts/smoke-signed-desktop-artifact.sh").read_text(encoding="utf-8")
    assert "stage_darwin_sharp_arches" in prepare
    assert "for package_arch in arm64 x64" in prepare
    assert 'npm install --prefix "$overlay" --force' in prepare
    assert "@img/sharp-darwin-$package_arch@$sharp_version" in prepare
    assert "@img/sharp-libvips-darwin-$package_arch@$libvips_version" in prepare
    assert "for sharp_arch in arm64 x64" in prepare
    assert "agent runtime missing Sharp/libvips darwin-$sharp_arch pair" in smoke


def test_local_candidate_evidence_beta_stable_repoint_and_retry_simulation():
    """No-cloud release-path simulation keeps both pointers bound to exact bytes."""
    manifest = normalize_release_manifest(_manifest())
    beta = _build_pointer(
        {},
        manifest,
        transition="promote",
        platform="macos",
        channel="beta",
        release_id=manifest["release_id"],
        expected_generation=0,
    )
    stable = _build_pointer(
        {},
        manifest,
        transition="promote",
        platform="macos",
        channel="stable",
        release_id=manifest["release_id"],
        expected_generation=0,
    )
    retry = _build_pointer(
        stable,
        manifest,
        transition="promote",
        platform="macos",
        channel="stable",
        release_id=manifest["release_id"],
        expected_generation=0,
    )
    assert retry is stable
    retained = dict(manifest, release_id="v0.12.63+12063-macos", version="0.12.63+12063", build_number=12063)
    repointed = _build_pointer(
        stable,
        retained,
        transition="repoint",
        platform="macos",
        channel="stable",
        release_id=retained["release_id"],
        expected_generation=stable["generation"],
        expected_current_release_id=stable["release_id"],
    )
    assert beta["release_id"] == manifest["release_id"]
    assert repointed["release_id"] == retained["release_id"]
    assert manifest["zip_sha256"] == "sha256:" + "b" * 64


def test_stable_repair_bundle_uses_the_retained_manifest_installer_identity():
    manifest = _manifest()

    bundle = repair_installer.build_repair_bundle(manifest, "gs://omi_macos_updates")

    assert bundle["repair_object"] == "stable/v0.12.64+12064-macos/repair.json"
    assert bundle["repair"]["channel"] == "stable"
    assert bundle["repair"]["installer_sha256"] == "sha256:" + "c" * 64
    assert (
        bundle["repair"]["installer_url"]
        == "https://github.com/BasedHardware/omi/releases/download/v0.12.64+12064-macos/omi.dmg"
    )
    assert "/Applications" in bundle["landing_page"]


@pytest.mark.parametrize("field, value", [("platform", "windows"), ("dmg_sha256", "not-a-digest")])
def test_stable_repair_bundle_rejects_incomplete_or_wrong_platform_manifest(field, value):
    manifest = _manifest()
    manifest[field] = value

    with pytest.raises(ValueError):
        repair_installer.build_repair_bundle(manifest, "gs://omi_macos_updates")


def test_stable_repair_bundle_requires_the_release_publication_time():
    manifest = _manifest()
    manifest.pop("published_at")

    with pytest.raises(ValueError, match="published_at"):
        repair_installer.build_repair_bundle(manifest, "gs://omi_macos_updates")


def test_codemagic_beta_promotion_is_bounded_idempotent_and_has_no_release_body_state():
    codemagic = CODEMAGIC_CONFIG.read_text(encoding="utf-8")
    promotion = codemagic[codemagic.index("      - name: Promote signed candidate to Omi Beta") :]

    assert "Retries are idempotent" in promotion
    assert 'gh release edit "$CM_TAG"' not in promotion
    assert "for attempt in 1 2 3" in promotion
    assert "ERROR: Beta promotion was not confirmed after bounded retry" in promotion
    assert promotion.index("ERROR: Beta promotion was not confirmed after bounded retry") < promotion.rindex("exit 1")
    assert "desktop_qualify_beta.yml" not in promotion


def test_stable_promotion_remains_manual_only():
    workflow = PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8")

    assert "on:\n  workflow_dispatch:" in workflow
    assert "\n  schedule:" not in workflow
    assert "\n  push:" not in workflow
    assert "confirm:" in workflow
    assert "promote-stable" in workflow


def test_stable_promotion_policy_guard_matches_the_workflow_owned_contract():
    assert promotion_policy.validate(PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8")) == []


def test_stable_workflow_reads_current_beta_and_owns_its_cas_inputs():
    workflow = PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8")

    assert "Read current pointers and capture workflow-owned CAS inputs" in workflow
    assert "Fetch exact retained Beta manifest" in workflow
    assert "actions/download-artifact@v7" not in workflow
    assert "Register immutable release manifest" not in workflow
    assert "appcast.xml?identity=stable" in workflow
    assert "verify_stable_appcast.py" in workflow
    assert 'Authorization: Bearer $ACCESS_TOKEN' in workflow
    assert 'Authorization: Bearer ***' not in workflow
    assert 'ref: ${{ github.workflow_sha }}' in workflow
    assert 'ref: ${{ inputs.release_tag }}' not in workflow
    assert "operation:" not in workflow
    assert "repoint" not in workflow
    assert "serving_backends" in workflow
    assert "check_desktop_backend_drift.py" in workflow
    assert "--strict" not in workflow


def _validate_step(workflow: str) -> str:
    start = workflow.index("      - name: Validate stable promotion request")
    return workflow[start : workflow.index("\n      - name:", start + 1)]


def test_stable_promotion_validates_the_tag_before_any_checked_out_script():
    """GH-1: the prod job runs only workflow_sha's controls; the tag is validated first."""
    workflow = PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8")
    checkout = workflow[workflow.index("      - name: Checkout promotion controls") :]
    checkout = checkout[: checkout.index("\n      - name:", 1)]

    assert "ref: ${{ github.workflow_sha }}" in checkout
    assert "persist-credentials: false" in checkout
    assert "git rev-parse HEAD" not in workflow
    assert "Checked-out promotion controls do not match" not in workflow
    assert 'git rev-parse "refs/tags/${RELEASE_TAG}^{commit}"' in workflow
    assert "grep -qE" not in _validate_step(workflow)

    regex = workflow.index('[[ "$RELEASE_TAG" =~ ^v[0-9]+\\.[0-9]+(\\.[0-9]+)?\\+[0-9]+-macos$ ]]')
    assert regex < workflow.index("git fetch --force origin")
    assert regex < workflow.index("python3 .github/scripts/")
    assert workflow.index("Validate stable promotion request") < workflow.index("Report backend drift")
    assert workflow.index("Validate stable promotion request") < workflow.index("Google Auth")


@pytest.mark.parametrize(
    "tag, accepted",
    [
        ("v1.2.3+4-macos", True),
        ("v1.2+40-macos", True),
        ("main", False),
        ("v1.2.3+4-macos\n$(touch pwned)", False),
        ("$(touch pwned)\nv1.2.3+4-macos", False),
        ("v1.2.3+4-macos-x", False),
    ],
)
def test_stable_promotion_tag_check_is_a_full_string_match(tmp_path, tag, accepted):
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not available")
    step = _validate_step(PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8"))
    body = step[step.index("run: |") + len("run: |") :]
    script = "\n".join(line[10:] for line in body.splitlines() if line.strip())
    # Stop before the network fetch: only the input checks are under test.
    script = script[: script.index("git fetch")] + "echo accepted\n"
    result = subprocess.run(
        [bash, "-c", script],
        cwd=tmp_path,
        env={"RELEASE_TAG": tag, "CONFIRM": "promote-stable", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert (result.returncode == 0 and "accepted" in result.stdout) is accepted
    assert not (tmp_path / "pwned").exists()


def test_stable_workflow_uses_current_beta_manifest_without_qualification_lookup():
    workflow = PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8")
    assert "desktop_qualify_beta.yml" not in workflow
    assert "desktop_qualification_admission.py" not in workflow
    assert 'text(beta, "release_id") != os.environ["RELEASE_TAG"]' in workflow


def test_beta_pointer_lost_response_retry_remains_exact_and_generation_stable():
    manifest = normalize_release_manifest(_manifest())
    current = {
        "platform": "macos",
        "channel": "beta",
        "release_id": manifest["release_id"],
        "version": manifest["version"],
        "build_number": 12064,
        "generation": 4,
    }
    assert (
        _build_pointer(
            current,
            manifest,
            transition="promote",
            platform="macos",
            channel="beta",
            release_id=manifest["release_id"],
            expected_generation=3,
        )
        is current
    )


def test_stable_repair_is_published_immutably_before_stable_pointer_advances():
    """Static wiring contract: a stable pointer is never advanced ahead of its repair artifact."""
    workflow = PROMOTE_PROD_WORKFLOW.read_text(encoding="utf-8")

    immutable_repair = workflow.index("      - name: Publish immutable stable repair installer")
    pointer = workflow.index("      - name: Advance explicit stable pointer")
    legacy_bridge = workflow.index("      - name: Bridge stable for legacy desktop clients")
    latest_route = workflow.index("      - name: Publish latest stable repair route")

    assert immutable_repair < pointer < legacy_bridge < latest_route
    assert "Fetch exact retained Beta manifest" in workflow
    assert "gh release download" not in workflow
    assert "--if-generation-match=0" in workflow
    assert "manifest_sha256" in workflow
    assert '"$BASE/macos-beta"' in workflow
    assert "EXPECTED_RELEASE_ID" in workflow
    assert "EXPECTED_GENERATION" in workflow
    assert "gcloud run deploy" not in workflow
