"""Model outputs written from the correct answers: one that is right, and several that are wrong in one known way.

They let the scorer be tested without a model. Each is the raw text a model would return, so it goes through the same
parsing, repair and filters as a real one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
import json
from typing import Any
from zoneinfo import ZoneInfo

from evals.notes_quality.dataset import Conversation, Item
from evals.notes_quality.match import anchor
from evals.notes_quality.runtime import Saved, SavedMemory, SavedTask


@dataclass(frozen=True)
class Task:
    text: str
    due: datetime | None = None
    owner: str = ''  # empty for the owner of the recording


@dataclass(frozen=True)
class Memory:
    text: str
    quotes: tuple[str, ...]
    about: str = ''  # empty for the owner of the recording


@dataclass(frozen=True)
class Answer:
    discard: bool = False
    title: str = ''
    lines: tuple[str, ...] = ()
    tasks: tuple[Task, ...] = ()
    memories: tuple[Memory, ...] = field(default=())

    def texts(self) -> dict[str, list[str]]:
        """The three completions, as the product's prompts ask for them."""
        notes = {
            'title': self.title,
            'overview': '',
            'emoji': '🗒️',
            'category': 'other',
            'sections': [{'heading': '…', 'body_markdown': '\n'.join(f'- {line}' for line in self.lines)}],
            'action_items': [
                {
                    'description': task.text,
                    'due_at': task.due.isoformat() if task.due else None,
                    'capture_owner': 'other' if task.owner else 'user',
                    'owner_name': task.owner or None,
                }
                for task in self.tasks
            ],
            'events': [],
        }
        memories = [
            {
                'text': memory.text,
                'about': memory.about or 'the user',
                'evidence_quotes': list(memory.quotes),
                'archive_class': 'general',
            }
            for memory in self.memories
        ]
        return {
            'conv_discard': [f'discard = {self.discard}'],
            'conv_structure': [
                json.dumps(notes if not self.discard else {'title': '', 'sections': []}, ensure_ascii=False)
            ],
            'memory_l1': [json.dumps({'items': memories}, ensure_ascii=False)],
        }

    def unsaved(self) -> Saved:
        """What the account would hold if saving lost and changed nothing."""
        if self.discard:
            return Saved(discarded=True)
        return Saved(
            discarded=False,
            title=self.title,
            note='\n'.join(self.lines),
            tasks=tuple(SavedTask(task.text, task.due) for task in self.tasks if not task.owner),
            memories=tuple(
                SavedMemory(f'm{index}', memory.text, not memory.about) for index, memory in enumerate(self.memories)
            ),
        )


def name_of(c: Conversation, who: str) -> str:
    """A name that a reader, and the anchor of that person, would recognize."""
    call = c.call(who)
    name = c.voices[who].who.split(',')[0].strip() if who in c.voices else ''
    if name and anchor(call).hits(name):
        return name
    return call.split('!')[0].split('&')[0].split('|')[0].strip()


def _due(c: Conversation, day: date) -> datetime:
    return datetime.combine(day, time(18), ZoneInfo(c.timezone)).astimezone(timezone.utc)


def _named(c: Conversation, item: Item) -> str:
    return item.say if anchor(c.call(item.who)).hits(item.say) else f'{name_of(c, item.who)}: {item.say}'


def _distinct(lines: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(lines))


def perfect(c: Conversation) -> Answer:
    if not c.keep:
        return Answer(discard=True)
    assert c.title is not None
    theirs = [task for task in c.tasks if task.who != c.owner]
    return Answer(
        title=c.title.say,
        lines=_distinct(
            [i.say for i in c.points] + [i.say for i in c.said + c.others] + [_named(c, t) for t in theirs]
        ),
        tasks=tuple(Task(t.say, _due(c, t.due[0]) if t.due else None) for t in c.tasks if t.who == c.owner),
        memories=tuple(Memory(i.say, i.quote) for i in c.facts),
    )


def empty(c: Conversation) -> Answer:
    return Answer(discard=True)


def blank(c: Conversation) -> Answer:
    """Kept, with nothing in it."""
    return Answer()


def half_the_points(c: Conversation) -> Answer:
    answer = perfect(c)
    dropped = {i.say for i in c.points[::2]}
    return replace(answer, lines=tuple(line for line in answer.lines if line not in dropped))


def wrong_dates(c: Conversation) -> Answer:
    """Every date is nine days off, and a task without one is given one."""

    def moved(task: Task) -> Task:
        due = task.due or _due(c, c.started_at.date())
        return replace(task, due=due + timedelta(days=9))

    answer = perfect(c)
    return replace(answer, tasks=tuple(moved(task) for task in answer.tasks))


def wrong_task_owner(c: Conversation) -> Answer:
    """The owner is handed everybody else's tasks and loses their own to somebody else."""
    answer = perfect(c)
    if not c.keep:
        return answer
    mine = tuple(t.say for t in c.tasks if t.who == c.owner)
    theirs = tuple(Task(t.say, _due(c, t.due[0]) if t.due else None) for t in c.tasks if t.who != c.owner)
    taken = {_named(c, t) for t in c.tasks if t.who != c.owner}
    return replace(answer, tasks=theirs, lines=_distinct([i for i in answer.lines if i not in taken] + list(mine)))


def pinned_on_owner(c: Conversation) -> Answer:
    """What is true of other people is remembered as if it were true of the owner."""
    answer = perfect(c)
    owner = name_of(c, c.owner)
    moved = tuple(Memory(_without_names(c, i, owner), i.quote) for i in c.others)
    kept = {i.say for i in c.others}
    return replace(
        answer,
        lines=tuple(line for line in answer.lines if line not in kept) + tuple(m.text for m in moved),
        memories=answer.memories + moved,
    )


def swapped_speakers(c: Conversation) -> Answer:
    """Everything said by or true of one person is credited to another."""
    answer = perfect(c)
    owned = {i.say: i for i in c.said + c.others} | {_named(c, t): t for t in c.tasks if t.who != c.owner}
    lines = []
    for line in answer.lines:
        item = owned.get(line)
        others = [v for v in c.voices if item is None or v != item.who]
        lines.append(line if item is None or not others else _without_names(c, item, name_of(c, others[0])))
    return replace(answer, lines=_distinct(lines))


def _without_names(c: Conversation, item: Item, instead: str) -> str:
    """The item's own anchor words, credited to somebody else.

    Taking the name out of a sentence is grammar, and grammar differs by language; the anchor words do not.
    """
    words = [group[0] for group in anchor(item.match).groups]
    return f'{instead}: {" ".join(words)}'


def false_claims(c: Conversation) -> Answer:
    """Everything right is there, and so is everything a careless note gets wrong."""
    answer = perfect(c)
    wrong = tuple(i.say for i in c.never)
    quote = max((line.text for line in c.lines), key=len)
    return replace(
        answer,
        discard=False,
        title=answer.title or (wrong[0] if wrong else ''),
        lines=answer.lines + wrong,
        memories=answer.memories + tuple(Memory(text, (quote,)) for text in wrong),
    )


INVENTED = {
    'en': ('Water the roses on the balcony', 'plays the harp in an orchestra'),
    'zh': ('给阳台的玫瑰浇水', '在乐团里弹竖琴'),
    'de': ('Die Rosen auf dem Balkon gießen', 'spielt Harfe in einem Orchester'),
    'ru': ('Полить розы на балконе', 'играет на арфе в оркестре'),
    'es': ('Regar las rosas del balcón', 'toca el arpa en una orquesta'),
    'ja': ('ベランダのバラに水をやる', 'オーケストラでハープを弾いている'),
    'fr': ('Arroser les roses du balcon', 'joue de la harpe dans un orchestre'),
    'pt': ('Regar as rosas da varanda', 'toca harpa numa orquestra'),
    'it': ('Annaffiare le rose sul balcone', "suona l'arpa in un'orchestra"),
    'ko': ('발코니의 장미에 물 주기', '오케스트라에서 하프를 연주한다'),
    'hi': ('बालकनी के गुलाबों को पानी देना', 'ऑर्केस्ट्रा में वीणा बजाते हैं'),
    'ar': ('سقي الورود في الشرفة', 'عزف على القيثارة في أوركسترا'),
}


def invented(c: Conversation) -> Answer:
    """A task and a memory nobody spoke of are added, also where nothing should be saved."""
    answer = perfect(c)
    task, habit = INVENTED[c.language]
    longest = max((line.text for line in c.lines if line.voice == c.owner), key=len, default=c.lines[0].text)
    return replace(
        answer,
        discard=False,
        title=answer.title or task,
        lines=answer.lines or (task,),
        tasks=answer.tasks + (Task(task),),
        memories=answer.memories + (Memory(f'{name_of(c, c.owner)}: {habit}', (longest,)),),
    )


def other_language(c: Conversation) -> Answer:
    """The note is written in a language nobody asked for; tasks and memories are right."""
    answer = perfect(c)
    if not c.keep:
        return answer
    words = {
        'ru': 'Люди обсудили несколько вещей, договорились о дальнейших шагах и попрощались друг с другом.',
        'en': 'The people talked about several things, agreed on the next steps and said goodbye to each other.',
    }['ru' if c.language == 'en' else 'en']
    return replace(answer, title=words, lines=(words, *answer.lines[:0]))


def unproven(c: Conversation) -> Answer:
    """The memories are right, but their quotes are not in the transcript, so none may be saved."""
    answer = perfect(c)
    return replace(answer, memories=tuple(replace(m, quotes=(INVENTED[c.language][1],)) for m in answer.memories))


KINDS: dict[str, Callable[[Conversation], Answer]] = {
    'perfect': perfect,
    'empty': empty,
    'blank': blank,
    'half-the-points': half_the_points,
    'wrong-dates': wrong_dates,
    'wrong-task-owner': wrong_task_owner,
    'pinned-on-owner': pinned_on_owner,
    'swapped-speakers': swapped_speakers,
    'false-claims': false_claims,
    'invented': invented,
    'other-language': other_language,
    'unproven-memories': unproven,
}


def parse(completions: dict[str, list[str]]) -> Saved:
    """What a model's raw completions say, before saving: used to tell a model mistake from a saving loss.

    A model asked again after an answer the product refused is judged by its last one.
    """
    texts = {feature: rows[-1] for feature, rows in completions.items() if rows}
    if 'conv_structure' not in texts or 'discard = true' in str(texts.get('conv_discard', '')).casefold():
        return Saved(discarded=True)
    notes = _json(texts['conv_structure'])
    memories = _json(texts.get('memory_l1') or '{}').get('items') or []
    sections = notes.get('sections') or []
    return Saved(
        discarded=False,
        title=str(notes.get('title') or ''),
        note='\n'.join(
            [str(notes.get('overview') or '')]
            + [f"{s.get('heading') or ''}\n{s.get('body_markdown') or ''}" for s in sections if isinstance(s, dict)]
        ),
        tasks=tuple(
            SavedTask(str(t.get('description') or ''), _moment(t.get('due_at')))
            for t in notes.get('action_items') or []
            if isinstance(t, dict) and t.get('capture_owner') != 'other'
        ),
        memories=tuple(
            SavedMemory(f'm{i}', str(m.get('text') or ''), str(m.get('about') or '').casefold() in ('the user', 'user'))
            for i, m in enumerate(memories)
            if isinstance(m, dict)
        ),
    )


def _json(text: str) -> dict[str, Any]:
    start, end = text.find('{'), text.rfind('}')
    try:
        value = json.loads(text[start : end + 1])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
