"""Run random journeys in several lanes at once, and every named case first."""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from testing.lifecycle_sim.cases import CASES

BACKEND = Path(__file__).resolve().parents[2]
STARTING = 40  # seconds a lane needs before its first journey, and may need to finish its last


def build_go(root: Path) -> Path:
    binary = root / 'workerd-bench'
    subprocess.run(
        ['go', 'test', '-mod=readonly', '-c', '-o', str(binary), './cmd/workerd'],
        cwd=BACKEND.parent / 'backend-go',
        check=True,
    )
    return binary


def _lane_env(root: Path, name: str) -> dict[str, str]:
    """Nothing of the caller's environment but where its programs are."""
    project = f'demo-omi-recordings-{name}'
    for folder in ('home', 'storage'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    return {
        **{key: os.environ[key] for key in ('PATH', 'FIRESTORE_EMULATOR_HOST', 'JAVA_HOME') if key in os.environ},
        'HOME': str(root / 'home'),
        'LANG': 'C.UTF-8',
        'PYTHONPATH': str(BACKEND),
        'GOOGLE_CLOUD_PROJECT': project,
        'GCLOUD_PROJECT': project,
        'FIREBASE_PROJECT_ID': project,
        'OMI_HARNESS_STATE_ROOT': str(root),
        'OMI_HARNESS_INSTANCE': 'listen-pusher-stack',
        'OMI_LOCAL_STORAGE_ROOT': str(root / 'storage'),
        'OMI_LOCAL_STORAGE_BASE_URL': 'http://127.0.0.1:1',
        'LOCAL_DEVELOPMENT': 'true',
        'OMP_NUM_THREADS': '1',
        'OPENBLAS_NUM_THREADS': '1',
    }


def _database(name: str) -> str:
    server, _, options = os.environ['TEST_DATABASE_URL'].partition('?')
    return f"{server.rsplit('/', 1)[0]}/recordings_{name}" + (f'?{options}' if options else '')


def run_journeys(root: Path, *, minutes: float, lanes: int, first: int, everything=False, plans=None) -> int:
    """Report every journey as it ends. ``plans`` replaces the named cases and the random seeds."""
    binary = build_go(root)
    until = 0 if plans is not None else time.time() + minutes * 60 - STARTING
    named = CASES if plans is None else plans
    still_open = {plan['name']: plan['open'] for plan in named if plan.get('open')}
    results: queue.Queue = queue.Queue()
    processes, threads = [], []
    for index in range(lanes):
        name = f'l{os.getpid()}x{index}'
        lane_root = root / f'lane-{index}'
        lane_root.mkdir()
        log = (lane_root / 'lane.log').open('wb')
        process = subprocess.Popen(
            [
                *(sys.executable, '-m', 'testing.lifecycle_sim.lane', str(lane_root), str(binary), _database(name)),
                *('--plans', json.dumps(named[index::lanes])),
                *('--seeds', str(first + index), str(lanes), '--until', str(until)),
                *(('--everything',) if everything else ()),
            ],
            cwd=BACKEND,
            env=_lane_env(lane_root, name),
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
        )
        processes.append(process)
        threads.append(threading.Thread(target=_read, args=(process, results), daemon=True))
        threads[-1].start()
    broken, seen, done = [], Counter(), 0
    while done < lanes:
        result = results.get()
        if result is None:
            done += 1
            continue
        seen['journeys'] += 1
        label = result['name'] or f"seed {result['seed']}"
        word = 'BROKEN' if result['problems'] else 'ok    '
        if still := still_open.get(result['name']):
            # A bug nobody has fixed yet has to show itself, and nothing else may.
            still = (still,) if isinstance(still, str) else tuple(still)
            if result['problems'] and all(problem.startswith(still) for problem in result['problems']):
                word, result['problems'] = 'open  ', []
            elif not result['problems']:
                word, result['problems'] = 'BROKEN', [
                    f'no longer shows "{", ".join(still)}": remove `open` from its case'
                ]
        print(f"{word} {label} {result['seconds']}s {result['facts']}", flush=True)
        for line in result['problems']:
            print(f'       {line}', flush=True)
        for line in result['surprises']:
            print(f'       (a step failed on its own: {line[:300]})', flush=True)
        if result['problems']:
            broken.append(label)
    crashed = [index for index, process in enumerate(processes) if process.wait()]
    print(f"{seen['journeys']} journeys, {len(broken)} broken: {', '.join(broken) or 'none'}", flush=True)
    for index in crashed:
        print(f'lane {index} stopped early; see {root}/lane-{index}/lane.log', flush=True)
    return 1 if broken or crashed or not seen['journeys'] else 0


def _read(process, results) -> None:
    for line in process.stdout:
        if line.startswith('{'):
            results.put(json.loads(line))
    results.put(None)
