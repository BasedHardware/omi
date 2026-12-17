#!/usr/bin/env python3
"""Let the Pipeline owner record one census snapshot-blind firing in Multica."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

RULE_UID = 'omi-census-snapshot-blind'
MULTICA_ISSUE = 'SCA-2119'


def utc_timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as error:
        raise argparse.ArgumentTypeError('timestamp must be RFC3339 with a UTC offset') from error
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise argparse.ArgumentTypeError('timestamp must be RFC3339 UTC')
    return parsed.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def window_end(value: str) -> str:
    return 'ongoing' if value == 'ongoing' else utc_timestamp(value)


def nonnegative_seconds(value: str) -> int:
    try:
        seconds = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError('age must be whole seconds') from error
    if seconds < 0:
        raise argparse.ArgumentTypeError('age must be nonnegative')
    return seconds


def build_record(state: str, age_seconds: int | None, start: str, end: str) -> str:
    age = str(age_seconds) if age_seconds is not None else 'unknown'
    return (
        '\n'.join(
            (
                f'Rule UID: {RULE_UID}',
                f'Snapshot state: {state}',
                f'Snapshot age seconds: {age}',
                f'Incident window: {start}/{end}',
            )
        )
        + '\n'
    )


def idempotency_key(start: str) -> str:
    # Alert startsAt stays fixed across repeat notifications for one firing.
    identity = f'{RULE_UID}\0{start}'.encode('utf-8')
    return 'census-' + hashlib.sha256(identity).hexdigest()[:32]


def record_incident(state: str, age_seconds: int | None, start: str, end: str) -> None:
    cli_path = os.environ.get('MULTICA_CLI_PATH')
    if not cli_path:
        raise RuntimeError('MULTICA_CLI_PATH is unavailable; run inside an authenticated Multica workspace')
    if end != 'ongoing' and datetime.fromisoformat(end.replace('Z', '+00:00')) < datetime.fromisoformat(
        start.replace('Z', '+00:00')
    ):
        raise ValueError('incident window end precedes its start')

    body = build_record(state, age_seconds, start, end)
    command = [
        cli_path,
        'issue',
        'comment',
        'add',
        MULTICA_ISSUE,
        '--content-file',
        '',
        '--idempotency-key',
        idempotency_key(start),
        '--output',
        'table',
    ]
    path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w',
            encoding='utf-8',
            newline='\n',
            prefix='.census-incident-',
            suffix='.md',
            dir=Path.cwd(),
            delete=False,
        ) as handle:
            path = Path(handle.name)
            handle.write(body)
        command[command.index('--content-file') + 1] = str(path)
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError('Multica incident comment could not be submitted') from error
        if result.returncode != 0:
            raise RuntimeError(f'Multica incident comment failed with exit code {result.returncode}')
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rule-uid', choices=(RULE_UID,), default=RULE_UID)
    parser.add_argument('--state', choices=('missing', 'stale'), required=True)
    parser.add_argument('--age-seconds', type=nonnegative_seconds)
    parser.add_argument('--window-start', type=utc_timestamp, required=True)
    parser.add_argument('--window-end', type=window_end, default='ongoing')
    args = parser.parse_args(argv)
    record_incident(args.state, args.age_seconds, args.window_start, args.window_end)
    print(f'Incident recorded or already present on {MULTICA_ISSUE}.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
