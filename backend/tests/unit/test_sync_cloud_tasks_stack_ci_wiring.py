"""Static wiring contract for the blocking Sync Cloud Tasks stack gauntlet.

Behavior is proved by the emulator stack itself.  This test prevents its
package script, high-risk workflow contract, or blocking CI job from silently
disconnecting.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from google.cloud import tasks_v2
from google.protobuf import duration_pb2
from testing.sync_cloud_tasks_stack.cloud_tasks import CloudTasksRecorder
from utils.cloud_tasks import DISPATCH_DEADLINE_SECONDS, SYNC_JOB_TASK_PAYLOAD_KEYS

_REPO_ROOT = Path(__file__).resolve().parents[3]

# Keep in lockstep with test_listen_pusher_stack_ci_wiring: unbounded apt-get is
# the hang that previously burned this job's timeout, and the install must not
# read the runner's own apt sources - ubuntu-26.04 image 20261207.23.1 can boot
# with an empty /etc/apt/sources.list.d/ubuntu.sources
# (actions/runner-images#15501), which fails the install with "no installation
# candidate". Each step generates its source list and passes an apt config that
# disables /etc/apt/sources.list.d.
_APT_ACQUIRE_BOUNDS = '-o Acquire::Retries=3 -o Acquire::http::Timeout=10 -o Acquire::https::Timeout=10'
_REDIS_APT_CONFIG = '-c "$RUNNER_TEMP/redis-apt.conf"'
_REDIS_APT_UPDATE = f'sudo apt-get {_REDIS_APT_CONFIG} {_APT_ACQUIRE_BOUNDS} update'
_REDIS_APT_INSTALL = (
    f'sudo env DEBIAN_FRONTEND=noninteractive apt-get {_REDIS_APT_CONFIG} '
    f'{_APT_ACQUIRE_BOUNDS} install --yes redis-server'
)


def test_concurrent_lease_probe_holds_stt_instead_of_deferred_full_processing():
    """Execute the provider leaf: hold policy may defer the full note processor."""
    source = _REPO_ROOT / 'backend/testing/sync_cloud_tasks_stack/app.py'
    tree = ast.parse(source.read_text())
    provider = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_local_prerecorded')
    events = []
    namespace = {
        'Any': object,
        'os': SimpleNamespace(getenv=lambda name, default: default),
        '_wait_for_stt_gate': lambda job_id: events.append(('gate', job_id)),
        'write_event': lambda channel, row: events.append((row['event'], row['job_id'])),
    }
    exec(compile(ast.Module(body=[provider], type_ignores=[]), str(source), 'exec'), namespace)
    namespace['_local_prerecorded']('http://local/opaque-job')
    assert events == [('gate', 'opaque-job'), ('stt_completed', 'opaque-job')]
    processor = next(
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_local_process_conversation'
    )
    assert not any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == '_wait_for_stt_gate'
        for n in ast.walk(processor)
    )


def test_sync_cloud_tasks_stack_gauntlet_has_a_deterministic_hermetic_ci_job() -> None:
    workflow = (_REPO_ROOT / '.github' / 'workflows' / 'backend-hermetic-e2e.yml').read_text(encoding='utf-8')
    package = json.loads((_REPO_ROOT / 'package.json').read_text(encoding='utf-8'))
    contracts = json.loads((_REPO_ROOT / 'backend' / 'testing' / 'workflow_contracts.json').read_text(encoding='utf-8'))

    assert '  sync-cloud-tasks-stack-gauntlet:' in workflow
    job = workflow.split('  sync-cloud-tasks-stack-gauntlet:\n', 1)[1].split(
        '\n  replay-harness-phase0a-gauntlet:\n', 1
    )[0]

    # 25 minutes of work plus the 5-minute checkout hydration recovery; the
    # listen gauntlet test pins the same ceiling for its twin job.
    assert 'timeout-minutes: 30' in job
    assert 'needs: scope' in job
    assert "github.event_name != 'merge_group' && (needs.scope.outputs.applies == 'true'" in job
    assert 'uses: actions/setup-python@v6' in job
    assert 'uses: astral-sh/setup-uv@6ee6290f1cbc4156c0bdd66691b2c144ef8df19a' in job
    assert 'uv venv .venv' in job
    assert 'uv pip sync pylock.toml --python .venv/bin/python' in job
    assert 'uses: actions/setup-node@v7' in job
    assert "node-version: '22'" in job
    assert 'cache-dependency-path: package-lock.json' in job
    assert 'npm ci --ignore-scripts' in job
    assert 'uses: actions/setup-java@v5' in job
    assert "java-version: '21'" in job
    assert _REDIS_APT_UPDATE in job
    assert _REDIS_APT_INSTALL in job
    assert 'Dir::Etc::sourceparts "-"' in job
    assert 'timeout-minutes: 5' in job
    assert 'npm run test:sync-cloud-tasks-stack:emulator' in job

    assert package['scripts']['test:sync-cloud-tasks-stack:emulator'] == 'backend/testing/sync_cloud_tasks_stack/run.sh'
    run_script = (_REPO_ROOT / 'backend' / 'testing' / 'sync_cloud_tasks_stack' / 'run.sh').read_text(encoding='utf-8')
    assert 'websocketPort' in run_script
    run_py = (_REPO_ROOT / 'backend' / 'testing' / 'sync_cloud_tasks_stack' / 'run.py').read_text(encoding='utf-8')
    assert 'def _free_ports(count: int) -> list[int]:' in run_py
    # SO_REUSEADDR on a probe waives the exclusive bind that makes the
    # reservation meaningful; a probe must hold the port alone.
    assert 'SO_REUSEADDR' not in run_py
    assert 'ports = _free_ports(3)' in run_py
    assert 'self.redis_port = ports[0]' in run_py
    assert 'self.admission_port = ports[1]' in run_py
    assert 'self.worker_port = ports[2]' in run_py

    sync_contract = next(contract for contract in contracts['workflows'] if contract['id'] == 'sync_cloud_tasks')
    assert 'backend/testing/sync_cloud_tasks_stack/**' in sync_contract['sources']
    assert 'tests/unit/test_sync_cloud_tasks_stack_ci_wiring.py' in sync_contract['tests']


@pytest.mark.parametrize('archived', [False, True])
def test_gauntlet_recorder_shares_the_production_task_payload_schema(monkeypatch, tmp_path, archived) -> None:
    """The recorder must accept every durable field admission can enqueue."""
    handler_url = 'http://127.0.0.1:39123/v2/sync-jobs/run'
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'test-project')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'us-central1')
    monkeypatch.setenv('SYNC_TASKS_QUEUE', 'sync-jobs')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', handler_url)
    monkeypatch.setenv('SYNC_TASKS_OIDC_AUDIENCE', handler_url)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@test-project.iam.gserviceaccount.com')
    monkeypatch.setenv('OMI_SYNC_STACK_STATE_DIR', str(tmp_path))

    payload = {key: None for key in SYNC_JOB_TASK_PAYLOAD_KEYS}
    payload.update(
        {
            'schema_version': 1,
            'job_id': 'job-1',
            'raw_blob_paths': ['gs://sync/job-1.opus'],
        }
    )
    if archived:
        payload['raw_capture_paths'] = ['raw-sync/synthetic/source/digest.bin.enc']
    recorder = CloudTasksRecorder()
    task = tasks_v2.Task(
        name=recorder.task_path('test-project', 'us-central1', 'sync-jobs', 'job-1'),
        http_request=tasks_v2.HttpRequest(
            http_method=tasks_v2.HttpMethod.POST,
            url=handler_url,
            headers={'Content-Type': 'application/json'},
            body=json.dumps(payload).encode('utf-8'),
            oidc_token=tasks_v2.OidcToken(
                service_account_email='invoker@test-project.iam.gserviceaccount.com',
                audience=handler_url,
            ),
        ),
        dispatch_deadline=duration_pb2.Duration(seconds=DISPATCH_DEADLINE_SECONDS),
    )

    assert (
        recorder.create_task(parent=recorder.queue_path('test-project', 'us-central1', 'sync-jobs'), task=task) is task
    )
    assert recorder._tasks['job-1'].body == payload


def test_sync_cloud_tasks_stack_free_ports_are_strictly_distinct_and_bindable() -> None:
    import socket

    def _free_ports(count: int) -> list[int]:
        probes = []
        ports = []
        try:
            for _ in range(count):
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                probe.bind(('127.0.0.1', 0))
                probes.append(probe)
                ports.append(int(probe.getsockname()[1]))
            return ports
        finally:
            for probe in probes:
                probe.close()

    ports = _free_ports(3)
    assert len(ports) == 3
    assert len(set(ports)) == 3
    assert all(isinstance(p, int) and p > 1024 for p in ports)

    sockets = []
    try:
        for p in ports:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(('127.0.0.1', p))
            sockets.append(s)
    finally:
        for s in sockets:
            s.close()
