#!/usr/bin/env python3
"""Shifted-clock canary: find unit tests that pass today and fail on a later calendar date.

Runs the given test files with the wall clock moved forward (``--shift-clock``, implemented in
``tests/conftest.py`` with ``time-machine``), then re-runs only the failures at the real clock.
A node that fails shifted and passes unshifted is a calendar dependence and is reported as::

    CLOCK_BOMB tests/unit/test_x.py::test_y clock=+8d

Exit status: 0 clean, 1 a clock bomb or a stale allowlist entry, 2 ``time-machine`` is not
installed in the interpreter that runs the tests (the canary is opt-in; normal pytest runs never
import it).

Examples (from ``backend/``)::

    python3 scripts/clock_canary.py tests/unit/test_backend_runtime_env_validator.py
    python3 scripts/clock_canary.py --at 2026-12-13T00:30:00Z tests/unit/test_x.py
    python3 scripts/clock_canary.py --changed --base origin/main
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALLOWLIST = BACKEND_DIR / 'tests' / 'clock_canary_allowlist.txt'
CLOCK_ENV = 'BACKEND_TEST_CLOCK_SHIFT'
DEFAULT_SHIFTS = ('+8d', '+400d')
INSTALL_HINT = 'time-machine is required for the clock canary: uv pip install --python <venv python> time-machine'
_SUMMARY_LINE = re.compile(r'^(?:FAILED|ERROR) (\S+)')
_SHIFT = re.compile(r'^\+?(\d+)d?$')

# (test paths or node ids, clock spec or None for the real clock) -> failing node ids
Runner = Callable[[Sequence[str], 'str | None'], set[str]]


def clock_target(spec: str, now: datetime | None = None) -> datetime:
    """``+8d`` / ``8`` is that many days after ``now``; anything else is an ISO-8601 instant."""
    now = now or datetime.now(timezone.utc)
    shift = _SHIFT.match(spec.strip())
    if shift:
        return now + timedelta(days=int(shift.group(1)))
    target = datetime.fromisoformat(spec.strip().replace('Z', '+00:00'))
    return target if target.tzinfo else target.replace(tzinfo=timezone.utc)


def start_clock_shift(spec: str):
    """Move the process wall clock to ``spec`` (ticking) and return the started traveller."""
    try:
        import time_machine
    except ImportError as exc:  # pragma: no cover - exercised only where time-machine is absent
        raise RuntimeError(INSTALL_HINT) from exc
    traveller = time_machine.travel(clock_target(spec), tick=True)
    traveller.start()
    return traveller


def failed_nodes(output: str) -> set[str]:
    """Node ids from pytest's ``-rfE`` short summary."""
    return {match.group(1) for line in output.splitlines() if (match := _SUMMARY_LINE.match(line.strip()))}


def pytest_runner(python: str, extra_args: Sequence[str] = ()) -> Runner:
    def run(targets: Sequence[str], clock: str | None) -> set[str]:
        env = {key: value for key, value in os.environ.items() if key != CLOCK_ENV}
        if clock is not None:
            env[CLOCK_ENV] = clock
        result = subprocess.run(
            [python, '-m', 'pytest', '-q', '-rfE', '-p', 'no:cacheprovider', *extra_args, *targets],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        failures = failed_nodes(result.stdout)
        if result.returncode not in (0, 1) and not failures:
            raise RuntimeError(f'pytest exited {result.returncode}:\n{result.stdout[-2000:]}{result.stderr[-2000:]}')
        return failures

    return run


@dataclass(frozen=True)
class Report:
    bombs: dict[str, list[str]]  # node id -> clock specs where it flipped
    allowed: dict[str, list[str]]
    stale_allowlist: list[str]
    shifted_only_unknown: dict[str, list[str]]  # failed shifted and still failing unshifted

    @property
    def ok(self) -> bool:
        return not self.bombs and not self.stale_allowlist


def load_allowlist(path: Path = ALLOWLIST) -> dict[str, str]:
    """``<node id> <reason>`` per line; ``#`` comments and blank lines ignored."""
    entries: dict[str, str] = {}
    if not path.exists():
        return entries
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        node, _, reason = line.partition(' ')
        if len(reason.strip()) < 10:
            raise ValueError(f'{path.name}: {node} needs a reason of at least 10 characters')
        entries[node] = reason.strip()
    return entries


def run_canary(
    targets: Sequence[str], clocks: Iterable[str], runner: Runner, allowlist: dict[str, str] | None = None
) -> Report:
    allowlist = allowlist or {}
    bombs: dict[str, list[str]] = {}
    allowed: dict[str, list[str]] = {}
    persistent: dict[str, list[str]] = {}
    for clock in clocks:
        shifted = runner(targets, clock)
        if not shifted:
            continue
        unshifted = runner(sorted(shifted), None)
        for node in sorted(shifted):
            bucket = persistent if node in unshifted else allowed if node in allowlist else bombs
            bucket.setdefault(node, []).append(clock)
    covered_files = {target.split('::', 1)[0] for target in targets}
    stale = sorted(node for node in allowlist if node.split('::', 1)[0] in covered_files and node not in allowed)
    return Report(bombs, allowed, stale, persistent)


def changed_test_files(base: str) -> list[str]:
    """Unit test files the backend selector picks for the paths changed in ``base...HEAD``."""
    changed = subprocess.run(
        ['git', 'diff', '--name-only', f'{base}...HEAD'], cwd=BACKEND_DIR, check=True, capture_output=True, text=True
    ).stdout
    with tempfile.TemporaryDirectory() as scratch:
        changed_path, out_path = Path(scratch) / 'changed.txt', Path(scratch) / 'tests.txt'
        changed_path.write_text(changed)
        subprocess.run(
            [
                sys.executable,
                'scripts/select_backend_unit_tests.py',
                '--changed-files',
                changed_path,
                '--output',
                out_path,
            ],
            cwd=BACKEND_DIR,
            check=True,
        )
        return [line.strip() for line in out_path.read_text().splitlines() if line.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('targets', nargs='*', help='test files or node ids, relative to backend/')
    parser.add_argument('--changed', action='store_true', help='use the backend unit selector for --base...HEAD')
    parser.add_argument('--base', default='origin/main')
    parser.add_argument('--shift-days', action='append', type=int, help='repeatable; default 8 and 400')
    parser.add_argument('--at', action='append', default=[], help='repeatable ISO-8601 instant, e.g. 2026-12-13T00:30Z')
    parser.add_argument('--python', default=sys.executable, help='interpreter that runs pytest')
    parser.add_argument('--pytest-arg', action='append', default=[], help='extra pytest argument (repeatable)')
    parser.add_argument('--json', type=Path, help='write the report here')
    args = parser.parse_args(argv)

    targets = list(args.targets)
    if args.changed:
        targets += changed_test_files(args.base)
    if not targets:
        print('clock_canary: no tests selected')
        return 0
    probe = subprocess.run(
        [args.python, '-c', 'import importlib.util,sys; sys.exit(importlib.util.find_spec("time_machine") is None)'],
        check=False,
        env=os.environ,
    )
    if probe.returncode != 0:
        print(f'clock_canary: {INSTALL_HINT}', file=sys.stderr)
        return 2
    clocks = [f'+{days}d' for days in args.shift_days] if args.shift_days else []
    clocks += args.at
    if not clocks:
        clocks = list(DEFAULT_SHIFTS)

    report = run_canary(targets, clocks, pytest_runner(args.python, args.pytest_arg), load_allowlist())
    for node, hits in sorted(report.bombs.items()):
        print(f'CLOCK_BOMB {node} clock={",".join(hits)}')
    for node, hits in sorted(report.allowed.items()):
        print(f'clock_canary: allowlisted {node} clock={",".join(hits)}')
    for node, hits in sorted(report.shifted_only_unknown.items()):
        print(f'clock_canary: {node} fails at the real clock too (not a clock bomb) clock={",".join(hits)}')
    for node in report.stale_allowlist:
        print(f'clock_canary: stale allowlist entry {node} no longer flips; remove it')
    if args.json:
        args.json.write_text(json.dumps(report.__dict__, indent=2, sort_keys=True) + '\n')
    if report.ok:
        print(f'clock_canary: {len(targets)} target(s) clean at {", ".join(clocks)}')
    return 0 if report.ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
