"""Run the pinned offline batch corpus, comparing A/A or a local candidate."""

import argparse
import hashlib
from http.client import HTTPException
import json
import logging
from pathlib import Path
import signal
import subprocess
import tempfile

from testing.sync_cloud_tasks_stack.isolation import install_no_egress_guard

REPLAY = Path(__file__).resolve().parents[1]
ROOT = REPLAY.parents[2]


def cases_for(tier):
    manifest = json.loads((REPLAY / 'corpus/manifest.json').read_bytes())
    if manifest['version'] != 1:
        raise ValueError('unsupported corpus manifest')
    for relative, pin in manifest['fixtures'].items():
        path = (REPLAY / relative).resolve()
        if not path.is_relative_to(REPLAY / 'fixtures') or hashlib.sha256(path.read_bytes()).hexdigest() != pin:
            raise ValueError('fixture digest mismatch')
    cases = []
    for relative, pin in sorted(manifest['cases'].items()):
        if not relative.startswith(f'{tier}/'):
            continue
        path = (REPLAY / 'corpus' / relative).resolve()
        if not path.is_relative_to(REPLAY / 'corpus' / tier):
            raise ValueError('invalid case path')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError('case digest mismatch')
        case = json.loads(raw)
        if case['version'] != 1 or case['tier'] != tier:
            raise ValueError('invalid case version or tier')
        cases.append(case)
    if not cases:
        raise ValueError('no pinned cases for selected tier')
    return cases


def compare_streams(comparator, left, right, sha, *, final=False, require_budget=False):
    with tempfile.TemporaryDirectory(prefix='batch-replay-compare-') as temporary:
        directory = Path(temporary)
        left_path, right_path = directory / 'left.jsonl', directory / 'right.jsonl'
        report = directory / 'report.json'
        left_path.write_bytes(left)
        right_path.write_bytes(right)
        process = subprocess.run(
            [
                str(comparator),
                '-python',
                str(left_path),
                '-go',
                str(right_path),
                '-output',
                str(report),
                '-commit',
                sha,
                *(['-final'] if final else []),
                *(['-require-firestore-budget'] if require_budget else []),
            ],
            cwd=directory,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        if process.returncode not in (0, 1):
            raise ValueError('Go comparator failed')
        result = json.loads(report.read_bytes())
    if result['input_error']:
        raise ValueError('Go comparator rejected replay input')
    return result['gate_count']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--aa', action='store_true')
    mode.add_argument('--candidate', type=Path)
    parser.add_argument('--final', action='store_true', help='compare the quiet final state')
    parser.add_argument('--comparator', type=Path, help='built Go batchcompare CLI')
    parser.add_argument('--tier', choices=('S', 'C', 'F', 'D'), required=True)
    args = parser.parse_args()
    comparator = args.comparator.resolve() if args.comparator else None
    if args.candidate:
        comparator = (comparator or args.candidate.with_name('batchcompare')).resolve()
        if not comparator.is_file():
            parser.error('candidate needs a batchcompare binary beside it or --comparator PATH')
    signal.signal(signal.SIGTERM, _terminate)
    install_no_egress_guard()
    import testing.pipeline_sim  # Initializes synthetic provider defaults before backend imports.

    from .candidate import run_candidate
    from ..emit.canonical import canonical
    from .compare import aa_differences, firestore_measurements
    from .final_state import snapshot
    from .python_side import PythonReplay
    from .scripted import case_limitation

    logging.disable(logging.CRITICAL)
    sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    total, cases, insufficient = 0, 0, 0
    expected_errors = (KeyError, ValueError, OSError, RuntimeError, subprocess.SubprocessError, HTTPException)
    for case in cases_for(args.tier):
        name = case['name']
        if limitation := case_limitation(case):
            insufficient += 1
            print(f'{name}: insufficient_evidence ({limitation})', flush=True)
            continue
        phase = 'Python'
        try:
            first = PythonReplay(case, sha, 11, 0, 1).run()
            if args.final:
                python_state = snapshot(first)
                python_cost = first.cost.report(first.emitter.records)
                if args.aa:
                    second = PythonReplay(case, sha, 31, 3600, 3).run()
                    differences = int(canonical(python_state) != canonical(snapshot(second)))
                else:
                    phase = 'Go'
                    with tempfile.TemporaryDirectory(prefix='batch-replay-') as temporary:
                        right, checkpoints = run_candidate(args.candidate, Path(temporary), case, final=True)
                    print(f'{name}: cost {json.dumps(checkpoints[-1], sort_keys=True)}', flush=True)
                    phase = 'comparator'
                    go_state = json.loads(right)
                    python_state['firestore'], go_state['firestore'] = firestore_measurements(
                        python_cost, checkpoints[-1]
                    )
                    differences = compare_streams(
                        comparator,
                        canonical(python_state),
                        canonical(go_state),
                        go_state['impl_sha'],
                        final=True,
                        require_budget=True,
                    )
                print(f'{name}: Python cost {json.dumps(python_cost, sort_keys=True)}')
            elif args.aa:
                second = PythonReplay(case, sha, 31, 3600, 3).run()
                differences = 0
                for a, b in zip(first.checkpoints, second.checkpoints, strict=True):
                    if a['step'] != b['step']:
                        raise ValueError('A/A checkpoint steps differ')
                    left = first.emitter.records[: a['records']]
                    right = list(reversed(second.emitter.records[: b['records']]))
                    if comparator:
                        tagged_right = [
                            {
                                **row,
                                'envelope': {
                                    **row['envelope'],
                                    'side': 'go',
                                    'emitter': 'go-replayd',
                                    'route': 'go-all',
                                },
                            }
                            for row in right
                        ]
                        differences += compare_streams(
                            comparator,
                            b''.join(canonical(row) + b'\n' for row in left),
                            b''.join(canonical(row) + b'\n' for row in tagged_right),
                            sha,
                        )
                    else:
                        differences += aa_differences(left, right)
                differences += sum(second.emitter.unattributed.values())
            else:
                phase = 'Go'
                with tempfile.TemporaryDirectory(prefix='batch-replay-') as temporary:
                    records, checkpoints = run_candidate(args.candidate, Path(temporary), case)
                print(f'{name}: cost {json.dumps(checkpoints[-1], sort_keys=True)}', flush=True)
                phase = 'comparator'
                candidate_sha = json.loads(records.split(b'\n', 1)[0])['envelope']['impl_sha']
                differences = compare_streams(comparator, first.emitter.jsonl(), records, candidate_sha)
            differences += sum(first.emitter.unattributed.values())
        except expected_errors as error:
            insufficient += 1
            print(f'{name}: insufficient_evidence ({phase} {type(error).__name__})', flush=True)
            continue
        cases += 1
        total += differences
        print(f'{name}: {differences} differences', flush=True)
    print(f'Tier {args.tier}: {total} differences across {cases} cases, {insufficient} with insufficient evidence')
    return 2 if insufficient else int(total != 0)


def _terminate(_signum, _frame):
    raise SystemExit(143)


if __name__ == '__main__':
    raise SystemExit(main())
