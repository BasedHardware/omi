"""Run v3 days in one isolated emulator namespace and summarize numeric cross-day effects."""

from __future__ import annotations

from argparse import Namespace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable
from unittest.mock import patch

import os

from testing.pipeline_lab import orchestrator, worktrees
from testing.pipeline_lab.quality_metrics import day_metrics
from testing.pipeline_lab.scenario.stack import RedisSlots, isolated_run, local_stack
from testing.pipeline_lab.store import Store, atomic_write_json, ensure_private_dir, read_json
from testing.pipeline_lab.v3.corpus import day_has_v3

STEP_ENV = 'OMI_PIPELINE_LAB_SEQUENCE_STEP'


def accumulate(run_dir: Path, previous_memory_keys: set[str]) -> dict[str, Any]:
    day = read_json(run_dir / 'day.json') or {}
    memory_delta = day.get('memory_delta') or {}
    keys = [row['key'] for row in memory_delta.get('added') or [] if row.get('key')]
    duplicates = sum(key in previous_memory_keys for key in keys)
    previous_memory_keys.update(keys)
    info = read_json(run_dir / 'quality_inputs.json') or {}
    return {
        'quality': day_metrics(run_dir),
        'carried_state': info.get('carried_state'),
        'cross_day_memory_duplicates': duplicates,
        'cross_day_clock_bleed_cards': int(info.get('clock_bleed_cards') or 0),
    }


def run_sequence(
    args: Namespace,
    store: Store,
    overlay: dict[str, Any],
    run: Callable[[Namespace, dict[str, Any]], tuple[dict[str, Any], int]],
) -> tuple[dict[str, Any], int]:
    if len(args.days) < 2 or args.engine != 'product':
        raise ValueError('day-sequence needs at least two consecutive days and the product engine')
    days = [store.read_day(day_id) for day_id in args.days]
    if any(not day_has_v3(store, day.day_id) for day in days):
        raise ValueError('every sequence day needs a v3 corpus export')
    if any(
        date.fromisoformat(right.date) - date.fromisoformat(left.date) != timedelta(days=1)
        or left.timezone != right.timezone
        for left, right in zip(days, days[1:])
    ):
        raise ValueError('sequence days must be consecutive and share a timezone')
    model_config = {**(overlay.get('model_config') or {}), 'pipeline': 'v3'}
    overlay = {**overlay, 'model_config': model_config}
    output = Path(args.out).expanduser() if args.out else None
    if output is not None:
        ensure_private_dir(output.parent)
        if output.is_symlink():
            raise ValueError('day-sequence output cannot be a symlink')

    repo = Path(args.repo) if args.repo else Path(__file__).resolve().parents[4]
    ref = worktrees.resolve_ref(repo, 'HEAD' if args.in_place else args.ref)
    if args.in_place and args.tree:
        raise ValueError('--in-place and --tree are exclusive')
    start_stage = args.from_stage
    if (
        start_stage is None
        and not model_config.get('stt')
        and (model_config.get('v3') or {}).get('stt_cassette') is not True
    ):
        start_stage = 'discard'
    if args.stages or (start_stage and orchestrator.STAGES.index(start_stage) > orchestrator.STAGES.index('discard')):
        raise ValueError('day-sequence needs the complete v3 day stages')
    result: dict[str, Any] = {'days': [], 'spend_usd': 0, 'status': 'ok'}
    previous_memory_keys: set[str] = set()
    code = 0
    with TemporaryDirectory(prefix='day-sequence-', dir=store.root) as work, local_stack(Path(work)) as peers:
        with isolated_run(peers, RedisSlots(peers.redis), ttl=12 * 3600) as isolation:
            for index, day in enumerate(days):
                options = Namespace(
                    **{
                        **vars(args),
                        'day': day.day_id,
                        'ref': ref,
                        'no_cache': True,
                        'from_stage': start_stage,
                        'budget_usd': max(0.0, round(args.budget_usd - result['spend_usd'], 9)),
                    }
                )
                step = 'continue' if index else 'first'
                with patch.dict(os.environ, {**peers.env(), **isolation.env(), STEP_ENV: step}):
                    receipt, code = run(options, overlay)
                ledger = read_json(store.ledger_path(receipt['run_id'])) if receipt.get('run_id') else None
                spent = (ledger or {}).get('settled_usd', receipt.get('spend_usd') or 0)
                result['spend_usd'] = round(result['spend_usd'] + float(spent), 9)
                if code:
                    result['status'] = 'stopped'
                    break
                run_dir = store.run_dir(receipt['run_id'])
                entry = read_json(run_dir / 'chain_entry.json') or {}
                driver = entry.get('driver') or {}
                driver = driver.get('summary', driver)
                if (
                    entry.get('pipeline') != 'v3'
                    or driver.get('status') != 'ok'
                    or driver.get('stopped') == 'max_events'
                ):
                    result['status'] = 'partial_day'
                    code = orchestrator.EXIT_ERROR
                    break
                result['days'].append({'day': day.date, **accumulate(run_dir, previous_memory_keys)})
    for key in ('cross_day_memory_duplicates', 'cross_day_clock_bleed_cards'):
        result[key] = sum(row[key] for row in result['days'])
    if output is not None:
        atomic_write_json(output, result)
    return result, code
