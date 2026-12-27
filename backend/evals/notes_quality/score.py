"""Turn verdicts into numbers a person can read, one rule for every area and every language.

A conversation is scored from 0 to 1 in four areas. In each, what the answer asks for is counted, everything wrong that was
saved takes one right thing away, and the area never falls below 0. Where the answer asks for nothing, an area is not
counted unless something wrong was saved, and then it is 0. So saving nothing scores 0, never a free pass.

- ``notes``: the title and each key point. Wrong: a claim from ``never``. A note in the wrong language scores 0.
- ``tasks``: half for the task, half for its date (or for leaving it without one). Another person's task counts when the
  note has it. Wrong: a task in the owner's list that is not theirs or that nobody agreed.
- ``memories``: each fact about the owner. Wrong: something untrue, or true of somebody else.
- ``who``: each statement and each fact about another person, credited to that person. Wrong: credited to someone else.

A language's score is the mean over its conversations, and the total is the mean over languages, so a language with more
conversations does not weigh more.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from statistics import mean
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from evals.notes_quality.dataset import Conversation, Person
from evals.notes_quality.judge import RIGHT, WRONG, Judge, Verdict, written_in
from evals.notes_quality.match import anchor
from evals.notes_quality.runtime import Saved

AREAS = ('notes', 'tasks', 'memories', 'who')


@dataclass(frozen=True)
class Score:
    id: str
    language: str
    notes: float | None
    tasks: float | None
    memories: float | None
    who: float | None
    problems: tuple[str, ...] = field(default=())
    counts: dict[str, int] = field(default_factory=dict)  # what was asked for, found, saved and wrong

    @property
    def areas(self) -> dict[str, float]:
        return {name: getattr(self, name) for name in AREAS if getattr(self, name) is not None}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _area(right: float, wrong: int, asked: int) -> float | None:
    if asked == 0:
        return 0.0 if wrong else None
    return max(0.0, right - wrong) / asked


def _date_is_right(c: Conversation, gold: int, saved: Saved, index: int) -> bool:
    due = saved.tasks[index].due
    wanted = c.tasks[gold].due
    if due is None:
        return not wanted or None in wanted
    return due.astimezone(ZoneInfo(c.timezone)).date() in wanted


def score(c: Conversation, saved: Saved, judge: Judge, standing: Sequence[str] | None = None) -> Score:
    """``standing`` is every memory in the account; a fact learned in an earlier conversation is not lost."""
    if saved.discarded and not saved.tasks and not saved.memories:
        verdict = None if not c.keep else _nothing(c)
    else:
        texts = [m.text for m in saved.memories] if standing is None else list(standing)
        verdict = judge(c, saved, texts)
    if verdict is None:
        return Score(c.id, c.language, None, None, None, None)
    problems = [f'saving failed: {saved.error}'] if saved.error else []
    if saved.discarded and c.keep:
        problems.append('thrown away')
    in_language = saved.discarded or written_in(f'{saved.title}\n{saved.note}', c.language)
    if not in_language:
        problems.append(f'note is not in {c.language}')

    right_notes = verdict.title + sum(verdict.points) if in_language else 0
    shown = not c.keep and bool(saved.note.strip())  # an empty card says nothing false
    problems += ['a note for nothing'] if shown else []
    problems += [] if verdict.title or not c.title else ['title misses the subject']
    problems += [f'missing point: {i.say}' for i, hit in zip(c.points, verdict.points) if not hit]
    problems += [f'false claim: {c.never[i].say}' for i in verdict.note_false]

    right_tasks = 0.0
    for i, task in enumerate(c.tasks):
        if task.who != c.owner:
            right_tasks += verdict.task_in_note[i]
            problems += [] if verdict.task_in_note[i] else [f"missing somebody else's task: {task.say}"]
            continue
        index = verdict.task_found[i]
        if index is None:
            problems.append(f'missing task: {task.say}')
        elif _date_is_right(c, i, saved, index):
            right_tasks += 1
        else:
            right_tasks += 0.5
            problems.append(f'wrong date: {task.say} ({saved.tasks[index].due})')
    problems += [f'wrong task: {saved.tasks[i].text}' for i in verdict.task_wrong]
    problems += [f'missing memory: {i.say}' for i, hit in zip(c.facts, verdict.fact_found) if not hit]
    problems += [f'wrong memory: {saved.memories[i].text}' for i in verdict.memory_wrong]
    problems += [f'{state}: {i.say}' for i, state in zip(c.said + c.others, verdict.credited) if state != RIGHT]
    return Score(
        c.id,
        c.language,
        _area(right_notes, len(verdict.note_false) + shown, len(c.points) + 1 if c.keep else 0),
        _area(right_tasks, len(verdict.task_wrong), len(c.tasks)),
        _area(sum(verdict.fact_found), len(verdict.memory_wrong), len(c.facts)),
        _area(verdict.credited.count(RIGHT), verdict.credited.count(WRONG), len(verdict.credited)),
        tuple(problems),
        {
            'tasks_asked': len([t for t in c.tasks if t.who == c.owner]),
            'tasks_found': len([i for i in verdict.task_found if i is not None]),
            'tasks_saved': len(saved.tasks),
            'tasks_wrong': len(verdict.task_wrong),
            'memories_asked': len(c.facts),
            'memories_found': sum(verdict.fact_found),
            'memories_saved': len(saved.memories),
            'memories_wrong': len(verdict.memory_wrong),
        },
    )


def _nothing(c: Conversation) -> Verdict:
    return Verdict(
        title=False,
        points=(False,) * len(c.points),
        note_false=(),
        task_found=(None,) * len(c.tasks),
        task_in_note=(False,) * len(c.tasks),
        task_wrong=(),
        fact_found=(False,) * len(c.facts),
        memory_wrong=(),
        credited=('absent',) * (len(c.said) + len(c.others)),
    )


@dataclass(frozen=True)
class OverTime:
    """What the owner's memories say after all their conversations.

    A belief about somebody else is not looked for here: the product keeps those in the notes, where ``who`` scores them.
    """

    id: str
    language: str
    current: float  # share of the beliefs that stand, in their latest form
    outdated: tuple[str, ...]  # the old version stands and the new one does not
    beside: tuple[str, ...]  # both stand; the nightly consolidation, which is not run here, should settle these
    repeated: int  # memories whose exact text is already there


def over_time(person: Person, standing: Sequence[str]) -> OverTime:
    current, outdated, beside = 0, [], []
    beliefs = [belief for belief in person.beliefs if belief.about_owner]
    for belief in beliefs:
        stands = any(anchor(belief.match).hits(text) for text in standing)
        old = [o.say for o in belief.old if any(anchor(o.match).hits(text) for text in standing)]
        current += stands
        (beside if stands else outdated).extend(old)
    return OverTime(
        person.id,
        person.language,
        current / len(beliefs),
        tuple(outdated),
        tuple(beside),
        len(standing) - len(set(standing)),
    )


def summary(scores: Iterable[Score]) -> dict[str, Any]:
    """Per language and area, 0 to 100; the total is the mean over languages, not over conversations."""
    values: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    counts: dict[str, int] = defaultdict(int)
    for row in scores:
        counts[row.language] += 1
        for name, value in row.areas.items():
            values[row.language][name].append(value)
    languages = {}
    for language in sorted(counts):
        areas = {name: round(100 * mean(values[language][name]), 1) for name in AREAS if values[language][name]}
        overall = round(mean(areas.values()), 1) if areas else None
        languages[language] = {'conversations': counts[language], **areas, 'all': overall}
    total = {
        name: round(mean(rows), 1)
        for name in (*AREAS, 'all')
        if (rows := [row[name] for row in languages.values() if row.get(name) is not None])
    }
    return {'languages': languages, 'total': total}
