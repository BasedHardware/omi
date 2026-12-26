"""Record parity cases from the real Python backend.

    cd backend && PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit <id> [--case <id>]
    ... record --unit <id> --check          record into a temp dir, require identical bytes
    ... record --unit <id> --dir <dir>      cases kept beside a Go package (its testdata)
    ... variants --unit <id> --seed N --count K --out DIR
    ... openapi --unit <id>

Run it through the wrapper, which starts the Firestore emulator:
`cd backend-go && make parity-record UNIT=<id>`. The guide is backend-go/docs/port-lane.md.
Exit status: 0 recorded (or identical), 1 a re-recording differs, 2 a case could not be recorded.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .snapshot import (
    RECORDER_VERSION,
    canonical,
    compact,
    case_files,
    corpus_dir,
    load_case,
    loopback_emulator_host,
    python_commit,
    unit_entry,
    write_manifest,
)

CHILD_TIMEOUT_SECONDS = 180
BACKEND_DIR = Path(__file__).resolve().parents[3] / 'backend'


def _refuse_credentials() -> None:
    for name in ('GOOGLE_APPLICATION_CREDENTIALS', 'SERVICE_ACCOUNT_JSON'):
        if os.environ.get(name):
            raise SystemExit(f'port_goldens: {name} is set; the recorder uses no credential. Unset it.')


def _record_one(case: dict, index: int, emulator_host: str) -> dict:
    """Run one case in a fresh interpreter with its own emulator project."""
    project = f'demo-parity-py-{os.getpid()}-{index}'
    with tempfile.TemporaryDirectory(prefix='port-goldens-') as scratch:
        case_path, result_path = Path(scratch) / 'case.json', Path(scratch) / 'result.json'
        case_path.write_text(json.dumps(case), encoding='utf-8')
        command = [sys.executable, '-m', 'parity.port_goldens', '_case', str(case_path), project, str(result_path)]
        try:
            done = subprocess.run(
                command, cwd=BACKEND_DIR, capture_output=True, text=True, timeout=CHILD_TIMEOUT_SECONDS, check=False
            )
        except subprocess.TimeoutExpired:
            return {
                'then': None,
                'errors': [f'no result within {CHILD_TIMEOUT_SECONDS}s (hung request or background work)'],
            }
        if done.returncode != 0 or not result_path.exists():
            tail = '\n'.join((done.stderr or '').strip().splitlines()[-12:])
            return {'then': None, 'errors': [f'recorder process failed (exit {done.returncode}):\n{tail}']}
        return json.loads(result_path.read_text(encoding='utf-8'))


def compact_conversation(case: dict) -> None:
    # MANIFEST.json pins the recorder, Python revision and digest of every case.
    case.pop('python', None)
    if case.get('expect_go') is None:
        case.pop('expect_go', None)
    given, when, outcome = case['given'], case['when'], case['then']
    if 'firestore_from' in given:
        given.pop('firestore', None)
        given.pop('firestore_packed', None)
    for obj, keys in ((given, ('redis', 'firestore')), (when, ('query',)), (outcome, ('effects', 'redis_changed', 'firestore_after'))):
        for key in keys:
            if not obj.get(key):
                obj.pop(key, None)
    outcome['cost'] = {key: value for key, value in outcome['cost'].items() if value}
    # Preserve complete documents, including repeated schemas and values.
    for obj, field in ((given, 'firestore'), (outcome, 'body'), (outcome, 'firestore_after')):
        if field not in obj:
            continue
        raw = compact(obj[field])
        if len(raw) < 300:
            continue
        data = base64.b64encode(gzip.compress(raw, mtime=0)).decode('ascii')
        if field == 'firestore':
            packed = {'encoding': 'gzip+base64', 'count': len(obj[field]), 'data': data}
            if len(raw) > len(compact(packed)) + 8:
                obj['firestore_packed'] = packed
                del obj[field]
        elif len(raw) > len(data) + 8:
            obj[field + '_gzip'] = data
            del obj[field]


def _record(unit: str, only: str | None, directory: Path, out: Path, reverse: bool, jobs: int) -> int:
    emulator_host = loopback_emulator_host()
    entry = unit_entry(unit)
    commit = python_commit(entry['python_sources'])
    paths = [p for p in case_files(directory) if only in (None, p.stem)]
    if not paths:
        print(f'port_goldens: no case to record for unit {unit} in {directory}', file=sys.stderr)
        return 2
    cases = [load_case(path, unit) for path in paths]
    if unit == 'convwrite':
        files = {p.stem: p for p in case_files(directory)}
        for case in cases:
            given = case['given']
            if source := given.get('firestore_from'):
                donor = load_case(files[source], unit)['given']
                if 'firestore' in given or 'firestore_packed' in given or 'firestore_from' in donor:
                    raise ValueError('ambiguous Firestore seed')
                given.update({key: donor[key] for key in ('firestore', 'firestore_packed') if key in donor})
    order = list(range(len(cases)))
    if reverse:
        order.reverse()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = dict(zip(order, pool.map(lambda i: _record_one(cases[i], i, emulator_host), order)))
    failed = 0
    out.mkdir(parents=True, exist_ok=True)
    for index, (path, case) in enumerate(zip(paths, cases)):
        result = results[index]
        if result['errors']:
            failed += 1
            print(f'NOT RECORDED {case["id"]}:', file=sys.stderr)
            for error in result['errors']:
                print(f'  {error}', file=sys.stderr)
            continue
        case['then'] = result['then']
        case.setdefault('normalize', [])
        case.setdefault('expect_go', None)
        case['python'] = {'commit': commit, 'recorder': RECORDER_VERSION}
        if unit == 'convwrite':
            compact_conversation(case)
            (out / path.name).write_text(compact(case).decode('utf-8') + '\n', encoding='utf-8')
        # Preserve single-line corpora on re-record.
        elif len(path.read_bytes().splitlines()) == 1:
            (out / path.name).write_bytes(compact(case) + b'\n')
        else:
            (out / path.name).write_text(canonical(case), encoding='utf-8')
    if out != directory:
        for path in case_files(directory):  # cases outside the selection ride along unchanged
            if not (out / path.name).exists():
                (out / path.name).write_bytes(path.read_bytes())
    write_manifest(out, unit, commit)
    print(f'port_goldens: unit={unit} recorded={len(paths) - failed} failed={failed} python={commit[:12]} out={out}')
    return 2 if failed else 0


def _check(unit: str, directory: Path, jobs: int) -> int:
    """Re-record in reverse order into a temp dir; every byte must match the committed corpus."""
    with tempfile.TemporaryDirectory(prefix='port-goldens-rerecord-') as scratch:
        status = _record(unit, None, directory, Path(scratch), reverse=True, jobs=jobs)
        if status != 0:
            return status
        names = sorted({p.name for p in directory.glob('*.json')} | {p.name for p in Path(scratch).glob('*.json')})
        names = [name for name in names if name != 'openapi.json']
        differing = [
            name
            for name in names
            if not (directory / name).exists()
            or not (Path(scratch) / name).exists()
            or (directory / name).read_bytes() != (Path(scratch) / name).read_bytes()
        ]
    for name in differing:
        print(f'DIFFERS {unit}/{name}', file=sys.stderr)
    print(f'RERECORD unit={unit} files={len(names)} identical={len(names) - len(differing)} differing={len(differing)}')
    return 1 if differing else 0


def _child(case_path: str, project: str, result_path: str) -> int:
    from .app import run_case

    case = json.loads(Path(case_path).read_text(encoding='utf-8'))
    result = run_case(case, project, loopback_emulator_host())
    Path(result_path).write_text(json.dumps(result), encoding='utf-8')
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)  # the app's executors and pub/sub threads are not worth a graceful shutdown


def main(argv: list[str]) -> int:
    if argv[:1] == ['_case']:
        return _child(*argv[1:4])
    parser = argparse.ArgumentParser(prog='python -m parity.port_goldens', description=__doc__.split('\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    record = commands.add_parser('record', help='write `then` for a unit from the real Python app')
    record.add_argument('--unit', required=True)
    record.add_argument('--case')
    record.add_argument('--check', action='store_true', help='record into a temp dir and require identical bytes')
    record.add_argument(
        '--dir', help="the case directory (default backend-go/parity/corpus/<unit>), e.g. a Go package's testdata"
    )
    record.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    variants = commands.add_parser('variants', help='derive and record new cases from existing ones')
    variants.add_argument('--unit', required=True)
    variants.add_argument('--seed', type=int, required=True)
    variants.add_argument('--count', type=int, required=True)
    variants.add_argument('--out', required=True)
    variants.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    openapi = commands.add_parser('openapi', help="write the unit's slice of the app's OpenAPI document")
    openapi.add_argument('--unit', required=True)
    args = parser.parse_args(argv)
    _refuse_credentials()
    if args.command == 'record':
        directory = Path(args.dir).resolve() if args.dir else corpus_dir(args.unit)
        if args.check:
            return _check(args.unit, directory, args.jobs)
        return _record(args.unit, args.case, directory, directory, reverse=False, jobs=args.jobs)
    if args.command == 'variants':
        from .variants import derive

        out = Path(args.out).resolve()
        derive(args.unit, args.seed, args.count, out)
        return _record(args.unit, None, out, out, reverse=False, jobs=args.jobs)
    from .variants import write_openapi

    return write_openapi(args.unit)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
