"""Join filtered listen text and pushd JSON lines. Print only aggregate gate evidence."""

import argparse
import json
import re
import sys
from pathlib import Path


def records(lines, listen):
    rows = {}
    for line in lines:
        if not line.strip():
            continue
        if listen:
            fields = line.split('event=', 1)[-1].strip().split()
            if not fields or fields[0] != 'custody_mirror':
                raise ValueError
            row = dict(field.split('=', 1) for field in fields[1:])
            if row['saw103'] not in ('0', '1') or row['reconnect'] not in ('0', '1'):
                raise ValueError
        else:
            row = json.loads(line)
            if row['event'] != 'custody_mirror':
                raise ValueError
        mid = row['mirror_id']
        if mid in rows or not re.fullmatch('[0-9a-f]{32}', mid) or not re.fullmatch('[0-9a-f]{64}', row['digest']):
            raise ValueError
        for key in ('windows', 'samples'):
            if not re.fullmatch('0|[1-9][0-9]*', str(row[key])):
                raise ValueError
        if (int(row['windows']) == 0) != (int(row['samples']) == 0):
            raise ValueError
        rows[mid] = (int(row['windows']), int(row['samples']), row['digest'], row.get('saw103'), row.get('reconnect'))
    return rows


def compare(listen, pushd):
    left, right = records(listen, True), records(pushd, False)
    shared = left.keys() & right.keys()
    matched = [left[mid] for mid in shared if left[mid][:3] == right[mid][:3]]
    missing = len(left.keys() ^ right.keys())
    mismatch = len(shared) - len(matched)
    empty = sum(row[0] == 0 for row in matched)
    matched = [row for row in matched if row[0]]
    switched = sum(row[3] == '1' for row in matched)
    reconnects = sum(row[4] == '1' for row in matched)
    return dict(
        matched=len(matched),
        empty=empty,
        missing=missing,
        mismatch=mismatch,
        saw103=switched,
        reconnects=reconnects,
        passed=not missing and not mismatch and len(matched) >= 500 and switched >= 50 and reconnects >= 13,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('listen', type=Path)
    parser.add_argument('pushd', type=Path)
    args = parser.parse_args()
    try:
        with args.listen.open() as left, args.pushd.open() as right:
            result = compare(left, right)
    except (OSError, KeyError, ValueError, TypeError):
        sys.exit('invalid, incomplete, or duplicate mirror evidence')
    print(json.dumps(result, sort_keys=True))
    return int(not result['passed'])


if __name__ == '__main__':
    sys.exit(main())
