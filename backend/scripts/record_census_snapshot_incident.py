#!/usr/bin/env python3
"""Let the Pipeline owner record one census snapshot-blind firing in Multica."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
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


def safe_cli_error(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if not lines:
        return 'no CLI diagnostic was provided'
    detail = lines[-1]
    detail = re.sub(r'(?i)\bBearer\s+\S+', 'Bearer [REDACTED]', detail)
    detail = re.sub(
        r'(?i)\b(api[_ -]?key|access[_ -]?token|bot[_ -]?token|authorization|secret)(\s*[:=]\s*)\S+',
        r'\1\2[REDACTED]',
        detail,
    )
    detail = ''.join(character for character in detail if character.isprintable())
    return detail[:500] or 'CLI returned an empty diagnostic line'


def actionable_cli_error(stderr: str) -> str:
    detail = safe_cli_error(stderr)
    normalized = detail.casefold()
    if 'invalid parent comment' in normalized:
        return (
            f'{detail}; --parent must be a comment on {MULTICA_ISSUE}. Run from an '
            f'{MULTICA_ISSUE} thread or use a standalone/untriggered run without --parent.'
        )
    if 'comment-triggered tasks cannot create top-level comments' in normalized:
        return (
            f'{detail}; pass --parent with a comment ID on {MULTICA_ISSUE}, or use a '
            'standalone/untriggered run without --parent.'
        )
    return detail


def record_incident(
    state: str,
    age_seconds: int | None,
    start: str,
    end: str,
    parent: str | None = None,
) -> None:
    # The runtime-provided path is authoritative in agent runs. PATH supports
    # standalone owner shells where the runtime variable is not configured.
    cli_path = os.environ.get('MULTICA_CLI_PATH') or shutil.which('multica')
    if not cli_path:
        raise RuntimeError('Multica CLI is unavailable; set MULTICA_CLI_PATH or add multica to PATH')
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
    if parent is not None:
        command.extend(['--parent', parent])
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
            detail = actionable_cli_error(result.stderr)
            raise RuntimeError(f'Multica incident comment failed with exit code {result.returncode}: {detail}')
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
    parser.add_argument('--parent', help='triggering Multica comment ID for a comment-triggered run')
    args = parser.parse_args(argv)
    record_incident(args.state, args.age_seconds, args.window_start, args.window_end, args.parent)
    print(f'Incident recorded or already present on {MULTICA_ISSUE}.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
