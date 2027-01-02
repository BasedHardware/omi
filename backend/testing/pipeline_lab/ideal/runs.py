"""Compare full replays of one day: a score table against the day's ideal, and a per-card diff.

    python -m testing.pipeline_lab.ideal.runs score DAY LABEL=RUN_ID [LABEL=RUN_ID ...] [--ignore-kind voice_work]
    python -m testing.pipeline_lab.ideal.runs diff  LABEL=RUN_ID LABEL=RUN_ID [...]
    python -m testing.pipeline_lab.ideal.runs frag  DAY LABEL=RUN_ID [...]   # no ideal needed

Paths come from the run store (``$OMI_PIPELINE_LAB_ROOT``, or ``--root``):

- ``score`` reads ``ideal/DAY/packet``, ``ideal/DAY/ideal.json``, production's
  ``corpus/DAY/baseline/v3_conversations.jsonl`` (printed first when present) and each
  ``runs/RUN_ID/conversations/*.json``.
- ``frag`` counts fragmentation without an ideal, for production's row (first) and each run: Home cards,
  neighbouring Home cards at most ``--gap`` seconds apart (and how many of those share a recording, so the
  outline cut them rather than a capture boundary), and hidden non-media pieces inside a Home card's span or
  within 60 s of its edge, with their words.
- ``diff`` compares every run with the first one: cards whose (start, end) match exactly,
  cards only one side has, and Home flips on matching cards.

A card still open when the run ended (no ``finished_at``) ends at its last segment and is marked
``open``. Output is times (UTC), minutes, word counts, the Home flag and its reason: never transcript text
or titles, so it is safe to paste into a PR or an issue.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from testing.pipeline_lab.baseline.compare import home_reason, on_home
from testing.pipeline_lab.ideal.schema import load_lines
from testing.pipeline_lab.ideal.score import conversations_partition, ideal_partition, score
from testing.pipeline_lab.store import lab_root

Card = tuple[datetime, datetime, int, bool, str]  # start, end, words, on Home, reason ('+open' if open)


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def load_run(root: Path, run_id: str) -> list[dict[str, Any]]:
    return [
        json.loads(p.read_text(encoding='utf-8'))
        for p in sorted((root / 'runs' / run_id / 'conversations').glob('*.json'))
    ]


def card(conversation: Mapping[str, Any]) -> Card:
    segments = conversation.get('segments') or conversation.get('transcript_segments') or []
    words = sum(len((s.get('text') or '').split()) for s in segments)
    home = on_home(conversation)  # the scorer's predicate: v3 visibility, else not discarded (classic)
    start = _when(conversation['started_at'])
    reason = '' if home else home_reason(conversation)
    if conversation.get('finished_at'):
        end = _when(conversation['finished_at'])
    else:
        last = max((float(s.get('end') or s.get('start') or 0) for s in segments), default=0.0)
        end = start + timedelta(seconds=last)
        reason = (reason + ' +open').strip()
    return (start, end, words, bool(home), reason)


def card_diff(a: Iterable[Card], b: Iterable[Card]) -> dict[str, Any]:
    a, b = sorted(a), sorted(b)
    b_by_span = {(c[0], c[1]): c for c in b}
    a_spans = {(c[0], c[1]) for c in a}
    same = [c for c in a if (c[0], c[1]) in b_by_span]
    return {
        'identical': len(same),
        'only_a': [c for c in a if (c[0], c[1]) not in b_by_span],
        'only_b': [c for c in b if (c[0], c[1]) not in a_spans],
        'home_flips': [(x, b_by_span[(x[0], x[1])]) for x in same if b_by_span[(x[0], x[1])][3] != x[3]],
    }


def fmt(c: Card) -> str:
    start, end, words, home, why = c
    minutes = int((end - start).total_seconds() / 60)
    return f"{start:%H:%M:%S}-{end:%H:%M:%S} {minutes:>4}m {words:>6}w {'HOME' if home else 'hid '} {why}".rstrip()


def score_row(name: str, result: Mapping[str, Any]) -> str:
    home = result['home']
    n = home['ideal']
    return (
        f"{name:26} cards {result['cards']['candidate']:>4} split {result['split']:>4} merge {result['merge']:>3} "
        f"F1 {result['boundary']['f1']:.2f} | home {home['candidate']:>3} rec {round(home['recall'] * n)}/{n} "
        f"whole {round(home['whole'] * n)}/{n} prec {home['precision']:.2f} wprec {home['word_precision']:.2f}"
    )


EDGE = timedelta(seconds=60)


def frag(conversations: Sequence[Mapping[str, Any]], *, gap: float = 180.0) -> dict[str, int]:
    """Fragmentation counts over one day's cards (dictionary of integers, no text)."""
    rows = []
    for c in conversations:
        if (c.get('v3') or {}).get('deleted') or c.get('discarded'):
            continue
        start, end, words, home, _ = card(c)
        kind = (c.get('v3') or {}).get('outline_kind') or (c.get('v3') or {}).get('kind')
        rows.append((start, end, words, home, kind, set(c.get('recordings') or ())))
    rows.sort(key=lambda r: (r[0], r[1]))
    home = [r for r in rows if r[3]]
    out = {'cards': len(rows), 'home': len(home), 'home_pairs': 0, 'home_pairs_same_recording': 0}
    for a, b in zip(home, home[1:]):
        if (b[0] - a[1]).total_seconds() <= gap:
            out['home_pairs'] += 1
            out['home_pairs_same_recording'] += bool(a[5] & b[5])
    out.update(hidden_inside=0, hidden_inside_words=0, hidden_edge=0, hidden_edge_words=0)
    for r in rows:
        if r[3] or r[4] == 'media':
            continue
        if any(h[0] <= r[0] and r[1] <= h[1] for h in home):
            out['hidden_inside'] += 1
            out['hidden_inside_words'] += r[2]
        elif any(abs(h[0] - r[1]) <= EDGE or abs(r[0] - h[1]) <= EDGE for h in home):
            out['hidden_edge'] += 1
            out['hidden_edge_words'] += r[2]
    return out


def frag_row(name: str, counts: Mapping[str, int]) -> str:
    c = counts
    return (
        f"{name:26} cards {c['cards']:>4} home {c['home']:>3} | home pairs {c['home_pairs']:>3} "
        f"(same recording {c['home_pairs_same_recording']:>3}) | hidden inside {c['hidden_inside']:>3} "
        f"({c['hidden_inside_words']}w) edge {c['hidden_edge']:>3} ({c['hidden_edge_words']}w)"
    )


def _pairs(values: Sequence[str]) -> list[tuple[str, str]]:
    out = []
    for value in values:
        label, sep, run_id = value.partition('=')
        if not sep or not label or not run_id:
            raise SystemExit(f'expected LABEL=RUN_ID, got {value!r}')
        out.append((label, run_id))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='python -m testing.pipeline_lab.ideal.runs')
    parser.add_argument('--root', help='run store (default $OMI_PIPELINE_LAB_ROOT)')
    sub = parser.add_subparsers(dest='command', required=True)
    p_score = sub.add_parser('score')
    p_score.add_argument('day')
    p_score.add_argument('runs', nargs='+')
    p_score.add_argument('--ignore-kind', action='append', default=None, help='default: voice_work (dictation)')
    p_frag = sub.add_parser('frag')
    p_frag.add_argument('day')
    p_frag.add_argument('runs', nargs='+')
    p_frag.add_argument('--gap', type=float, default=180.0, help='seconds between Home cards counted as a pair')
    p_diff = sub.add_parser('diff')
    p_diff.add_argument('runs', nargs='+')
    args = parser.parse_args(argv)
    root = lab_root(args.root)
    runs = _pairs(args.runs)

    if args.command == 'score':
        day = root / 'ideal' / args.day
        lines = load_lines(day / 'packet')
        kinds = tuple(args.ignore_kind) if args.ignore_kind is not None else ('voice_work',)
        ideal = ideal_partition(json.loads((day / 'ideal.json').read_text(encoding='utf-8')), ignore_kinds=kinds)
        print(args.day)
        baseline = root / 'corpus' / args.day / 'baseline' / 'v3_conversations.jsonl'
        if baseline.exists():
            rows = [json.loads(r) for r in baseline.read_text(encoding='utf-8').splitlines() if r.strip()]
            print('  ' + score_row('production', score(ideal, conversations_partition(rows, lines), lines)))
        for label, run_id in runs:
            convs = load_run(root, run_id)
            print('  ' + score_row(label, score(ideal, conversations_partition(convs, lines), lines)))
        return 0

    if args.command == 'frag':
        print(args.day)
        baseline = root / 'corpus' / args.day / 'baseline' / 'v3_conversations.jsonl'
        if baseline.exists():
            rows = [json.loads(r) for r in baseline.read_text(encoding='utf-8').splitlines() if r.strip()]
            print('  ' + frag_row('production', frag(rows, gap=args.gap)))
        for label, run_id in runs:
            print('  ' + frag_row(label, frag(load_run(root, run_id), gap=args.gap)))
        return 0

    if len(runs) < 2:
        parser.error('diff needs at least two LABEL=RUN_ID')
    loaded = {label: [card(c) for c in load_run(root, run_id)] for label, run_id in runs}
    base, *others = [label for label, _ in runs]
    for other in others:
        d = card_diff(loaded[base], loaded[other])
        print(
            f"== {base} vs {other}: identical boundaries {d['identical']}, only in {base} {len(d['only_a'])}, "
            f"only in {other} {len(d['only_b'])}, Home flips on identical cards {len(d['home_flips'])}"
        )
        print(f'-- only in {base}:')
        for c in d['only_a']:
            print('  ' + fmt(c))
        print(f'-- only in {other}:')
        for c in d['only_b']:
            print('  ' + fmt(c))
        for x, y in d['home_flips']:
            print(f"  flip {fmt(x)} -> {'HOME' if y[3] else 'hid'} {y[4]}".rstrip())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
