"""Join filtered listen JSON rows and pushd JSON lines. Print only aggregate gate evidence."""

import argparse
import json
import re
import sys
from pathlib import Path


def _listen_row(line):
    stripped = line.strip()
    if stripped.startswith('{'):
        return json.loads(stripped)
    fields = line.split('event=', 1)[-1].strip().split()
    if not fields:
        raise ValueError
    row = dict(field.split('=', 1) for field in fields[1:])
    row['event'] = fields[0]
    return row


def records(lines, listen):
    """Return success rows by mirror_id, plus dropped mirror_ids from either side."""
    rows, dropped = {}, set()
    for line in lines:
        if not line.strip():
            continue
        row = _listen_row(line) if listen else json.loads(line)
        if not isinstance(row, dict) or row.get('event') not in ('custody_mirror', 'custody_mirror_drop'):
            raise ValueError
        if listen and row['event'] == 'custody_mirror_drop' and row.get('reason') == 'setup' and 'mirror_id' not in row:
            continue  # Setup can fail before a socket is assigned an ID.
        mid = row['mirror_id']
        if not re.fullmatch('[0-9a-f]{32}', mid):
            raise ValueError
        if row['event'] == 'custody_mirror_drop':
            dropped.add(mid)
            continue
        if listen:
            for flag in ('saw103', 'reconnect'):
                row[flag] = str(row[flag])
                if row[flag] not in ('0', '1'):
                    raise ValueError
        if mid in rows or not re.fullmatch('[0-9a-f]{64}', row['digest']):
            raise ValueError
        for key in ('windows', 'samples'):
            if not re.fullmatch('0|[1-9][0-9]*', str(row[key])):
                raise ValueError
        if (int(row['windows']) == 0) != (int(row['samples']) == 0):
            raise ValueError
        rows[mid] = (int(row['windows']), int(row['samples']), row['digest'], row.get('saw103'), row.get('reconnect'))
    return rows, dropped


def compare(listen, pushd):
    left, ldrop = records(listen, True)
    right, rdrop = records(pushd, False)
    dropped = ldrop | rdrop
    # A Listen drop (including idle timeout) ends sampling. A pushd drop
    # cannot excuse a missing counterpart for a completed Listen socket.
    left = {mid: row for mid, row in left.items() if mid not in ldrop}
    right = {mid: row for mid, row in right.items() if mid not in dropped}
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
        dropped=len(dropped),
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
