"""Compare two independent Go candidate runs at quiet S-tier final state."""

import argparse
import json
from pathlib import Path
import tempfile

from testing.batch_replay.driver.candidate import run_candidate
from testing.batch_replay.driver.main import cases_for, compare_streams


def run(case, binary, comparator):
    with tempfile.TemporaryDirectory(prefix='batch-replay-go-aa-') as temporary:
        first = Path(temporary) / 'a'
        second = Path(temporary) / 'b'
        first.mkdir()
        second.mkdir()
        left, _ = run_candidate(binary, first, case, final=True)
        right, _ = run_candidate(binary, second, case, final=True)
    sha = json.loads(right)['impl_sha']
    return compare_streams(comparator, left, right, sha, final=True)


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
