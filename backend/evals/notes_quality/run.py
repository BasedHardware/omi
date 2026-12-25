"""Run conversations through saving and score them, from recorded completions."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from itertools import count
import json
from math import sqrt
import multiprocessing
from pathlib import Path
from statistics import mean, stdev
from typing import Any

from evals.notes_quality import answers, runtime
from evals.notes_quality.dataset import Conversation, Dataset
from evals.notes_quality.judge import Judge
from evals.notes_quality.runtime import Saved
from evals.notes_quality.score import AREAS, OverTime, Score, over_time, score, summary

Texts = dict[str, list[str]]  # feature -> what the model returned, one entry per call


@dataclass(frozen=True)
class Outcome:
    """One conversation after saving, and every memory that stood in the account then."""

    saved: Saved
    standing: tuple[str, ...]


_account = count()


def accounts(dataset: Dataset) -> list[tuple[Conversation, ...]]:
    """Conversations that share an account, in order. An invented person's 20 are saved one after another."""
    return [(c,) for c in dataset.conversations] + [p.conversations for p in dataset.people]


def save_account(
    conversations: Sequence[Conversation], model_for: Callable[[Conversation], runtime.Model]
) -> dict[str, Outcome]:
    uid = f'{conversations[0].person or conversations[0].id}-{next(_account)}'
    runtime.new_account(uid, conversations[0])
    outcomes = {}
    for c in conversations:
        saved = runtime.save(uid, c, model_for(c))
        outcomes[c.id] = Outcome(saved, tuple(m.text for m in runtime.memories_of(uid)))
    return outcomes


def recorded(texts: Texts) -> runtime.Model:
    """Give back what was recorded, call by call. A feature the recording never asked answers nothing."""
    asked: Counter[str] = Counter()

    def model(feature: str, _messages: Any) -> str:
        rows = texts.get(feature) or ['']
        asked[feature] += 1
        return rows[min(asked[feature], len(rows)) - 1]

    return model


def _replay(work: tuple[Sequence[Conversation], dict[str, Texts]]) -> dict[str, Outcome]:
    conversations, texts = work
    return save_account(conversations, lambda c: recorded(texts[c.id]))


def replay_many(dataset: Dataset, recordings: Sequence[dict[str, Texts]], workers: int = 4) -> list[dict[str, Outcome]]:
    """Save recorded model output. Free, offline and repeatable. An account that was not recorded whole is left out."""
    work, owner = [], []
    for index, texts in enumerate(recordings):
        for account in accounts(dataset):
            if all(c.id in texts for c in account):
                work.append((account, {c.id: texts[c.id] for c in account}))
                owner.append(index)
    results: list[dict[str, Outcome]] = [{} for _ in recordings]
    if not work:
        return results
    if workers <= 1:
        for index, result in zip(owner, map(_replay, work)):
            results[index].update(result)
        return results
    # The product keeps its state per process, and it must be imported on the fakes, so each worker is a new process.
    with ProcessPoolExecutor(min(workers, len(work)), multiprocessing.get_context('spawn')) as pool:
        for index, result in zip(owner, pool.map(_replay, work, chunksize=4)):
            results[index].update(result)
    return results


def replay(dataset: Dataset, texts: dict[str, Texts], workers: int = 4) -> dict[str, Outcome]:
    return replay_many(dataset, [texts], workers)[0]


def unsaved(dataset: Dataset, saved_by_id: dict[str, Saved]) -> dict[str, Outcome]:
    """The same answers without the saving code, so what saving loses is the difference between the two."""
    outcomes = {}
    for account in accounts(dataset):
        standing: list[str] = []
        if not all(c.id in saved_by_id for c in account):
            continue
        for c in account:
            standing += [m.text for m in saved_by_id[c.id].memories]
            outcomes[c.id] = Outcome(saved_by_id[c.id], tuple(standing))
    return outcomes


@dataclass(frozen=True)
class Report:
    scores: tuple[Score, ...]
    people: tuple[OverTime, ...]
    judge: str

    @property
    def numbers(self) -> dict[str, Any]:
        result = summary(self.scores)
        if self.people:
            result['people'] = {
                'current': round(100 * mean(p.current for p in self.people), 1),
                'outdated': sum(len(p.outdated) for p in self.people),
                'beside': sum(len(p.beside) for p in self.people),
                'repeated': sum(p.repeated for p in self.people),
            }
        return result

    @property
    def pooled(self) -> dict[str, float]:
        """Precision and recall over every task and memory of the set, for the quality gauge."""
        totals: Counter[str] = Counter()
        for row in self.scores:
            totals.update(row.counts)

        def share(part: int, whole: int) -> float:
            return round(part / whole, 4) if whole else 0.0

        return {
            'memory_precision': share(totals['memories_saved'] - totals['memories_wrong'], totals['memories_saved']),
            'memory_recall': share(totals['memories_found'], totals['memories_asked']),
            'action_item_precision': share(totals['tasks_saved'] - totals['tasks_wrong'], totals['tasks_saved']),
            'action_item_recall': share(totals['tasks_found'], totals['tasks_asked']),
        }


def evaluate(dataset: Dataset, outcomes: dict[str, Outcome], judge: Judge, workers: int = 1) -> Report:
    rows = [c for c in dataset.all if c.id in outcomes]

    def one(c: Conversation) -> Score:
        return score(c, outcomes[c.id].saved, judge, outcomes[c.id].standing)

    with ThreadPoolExecutor(workers) as pool:  # a model judge waits on the network
        scores = tuple(pool.map(one, rows))
    people = tuple(
        over_time(p, outcomes[p.conversations[-1].id].standing)
        for p in dataset.people
        if p.conversations[-1].id in outcomes
    )
    return Report(scores, people, judge.name)


def worse(base: Report, candidate: Report) -> dict[str, dict[str, float]]:
    """Per area, the mean difference over the conversations both were scored on, and whether it is a real loss.

    A loss counts when it is larger than twice its standard error, so a few unlucky conversations do not.
    """
    if base.judge != candidate.judge:
        raise ValueError(f'judged by {base.judge} and by {candidate.judge}: score both with one judge')
    before = {row.id: row.areas for row in base.scores}
    result = {}
    for area in AREAS:
        gaps = [
            100 * (row.areas[area] - before[row.id][area])
            for row in candidate.scores
            if area in row.areas and area in before.get(row.id, {})
        ]
        if not gaps:
            continue
        error = stdev(gaps) / sqrt(len(gaps)) if len(gaps) > 1 else 0.0
        change = mean(gaps)
        result[area] = {
            'change': round(change, 2),
            'error': round(error, 2),
            'conversations': len(gaps),
            'regressed': change < -2 * error and change < -0.5,
        }
    return result


def built(dataset: Dataset, kind: str) -> tuple[dict[str, Texts], dict[str, Saved]]:
    """The model output of one kind of built answer: as text to be saved, and as it was meant."""
    made = {c.id: answers.KINDS[kind](c) for c in dataset.all}
    return {key: a.texts() for key, a in made.items()}, {key: a.unsaved() for key, a in made.items()}


def read_recording(path: Path) -> dict[str, Texts]:
    if not path.exists():
        return {}
    rows = (json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip())
    return {row['id']: row['texts'] for row in rows}


def table(numbers: dict[str, Any]) -> str:
    names = (*AREAS, 'all')

    def cells(row: dict[str, Any]) -> str:
        return ''.join(f'{row[name] if row.get(name) is not None else "-":>10}' for name in names)

    lines = ['          ' + ''.join(f'{name:>10}' for name in names)]
    lines += [f'{language:10}{cells(row)}' for language, row in numbers['languages'].items()]
    lines.append(f'{"total":10}{cells(numbers["total"])}')
    if 'people' in numbers:
        p = numbers['people']
        lines.append(
            f'after two months: {p["current"]}% of what is true now stands, {p["outdated"]} outdated facts stand alone, '
            f'{p["beside"]} stand beside the new one, {p["repeated"]} exact repeats'
        )
    return '\n'.join(lines)
