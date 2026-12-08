"""Numeric quality extractors for day replays and hermetic scenario arms."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from testing.pipeline_lab.quality_schema import Numbers, numeric_quality
from testing.pipeline_lab.scenario.metrics import register_metric, scenario_results


@register_metric('quality', description='numeric card hygiene, leakage, LLM latency and operation counts')
def quality_metrics(run_dir: Path) -> Numbers:
    if (run_dir / 'verdict.json').is_file():
        return {
            f'scenario_{index}.{metric}': value
            for index, (_, result) in enumerate(scenario_results(run_dir), 1)
            for metric, value in numeric_quality(result.get('quality') or {}).items()
        }
    if (run_dir / 'result.json').is_file():
        return numeric_quality(json.loads((run_dir / 'result.json').read_text()).get('quality') or {})
    if not (run_dir / 'conversations').is_dir() and not (run_dir / 'chain.json').is_file():
        if (run_dir / 'quality.json').is_file():
            return numeric_quality(json.loads((run_dir / 'quality.json').read_text()))
        raise ValueError('not a day replay or scenario result directory')
    from testing.pipeline_lab.quality_metrics import day_metrics

    return day_metrics(run_dir)


def report(runs: Sequence[Path], ground_truth: Path | None = None) -> list[Numbers]:
    ledger = None
    if ground_truth is not None:
        from testing.pipeline_lab.quality_ledger import evaluate
        from testing.pipeline_lab.quality_metrics import day_cards

        # Unlike run logs, the ledger is a complete input. A malformed last line must fail.
        ledger = [json.loads(line) for line in ground_truth.read_text(encoding='utf-8').splitlines() if line.strip()]
    result = []
    for run in runs:
        metrics = quality_metrics(run)
        if ledger is not None:
            if not (run / 'conversations').is_dir():
                raise ValueError('ledger scoring requires day conversation artifacts')
            metrics.update(evaluate(run, day_cards(run), ledger))
        result.append(metrics)
    return result


def format_report(runs: Sequence[Numbers]) -> str:
    keys = sorted(set().union(*runs))
    width = max([len('Metric'), *(len(key) for key in keys)])
    lines = ['  '.join([f'{"Metric":<{width}}', *(f'{"Run " + str(i + 1):>14}' for i in range(len(runs)))])]
    for key in keys:
        values = [f'{run[key]:.9g}' if key in run else '—' for run in runs]
        lines.append('  '.join([f'{key:<{width}}', *(f'{value:>14}' for value in values)]))
    return '\n'.join(lines)
