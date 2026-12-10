"""Live notes arm: run the production notes agent on every labeled conversation and score its action items.

The memory predictions of a run (`--memories`, default the checked-in baseline) are kept, and each conversation's
row gains the `action_items` the notes agent returned. The merged predictions are saved and scored in the same
command, so action items are measured on live output, and the saved file replays them offline afterwards.

Importing the production notes path needs the backend's runtime environment: the same `ENCRYPTION_SECRET` and fake
provider keys `backend/test.sh` exports. No request reaches a provider other than the model passed in.

    python -m evals.memory_accuracy.notes_run --provider claude-cli --model sonnet \\
        --save-predictions /tmp/pred_notes.jsonl --out /tmp/results_notes.json
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, cast

from langchain_openai import ChatOpenAI

from evals.memory_accuracy import run
from evals.memory_accuracy.adapter import Invoker
from evals.memory_accuracy.claude_cli import ClaudeCli
from evals.memory_accuracy.contracts import ROOT, Conversation, Day, load_days
from evals.memory_accuracy.notes_arm import extract_action_items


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
            except Exception as exc:  # recorded per conversation, never scored as an empty success
                error = f'{type(exc).__name__}: {str(exc)[:200]}'
        return conversation.id, {'action_items': [], 'notes_error': error}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return dict(pool.map(one, jobs))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--memories', type=Path, default=ROOT / 'baseline' / 'predictions.jsonl')
    parser.add_argument('--condition', choices=(*run.CONDITIONS, 'both'), default='both')
    parser.add_argument('--provider', choices=('openai', 'claude-cli'), default='openai')
    parser.add_argument('--model', default=run.DEFAULT_MODEL)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--save-predictions', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--label', default='')
    parser.add_argument('--judge', choices=('cache', 'claude-cli', 'none'), default='cache')
    parser.add_argument('--judge-model', default='sonnet')
    args = parser.parse_args(argv)

    def factory() -> Invoker:
        if args.provider == 'claude-cli':
            return ClaudeCli(args.model)
        return cast(Invoker, ChatOpenAI(model=args.model, max_retries=2, timeout=180))

    days = load_days()
    conditions = run.CONDITIONS if args.condition == 'both' else (args.condition,)
    predictions = run.load_predictions(args.memories)
    source = f'{args.provider}:{args.model}'
    errors = 0
    for condition in conditions:
        notes = predict_notes(run.condition_days(days, condition), factory, workers=args.workers)
        table = predictions.setdefault(condition, {})
        for conversation_id, payload in notes.items():
            errors += 'notes_error' in payload
            table.setdefault(conversation_id, {'memories': []}).update({**payload, 'notes_source': source})
    run.write_predictions(args.save_predictions, predictions)
    print(f'notes: {errors} conversation(s) failed', file=sys.stderr)
    return run.main(
        ['--arm', 'replay', '--predictions', str(args.save_predictions), '--out', str(args.out), '--label', args.label]
        + ['--condition', args.condition, '--judge', args.judge, '--judge-model', args.judge_model]
    )


if __name__ == '__main__':
    raise SystemExit(main())
