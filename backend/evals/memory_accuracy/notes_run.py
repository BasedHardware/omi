"""Live notes arm: run the production notes agent on every labeled conversation and score its action items.

The memory predictions of a run (`--memories`, a run.py `--save-predictions` file) are kept, and each conversation's
row gains the `action_items` the notes agent returned. The merged predictions are saved and scored in the same
command, so action items are measured on live output, and the saved file replays them offline afterwards.

Importing the production notes path needs the backend's runtime environment: the same `ENCRYPTION_SECRET` and fake
provider keys `backend/test.sh` exports. No request reaches a provider other than the model passed in, through
gateway.py with the same --provider / --model / --token-file / --budget-usd (default $2.00, fail closed) as run.py.

    python -m evals.memory_accuracy.notes_run --provider gateway --model gpt-6-luna --budget-usd 2 \\
        --memories /tmp/pred_luna.jsonl --save-predictions /tmp/pred_notes.jsonl --out /tmp/results_notes.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from evals.memory_accuracy import gateway, run
from evals.memory_accuracy.adapter import Invoker
from evals.memory_accuracy.contracts import Conversation, Day, load_days
from evals.memory_accuracy.notes_arm import extract_action_items


def _merge_budgets(notes_budget: dict[str, Any], replay_budget: dict[str, Any] | None) -> dict[str, Any]:
    if not replay_budget:
        return notes_budget
    return {
        'cap_usd': notes_budget['cap_usd'],
        'spent_usd': round(float(notes_budget['spent_usd']) + float(replay_budget['spent_usd']), 4),
        'calls': int(notes_budget['calls']) + int(replay_budget['calls']),
        'refused_calls': int(notes_budget['refused_calls']) + int(replay_budget['refused_calls']),
        'unpriced_calls': int(notes_budget['unpriced_calls']) + int(replay_budget['unpriced_calls']),
        'rates_usd_per_million': notes_budget['rates_usd_per_million'],
    }


def predict_notes(
    days: list[Day], llm_factory: Callable[[], Invoker], *, workers: int = 4, attempts: int = 2
) -> dict[str, dict[str, Any]]:
    """conversation id -> {'action_items': [...]} or {'action_items': [], 'notes_error': ...}."""
    jobs = [(day, conversation) for day in days for conversation in day.conversations]

    def one(job: tuple[Day, Conversation]) -> tuple[str, dict[str, Any]]:
        day, conversation = job
        error = None
        for _ in range(attempts):
            started = time.monotonic()
            try:
                items = extract_action_items(day, conversation, llm_factory())
                return conversation.id, {'action_items': items, 'notes_latency_s': round(time.monotonic() - started, 2)}
            except Exception as exc:
                if gateway.over_budget(exc):
                    raise gateway.BudgetExceeded(
                        str(exc)
                    ) from exc  # recorded per conversation, never scored as an empty success
                error = f'{type(exc).__name__}: {str(exc)[:200]}'
        return conversation.id, {'action_items': [], 'notes_error': error}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return dict(pool.map(one, jobs))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--memories', type=Path, required=True, help='memory predictions JSONL from run.py')
    parser.add_argument('--condition', choices=(*run.CONDITIONS, 'both'), default='both')
    parser.add_argument('--days', nargs='*', help='subset of day ids (e.g. day_01)')
    gateway.add_arguments(parser)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--save-predictions', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--label', default='')
    parser.add_argument(
        '--judge', choices=('cache', 'live', 'none'), default='cache', help='trap/task judge for scoring'
    )
    parser.add_argument('--judge-model', default=gateway.DEFAULT_MODEL)
    args = parser.parse_args(argv)
    try:
        budget = gateway.budget_from_args(args, [args.model])
        if args.judge == 'live' and args.judge_model != args.model and gateway.card_rates(args.judge_model) is None:
            raise gateway.ClientConfigError(
                f'no rate card for judge model {args.judge_model!r}: use a rate-carded --judge-model'
            )
        endpoint = gateway.resolve_endpoint(
            args.provider, args.model, base_url=args.base_url, token_file=args.token_file
        )
    except gateway.ClientConfigError as exc:
        print(f'notes_run: {exc}', file=sys.stderr)
        return 2

    def factory() -> Invoker:
        return gateway.BudgetedChat(endpoint, args.model, budget)

    days = load_days()
    if args.days:
        days = [day for day in days if day.id in set(args.days)]
    conditions = run.CONDITIONS if args.condition == 'both' else (args.condition,)
    predictions = run.load_predictions(args.memories)
    source = f'{args.provider}:{args.model}'
    errors = 0
    for condition in conditions:
        try:
            notes = predict_notes(run.condition_days(days, condition), factory, workers=args.workers)
        except gateway.BudgetExceeded as exc:
            print(f'notes_run: {exc}; stopped, nothing scored ({budget.summary()})', file=sys.stderr)
            return 3
        table = predictions.setdefault(condition, {})
        for conversation_id, payload in notes.items():
            errors += 'notes_error' in payload
            table.setdefault(conversation_id, {'memories': []}).update({**payload, 'notes_source': source})
    if budget.refused:  # the notes path may swallow a refused call; never score a partial run
        print(
            f'notes_run: budget refused {budget.refused} call(s); nothing scored ({budget.summary()})', file=sys.stderr
        )
        return 3
    run.write_predictions(args.save_predictions, predictions)
    notes_summary = budget.summary()
    print(f'notes: {errors} conversation(s) failed; spend {notes_summary}', file=sys.stderr)
    replay_argv = [
        '--arm',
        'replay',
        '--predictions',
        str(args.save_predictions),
        '--out',
        str(args.out),
        '--label',
        args.label,
        '--condition',
        args.condition,
        '--judge',
        args.judge,
    ]
    if args.days:
        replay_argv += ['--days', *args.days]
    if args.judge == 'live':
        remaining = round(budget.cap_usd - budget.spent_usd, 6)
        if remaining <= 0:
            print(f'notes_run: budget exhausted before live judging ({notes_summary})', file=sys.stderr)
            return 3
        replay_argv += [
            '--provider',
            'gateway',
            '--model',
            args.judge_model,
            '--judge-model',
            args.judge_model,
            '--budget-usd',
            str(remaining),
        ]
        if args.base_url:
            replay_argv += ['--base-url', args.base_url]
        if args.token_file:
            replay_argv += ['--token-file', str(args.token_file)]
        if args.judge_model == args.model:
            if args.price_in is not None:
                replay_argv += ['--price-in', str(args.price_in)]
            if args.price_out is not None:
                replay_argv += ['--price-out', str(args.price_out)]
    code = run.main(replay_argv)
    if code != 0:
        return code
    report = json.loads(args.out.read_text(encoding='utf-8'))
    meta = report.setdefault('meta', {})
    judge_budget = meta.get('budget')
    meta['notes_budget'] = notes_summary
    meta['budget'] = _merge_budgets(notes_summary, judge_budget)
    args.out.write_text(run.dump_results(report) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
