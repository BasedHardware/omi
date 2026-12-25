"""Credential refusal and deterministic single-use lifecycle fixture contracts."""

from concurrent.futures import ThreadPoolExecutor
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys
import io
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import PreconditionFailed

from testing.lifecycle_sim.clock import age_job_row, aged_job_fields
from testing.lifecycle_sim.faults import BoundaryFault, InjectedLifecycleFault, validate_fault_selector
from testing.lifecycle_sim.preflight import HermeticRefusal, preflight
from testing.lifecycle_sim import listener_faults
from testing.lifecycle_sim import run as simulator_runner
from testing.lifecycle_sim.storage import LifecycleBucket
from testing.lifecycle_sim.producers import CaptureRefused, begin_capture
from testing.listen_pusher_stack import run as stack_runner
from tests.support.lifecycle_state_table import ORDERING_RULES, durable_titling_rearm, ordering_holds


@pytest.fixture
def environment(tmp_path):
    return {
        'HOME': str(tmp_path / 'home'),
        'GOOGLE_CLOUD_PROJECT': 'demo-lifecycle-sim',
        'FIRESTORE_EMULATOR_HOST': '127.0.0.1:8081',
        'CLOUDSDK_CONFIG': str(tmp_path / 'config/gcloud'),
    }


def test_preflight_accepts_only_isolated_loopback(environment, tmp_path):
    preflight(tmp_path, environ=environment)


def test_lifecycle_ports_skip_parent_redis_before_it_binds(monkeypatch):
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:8081')
    monkeypatch.setenv('REDIS_DB_PORT', '45843')
    # The fourth probe would give the pusher the parent's still-unbound Redis port.
    candidates = [41001, 41002, 41003, 45843, 8081, 41004, 41005]
    probes = [Mock() for _ in candidates]
    for probe, port in zip(probes, candidates):
        probe.getsockname.return_value = ('127.0.0.1', port)
    monkeypatch.setattr(stack_runner.socket, 'socket', Mock(side_effect=probes))

    assert stack_runner._free_ports(5) == [41001, 41002, 41003, 41004, 41005]
    for probe in probes:
        probe.close.assert_called_once_with()


def test_isolated_children_bound_numerical_pools_after_dropping_ambient_environment(monkeypatch, tmp_path):
    limits = (
        'OMP_NUM_THREADS',
        'OPENBLAS_NUM_THREADS',
        'MKL_NUM_THREADS',
        'VECLIB_MAXIMUM_THREADS',
        'NUMEXPR_NUM_THREADS',
        'BLIS_NUM_THREADS',
    )
    for key in limits:
        monkeypatch.setenv(key, '128')
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:8081')
    monkeypatch.setattr(stack_runner.firestore, 'Client', Mock())
    child_env = stack_runner.Stack(tmp_path).env
    assert {key: child_env.get(key) for key in limits} == dict.fromkeys(limits, '1')


@pytest.mark.parametrize(
    'key,value',
    [
        ('GOOGLE_APPLICATION_CREDENTIALS', '/unopened/synthetic-key.json'),
        ('SERVICE_ACCOUNT_JSON', 'synthetic'),
        ('FIREBASE_AUTH_CREDENTIALS_PATH', '/unopened/synthetic.json'),
        ('GOOGLE_CLOUD_PROJECT', 'real-project'),
        ('GCLOUD_PROJECT', 'real-project'),
        ('FIREBASE_PROJECT_ID', 'real-project'),
        ('CLOUDSDK_AUTH_ACCESS_TOKEN_FILE', '/unopened/synthetic-token'),
        ('CLOUDSDK_CORE_PROJECT', 'real-project'),
        ('CLOUDSDK_CONFIG', '/outside-isolation'),
        ('FIRESTORE_EMULATOR_HOST', 'example.invalid:8081'),
        ('FIRESTORE_EMULATOR_HOST', '127.0.0.1.evil.invalid:8081'),
        ('FIRESTORE_EMULATOR_HOST', '127.0.0.1:0'),
        ('FIRESTORE_EMULATOR_HOST', ''),
    ],
)
def test_preflight_refuses_ambient_authority(environment, tmp_path, key, value):
    environment[key] = value
    with pytest.raises(HermeticRefusal):
        preflight(tmp_path, environ=environment)


@pytest.mark.parametrize('location', ['home/.config/gcloud', 'config/gcloud'])
def test_preflight_refuses_reachable_adc(environment, tmp_path, location):
    adc = tmp_path / location / 'application_default_credentials.json'
    adc.parent.mkdir(parents=True)
    adc.write_text('{}')
    with pytest.raises(HermeticRefusal, match='application default credentials'):
        preflight(tmp_path, environ=environment)


def test_runner_refuses_before_constructing_stack(monkeypatch, tmp_path):
    construct = Mock()
    monkeypatch.setattr(simulator_runner, 'Stack', construct)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'real-project')
    monkeypatch.setattr(sys, 'argv', ['simulator', '--scenarios-only', '--state-dir', str(tmp_path)])
    with pytest.raises(HermeticRefusal):
        simulator_runner.main()
    construct.assert_not_called()


def test_local_stream_upload_preserves_create_only_and_generation_fences(tmp_path):
    bucket = LifecycleBucket(tmp_path, 'synthetic-artifacts')
    blob = bucket.blob('synthetic.enc')
    blob.upload_from_file(io.BytesIO(b'encrypted-fixture'), if_generation_match=0)
    generation = blob.generation
    assert generation > 0
    assert blob.download_as_bytes(if_generation_match=generation) == b'encrypted-fixture'
    with pytest.raises(PreconditionFailed):
        blob.upload_from_file(io.BytesIO(b'replacement'), if_generation_match=0)
    with pytest.raises(PreconditionFailed):
        bucket.blob('synthetic.enc', generation=generation + 1).download_as_bytes()


@pytest.mark.parametrize('explicit', [False, True])
def test_runner_only_cleans_its_fresh_temporary_root(monkeypatch, tmp_path, explicit):
    root = tmp_path / 'state'
    root.mkdir()
    witness = root / 'caller-owned.txt'
    witness.write_text('preserve')
    outside = tmp_path / 'outside.txt'
    outside.write_text('outside')
    stack = Mock(env={})
    monkeypatch.setattr(simulator_runner, 'Stack', Mock(return_value=stack))
    monkeypatch.setattr(simulator_runner, 'preflight', Mock())
    monkeypatch.setattr(simulator_runner.tempfile, 'mkdtemp', Mock(return_value=str(root)))
    monkeypatch.setattr(simulator_runner.subprocess, 'run', Mock(return_value=SimpleNamespace(returncode=0)))
    arguments = ['--state-dir', str(root)] if explicit else []
    monkeypatch.setattr(sys, 'argv', ['simulator', '--scenarios-only', *arguments])
    assert simulator_runner.main() == 0
    if explicit:
        assert witness.read_text() == 'preserve'
    else:
        assert not root.exists()
    assert outside.read_text() == 'outside'
    stack.close.assert_called_once()


@pytest.mark.parametrize('failure', ['preflight', 'constructor'])
def test_runner_cleans_automatic_root_when_setup_refuses(monkeypatch, tmp_path, failure):
    root = tmp_path / 'owned'
    root.mkdir()
    monkeypatch.setattr(simulator_runner.tempfile, 'mkdtemp', Mock(return_value=str(root)))
    monkeypatch.setattr(sys, 'argv', ['simulator', '--scenarios-only'])
    monkeypatch.setattr(
        simulator_runner, 'preflight', Mock(side_effect=HermeticRefusal('refused') if failure == 'preflight' else None)
    )
    construct = Mock(side_effect=RuntimeError('constructor failed'))
    monkeypatch.setattr(simulator_runner, 'Stack', construct)
    with pytest.raises((HermeticRefusal, RuntimeError)):
        simulator_runner.main()
    assert not root.exists()
    if failure == 'preflight':
        construct.assert_not_called()


def test_relative_state_root_has_one_absolute_parent_child_identity(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    stack = Mock(env={})
    construct = Mock(return_value=stack)
    child = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(simulator_runner, 'Stack', construct)
    monkeypatch.setattr(simulator_runner, 'preflight', Mock())
    monkeypatch.setattr(simulator_runner.subprocess, 'run', child)
    monkeypatch.setattr(sys, 'argv', ['simulator', '--scenarios-only', '--state-dir', 'relative-state'])
    assert simulator_runner.main() == 0
    root = tmp_path / 'relative-state'
    construct.assert_called_once_with(root)
    assert child.call_args.kwargs['env']['LIFECYCLE_SIM_STATE_DIR'] == str(root)
    assert root.is_dir()


@pytest.mark.parametrize('only', [False, True])
def test_shell_routes_retained_diagnostics_to_its_own_subdirectory(tmp_path, only):
    """run.sh keeps the lifecycle sim's state and emulator logs under the caller's root.

    The emulator supervisor builds the inner command, so the shell's routing is
    observed through the `inner:` line it prints. Each attempt is additionally
    nested under `<state>/attempt-<n>`, so a retry never inherits a half-run
    lifecycle state; the lifecycle sim still gets its own `lifecycle-sim`
    subdirectory when the full gauntlet runs.
    """
    executables = tmp_path / 'bin'
    executables.mkdir()
    for name, body in {
        'java': 'exit 0',
        # Firebase never runs the generated inner script here: this test pins
        # the routing of the command, not the emulator's behaviour.
        'npx': 'exit 0',
    }.items():
        path = executables / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o700)
    state = tmp_path / 'caller state'
    script = Path(__file__).resolve().parents[2] / 'testing/listen_pusher_stack/run.sh'
    command = ['bash', str(script)] + (['--lifecycle-only'] if only else [])
    command += ['--keep', '--state-dir', str(state)]
    completed = subprocess.run(
        command,
        env=os.environ
        | {
            'PATH': str(executables) + os.pathsep + os.environ['PATH'],
            'TMPDIR': str(tmp_path),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    attempt_state = state / 'attempt-1'
    inner_lines = [line for line in completed.stdout.splitlines() if ' inner: ' in line]
    assert len(inner_lines) == 1, completed.stdout + completed.stderr
    assert '--state-dir' in inner_lines[0]
    lifecycle_command = shlex.split(inner_lines[0].split(' inner: ', 1)[1].split('&&')[-1])
    assert '--keep' in lifecycle_command
    assert lifecycle_command[lifecycle_command.index('--state-dir') + 1] == str(
        attempt_state if only else attempt_state / 'lifecycle-sim'
    )
    # Diagnostics stay under the caller's root instead of the emulator's temp dir.
    assert (state / 'emulator' / 'emulator-attempt-1.log').is_file()


def test_age_job_preserves_evidence_and_shifts_numeric_and_datetime_deadlines():
    stamp = datetime.fromtimestamp(1000, timezone.utc)
    row = {
        'enqueued_at': 1000.0,
        'available_at': 1060.0,
        'committed_at': stamp,
        'state': 'record_pending',
        'held_deadline_at': 2000.0,
        'held_expired_at': 1000.0,
    }
    ref = Mock()
    ref.get.return_value.to_dict.return_value = row
    updates = age_job_row(ref, 120)
    assert updates == {
        'enqueued_at': 880.0,
        'available_at': 940.0,
        'committed_at': datetime.fromtimestamp(880, timezone.utc),
        'held_deadline_at': 1880.0,
        'held_expired_at': 880.0,
    }
    ref.update.assert_called_once_with(updates)
    assert row['enqueued_at'] == 1000.0
    assert 'state' not in updates


@pytest.mark.parametrize('seconds', [-1, float('inf'), float('nan')])
def test_age_refuses_invalid_elapsed_time(seconds):
    with pytest.raises(ValueError):
        aged_job_fields({'enqueued_at': 1000}, seconds)


@pytest.mark.parametrize('row', [None, {'state': 'record_pending'}])
def test_age_refuses_absent_or_unclocked_jobs(row):
    reference = Mock()
    reference.get.return_value.to_dict.return_value = row
    with pytest.raises(ValueError):
        age_job_row(reference, 60)
    reference.update.assert_not_called()


@pytest.mark.parametrize('boundary', ['seal', 'register', 'admit'])
def test_fault_targets_one_operation_once_even_when_concurrent(boundary):
    fault = BoundaryFault(boundary, 'synthetic', 'capture')
    fault.check(boundary, 'other', 'capture')
    fault.check(boundary, 'synthetic', 'other')

    def attempt(_):
        try:
            fault.check(boundary, 'synthetic', 'capture')
        except InjectedLifecycleFault:
            return 1
        return 0

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert sum(executor.map(attempt, range(12))) == 1
    assert fault.fired


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['seal', 'register', 'admit'])
async def test_listener_installer_fails_the_real_callsite_once(monkeypatch, tmp_path, boundary):
    seal, register, admit = Mock(return_value=None), Mock(return_value=True), AsyncMock(return_value='admitted')
    monkeypatch.setattr(listener_faults.record_audio, 'seal_record_audio', seal)
    monkeypatch.setattr(listener_faults.live, 'register_recording', register)
    monkeypatch.setattr(listener_faults.finalizer, 'register_recording', register)
    monkeypatch.setattr(listener_faults.live, 'admit_recording', admit)
    selector = {'phase': boundary, 'uid': 'synthetic', 'conversation_id': 'capture'}
    listener_faults.install_boundary_fault(selector, state_dir=tmp_path)
    if boundary == 'seal':
        with pytest.raises(InjectedLifecycleFault):
            listener_faults.record_audio.seal_record_audio('synthetic', 'capture')
        listener_faults.record_audio.seal_record_audio('synthetic', 'capture')
        seal.assert_called_once_with('synthetic', 'capture')
    elif boundary == 'register':
        with pytest.raises(InjectedLifecycleFault):
            listener_faults.finalizer.register_recording('synthetic', {'id': 'capture'})
        listener_faults.live.register_recording('synthetic', {'id': 'capture'})
        register.assert_called_once_with('synthetic', {'id': 'capture'})
    else:
        pending = {'owner_id': 'synthetic', 'conversation_id': 'capture'}
        with pytest.raises(InjectedLifecycleFault):
            await listener_faults.live.admit_recording(None, pending)
        assert await listener_faults.live.admit_recording(None, pending) == 'admitted'
        admit.assert_awaited_once_with(None, pending)
    events = [json.loads(line) for line in (tmp_path / 'recording_lifecycle_fault.jsonl').read_text().splitlines()]
    assert events == [{'event': 'write_failed', 'scope': 'conversation', **selector}]


def test_boundary_selector_refuses_to_silently_widen_a_session_scope():
    with pytest.raises(ValueError, match='exactly'):
        listener_faults.install_boundary_fault(
            {'phase': 'seal', 'uid': 'synthetic', 'conversation_id': 'capture', 'recording_session_id': 'session'}
        )


@pytest.mark.parametrize(
    'phase', ['seal', 'register', 'admit', 'in_progress', 'processing', 'completed', 'failed', 'discarded']
)
def test_selector_preserves_conversation_and_legacy_session_identity(phase):
    selector = {'uid': 'synthetic', 'conversation_id': 'capture', 'phase': phase}
    if phase not in {'seal', 'register', 'admit'}:
        selector['recording_session_id'] = 'session'
    validate_fault_selector(selector)
    if 'recording_session_id' in selector:
        selector.pop('recording_session_id')
    else:
        selector['recording_session_id'] = 'session'
    with pytest.raises(ValueError, match='exactly'):
        validate_fault_selector(selector)


@pytest.mark.asyncio
async def test_producer_driver_reserves_inflight_capacity_and_duplicate_identity():
    entered, release = asyncio.Event(), asyncio.Event()

    class Barrier:
        def __init__(self, _uid):
            self.upload_sessions = {}

        async def begin_recording(self, cid):
            entered.set()
            await release.wait()
            self.upload_sessions[cid] = 'synthetic token'

    barriers = {}
    first = asyncio.create_task(begin_capture(barriers, 'synthetic-lifecycle-a', 'first', make_barrier=Barrier))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(CaptureRefused):
            await begin_capture(barriers, 'synthetic-lifecycle-a', 'first', make_barrier=Barrier)
        barriers.update({str(index): object() for index in range(3)})
        with pytest.raises(CaptureRefused):
            await begin_capture(barriers, 'synthetic-lifecycle-b', 'fifth', make_barrier=Barrier)
    finally:
        release.set()
        await first
    assert len(barriers) == 4


@pytest.mark.asyncio
async def test_cancelled_producer_driver_releases_its_inflight_reservation():
    entered = asyncio.Event()

    class Barrier:
        async def begin_recording(self, _cid):
            entered.set()
            await asyncio.Event().wait()

    barriers = {}
    task = asyncio.create_task(
        begin_capture(barriers, 'synthetic-lifecycle-a', 'capture', make_barrier=lambda uid: Barrier())
    )
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not barriers


@pytest.mark.asyncio
async def test_cancelled_old_producer_preserves_a_replacement_reservation():
    entered = asyncio.Event()

    class Barrier:
        async def begin_recording(self, _cid):
            entered.set()
            await asyncio.Event().wait()

    barriers = {}
    task = asyncio.create_task(
        begin_capture(barriers, 'synthetic-lifecycle-a', 'capture', make_barrier=lambda uid: Barrier())
    )
    await asyncio.wait_for(entered.wait(), 1)
    replacement = object()
    barriers['capture'] = replacement
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert barriers['capture'] is replacement


@pytest.mark.parametrize('source', ['backend/utils/fair_use.py', 'backend/database/fair_use.py'])
def test_fair_use_changes_select_generated_ladder_properties(source):
    backend = Path(__file__).resolve().parents[2]
    selector = runpy.run_path(str(backend / 'scripts/select_backend_unit_tests.py'))
    selected, _ = selector['tests_for_changed_paths']([source], selector['discover_all_tests']())
    assert 'tests/unit/test_lifecycle_ladder_properties.py' in selected


def test_late_result_contract_rejects_a_pending_outbox_without_an_increment():
    before = {'version': 7, 'task_token': 'synthetic-wake', 'due_at': 123.0}
    row = {'record_lane_owner': 'batch_live_v1', 'finalization_status': 'completed'}
    assert not ordering_holds(
        ORDERING_RULES[0],
        row,
        completed_before_results=True,
        batch_result_count=1,
        rearm_on_result_commit=durable_titling_rearm(before, dict(before)),
    )
    assert ordering_holds(
        ORDERING_RULES[0],
        row,
        completed_before_results=True,
        batch_result_count=1,
        rearm_on_result_commit=durable_titling_rearm(before, {**before, 'version': 8}),
    )
