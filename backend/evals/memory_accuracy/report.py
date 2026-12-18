"""Render a results JSON from run.py as a markdown report with the worst misses by conversation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _pct(value: float | None) -> str:
    return 'n/a' if value is None else f'{value * 100:.1f}%'


def _ci(value: list[float] | None) -> str:
    return '' if not value else f' ({value[0] * 100:.0f} to {value[1] * 100:.0f})'


def _badness(row: dict[str, Any]) -> tuple[int, int, int]:
    critical_missed = sum(1 for item in row['keep_missed'] if item['critical'])
    wrong = row['outcomes'].get('wrong_subject', 0)
    return (
        critical_missed * 3 + len(row['traps_hit']) * 2 + wrong * 2 + len(row['keep_missed']),
        critical_missed,
        wrong,
    )


def render(results: dict[str, Any], *, worst: int = 8) -> str:
    meta = results['meta']
    lines = [
        '# Memory accuracy report',
        '',
        f"Arm `{meta['arm']}`, model `{', '.join(meta.get('model_sources') or [meta.get('model') or 'unknown'])}`, dataset `{meta['dataset_sha256'][:12]}`, "
        f"{meta['dataset_counts']['days']} days, {meta['dataset_counts']['conversations']} conversations.",
        f"Production flags: {', '.join(f'{key}={value}' for key, value in meta['production_flags'].items())}.",
    ]
    if meta.get('label'):
        lines.append(f"Label: {meta['label']}")
    if trap_judge := meta.get('trap_judge'):
        misses = trap_judge['misses']
        lines.append(f'Trap judge cache misses: {misses}.')
        if misses:
            lines.append('Trap scores are provisional. Compare requires verdicts for every candidate.')
    names = list(results['conditions'])
    aggregates = [results['conditions'][name]['aggregate'] for name in names]
    lines += ['', '## Summary', '', '| metric | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names)]
    rows = (
        ('Keep recall (95% CI)', lambda a: _pct(a['keep_recall']) + _ci(a['keep_recall_ci95'])),
        ('Critical recall (95% CI)', lambda a: _pct(a['critical_recall']) + _ci(a['critical_recall_ci95'])),
        ('Precision (95% CI)', lambda a: _pct(a['precision']) + _ci(a['precision_ci95'])),
        (
            'Distinct precision, restatements removed (95% CI)',
            lambda a: _pct(a['distinct_precision']) + _ci(a['distinct_precision_ci95']),
        ),
        (
            'Noise rate: traps, wrong subject, unlabeled (95% CI)',
            lambda a: _pct(a['noise_rate']) + _ci(a['noise_rate_ci95']),
        ),
        ('Duplicate rate', lambda a: _pct(a['duplicate_rate'])),
        ('Precision over labeled items only', lambda a: _pct(a['labeled_precision'])),
        ('Trap hit rate (95% CI)', lambda a: _pct(a['trap_hit_rate']) + _ci(a['trap_hit_rate_ci95'])),
        ('Wrong subject', lambda a: str(a['wrong_subject'])),
        ('Duplicates', lambda a: str(a['duplicates'])),
        ('Unlabeled (review these)', lambda a: str(a['unlabeled'])),
        ('Quotes not found in transcript', lambda a: str(a['ungrounded'])),
        ('Memories written', lambda a: str(a['predicted_memories'])),
        ('Extraction errors', lambda a: str(a['errors'])),
    )
    for title, cell in rows:
        lines.append(f'| {title} | ' + ' | '.join(cell(aggregate) for aggregate in aggregates) + ' |')
    if any('action_items' in aggregate for aggregate in aggregates):
        for key in (
            'owner_task_recall',
            'task_list_precision',
            'others_recall',
            'recall',
            'precision',
            'owner_accuracy',
            'due_accuracy',
        ):
            lines.append(
                f'| Action items {key.replace("_", " ")} | '
                + ' | '.join(_pct(aggregate.get('action_items', {}).get(key)) for aggregate in aggregates)
                + ' |'
            )
        lines.append(
            "| Other people's tasks put on the owner's task list | "
            + ' | '.join(
                str(aggregate.get('action_items', {}).get('others_on_task_list', '')) for aggregate in aggregates
            )
            + ' |'
        )
        lines.append(
            '| Action items found with the date left empty | '
            + ' | '.join(str(aggregate.get('action_items', {}).get('due_left_empty', '')) for aggregate in aggregates)
            + ' |'
        )
    lines += ['', '## Traps hit by kind', '', '| trap | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names)]
    kinds = sorted({kind for aggregate in aggregates for kind in aggregate['trap_hits_by_kind']})
    for kind in kinds:
        cells = []
        for aggregate in aggregates:
            value = aggregate['trap_hits_by_kind'].get(kind)
            cells.append(f"{value['hit']}/{value['total']}" if value else 'n/a')
        lines.append(f'| {kind} | ' + ' | '.join(cells) + ' |')

    for name in names:
        conversations = sorted(results['conditions'][name]['conversations'], key=_badness, reverse=True)
        lines += ['', f'## Worst conversations: {name}', '']
        for row in conversations[:worst]:
            if _badness(row)[0] == 0:
                break
            lines.append(f"### {row['conversation']}")
            if row.get('error'):
                lines.append(f"- extraction error: {row['error']}")
            for item in row['keep_missed']:
                lines.append(f"- missed{' (critical)' if item['critical'] else ''}: {item['fact']}")
            for item in row['traps_hit']:
                lines.append(f"- trap `{item['trap']}` written: {item['claim']}")
            for match in row['matches']:
                if match['outcome'] == 'wrong_subject':
                    lines.append(f"- wrong subject: \"{match['text']}\" filed under `{match['about']}`")
            lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--worst', type=int, default=8)
    args = parser.parse_args(argv)
    text = render(json.loads(args.results.read_text(encoding='utf-8')), worst=args.worst)
    if args.out:
        args.out.write_text(text, encoding='utf-8')
    else:
        print(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
