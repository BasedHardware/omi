"""Run the pinned synthetic R7 measurement against local emulators."""

import argparse
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import importlib
import json
import logging
import os
from pathlib import Path
from runpy import run_path
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

FROZEN = 'b6f42614d538a82016f16ced72c73bc0aef81100'
CORPUS = '283a521f0dda1c16dc250bf57650ae222773f5f5453d7d4d941ff461907b1318'
MATCHED_UNREADABLE_ENV = 'OMI_REPLAY_MATCHED_UNREADABLE'
SETTINGS = {
    'paired_lifecycle': True,
    'gateway_v2': True,
    'automatic_profile_refresh': True,
    'firestore_meter_before_database': True,
}


def candidate_lifecycle(raw_cases, cases, binary, database, key, backend, diag):
    metrics = importlib.import_module('testing.finalization_replay.metrics')
    if 'database._client' in sys.modules:
        raise RuntimeError('Firestore meter must be installed before database imports')
    metrics.install_firestore_meter()
    providers = importlib.import_module('testing.finalization_replay.providers')
    client = diag.firestore.Client(
        project=f'demo-sync-replay-{uuid4().hex[:12]}', credentials=diag.AnonymousCredentials()
    )
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
    with ExitStack() as cleanup, providers.provider_server() as server:
        cleanup.callback(client.close)
        cleanup.callback(diag._clear, client)
        url = f'http://127.0.0.1:{server.server_port}'
        state_module = importlib.import_module('testing.finalization_replay.state')
        states = [state_module.CaseState(client, case) for case in cases]
        if len({state.uid for state in states}) != len(states):
            raise ValueError('each case needs its own replay uid')
        for state, raw_case in zip(states, raw_cases, strict=True):
            state.raw_case = raw_case
            state.replay_matched_case040 = os.environ.get(MATCHED_UNREADABLE_ENV) == '1'
            byok: dict[str, bool | datetime] = {'active': bool(raw_case.get('own_key'))}
            if byok['active']:
                byok['last_seen_at'] = datetime.now(timezone.utc)
            state.user.set(
                {
                    # Match the frozen Python owner seed. The archived
                    # conversation retains its independent protection level.
                    'data_protection_level': 'standard',
                    'byok': byok,
                }
            )
            state.seed_app_catalog(url)
            state.replay_fence = state.case.get('delete_before_worker_read', False)
            state.replay_erase = state.case.get('erase_after', False)
            state.compare_full_derived_documents = True
        seeded = state_module.seeded_token_hashes(client)
        for state in states:
            state.seeded_token_hashes = seeded
        with (
            patch.object(diag.store_fixtures, '_emulator_client', lambda: client),
            diag.replay_environment(diag._ReplayKey(key, client.project, url)),
            providers.allow_provider_port(server.server_port, connect, connect_ex),
        ):
            diag.tiktoken.encoding_for_model('text-embedding-3-large')
            redis_db = sys.modules['database.redis_db']
            with (
                diag.fakeredis.FakeRedis() as redis,
                patch.object(redis_db, 'r', redis),
                patch.object(redis_db, 'create_bounded_redis_client', lambda *_a, **_kw: redis),
            ):
                runtime = importlib.import_module('testing.finalization_replay.ordinary_sync_runtime')
                bridge = importlib.import_module('testing.finalization_replay.gateway_bridge')
                if not runtime.ai_profile_refresh.automatic_refresh_enabled():
                    raise RuntimeError('candidate automatic profile refresh is disabled')
                with bridge.gateway_bridge(client, server, connect, connect_ex) as gateway:
                    return runtime.run_cases(
                        states,
                        'go',
                        binary,
                        database,
                        key,
                        backend,
                        server,
                        client,
                        url,
                        bridge=gateway,
                        held_transport=(connect, connect_ex),
                    )


def align_frozen_scope_seed(cases):
    for case in cases:
        if case['name'] != 'revision-two-segment-transcript':
            continue
        first, tail = case['document']['transcript_segments']
        capture = case.get('conversation_id', case['name'])
        speaker_id = first.get('speaker_id', 0)
        if first.get('speaker_id_scope') or tail.get('speaker_id_scope'):
            raise ValueError('case 037 seed already has speaker scope provenance')
        # Both fresh serving controls retain the first revision as a legacy
        # segment, then append the new, unscoped tail at revision two.
        first['speaker_id_scope'] = ':'.join(('legacy-conversation', capture, str(speaker_id)))


def run_frozen_lifecycle(diag, cases, side, binary, database, backend, state_type, metrics):
    align_frozen_scope_seed(cases)
    assignment = run_path(str(Path(__file__).with_name('r7_assignment.py')))
    case_name = assignment['UNREADABLE_SCOPE_CASE']
    scope_witness = assignment['scope_witness']
    seed = state_type.seed
    witness = {}

    def observe_seed(state, provider_url):
        seed(state, provider_url)
        if state.case['name'] == case_name:
            with metrics.suspend_meter():
                if os.environ.get(MATCHED_UNREADABLE_ENV) == '1':
                    _, witness['matched_unreadable'] = assignment['seed_matched_unreadable'](state)
                witness['seed'] = scope_witness(state.conversation.get().to_dict() or {})

    with patch.object(state_type, 'seed', observe_seed):
        results = diag._run_side(cases, side, binary, database, diag.DEFAULT_TEST_KEY, backend, SETTINGS)
    for result in results:
        if result['name'] == case_name and side in result:
            result[side]['scope_witness'] = witness
    return results


def run_child(backend, side, phase, binary):
    # -I drops the caller's cwd, PYTHONPATH and user site. There is only one
    # product backend root in this process, even for Python imports on Go's side.
    sys.path.insert(0, str(backend))
    diag = importlib.import_module('testing.finalization_replay.ordinary_sync_diag')
    diag.emulator_endpoint()
    raw_cases = diag.read_corpus(sys.stdin.buffer.read())
    logging.disable(logging.CRITICAL)

    # Send service chatter to stderr so stdout remains a single JSON value.
    with redirect_stdout(sys.stderr):
        if phase == 'assignment':
            assignment = run_path(str(Path(__file__).with_name('r7_assignment.py')))
            result = assignment['measure_assignment'](raw_cases, side)
        else:
            cases = diag._stored_sync_cases(raw_cases, paired_lifecycle=True)
            privacy = run_path(str(Path(__file__).with_name('r7_privacy_trace.py')))
            metrics = importlib.import_module('testing.finalization_replay.metrics')
            state = importlib.import_module('testing.finalization_replay.state')
            with (
                diag.replay_database(os.environ['TEST_DATABASE_URL']) as database,
                privacy['observe_python'](metrics, state.CaseState) as annotate_privacy,
            ):
                if side == 'python':
                    result = run_frozen_lifecycle(
                        diag, cases, side, binary, database, backend, state.CaseState, metrics
                    )
                else:
                    result = candidate_lifecycle(
                        raw_cases, cases, binary, database, diag.DEFAULT_TEST_KEY, backend, diag
                    )
                annotate_privacy(result, side)
    json.dump(result, sys.stdout, ensure_ascii=True, allow_nan=False)


def run_process(backend, side, phase, binary, payload, env, output):
    args = [sys.executable, '-IB', __file__, '--child', str(backend), side, phase, str(binary)]
    with (output / f'{side}-{phase}.log').open('xb') as log:
        process = subprocess.Popen(
            args, cwd=backend, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log
        )
        try:
            data, _ = process.communicate(payload, timeout=700)
            if process.returncode:
                raise RuntimeError(f'{side} {phase} exited {process.returncode}. See {log.name}')
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    return json.loads(data)


def digest_files(root, names):
    return {name: sha256((root / name).read_bytes()).hexdigest() for name in names}


def write_json(path, value):
    with path.open('x', encoding='utf-8') as output:
        json.dump(value, output, indent=2, allow_nan=False)
        output.write('\n')


def write_stock_observations(path, observations, commit, corpus_digest):
    diagnostic_fields = {
        'gateway_r7',
        'replay_entrypoints',
        'held_assignment',
        'scope_witness',
        'firestore_read_sources',
        'batch_privacy_operation_sources',
        'privacy_memo_witness',
        # The frozen Python runner retains these historical episode-attach diagnostics.
        'episode_attach_memo_expected',
        'episode_attach_memo_failure_reason',
        'episode_attach_memo_valid',
    }
    cases = []
    for case in observations:
        stock = {'name': case['name'], 'errors': case['errors']}
        for side in ('python', 'go'):
            if side not in case:
                continue
            view = {key: value for key, value in case[side].items() if key not in diagnostic_fields}
            if before := view.get('before_erasure'):
                view['before_erasure'] = {key: value for key, value in before.items() if key not in diagnostic_fields}
            if side == 'python':
                assignment = case.get('assignment', {}).get(side) or {}
            else:
                assignment = case[side].get('held_assignment') or {}
            if (checkpoint := assignment.get('assignment_index')) is not None:
                view['assignment_index_checkpoint'] = checkpoint
            stock[side] = view
        cases.append(stock)

    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as output:
        json.dump(
            {'commit_sha': commit, 'corpus_sha256': corpus_digest, 'cases': cases}, output, indent=2, allow_nan=False
        )
        output.write('\n')


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def build_workerd(module, work):
    # Attach read attribution to the existing test connection without adding a
    # production Docstore option or modifying any file in the serving tree.
    test = module / 'cmd/workerd/ordinary_sync_replay_test.go'
    source = test.read_text()
    original = 'docs, err := docstore.Open(t.Context(), docstore.Config{Project: input.Project, Emulator: emulator})'
    if source.count(original) != 1:
        raise ValueError('Workerd replay test connection changed. Update the R7 meter binding.')
    instrumented = work / test.name
    instrumented.write_text(
        source.replace(
            original,
            't.Setenv("FIRESTORE_EMULATOR_HOST", "")\n\tdocs, err := docstore.OpenR7ReplayMeter(t.Context(), input.Project, emulator)',
        )
    )
    transport = work / 'r7_replay_meter.go'
    transport.write_bytes((module / 'tools/replay/r7-docstore.go.txt').read_bytes())
    overlay = work / 'overlay.json'
    write_json(
        overlay,
        {
            'Replace': {
                str(test): str(instrumented),
                str(module / 'internal/platform/docstore' / transport.name): str(transport),
            }
        },
    )
    binary = work / 'workerd.test'
    subprocess.run(
        [
            'go',
            'test',
            '-overlay',
            str(overlay),
            '-tags',
            'omi_r7_replay_meter',
            '-c',
            '-o',
            str(binary),
            './cmd/workerd',
        ],
        cwd=module,
        check=True,
    )
    return binary


def run(args):
    repo = Path(git(Path(__file__).resolve().parent, 'rev-parse', '--show-toplevel'))
    backend = repo / 'backend'
    candidate = git(repo, 'rev-parse', 'HEAD')
    if git(repo, 'rev-parse', '--verify', f'{FROZEN}^{{commit}}') != FROZEN:
        raise ValueError('frozen revision is unavailable')
    payload = args.corpus.read_bytes()
    if sha256(payload).hexdigest() != CORPUS:
        raise ValueError('expected the archived 42-case synthetic corpus by SHA-256')
    serving_paths = (
        'backend',
        'backend-go',
        ':(exclude)backend/testing/finalization_replay',
        ':(exclude)backend-go/tools/replay',
        ':(exclude)backend-go/cmd/workerd/ordinary_sync_replay_test.go',
    )
    if git(repo, 'status', '--porcelain', '--untracked-files=all', '--', *serving_paths):
        raise ValueError('candidate serving files must match the reported Git revision')
    args.output.mkdir(mode=0o700)
    env = {
        key: os.environ[key]
        for key in ('PATH', 'TMPDIR', 'FIRESTORE_EMULATOR_HOST', 'TEST_DATABASE_URL', 'TIKTOKEN_CACHE_DIR')
        if key in os.environ
    }
    env['NO_PROXY'] = env['no_proxy'] = '*'
    if args.matched_case040:
        env[MATCHED_UNREADABLE_ENV] = '1'
    with TemporaryDirectory(prefix='omi-r7-') as directory:
        work = Path(directory)
        archive = work / 'frozen.tar'
        subprocess.run(
            [
                'git',
                '-C',
                str(repo),
                'archive',
                '-o',
                str(archive),
                FROZEN,
                'backend',
                'backend-go/tools/replay/r7-manifest.json',
            ],
            check=True,
        )
        subprocess.run(['tar', '-xf', str(archive), '-C', str(work)], check=True)
        binary = build_workerd(repo / 'backend-go', work)
        amendment = repo / 'backend-go/tools/replay/r7-manifest-entrypoint.patch'
        subprocess.run(['git', 'apply', str(amendment)], cwd=work, check=True)
        manifest = json.loads((work / 'backend-go/tools/replay/r7-manifest.json').read_text())
        if manifest['corpus_sha256'] != CORPUS or manifest['settings'] != SETTINGS:
            raise ValueError('R7 settings or corpus digest differ from the frozen manifest')
        report_tools = importlib.import_module('testing.finalization_replay.r7_report')

        with binary.open('rb') as source:
            harness = Path('testing/finalization_replay')
            bridge_files = (
                'gateway_bridge.py',
                'gateway_v2.py',
                'ordinary_sync_diag.py',
                'ordinary_sync_runtime.py',
                'providers.py',
            )
            provenance = {
                'bridge_revision': FROZEN,
                'python_revision': FROZEN,
                'worker_revision': candidate,
                'candidate_gateway_revision': candidate,
                'corpus_sha256': CORPUS,
                'bridge_source_sha256': digest_files(work / 'backend' / harness, bridge_files),
                'candidate_bridge_source_sha256': digest_files(backend / harness, bridge_files),
                'privacy_accounting_source_sha256': digest_files(
                    backend / harness, ('r7_assignment.py', 'r7_report.py')
                ),
                'held_driver_sha256': sha256((backend / harness / 'r7_held.py').read_bytes()).hexdigest(),
                'workerd_test_source_sha256': sha256(
                    (repo / 'backend-go/cmd/workerd/ordinary_sync_replay_test.go').read_bytes()
                ).hexdigest(),
                'manifest_amendment_sha256': sha256(amendment.read_bytes()).hexdigest(),
                'worker_binary_sha256': file_digest(source, 'sha256').hexdigest(),
                'replay_settings': SETTINGS,
                'hold': 'on',
                'provider_mode': 'loopback_fixture',
                'go_admission': {'enabled': False, 'allowlist': []},
            }
        sides = {'python': work / 'backend', 'go': backend}
        assignments = {
            side: run_process(root, side, 'assignment', binary, payload, env, args.output)
            for side, root in sides.items()
        }
        assignment = report_tools.assignment_report(assignments)
        write_json(args.output / 'assignment.json', provenance | assignment)
        observations = report_tools.pair_cases(
            {
                side: run_process(root, side, 'lifecycle', binary, payload, env, args.output)
                for side, root in sides.items()
            },
            assignment['cases'],
        )
        write_json(
            args.output / 'assignment-index.json', provenance | report_tools.assignment_index_report(observations)
        )
        report = report_tools.gateway_report(observations, manifest['entrypoint_contract'])
        if args.matched_case040:
            case = next(case for case in observations if case['name'] == 'unreadable-ciphertext-dead-letters')
            if case['errors']:
                raise RuntimeError(f"case 040 matched fixture failed: {case['errors']}")
            python_witness = case['python']['scope_witness']['matched_unreadable']
            go_witness = case['go']['held_assignment']['scope_witness']['matched_unreadable']
            if python_witness != go_witness:
                raise RuntimeError('case 040 readable pre-fault rows differed')
            write_json(args.output / 'case040-matched-prefault.json', provenance | python_witness)
        write_json(args.output / 'gateway-r7.json', provenance | report)
        for case in observations:
            for side in sides:
                case.get(side, {}).pop('gateway_r7', None)
        write_json(args.output / 'observations.json', provenance | {'cases': observations})
        write_stock_observations(args.output / 'stock-observations.json', observations, candidate, CORPUS)
        print(
            f"Assignment {assignment['status']} ({len(assignment['cases'])} cases). "
            f"Gateway measurement {report['measurement_status']} ({len(report['cases'])} cases). "
            f"Entrypoint audit {report['entrypoint_audit']}."
        )
        print('Privacy-document reads/writes/deletes (old -> new)')
        for row in report['cases']:
            for checkpoint, data in row.get('privacy_document', {}).items():
                if checkpoint == 'memo_witness':
                    for phase in ('assignment_phase', 'lifecycle_phase'):
                        evidence = '  '.join(f'{side}: {witness[phase]}' for side, witness in data.items())
                        print(f"{row['case']} {phase} memo rotations observed  {evidence}")
                    continue
                evidence = '  '.join(
                    f"{side}: {'/'.join(map(str, counts['old'].values()))} -> {'/'.join(map(str, counts['new'].values()))}"
                    for side, counts in data.items()
                )
                print(f"{row['case']} {checkpoint}  {evidence}")
        return (
            0
            if (
                assignment['status'] == 'pass'
                and report['complete_pairs'] == len(report['cases'])
                and report['entrypoint_audit'] == 'pass'
            )
            else 2
        )


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--child':
        backend, side, phase, binary = sys.argv[2:]
        run_child(Path(backend), side, phase, Path(binary))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument(
        '--matched-case040',
        action=argparse.BooleanOptionalAction,
        default=True,
        help='start the unreadable fault from the same readable business row in both lanes',
    )
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    return run(parser.parse_args())


def _terminate(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, _terminate)
    sys.exit(main())
