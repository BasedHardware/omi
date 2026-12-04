"""Compare two independent Go candidate runs at every S-tier checkpoint."""

import argparse
import json
from pathlib import Path
import tempfile

from testing.batch_replay.driver.candidate import run_candidate
from testing.batch_replay.driver.main import cases_for, compare_streams
from testing.batch_replay.emit.canonical import canonical


def run(case, binary, comparator):
    with tempfile.TemporaryDirectory(prefix='batch-replay-go-aa-') as temporary:
        first = Path(temporary) / 'a'
        second = Path(temporary) / 'b'
        first.mkdir()
        second.mkdir()
        left, left_checkpoints = run_candidate(binary, first, case)
        right, right_checkpoints = run_candidate(binary, second, case)
    left_rows = [json.loads(line) for line in left.splitlines()]
    right_lines = right.splitlines(keepends=True)
    sha = json.loads(right_lines[0])['envelope']['impl_sha']
    # The shared CLI assigns comparator input slots by envelope. Both sets of
    # decisions came from Go; adjust only the transport envelope for slot A.
    for row in left_rows:
        row['envelope'].update(side='python', emitter='py-store-tap', route='py-postgres')
    total = 0
    for a, b in zip(left_checkpoints, right_checkpoints, strict=True):
        if a['step'] != b['step']:
            raise ValueError('checkpoint steps differ')
        if a['records'] == b['records'] == 0:
            continue
        total += compare_streams(
            comparator,
            b''.join(canonical(row) + b'\n' for row in left_rows[: a['records']]),
            b''.join(reversed(right_lines[: b['records']])),
            sha,
        )
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('comparator', type=Path)
    args = parser.parse_args()
    cases = cases_for('S')
    total = 0
    for case in cases:
        count = run(case, args.candidate.resolve(), args.comparator.resolve())
        print(f"{case['name']}: {count} differences", flush=True)
        total += count
    print(f'Tier S Go/Go: {total} differences across {len(cases)} cases')
    return int(total != 0)


if __name__ == '__main__':
    raise SystemExit(main())
