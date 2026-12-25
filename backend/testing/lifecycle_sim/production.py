"""Environment of each production role, read from the deploy files, with every address turned into a local one."""

from __future__ import annotations

from functools import cache
from pathlib import Path
import re
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / 'backend'
NAMESPACE = 'batch_pipeline_prod'
ORIGIN = 'https://bench.local'
WORKER = 'worker@demo-bench.iam.gserviceaccount.com'  # the recovery loops check the form of this and of the place
SECRET = 'recording-bench-synthetic-secret-32-bytes'  # pragma: allowlist secret
EDGE_KEY = 'recording-bench-synthetic-edge-key-0123456789'  # pragma: allowlist secret
ADMIN_KEY = 'recording-bench-admin:'
CLOUD_RUN = {'intake': 'backend-sync', 'serving': 'backend-integration', 'home': 'backend'}
GKE = {
    'listen': 'backend-listen/prod_omi_backend_listen_values.yaml',
    'pusher': 'pusher/prod_omi_pusher_values.yaml',
}
ROLES = (*CLOUD_RUN, *GKE, 'gpu')
WORKER_CHART = BACKEND / 'charts/batch-pipeline-worker'
TEMPLATED = re.compile(r'\{name: (\w+), value: (?:\{\{ \.Values\.([\w.]+) \| quote \}\}|"?([\w.-]*)"?)\}')
# Set by the bench below, or an account that production alone has.
UNUSED = (
    'GOOGLE_',
    'FIREBASE_',
    'FIRESTORE_',
    'REDIS_',
    'GCLOUD_',
    'PROMETHEUS_',
    'TYPESENSE_',
    'PINECONE_',
    'OMI_FIRESTORE_',
    'OMI_FLAGS_',
)


def _worker_chart() -> dict[str, str]:
    """The worker's plain ``name: value`` lines, with production's values in them."""
    values = yaml.safe_load((WORKER_CHART / 'values.yaml').read_text())
    production = yaml.safe_load((WORKER_CHART / 'prod_omi_batch-pipeline-worker_values.yaml').read_text())
    settings = {}
    for name, path, literal in TEMPLATED.findall((WORKER_CHART / 'templates/deployment.yaml').read_text()):
        value = literal
        for source in (values, production) if path else ():
            for key in path.split('.'):
                source = source.get(key) if isinstance(source, dict) else None
            value = value if source is None else str(source).lower() if isinstance(source, bool) else str(source)
        settings.setdefault(name, value)
    return settings


@cache
def _runtime() -> dict:
    return yaml.safe_load((BACKEND / 'deploy/runtime_env.yaml').read_text())['environments']['prod']


def _deployed(role: str) -> dict[str, str]:
    if role == 'gpu':
        return _worker_chart()
    if role in CLOUD_RUN:
        entries = _runtime()['cloud_run']['services'][CLOUD_RUN[role]]['env']
        return {name: str(entry['value']) for name, entry in entries.items() if entry.get('value') is not None}
    chart = yaml.safe_load((BACKEND / 'charts' / GKE[role]).read_text())
    # The config map is filled from settings outside the repository. Cloud Run states the same switches.
    shared = _runtime()['gke']['config_map']['entries']
    stated = _runtime()['cloud_run']['services']['backend']['env']
    settings = {}
    for entry in chart['env']:
        key = ((entry.get('valueFrom') or {}).get('configMapKeyRef') or {}).get('key')
        mapped = (stated.get(key) or {}).get('value') or (shared.get(key) or {}).get('default')
        value = entry.get('value', mapped)
        if value is not None:
            settings[entry['name']] = str(value)
    return settings


def _local(value: str) -> str:
    return ORIGIN + urlsplit(value).path if value.startswith(('http://', 'https://')) else value


def _invented_keys(secrets) -> dict[str, str]:
    """A value that opens nothing for every key production has, because the code will not start without one."""
    return {name: 'invented' for name in secrets if name.endswith('_API_KEY')}


def role_settings(role: str) -> dict[str, str]:
    """This role's production switches, with local names for everything that is a place."""
    return {
        **{name: _local(value) for name, value in _deployed(role).items() if not name.startswith(UNUSED)},
        'OMI_ENV_STAGE': 'prod',
        'PROVIDER_MODE': 'offline',
        'BATCH_PIPELINE_NAMESPACE': NAMESPACE,
        'BUCKET_BATCH_PIPELINE': 'staging',
        'BUCKET_PRIVATE_CLOUD_SYNC': 'recordings',
        'BUCKET_AUDIO_DERIVED': 'derived',
        'BUCKET_AUDIO_CANONICAL_REGIONAL': 'canonical',
        'BUCKET_TEMPORAL_SYNC_LOCAL': 'temporal',
        'BUCKET_SPEECH_PROFILES': 'profiles',
        'ENCRYPTION_SECRET': SECRET,
        'ADMIN_KEY': ADMIN_KEY,
        'GO_BATCH_SESSION_EDGE_KEY': EDGE_KEY,
        'BATCH_PIPELINE_WORKER_AUDIENCE': ORIGIN,
        'BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT': WORKER,
        'BATCH_PIPELINE_API_URL': ORIGIN,
        'BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE': ORIGIN,
        'SYNC_TASKS_PROJECT': 'demo-bench',
        'SYNC_TASKS_LOCATION': 'us-central1',
        'SYNC_TASKS_INVOKER_SA': WORKER,
        'SYNC_TASKS_HANDLER_URL': ORIGIN + '/v2/sync-jobs/run',
        'SYNC_TASKS_OIDC_AUDIENCE': ORIGIN,
        'SYNC_BACKFILL_TASKS_HANDLER_URL': ORIGIN + '/v2/sync-jobs/run',
        'SYNC_BACKFILL_TASKS_OIDC_AUDIENCE': ORIGIN,
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL': ORIGIN + '/v1/conversation-finalization-jobs/run',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA': WORKER,
        'AUDIO_MERGE_TASKS_QUEUE': 'audio-merge',
        'AUDIO_MERGE_HANDLER_URL': ORIGIN + '/v2/audio-merge-jobs/run',
        'AUDIO_MERGE_OIDC_AUDIENCE': ORIGIN,
        'ACCOUNT_DELETION_HANDLER_URL': ORIGIN + '/v1/users/account-deletion/run',
        'STT_PRERECORDED_MODEL': 'parakeet',
        **_invented_keys(_runtime()['cloud_run']['services']['backend']['secrets']),
    }


def go_settings() -> dict[str, str]:
    values = yaml.safe_load((ROOT / 'backend-go/deploy/workerd/values-prod.yaml').read_text())
    chart = (ROOT / 'backend-go/deploy/workerd/templates/deployment.yaml').read_text()
    return {
        'OMI_ENV_STAGE': 'prod',
        'ENCRYPTION_SECRET': SECRET,
        'LEASE_SECONDS': '60',
        'GO_BATCH_SESSION_EDGE_KEY': EDGE_KEY,
        'GO_BATCH_SESSION_BUCKET': 'staging',
        'GO_BATCH_SESSION_NAMESPACE': NAMESPACE,
        'GO_BATCH_COMPUTE_AUDIENCE': ORIGIN,
        'GO_BATCH_COMPUTE_SUBJECT': '1',
        'GO_BATCH_PRIVACY_SUBJECT': '2',
        'GO_BATCH_SESSION_NATIVE_RECORD': values['intake']['nativeRecord'],
        # The bench has no paid vendor queue: a chunk the GPU cannot do stays with the GPU.
        'GO_BATCH_GPU_SECOND_TRANSCRIBER': 'off',
        **_invented_keys(re.findall(r'"(\w+)"', chart.split('range $key := list', 1)[1].split('}}', 1)[0])),
        'GO_BATCH_SESSION_SUMMARY_QUEUE': 'projects/demo-bench/locations/us-central1/queues/enrichment',
        'GO_BATCH_SESSION_SUMMARY_HANDLER': ORIGIN + '/v2/enrichment/run',
        'GO_BATCH_SESSION_SUMMARY_INVOKER': WORKER,
    }
