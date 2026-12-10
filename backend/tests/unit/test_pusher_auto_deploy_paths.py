"""Contract for development Pusher image freshness on shared runtime imports."""

import fnmatch
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
WORKFLOW = REPO / '.github/workflows/gcp_backend_pusher_auto_deploy.yml'
PROMOTION_EVIDENCE = REPO / 'backend/scripts/verify_pusher_promotion_evidence.py'


def _trigger_paths() -> set[str]:
    lines = WORKFLOW.read_text(encoding='utf-8').splitlines()
    paths_start = lines.index('    paths:') + 1
    paths = set()
    for line in lines[paths_start:]:
        if line.startswith('      #'):
            continue
        if not line.startswith('      - '):
            break
        paths.add(line.split("'", 2)[1])
    return paths


def _covers(pattern: str, path: str) -> bool:
    """Whether a workflow `paths` pattern selects everything under a control path."""
    if pattern.endswith('/**'):
        prefix = pattern[:-3].rstrip('/')
        return path == prefix or path.startswith(prefix + '/')
    return fnmatch.fnmatch(path, pattern)


def test_pusher_auto_deploy_tracks_its_shared_lifecycle_and_observability_imports():
    assert _trigger_paths() == {
        'backend/config/**',
        'backend/database/**',
        'backend/models/**',
        'backend/routers/**',
        'backend/services/**',
        'backend/utils/**',
        'backend/testing/parity_pack_v0/**',
        'backend/testing/release_fixtures/**',
        'backend/pusher/**',
        'backend/omi_logging.py',
        'backend/charts/pusher/**',
        # A monitoring-only change can invalidate source admission.
        'backend/charts/monitoring/alerts/**',
        'backend/charts/monitoring/live-alert-gate.json',
        'backend/charts/monitoring/mute-timings.json',
        'backend/charts/monitoring/dashboards/gke/pusher.json',
        'backend/charts/monitoring/kube-prometheus-stack/dev_omi_monitoring_values.yaml',
        # A listen values change can invalidate the shared runtime policy.
        'backend/charts/backend-listen/dev_omi_backend_listen_values.yaml',
        'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml',
        # Plan B B3: a qualification may deploy the backend-pusher role image.
        'backend/Dockerfile.roles',
        '.dockerignore',
        # SCA-6392: admission treats the whole directory as deployment controls,
        # so a finops or tooling script change must requalify like a probe change.
        'backend/scripts/**',
        'backend/cloud-run-guard.json',
        # Admission also compares the composed manifest's Pusher projection.
        'backend/deploy/runtime_env.yaml',
        'backend/deploy/compose_runtime_env.py',
        'backend/deploy/runtime_env/**',
        'config/diarization-cohort-stages.json',
        # Bound by source admission; a change requires a fresh qualification.
        '.github/scripts/verify_backend_release_admission.py',
        '.github/scripts/pusher_canary_inverse.py',
        '.github/scripts/pusher_image_rehearsal.py',
        '.github/scripts/pusher_image_only.py',
        '.github/workflows/gcp_backend_pusher_auto_deploy.yml',
        '.github/workflows/gcp_backend_pusher.yml',
        '.github/workflows/release-eligibility.yml',
        '.github/actions/release-eligibility/**',
        '.github/actions/firestore-readiness/**',
        '.github/actions/deployment-summary/**',
        '.github/actions/deployment-notifier/**',
    }


def test_pusher_auto_deploy_triggers_on_every_source_admission_control_path():
    # Source admission refuses a qualification whose CONTROL_PATHS differ from
    # main, so a control path this lane does not watch strands the qualified
    # digest until an unrelated push happens to requalify (SCA-6392).
    source = PROMOTION_EVIDENCE.read_text(encoding='utf-8')
    block = re.search(r'CONTROL_PATHS = \((.*?)\n\)', source, re.S)
    assert block is not None
    controls = [
        line.strip().strip('",')
        for line in block.group(1).splitlines()
        if line.strip() and not line.strip().startswith('#')
    ]
    manifest = re.search(r'RUNTIME_ENV_MANIFEST = ROOT / "([^"]+)"', source)
    assert manifest is not None
    triggers = _trigger_paths()
    unwatched = [path for path in controls if not any(_covers(trigger, path) for trigger in triggers)]
    assert unwatched == []
    # Admission also refuses when the composed manifest's Pusher projection
    # differs, so the manifest and its composer must requalify the same way.
    assert any(_covers(trigger, manifest.group(1)) for trigger in triggers)
    assert any(_covers(trigger, 'backend/deploy/compose_runtime_env.py') for trigger in triggers)
