"""Run the shared comparator in what-if mode and retain its value-free findings."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

# Boundaries are owned by the lane that determines or persists the event.
LANE = {
    'intake': 'k-adm',
    'admission': 'k-adm',
    'allowance_hold': 'k-adm',
    'allowance_release': 'k-adm',
    'expire': 'k-adm',
    'lease': 'k-gpu',
    'complete': 'k-comp',
    'retry': 'k-comp',
    'quarantine': 'k-comp',
    'dead_letter': 'k-comp',
    'recovery': 'k-comp',
    'merge_commit': 'k-merge',
    'projection_assign': 'p-assign',
    'projection_part': 'p-conv',
    'projection_hold': 'p-shell',
    'followup_ready': 'p-follow',
    'upload_complete': 'p-rules',
    'usage_commit': 'p-rules',
    'status_view': 'p-shell',
    'privacy_refusal': 'k-ledger',
    'purge': 'k-erase',
    'retention_delete': 'k-erase',
    'record_seal': 'k-edge',
    'wal_handoff': 'k-edge',
}


def compare(binary, directory, args):
    options = argparse.ArgumentParser()
    options.add_argument('-python', type=Path, required=True)
    options.add_argument('-go', type=Path, required=True)
    options.add_argument('-output', type=Path, required=True)
    options.add_argument('-commit', required=True)
    options.add_argument('-final', action='store_true')
    options.add_argument('-require-firestore-budget', action='store_true')
    inputs = options.parse_args(args)
    if inputs.final:
        case = json.loads(inputs.go.read_bytes())['case']
        python_sha = json.loads(inputs.python.read_bytes())['impl_sha']
    else:
        with inputs.go.open('rb') as stream:
            case = json.loads(stream.readline())['envelope']['case']
        with inputs.python.open('rb') as stream:
            first = stream.readline()
        python_sha = json.loads(first)['envelope']['impl_sha'] if first else None
    if not re.fullmatch(r'[a-z0-9-]+', case):
        raise ValueError('invalid synthetic case id')
    result = subprocess.run([str(binary), *args, '-what-if'], timeout=25, check=False)
    if result.returncode in (0, 1):
        report = json.loads(inputs.output.read_bytes())
        with (directory / f'{case}.json').open('x') as file:
            json.dump({'case': case, 'go_sha': inputs.commit, 'python_sha': python_sha, **report}, file)
            file.write('\n')
    return result.returncode


def summary(directory):
    groups = {}
    for path in sorted(directory.glob('*.json')):
        report = json.loads(path.read_bytes())
        for row in (report['diffs'] or []) + (report['findings'] or []):
            boundary = row.get('boundary', '')
            lane = LANE.get(boundary, 'k-comp' if row.get('class') == 'S-paid' else 'unassigned')
            family = row.get('class', 'evidence')
            groups.setdefault((lane, family), []).append((report['case'], row))
    for (lane, family), rows in sorted(groups.items()):
        print(f'{lane} / {family}')
        for case, row in rows:
            what_if = f" WHAT-IF {row['rule_id']}" if row.get('what_if') else ''
            print(
                f"  {case} {row.get('boundary') or '-'} {row.get('path') or '/'} "
                f"{row.get('kind', row['label'])} x{row.get('count', 1)}{what_if}"
            )


if __name__ == '__main__':
    if len(sys.argv) == 2:
        summary(Path(sys.argv[1]))
    else:
        raise SystemExit(compare(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]))
