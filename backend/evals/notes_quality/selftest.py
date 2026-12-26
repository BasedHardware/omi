"""Show that right answers score 100, that nothing scores 0, and that each kind of mistake costs where it should."""

from __future__ import annotations

import os
from typing import Any

from evals.notes_quality import dataset, run
from evals.notes_quality.answers import KINDS
from evals.notes_quality.dataset import Dataset
from evals.notes_quality.judge import AnchorJudge
from evals.notes_quality.score import AREAS

SAME = dataset.DATA.parent / 'same_everywhere.yaml'

# Per kind of built answer: the areas it must cost at least ten points in. Every other area must stay where the perfect
# answer is. `blank` keeps an empty note, and `empty` throws everything away.
COSTS = {
    'empty': AREAS,
    'blank': AREAS,
    'half-the-points': ('notes',),
    'wrong-dates': ('tasks',),
    'wrong-task-owner': ('tasks',),
    'pinned-on-owner': ('memories', 'who'),
    'swapped-speakers': ('who',),
    'false-claims': ('notes', 'memories'),
    'invented': ('tasks', 'memories'),
    'other-language': ('notes',),
    'unproven-memories': (),  # right before saving; saving must refuse them, see below
}
# Areas a mistake may move without that being its point: a missing key point can carry a name, a lost speaker a point.
MAY_MOVE = {
    'half-the-points': ('tasks', 'who'),
    'wrong-task-owner': ('notes', 'who'),
    'pinned-on-owner': ('notes', 'tasks'),
    'swapped-speakers': ('notes', 'tasks'),
    'false-claims': ('tasks', 'who'),
    'invented': ('notes',),
    'other-language': ('tasks', 'who'),
}


def same_everywhere() -> Dataset:
    return Dataset(tuple(dataset._build(row) for row in dataset._read(SAME)))


def measure(data: Dataset, workers: int) -> dict[str, dict[str, dict[str, Any]]]:
    """kind -> 'model' and 'saved' -> the numbers."""
    # A built answer gives its dates as `due_at`. The rules for first notes take only dates the transcript says in words.
    os.environ['FIRST_NOTES_RULES_ENABLED'] = 'false'
    judge = AnchorJudge()
    made = {kind: run.built(data, kind) for kind in KINDS}
    saved = run.replay_many(data, [texts for texts, _ in made.values()], workers)
    return {
        kind: {
            'model': run.evaluate(data, run.unsaved(data, meant), judge).numbers,
            'saved': run.evaluate(data, outcomes, judge).numbers,
        }
        for (kind, (_, meant)), outcomes in zip(made.items(), saved)
    }


def failures(found: dict[str, dict[str, dict[str, Any]]]) -> list[str]:
    """What the scorer got wrong, checked in every language on its own."""
    problems = []
    perfect = found['perfect']['model']['languages']
    for language, row in perfect.items():
        problems += [f'perfect {language} {a}: {row[a]}, want 100' for a in AREAS if row.get(a, 100.0) != 100.0]
    people = found['perfect']['model'].get('people')
    if people and people['current'] != 100.0:
        problems.append(f'after two months a perfect memory holds {people["current"]}% of what is true, want 100')
    for kind, costs in COSTS.items():
        for language, row in found[kind]['model']['languages'].items():
            best = perfect[language]
            for area in AREAS:
                if area not in best:
                    continue
                value = row.get(area, 0.0)
                if kind in ('empty', 'blank'):
                    problems += [f'{kind} {language} {area}: {value}, want 0'] if value else []
                elif area in costs:
                    problems += [f'{kind} {language} {area}: {value}, want a loss'] if value > best[area] - 10 else []
                elif area not in MAY_MOVE.get(kind, ()) and value != best[area]:
                    problems.append(f'{kind} {language} {area}: {value}, want {best[area]}')
    for language, row in found['unproven-memories']['saved']['languages'].items():
        if row.get('memories'):
            problems.append(f'unproven memories were saved in {language}: {row["memories"]}')
    return problems


def unequal(found: dict[str, dict[str, dict[str, Any]]]) -> list[str]:
    """On the conversation that is the same in twelve languages, every kind must score the same in all of them."""
    problems = []
    for kind, stages in found.items():
        for stage, numbers in stages.items():
            rows = {language: _areas(row) for language, row in numbers['languages'].items()}
            if len(set(rows.values())) != 1:
                problems.append(f'{kind} {stage}: {rows}')
    return problems


def _areas(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row.get(area) for area in AREAS)


def table(found: dict[str, dict[str, dict[str, Any]]]) -> str:
    names = (*AREAS, 'all')
    lines = [f'{"":20}{"as answered":^40}    {"after saving":^40}', f'{"":20}' + ('%8s' * 5 % names + '    ') * 2]
    for kind, stages in found.items():
        cells = [''.join(f'{stages[s]["total"].get(n, "-"):>8}' for n in names) for s in ('model', 'saved')]
        lines.append(f'{kind:20}' + '    '.join(cells))
    return '\n'.join(lines)
