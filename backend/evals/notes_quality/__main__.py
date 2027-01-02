"""python -m evals.notes_quality <command>. See README.md."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from evals.notes_quality import agree, answers, dataset, gateway, judge, record, run, selftest


def check(paths: list[Path]) -> int:
    """Name every bad conversation, not only the first."""
    failures, seen = [], []
    for path in paths or _files():
        try:
            raw = dataset._read(path)
        except Exception as exc:
            failures.append(f'{path.name}: {exc}')
            continue
        if isinstance(raw, dict):
            try:
                seen += dataset.load_person(path).conversations
            except dataset.DatasetError as exc:
                failures.append(str(exc))
            continue
        for row in raw:
            try:
                seen.append(dataset._build(row))
            except dataset.DatasetError as exc:
                failures.append(str(exc))
    for failure in failures:
        print('BAD', failure)
    print(f'{len(seen)} good, {len(failures)} bad')
    print('languages', dict(Counter(c.language for c in seen).most_common()))
    print('shapes', dict(Counter(s for c in seen for s in c.shape).most_common()))
    print('heard', dict(Counter(c.heard for c in seen)))
    return 1 if failures else 0


def blind(out: Path, paths: list[Path]) -> int:
    """Write the transcripts without their answers, for the second pass."""
    out.mkdir(parents=True, exist_ok=True)
    for path in paths or _files():
        raw = dataset._read(path)
        rows = raw['conversations'] if isinstance(raw, dict) else raw
        shared = {key: raw[key] for key in ('lang', 'tz', 'owner')} if isinstance(raw, dict) else {}
        parts = []
        for row in rows:
            row = {**shared, **row}
            voices = {**(raw['voices'] if isinstance(raw, dict) else {}), **(row.get('voices') or {})}
            used = {line.voice for line in dataset.parse_lines(row['text'], voices)}
            who = '\n'.join(f'  {key}: {value["who"]}' for key, value in voices.items() if key in used)
            parts.append(
                f'=== {row["id"]}\nlanguage of the note: {row["lang"]}\nstarted: {row["at"]:%A %Y-%m-%d %H:%M} {row["tz"]}\n'
                f'owner: {row["owner"]}\nvoices:\n{who}\ntranscript:\n{row["text"].strip()}\n'
            )
        (out / f'{path.stem}.txt').write_text('\n'.join(parts), encoding='utf-8')
    return 0


def _files() -> list[Path]:
    return [*sorted(dataset.DATA.glob('*.yaml')), *sorted((dataset.DATA / 'people').glob('*.yaml'))]


def show_agreement(second: Path, only: list[str]) -> int:
    found, counts = agree.compare(dataset.load().only(only).all, second)
    for key, rows in found.items():
        print(*([f'=== {key}'] + [f'- {row}' for row in rows] if rows else []), sep='\n', end='\n' if rows else '')
    for part in agree.PARTS:
        print(
            f'{part}: {counts[f"{part} first found"]} of {counts[f"{part} first"]} are in the second, '
            f'{counts[f"{part} second found"]} of {counts[f"{part} second"]} are in the first'
        )
    print(f'of {counts["task pairs"]} shared tasks, {counts["task owner agrees"]} agree on the owner')
    print(f'and {counts["task date agrees"]} of those on the date; keep differs {counts["keep differs"]} times')
    return 0


def run_selftest(only: list[str], workers: int, quick: bool) -> int:
    same = selftest.measure(selftest.same_everywhere(), workers)
    problems = selftest.failures(same) + selftest.unequal(same)
    print('one conversation in twelve languages')
    print(selftest.table(same))
    if not quick:
        found = selftest.measure(dataset.load().only(only), workers)
        problems += selftest.failures(found)
        print('\nthe whole set')
        print(selftest.table(found))
    for problem in problems:
        print('BAD', problem)
    print(f'{len(problems)} problems')
    return 1 if problems else 0


def _rates(model: str, args: argparse.Namespace) -> tuple[float, float]:
    if args.price_in is not None and args.price_out is not None:
        return args.price_in, args.price_out
    rates = gateway.card_rates(model)
    if rates is None:
        raise gateway.ClientConfigError(f'no rate card for {model!r}: pass --price-in and --price-out')
    return rates


def run_estimate(args: argparse.Namespace) -> int:
    found = record.estimate(
        dataset.load().only(args.only), _rates(args.model, args), _rates(args.judge_model, args), args.workers
    )
    print(
        f'{args.model}: {found["calls"]:,} calls, about {found["in"]:,} tokens in and {found["out"]:,} out, '
        f'${found["record_usd"]:.2f}'
    )
    print(f'judge {args.judge_model}: at most {2 * found["judge_calls"]:,} calls, ${found["judge_usd"]:.2f}')
    print('prices are the dearest band of the gateway rate cards; see record.py for how tokens are counted')
    return 0


def run_record(args: argparse.Namespace) -> int:
    rates = _rates(args.model, args)
    gateway.Budget(args.budget_usd, *rates)  # refuse a bad limit or price here, not inside a worker
    endpoint = gateway.resolve_endpoint(args.provider, args.model, base_url=args.base_url, token_file=args.token_file)
    live = record.Live(endpoint, args.model, rates, args.budget_usd)
    result = record.record(dataset.load().only(args.only), args.out, live, args.workers)
    print(json.dumps(result, ensure_ascii=False))
    return 3 if result['over_budget'] else 1 if result['stopped'] else 0


def _judge(args: argparse.Namespace) -> tuple[judge.Judge, gateway.Budget]:
    budget = gateway.Budget(args.budget_usd, *_rates(args.judge_model, args))
    if args.judge == 'anchors':
        return judge.AnchorJudge(), budget
    endpoint = gateway.resolve_endpoint(
        args.provider, args.judge_model, base_url=args.base_url, token_file=args.token_file
    )
    chat = gateway.BudgetedChat(endpoint, args.judge_model, budget)

    def ask(system: str, user: str) -> str:
        return record.ask(chat, [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}])

    return judge.ModelJudge(args.judge_model, ask, args.verdicts), budget


def run_score(args: argparse.Namespace) -> int:
    """Score a recording twice, as the model answered and after saving; with two recordings, compare them."""
    data, (by, budget) = dataset.load().only(args.only), _judge(args)
    reports = []
    recordings = [run.read_recording(path) for path in args.recordings]
    for path, texts, outcomes in zip(args.recordings, recordings, run.replay_many(data, recordings, args.workers)):
        if not outcomes:
            print(f'{path}: nothing recorded')
            return 2
        answered = run.unsaved(data, {key: answers.parse(value) for key, value in texts.items()})
        before = run.evaluate(data, answered, by, args.judge_calls)
        after = run.evaluate(data, outcomes, by, args.judge_calls)
        reports.append((before, after))
        print(f'{path}: {len(after.scores)} of {len(data.all)} conversations, judged by {by.name}')
        print('as the model answered\n' + run.table(before.numbers))
        print('after saving\n' + run.table(after.numbers))
        if args.problems:
            for row in after.scores:
                print(*(f'{row.id}: {problem}' for problem in row.problems), sep='\n')
    print(f'judge: {json.dumps(budget.summary())}')
    if args.out:
        rows = [
            {
                'recording': str(path),
                'judge': by.name,
                'answered': before.numbers,
                'saved': after.numbers,
                'conversations': [row.as_dict() for row in after.scores],
            }
            for path, (before, after) in zip(args.recordings, reports)
        ]
        args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    if len(reports) < 2:
        return 0
    change = run.worse(reports[0][1], reports[1][1])
    print('second against first, after saving')
    for area, row in change.items():
        print(f'{area:10}{row["change"]:+7.2f} ± {row["error"]:.2f}' + ('  WORSE' if row['regressed'] else ''))
    return 1 if any(row['regressed'] for row in change.values()) else 0


def _live(parser: argparse.ArgumentParser, budget: float) -> None:
    parser.add_argument('--provider', choices=gateway.PROVIDERS, default='gateway')
    parser.add_argument('--base-url', help='gateway base URL (default: OMI_LLM_GATEWAY_URL)')
    parser.add_argument(
        '--token-file', type=Path, help='owner-only 0600 file; needed for any --base-url of another origin'
    )
    parser.add_argument('--budget-usd', type=float, default=budget, help='limit; a call that could pass it is not sent')
    _prices(parser)


def _prices(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--price-in', type=float, help='USD per 1M input tokens, for a model without a rate card')
    parser.add_argument('--price-out', type=float, help='USD per 1M output tokens, for a model without a rate card')


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='python -m evals.notes_quality')
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('check', help='load the files and name every bad conversation')
    one.add_argument('paths', nargs='*', type=Path)
    one = commands.add_parser('blind', help='write the transcripts without their answers, for a second pass')
    one.add_argument('out', type=Path)
    one.add_argument('paths', nargs='*', type=Path)
    agreement = commands.add_parser('agree', help='list where a second, blind set of answers differs')
    agreement.add_argument('second', type=Path)
    test = commands.add_parser('selftest', help='score built right, wrong and empty answers; free, a few minutes')
    test.add_argument('--quick', action='store_true', help='only the conversation that is the same in all languages')
    price = commands.add_parser('estimate', help='what a real run would cost; free')
    price.add_argument('--model', default=gateway.SERVING, help='`serving`, or one gateway lane for every step')
    price.add_argument('--judge-model', default=gateway.JUDGE_LANE)
    _prices(price)
    live = commands.add_parser('record', help='ask a real model and keep its answers; costs money')
    live.add_argument('out', type=Path, help='JSONL; run again with the same file to go on where it stopped')
    live.add_argument('--model', default=gateway.SERVING, help='`serving`, or one gateway lane for every step')
    _live(live, gateway.DEFAULT_BUDGET_USD)
    scoring = commands.add_parser('score', help='score one recording, or compare two')
    scoring.add_argument('recordings', nargs='+', type=Path)
    scoring.add_argument(
        '--judge', choices=('model', 'anchors'), default='anchors', help='anchors is free but coarse; model costs money'
    )
    scoring.add_argument('--judge-model', default=gateway.JUDGE_LANE)
    scoring.add_argument('--judge-calls', type=int, default=8, help='judge calls at the same time')
    scoring.add_argument('--verdicts', type=Path, default=Path('verdicts.jsonl'), help='judge answers, reused')
    scoring.add_argument('--problems', action='store_true', help='list everything lost or wrong')
    scoring.add_argument('--out', type=Path, help='write the numbers and problems as JSON')
    _live(scoring, gateway.DEFAULT_BUDGET_USD)
    for command in (agreement, test, price, live, scoring):
        command.add_argument('--only', nargs='*', default=[], help='ids that start with this, such as ja or ru-zarema')
    for command in (test, price, live, scoring):
        command.add_argument('--workers', type=int, default=4, help='processes')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == 'check':
            return check(args.paths)
        if args.command == 'blind':
            return blind(args.out, args.paths)
        if args.command == 'agree':
            return show_agreement(args.second, args.only)
        if args.command == 'selftest':
            return run_selftest(args.only, args.workers, args.quick)
        return {'estimate': run_estimate, 'record': run_record, 'score': run_score}[args.command](args)
    except gateway.ClientConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    except gateway.BudgetExceeded as exc:
        print(exc, file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main())
