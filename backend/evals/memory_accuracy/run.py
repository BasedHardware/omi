"""Run the memory accuracy eval and write one results JSON.

Arms:
  l1      the production L1 memory extractor on a live model through gateway.py: --provider gateway (default, the
          Omi LLM gateway; --model gpt-6-luna is the production baseline, a Gemini id the Vertex PT candidate),
          vertex (the gateway, Gemini ids only) or openai. Spend is capped by --budget-usd (default $2.00) and
          the run stops, exit 3, before a call that could pass it.
  replay  score a predictions JSONL written by an earlier run, or exported from elsewhere (offline, $0)

Conditions:
  clean     the scripted transcript with confirmed owner voice
  pipeline  the same transcript after perturb.py's transcription and diarization damage
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from evals.memory_accuracy import gateway
from evals.memory_accuracy.adapter import Invoker, extract_memories, production_flags
from evals.memory_accuracy.contracts import ROOT, Conversation, Day, counts, digest, load_days
from evals.memory_accuracy.judge import TaskJudge, TrapJudge
from evals.memory_accuracy.match import Confirm
from evals.memory_accuracy.metrics import aggregate, score_conversation
from evals.memory_accuracy.perturb import pipeline_day

CONDITIONS = ('clean', 'pipeline')
DEFAULT_MODEL = gateway.DEFAULT_MODEL


def condition_days(days: list[Day], condition: str) -> list[Day]:
    if condition == 'clean':
        return days
    if condition == 'pipeline':
        return [pipeline_day(day) for day in days]
    raise ValueError(f'unknown condition {condition!r}')


def predict_l1(
    days: list[Day], llm_factory: Callable[[], Invoker], *, workers: int = 4, attempts: int = 2
) -> dict[str, dict[str, Any]]:
    """conversation id -> {'memories': [...]} or {'memories': [], 'error': ...}. Retries once, never hides errors."""
    jobs = [(day, conversation) for day in days for conversation in day.conversations]

    def one(job: tuple[Day, Conversation]) -> tuple[str, dict[str, Any]]:
        day, conversation = job
        error = None
        for _ in range(attempts):
            started = time.monotonic()
            try:
                memories = extract_memories(day, conversation, llm_factory())
                return conversation.id, {'memories': memories, 'latency_s': round(time.monotonic() - started, 2)}
            except Exception as exc:
                if gateway.over_budget(exc):
                    raise gateway.BudgetExceeded(
                        str(exc)
                    ) from exc  # recorded per conversation and counted in the aggregate
                error = f'{type(exc).__name__}: {str(exc)[:200]}'
        return conversation.id, {'memories': [], 'error': error}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return dict(pool.map(one, jobs))


def gold_predictions(days: list[Day]) -> dict[str, dict[str, Any]]:
    """Predictions that restate every keep fact and action item from the gold, as a correct extractor would.

    Scoring them must give perfect recall and no traps: the offline self-check of the dataset and the scorer."""

    def about(day: Day, value: str) -> str:
        if value == 'user':
            return 'the user'
        person = day.person(value)
        return person.name if person else value

    table: dict[str, dict[str, Any]] = {}
    for day in days:
        for conversation in day.conversations:
            segments = {segment.id: segment.text for segment in conversation.segments}
            table[conversation.id] = {
                'memories': [
                    {
                        'text': fact.fact,
                        'about': about(day, fact.about),
                        'evidence_quotes': [segments[segment_id] for segment_id in fact.evidence],
                    }
                    for fact in conversation.gold.keep
                ],
                'action_items': [
                    {
                        'description': item.task,
                        'owner': about(day, item.owner),
                        'due': item.due.isoformat() if item.due else None,
                    }
                    for item in conversation.gold.action_items
                ],
            }
    return table


def load_predictions(path: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """JSONL rows: {"condition": ..., "conversation": ..., "memories": [...], "action_items": [...]?}."""
    table: dict[str, dict[str, dict[str, Any]]] = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        payload = {key: value for key, value in row.items() if key not in {'condition', 'conversation'}}
        table.setdefault(row['condition'], {})[row['conversation']] = payload
    return table


def write_predictions(path: Path, predictions: dict[str, dict[str, dict[str, Any]]]) -> None:
    lines = [
        json.dumps({'condition': condition, 'conversation': conversation_id, **payload}, ensure_ascii=False)
        for condition, table in predictions.items()
        for conversation_id, payload in sorted(table.items())
    ]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def dump_results(report: dict[str, Any]) -> str:
    """Indented summary, one line per conversation: readable, and a small diff when one conversation changes."""
    rows: dict[str, str] = {}
    conditions: dict[str, Any] = {}
    for condition, scored in report['conditions'].items():
        placeholders: list[str] = []
        for row in scored['conversations']:
            key = f'@@row{len(rows)}@@'
            rows[key] = json.dumps(row, ensure_ascii=False)
            placeholders.append(key)
        conditions[condition] = {**scored, 'conversations': placeholders}
    text = json.dumps({**report, 'conditions': conditions}, indent=2, ensure_ascii=False)
    for key, row in rows.items():
        text = text.replace(f'"{key}"', row)
    return text


def score(
    days: list[Day],
    predictions: dict[str, dict[str, dict[str, Any]]],
    conditions: tuple[str, ...],
    confirm_trap: Confirm | None = None,
    confirm_task: Confirm | None = None,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for condition in conditions:
        scored_days = condition_days(days, condition)
        table = predictions.get(condition, {})
        rows = [
            score_conversation(
                day,
                conversation,
                table.get(conversation.id, {'memories': [], 'error': 'missing_prediction'}),
                confirm_trap,
                confirm_task,
            )
            for day in scored_days
            for conversation in day.conversations
        ]
        results[condition] = {'aggregate': aggregate(scored_days, rows), 'conversations': rows}
    return results


def _git_head() -> str | None:
    try:
        return subprocess.run(
            ['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True, cwd=ROOT
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--arm', choices=('l1', 'replay'), default='replay')
    parser.add_argument('--condition', choices=(*CONDITIONS, 'both'), default='both')
    parser.add_argument('--predictions', type=Path, help='with --arm replay, the predictions JSONL to score')
    gateway.add_arguments(parser)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--days', nargs='*', help='only these day ids, e.g. day_01 day_02')
    parser.add_argument('--out', type=Path, help='results JSON path (default: stdout)')
    parser.add_argument('--save-predictions', type=Path, help='with --arm l1, also write the raw predictions JSONL')
    parser.add_argument(
        '--judge',
        choices=('cache', 'live', 'none'),
        default='cache',
        help='trap judge: cached verdicts only (default, offline), fill misses live through --provider, or none',
    )
    parser.add_argument('--judge-model', default=DEFAULT_MODEL)
    parser.add_argument('--label', default='', help='the A/B arm name stored in the results, e.g. luna or vertex-pt')
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except gateway.ClientConfigError as exc:
        print(f'memory_accuracy: {exc}', file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:

    days = load_days()
    if args.days:
        days = [day for day in days if day.id in set(args.days)]
    conditions = CONDITIONS if args.condition == 'both' else (args.condition,)

    live = args.arm == 'l1' or args.judge == 'live'
    budget = None
    endpoint = None
    if live:
        models = ([args.model] if args.arm == 'l1' else []) + ([args.judge_model] if args.judge == 'live' else [])
        budget = gateway.budget_from_args(args, models)
        endpoint = gateway.resolve_endpoint(
            args.provider, args.model, base_url=args.base_url, token_file=args.token_file
        )
    if args.arm == 'l1':
        assert budget is not None and endpoint is not None

        def factory() -> Invoker:
            return gateway.BudgetedChat(endpoint, args.model, budget, timeout=120)

        source = f'{args.provider}:{args.model}'
        try:
            predictions = {
                condition: {
                    conversation_id: {**payload, 'source': source}
                    for conversation_id, payload in predict_l1(
                        condition_days(days, condition), factory, workers=args.workers
                    ).items()
                }
                for condition in conditions
            }
        except gateway.BudgetExceeded as exc:
            print(f'memory_accuracy: {exc}; stopped, nothing scored ({budget.summary()})', file=sys.stderr)
            return 3
        if budget.refused:  # a refusal the extractor swallowed still stops the run: nothing partial is scored
            print(f'memory_accuracy: budget refused {budget.refused} call(s); nothing scored', file=sys.stderr)
            return 3
        if args.save_predictions:
            write_predictions(args.save_predictions, predictions)
    else:
        if not args.predictions:
            raise gateway.ClientConfigError('--arm replay needs --predictions')
        predictions = load_predictions(args.predictions)

    sources = sorted(
        {
            str(payload.get('source'))
            for table in predictions.values()
            for payload in table.values()
            if payload.get('source')
        }
    )
    judge = task_judge = None
    if args.judge != 'none':
        judge_model = None
        judge_name = ''
        if args.judge == 'live':
            assert budget is not None and endpoint is not None
            judge_model = gateway.BudgetedChat(endpoint, args.judge_model, budget)
            judge_name = f'{args.provider}:{args.judge_model}'
        judge = TrapJudge(model=judge_model, model_name=judge_name)
        task_judge = TaskJudge(model=judge_model, model_name=judge_name)
    try:
        scored = score(days, predictions, conditions, judge, task_judge)
    except gateway.BudgetExceeded as exc:
        print(f'memory_accuracy: {exc}; stopped, nothing scored', file=sys.stderr)
        return 3
    if budget is not None and budget.refused:
        print(f'memory_accuracy: budget refused {budget.refused} judge call(s); nothing scored', file=sys.stderr)
        return 3
    report: dict[str, Any] = {
        'meta': {
            'model_sources': sources,
            'arm': args.arm,
            'provider': args.provider if args.arm == 'l1' else None,
            'model': args.model if args.arm == 'l1' else None,
            'predictions': None if args.arm == 'l1' else str(args.predictions.name),
            'label': args.label,
            'conditions': list(conditions),
            'dataset_sha256': digest(days),  # the days evaluated: --days subsets never compare
            'dataset_counts': counts(days),
            'production_flags': production_flags(),
            'trap_judge': judge.stats() if judge else None,
            'task_judge': task_judge.stats() if task_judge else None,
            'budget': budget.summary() if budget else None,
            'git_head': _git_head(),
            'created_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        },
        'conditions': scored,
    }
    text = dump_results(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + '\n', encoding='utf-8')
    else:
        print(text)
    if judge:
        print(f'memory_accuracy: trap judge cache misses: {judge.misses}', file=sys.stderr)
    for condition in conditions:
        summary: dict[str, Any] = scored[condition]['aggregate']
        print(
            f"{condition}: keep_recall={summary['keep_recall']} critical_recall={summary['critical_recall']} "
            f"precision={summary['precision']} trap_hit_rate={summary['trap_hit_rate']} "
            f"wrong_subject={summary['wrong_subject']} errors={summary['errors']}",
            file=sys.stderr,
        )
        actions = summary.get('action_items')
        if actions:
            print(
                f"{condition}: owner_task_recall={actions['owner_task_recall']} "
                f"task_list_precision={actions['task_list_precision']} others_recall={actions['others_recall']} "
                f"action_recall={actions['recall']} action_precision={actions['precision']} "
                f"owner_accuracy={actions['owner_accuracy']} due_accuracy={actions['due_accuracy']} "
                f"due_left_empty={actions['due_left_empty']}",
                file=sys.stderr,
            )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
