"""Word, character and mixed error rates for STT hypotheses against public references. Numbers only out.

    python -m evals.stt_wer.score BLOCKS.json HYP.jsonl [HYP.jsonl ...] [--out scores.json]

Metric per set: CER for Chinese, Japanese and Korean (`*-zh`, `*-ja`, `*-ko`), MER for code-switched sets
(`ascend*`: each CJK character and each Latin word is one token), WER elsewhere; a block may name its own `metric`.
Text is NFKC-normalised, lowercased and stripped of punctuation and symbols. Numbers are not normalised ("40" vs
"forty"), which inflates every engine a little. The rate is pooled per set: total edits over total reference tokens.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable

_CJK = '぀-ヿ㐀-䶿一-鿿가-힯豈-﫿'
MIXED_TOKEN = re.compile(f'[{_CJK}]|[^{_CJK}]+')
METRICS = ('wer', 'cer', 'mer')


def normalize(text: str | None) -> str:
    text = unicodedata.normalize('NFKC', text or '').lower()
    text = ''.join(' ' if unicodedata.category(c)[0] in 'PS' else c for c in text)
    return ' '.join(text.split())


def tokens(text: str | None, metric: str) -> list[str]:
    value = normalize(text)
    if metric == 'cer':
        return [c for c in value if not c.isspace()]
    if metric == 'mer':
        return [part for word in value.split() for part in MIXED_TOKEN.findall(word)]
    if metric == 'wer':
        return value.split()
    raise ValueError(f'unknown metric {metric!r}')


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    previous = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        current = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (r != h))
        previous = current
    return previous[-1]


def metric_for(block: dict[str, Any]) -> str:
    if block.get('metric'):
        return str(block['metric'])
    name = str(block['set'])
    if name.startswith('ascend'):
        return 'mer'
    if name.rsplit('-', 1)[-1] in {'zh', 'ja', 'ko'}:
        return 'cer'
    return 'wer'


def error_rate(reference: str, hypothesis: str, metric: str = 'wer') -> float | None:
    ref = tokens(reference, metric)
    return edit_distance(ref, tokens(hypothesis, metric)) / len(ref) if ref else None


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def score(blocks: Iterable[dict[str, Any]], rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """{'sets': {set: {engine: cell}}}; a cell holds counts and the pooled rate, never text."""
    by_id = {b['block']: b for b in blocks}
    sets: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        block = by_id.get(row.get('block'))
        if block is None:
            continue
        metric = metric_for(block)
        cell = sets.setdefault(block['set'], {}).setdefault(
            row['engine'],
            {'metric': metric, 'errors': 0, 'ref_tokens': 0, 'blocks': 0, 'failed': 0, 'audio_seconds': 0.0},
        )
        if 'error' in row:
            cell['failed'] += 1
            continue
        ref = tokens(block['reference'], metric)
        cell['errors'] += edit_distance(ref, tokens(row.get('text'), metric))
        cell['ref_tokens'] += len(ref)
        cell['blocks'] += 1
        cell['audio_seconds'] = round(cell['audio_seconds'] + float(block.get('seconds') or 0), 2)
    for engines in sets.values():
        for cell in engines.values():
            cell['rate'] = round(cell['errors'] / cell['ref_tokens'], 4) if cell['ref_tokens'] else None
    return {'sets': sets}


def table(scores: dict[str, Any]) -> str:
    engines = sorted({e for cells in scores['sets'].values() for e in cells})
    lines = ['| set | metric | ' + ' | '.join(engines) + ' |', '|---|---|' + '---|' * len(engines)]
    for name in sorted(scores['sets']):
        cells = scores['sets'][name]
        metric = next(iter(cells.values()))['metric'].upper()
        row = []
        for engine in engines:
            cell = cells.get(engine)
            if not cell or cell['rate'] is None:
                row.append('-')
                continue
            row.append(f"{100 * cell['rate']:.1f}%" + (f" ({cell['failed']} failed)" if cell['failed'] else ''))
        lines.append(f'| {name} | {metric} | ' + ' | '.join(row) + ' |')
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('blocks', type=Path, help='blocks JSON: [{block, set, reference, seconds, path}]')
    parser.add_argument('hypotheses', type=Path, nargs='+', help='run.py output JSONL, one per engine')
    parser.add_argument('--out', type=Path, help='write the numbers-only scores JSON here')
    args = parser.parse_args(argv)
    blocks = json.loads(args.blocks.read_text(encoding='utf-8'))
    result = score(blocks, (row for path in args.hypotheses for row in load_jsonl(path)))
    if args.out:
        args.out.write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')
    print(table(result))
    return 0 if result['sets'] else 2


if __name__ == '__main__':
    sys.exit(main())
