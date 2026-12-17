"""Contract for development Pusher image freshness on shared runtime imports."""

import fnmatch
import re
from pathlib import Path

import yaml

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
        # The qualifier watches the directory, including all admission controls.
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


def _control_paths() -> set[str]:
    source = PROMOTION_EVIDENCE.read_text(encoding='utf-8')
    block = re.search(r'CONTROL_PATHS = \((.*?)\n\)', source, re.S)
    assert block is not None
    return set(re.findall(r'^    "([^"]+)",$', block.group(1), re.M))


def test_pusher_auto_deploy_triggers_on_every_source_admission_control_path():
    # A control path this lane misses can strand an otherwise qualified digest.
    source = PROMOTION_EVIDENCE.read_text(encoding='utf-8')
    manifest = re.search(r'RUNTIME_ENV_MANIFEST = ROOT / "([^"]+)"', source)
    assert manifest is not None
    triggers = _trigger_paths()
    unwatched = [path for path in sorted(_control_paths()) if not any(_covers(trigger, path) for trigger in triggers)]
    assert unwatched == []
    # Admission also refuses when the composed manifest's Pusher projection
    # differs, so the manifest and its composer must requalify the same way.
    assert any(_covers(trigger, manifest.group(1)) for trigger in triggers)
    assert any(_covers(trigger, 'backend/deploy/compose_runtime_env.py') for trigger in triggers)


def test_pusher_workflow_script_references_are_admission_controls():
    controls = _control_paths()
    script_references = set()
    for path in (
        WORKFLOW,
        WORKFLOW.with_name('gcp_backend_pusher.yml'),
        REPO / '.github/actions/firestore-readiness/action.yml',
    ):
        workflow = yaml.load(path.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
        groups = workflow['jobs'].values() if 'jobs' in workflow else (workflow['runs'],)
        for group in groups:
            for step in group.get('steps', ()):
                if step.get('if') == "env.SERVICE == 'llm-gateway'":
                    continue
                commands = step.get('run', '')
                # The shared Helm step has a separate branch for llm-gateway.
                if step.get('id') == 'deploy-gke' and path.name == 'gcp_backend_pusher.yml':
                    commands = re.sub(
                        r'^if \[\[ "\$\{\{ env\.SERVICE \}\}" == "llm-gateway" \]\]; then\n.*?^else\n',
                        '',
                        commands,
                        count=1,
                        flags=re.M | re.S,
                    )
                commands = re.sub(r'^\s*#.*$', '', commands, flags=re.M)
                script_references.update(re.findall(r'backend/scripts/[\w./-]+\.(?:py|sh)\b', commands))

    image_only = REPO / '.github/scripts/pusher_image_only.py'
    script_references.update(re.findall(r'backend/scripts/[\w./-]+\.(?:py|sh)\b', image_only.read_text()))
    assert script_references
    assert sorted(path for path in script_references if not any(_covers(control, path) for control in controls)) == []
