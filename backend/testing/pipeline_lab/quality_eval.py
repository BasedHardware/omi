"""One entrypoint for Omi's golden quality evals. Every receipt it writes holds numbers only: no transcript text,
no memory text, no names, no uids.

    python -m testing.pipeline_lab.quality_eval ci --out receipt.json
        $0, offline, seconds: the speaker bench on the committed public-libri corpus (replayed cassettes, regression
        floors below), the notes-quality set and scorer (right answers score 100, empty ones 0), and the STT
        WER/CER/MER scorer self-check. Exit 0 when every check passes, 1 otherwise.

    python -m testing.pipeline_lab.quality_eval ab --suite memory --work DIR --out ab.json \\
        --base-model gpt-6-luna --candidate-provider vertex --candidate-model gemini-3.8-flash \\
        [--token-file 0600-FILE] [--budget-usd 15]
        Live, budgeted: both arms answer the notes-quality set through the Omi LLM gateway, the product saves the
        answers, and both are scored (evals/notes_quality). Exit 1 on regression, 3 when a budget stopped. `--only en`
        runs a part of the set. A stopped run goes on when it is started again with the same --work.

    python -m testing.pipeline_lab.quality_eval ab --suite wer --work DIR --out ab.json --blocks BLOCKS.json \\
        --base soniox --candidate parakeet [--base-key-file 0600-FILE] [--budget-usd 0.50]
        Public-audio STT swap (evals/stt_wer): transcribe with both engines, score, compare. Same exit codes.

The `ci` receipt is the input for the workspace's quality `current.md` producer: `schema`, `passed` and, per check,
`passed`, `metrics`, `floors` and `failures`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = 'omi.quality_eval.ci/v1'
BACKEND = Path(__file__).resolve().parents[2]

# public-libri regression floors. Replayed cassettes are exact, so the bench is deterministic: measured 2026-12-15
# at origin/main ae3c595129cc (386 words, 5 conversations): attribution 0.9896, owner precision 0.9890, owner recall
# 1.0, named accuracy 0.9935, wrong-name rate 0.0052, named coverage 0.7927, speaker-count error 0.0. Each floor
# allows about one word of slack. Clean read speech: a floor against regressions, not a product quality number.
SPEAKER_FLOORS = (
    'base.attribution>=0.985',
    'base.owner_precision>=0.985',
    'base.owner_recall>=0.995',
    'base.named_accuracy>=0.99',
    'base.wrong_name_rate<=0.008',
    'base.named_coverage>=0.79',
    'base.mean_abs_speaker_count_error<=0.0',
)
SPEAKER_METRICS = (
    'words',
    'conversations',
    'attribution',
    'owner_precision',
    'owner_recall',
    'named_accuracy',
    'wrong_name_rate',
    'named_coverage',
    'mean_abs_speaker_count_error',
)
# (reference, hypothesis, metric, expected rate): synthetic text, exact answers by hand.
STT_SELF_CHECK = (
    ('The cat sat on the mat.', 'the cat sat on a mat', 'wer', 1 / 6),
    ('Hello, world!', 'hello world', 'wer', 0.0),
    ('ｆｕｌｌｗｉｄｔｈ text', 'fullwidth text', 'wer', 0.0),  # NFKC folds full-width forms
    ('今天天气很好', '今天天汽很好', 'cer', 1 / 6),
    ('我们 meeting 三点', '我们 meeting 四点', 'mer', 1 / 5),
    ('one two three', '', 'wer', 1.0),
)


def _git_head() -> Optional[str]:
    try:
        return subprocess.run(
            ['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True, cwd=BACKEND
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def speaker_check() -> dict[str, Any]:
    """The speaker bench on public-libri from committed cassettes, in a throwaway owner-only lab root."""
    from testing.pipeline_lab.speakers import bench, corpus

    started = time.monotonic()
    saved = {
        name: os.environ.get(name)
        for name in ('OMI_PIPELINE_LAB_ROOT', 'HOSTED_DIARIZATION_API_URL', 'HOSTED_SPEAKER_EMBEDDING_API_URL')
    }
    try:
        with tempfile.TemporaryDirectory(prefix='omi-quality-eval-') as work:
            root = Path(work) / 'lab'
            root.mkdir(mode=0o700)
            out = root / 'bench'
            out.mkdir(mode=0o700)
            os.environ['OMI_PIPELINE_LAB_ROOT'] = str(root)
            os.environ.pop('HOSTED_DIARIZATION_API_URL', None)
            os.environ.pop('HOSTED_SPEAKER_EMBEDDING_API_URL', None)
            report = bench.bench(corpus.load('public-libri'), [bench.Arm.parse('base')], mode='replay', out=out)
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    arm = report['arms']['base']
    pooled = arm.get('pooled') or {}
    failures = bench.check_gates(report, list(SPEAKER_FLOORS))
    misses = sum(int(route.get('miss') or 0) for route in (report.get('peer') or {}).values())
    if arm.get('errors'):
        failures.append(f"arm errors: {arm['errors']}")
    if misses:
        failures.append(f'cassette misses: {misses}')
    return {
        'passed': not failures,
        'corpus': 'public-libri',
        'seconds': round(time.monotonic() - started, 1),
        'metrics': {name: pooled.get(name) for name in SPEAKER_METRICS},
        'cassette_misses': misses,
        'floors': list(SPEAKER_FLOORS),
        'failures': failures,
    }


def notes_check() -> dict[str, Any]:
    """The set loads, right answers score 100 in every language, and empty ones 0. Saving is left to its own tests."""
    from evals.notes_quality import dataset, run
    from evals.notes_quality.judge import AnchorJudge

    started = time.monotonic()
    data = dataset.load()
    metrics: dict[str, Any] = {'conversations': len(data.all), 'people': len(data.people)}
    failures = []
    for kind, want in (('perfect', 100.0), ('empty', 0.0)):
        _, meant = run.built(data, kind)
        languages = run.evaluate(data, run.unsaved(data, meant), AnchorJudge()).numbers['languages']
        metrics[kind] = {language: row['all'] for language, row in languages.items()}
        failures += [f'{kind} {name}: {got} (want {want})' for name, got in metrics[kind].items() if got != want]
    return {
        'passed': not failures,
        'seconds': round(time.monotonic() - started, 1),
        'metrics': metrics,
        'floors': ['perfect==100', 'empty==0'],
        'failures': failures,
    }


def stt_check() -> dict[str, Any]:
    from evals.stt_wer import score

    failures = []
    for index, (reference, hypothesis, metric, want) in enumerate(STT_SELF_CHECK):
        got = score.error_rate(reference, hypothesis, metric)
        if got is None or abs(got - want) > 1e-9:
            failures.append(f'case {index} {metric}: {got} (want {want:.4f})')
    return {
        'passed': not failures,
        'metrics': {'cases': len(STT_SELF_CHECK), 'failed_cases': len(failures)},
        'floors': ['failed_cases==0'],
        'failures': failures,
    }


def ci() -> dict[str, Any]:
    checks = {'speakers_public_libri': speaker_check(), 'notes_quality': notes_check(), 'stt_wer': stt_check()}
    return {
        'schema': SCHEMA,
        'created_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'git_head': _git_head(),
        'passed': all(check['passed'] for check in checks.values()),
        'checks': checks,
    }


def memory_gauge_receipt(
    base: dict[str, float], candidate: dict[str, float], *, items: int, cost_usd: float, generated: str | None = None
) -> dict[str, Any]:
    """Numbers-only Pillar 3 gauge receipt matching `omi-workspace:infra/quality/gauge/producer.py`."""
    stamp = generated or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    return {
        'generated': stamp,
        'cost_usd': round(float(cost_usd), 4),
        'items': items,
        'luna': base,
        'candidate': candidate,
    }


def _memory_ab(args: argparse.Namespace, work: Path) -> tuple[dict[str, Any], int]:
    from evals.notes_quality import dataset, gateway, record, run
    from evals.notes_quality.judge import AnchorJudge, ModelJudge

    def rates(model: str) -> tuple[float, float]:
        found = gateway.card_rates(model)
        if found is None:
            raise SystemExit(f'no rate card for {model!r}')
        return found

    data = dataset.load().only(args.only)
    arms = {'base': (args.base_provider, args.base_model), 'candidate': (args.candidate_provider, args.candidate_model)}
    receipt: dict[str, Any] = {'suite': 'memory', 'arms': {name: list(arm) for name, arm in arms.items()}, 'spend': {}}
    # A third each for the two arms and for judging them.
    third = args.budget_usd / 3
    for name, (provider, model) in arms.items():
        endpoint = gateway.resolve_endpoint(provider, model, base_url=args.base_url, token_file=args.token_file)
        done = record.record(data, work / f'notes-{name}.jsonl', record.Live(endpoint, model, rates(model), third), 4)
        receipt['spend'][name] = done['spent_usd']
        if done['over_budget'] or done['stopped']:
            receipt['error'] = f'{name}: {len(done["stopped"])} accounts stopped'
            return receipt, 3 if done['over_budget'] else 2
    judge: Any = AnchorJudge()
    budget = gateway.Budget(third, *rates(args.judge_model))
    if args.judge == 'live':
        endpoint = gateway.resolve_endpoint(
            'gateway', args.judge_model, base_url=args.base_url, token_file=args.token_file
        )
        chat = gateway.BudgetedChat(endpoint, args.judge_model, budget)

        def ask(system: str, user: str) -> str:
            return record.ask(chat, [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}])

        judge = ModelJudge(args.judge_model, ask, work / 'verdicts.jsonl')
    recordings = [run.read_recording(work / f'notes-{name}.jsonl') for name in arms]
    try:
        reports = [run.evaluate(data, saved, judge, 8) for saved in run.replay_many(data, recordings)]
    except gateway.BudgetExceeded as exc:
        receipt['error'] = str(exc)
        return receipt, 3
    receipt['spend']['judge'] = round(budget.spent_usd, 4)
    receipt['total_cost_usd'] = round(sum(receipt['spend'].values()), 4)
    base, candidate = reports
    receipt['base'], receipt['candidate'] = base.numbers, candidate.numbers
    receipt['change'] = run.worse(base, candidate)
    receipt['regressed'] = any(row['regressed'] for row in receipt['change'].values())
    if args.gauge_receipt:
        gauge = memory_gauge_receipt(
            base.pooled, candidate.pooled, items=len(base.scores), cost_usd=receipt['total_cost_usd']
        )
        args.gauge_receipt.parent.mkdir(parents=True, exist_ok=True)
        args.gauge_receipt.write_text(json.dumps(gauge, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return receipt, 1 if receipt['regressed'] else 0


def _wer_ab(args: argparse.Namespace, work: Path) -> tuple[dict[str, Any], int]:
    from evals.stt_wer import compare, run, score

    if not args.blocks:
        raise SystemExit('ab --suite wer needs --blocks')
    blocks = json.loads(args.blocks.read_text(encoding='utf-8'))
    spends, rows = {}, []
    remaining = args.budget_usd
    for arm, engine, key_file in (
        ('base', args.base, args.base_key_file),
        ('candidate', args.candidate, args.candidate_key_file),
    ):
        if engine in run.KEY_ENV:
            if key_file:
                os.environ[run.KEY_ENV[engine]] = run.read_key(key_file)
            if not os.environ.get(run.KEY_ENV[engine]):
                raise SystemExit(f'{engine} needs --{arm}-key-file or {run.KEY_ENV[engine]}')
        out = work / f'wer-{engine}.jsonl'
        spends[arm] = run.transcribe_blocks(
            blocks,
            engine,
            run.make_engine(engine),
            out,
            rate_usd_per_hour=run.usd_per_hour(engine),
            budget_usd=remaining,
            workers=1 if engine == 'parakeet' else 4,
        )
        remaining -= spends[arm]['spent_usd_rate_card']
        if spends[arm]['refused_over_budget']:
            return {'suite': 'wer', 'spend': spends}, 3
        rows += score.load_jsonl(out)
    scores = score.score(blocks, rows)
    (work / 'wer-scores.json').write_text(json.dumps(scores, indent=1) + '\n', encoding='utf-8')
    result = compare.compare(scores, scores, args.base, args.candidate, args.tolerance)
    return {'suite': 'wer', 'spend': spends, **result}, 1 if result['regressed'] else 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python -m testing.pipeline_lab.quality_eval',
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest='command', required=True)
    ci_parser = sub.add_parser('ci', help='$0 deterministic checks; numbers-only receipt')
    ci_parser.add_argument('--out', type=Path, required=True)
    ab = sub.add_parser('ab', help='budgeted live A/B; numbers-only receipt')
    ab.add_argument('--suite', choices=('memory', 'wer'), required=True)
    ab.add_argument('--out', type=Path, required=True)
    ab.add_argument('--work', type=Path, required=True, help='private directory for predictions and transcripts')
    ab.add_argument('--budget-usd', type=float, help='total cap (default: memory $15.00, wer $0.50)')
    ab.add_argument('--base-provider', default='gateway')
    ab.add_argument('--base-model', default=os.environ.get('OMI_LUNA_MODEL', 'gpt-6-luna'))
    ab.add_argument('--candidate-provider', default='vertex')
    ab.add_argument('--candidate-model')
    ab.add_argument('--only', nargs='*', default=[], help='memory: ids that start with this, such as en or ru-zarema')
    ab.add_argument(
        '--judge',
        choices=('live', 'anchors'),
        default='live',
        help='memory: a model decides what is right (its answers are kept in --work), or the free, coarse anchors',
    )
    ab.add_argument('--judge-model', default=os.environ.get('OMI_LUNA_MODEL', 'gpt-6-luna'))
    ab.add_argument(
        '--gauge-receipt',
        type=Path,
        help='write a numbers-only Pillar 3 memory/action-item gauge receipt for omi-quality-gauge',
    )
    ab.add_argument('--token-file', type=Path)
    ab.add_argument('--base-url')
    ab.add_argument('--blocks', type=Path)
    ab.add_argument('--base', default='soniox')
    ab.add_argument('--candidate', default='parakeet')
    ab.add_argument('--base-key-file', type=Path)
    ab.add_argument('--candidate-key-file', type=Path)
    ab.add_argument('--tolerance', type=float, default=0.01)
    args = parser.parse_args(argv)

    if args.command == 'ci':
        receipt = ci()
        code = 0 if receipt['passed'] else 1
    else:
        if args.budget_usd is None:
            args.budget_usd = 15.0 if args.suite == 'memory' else 0.5
        if args.suite == 'memory' and not args.candidate_model:
            parser.error('ab --suite memory needs --candidate-model')
        args.work.mkdir(mode=0o700, parents=True, exist_ok=True)
        receipt, code = (_memory_ab if args.suite == 'memory' else _wer_ab)(args, args.work)
        receipt = {'schema': 'omi.quality_eval.ab/v1', 'git_head': _git_head(), 'exit_code': code, **receipt}
    args.out.write_text(json.dumps(receipt, indent=1) + '\n', encoding='utf-8')
    print(json.dumps({'out': str(args.out), 'exit_code': code}))
    return code


if __name__ == '__main__':
    sys.exit(main())
