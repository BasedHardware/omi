"""Load the conversations and their hand-written answers, and refuse any that contradict themselves.

``GUIDE.md`` describes the format. Everything an answer states carries the words that prove it, and those words must be
in the transcript, so an answer cannot claim something nobody said.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
import re
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import yaml

from evals.notes_quality.match import anchor, fold
from utils.conversations.relevance_rules import transcript_word_count

DATA = Path(__file__).resolve().parent / 'data'
LANGUAGES = ('en', 'zh', 'de', 'ru', 'es', 'ja', 'fr', 'pt', 'it', 'ko', 'hi', 'ar')
HEARD = ('labelled', 'no-owner', 'one-voice')
NEVER_KINDS = ('wrong-person', 'not-real', 'superseded', 'media', 'misheard', 'unsaid')
SHAPES = (
    'phone meeting doctor shop family driving lecture self-talk media-background two-languages bad-transcription '
    'missing-labels very-short very-long service travel friends work social memo school care'
).split()
_LINE = re.compile(r'^(?P<time>\d+(?::\d{1,2}){1,2})\s+(?P<voice>[^\s:>]+)(?:>(?P<label>[^\s:>]+))?:\s*(?P<text>.+)$')


class DatasetError(ValueError):
    pass


@dataclass(frozen=True)
class Line:
    id: str
    voice: str  # who really spoke
    label: str  # whose voice Omi took it for
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Item:
    """One checkable statement of an answer."""

    say: str
    match: str
    quote: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()
    who: str = ''  # voice key, or a name for somebody who is only talked about
    due: tuple[date | None, ...] = ()  # acceptable dates, None for no date; empty means the task has no date
    kind: str = ''


@dataclass(frozen=True)
class Voice:
    who: str
    call: str
    media: bool = False


@dataclass(frozen=True)
class Conversation:
    id: str
    language: str
    also: tuple[str, ...]
    shape: tuple[str, ...]
    setting: str
    started_at: datetime
    timezone: str
    voices: dict[str, Voice]
    owner: str
    heard: str
    lines: tuple[Line, ...]
    keep: bool
    title: Item | None
    points: tuple[Item, ...] = ()
    never: tuple[Item, ...] = ()
    tasks: tuple[Item, ...] = ()
    facts: tuple[Item, ...] = ()
    others: tuple[Item, ...] = ()
    said: tuple[Item, ...] = ()
    optional: tuple[Item, ...] = ()  # defensible either way: neither asked for nor wrong
    person: str = ''

    @property
    def finished_at(self) -> datetime:
        return self.started_at + timedelta(seconds=self.lines[-1].end)

    @property
    def owner_name(self) -> str:
        return self.voices[self.owner].who.split(',')[0].strip()

    def call(self, who: str) -> str:
        """The anchor for a person: a voice of this conversation, or a name written out in the answer."""
        return self.voices[who].call if who in self.voices else who


@dataclass(frozen=True)
class Belief:
    """What should stand about an invented person after all their conversations."""

    say: str
    match: str
    conversations: tuple[str, ...]
    old: tuple[Item, ...] = ()
    about_owner: bool = True  # learned as a fact about the owner, so it should be among their memories


@dataclass(frozen=True)
class Person:
    id: str
    language: str
    about: str
    beliefs: tuple[Belief, ...]
    conversations: tuple[Conversation, ...]


@dataclass(frozen=True)
class Dataset:
    conversations: tuple[Conversation, ...] = ()
    people: tuple[Person, ...] = field(default=())

    @property
    def all(self) -> tuple[Conversation, ...]:
        return self.conversations + tuple(c for p in self.people for c in p.conversations)

    def only(self, beginnings: Iterable[str]) -> Dataset:
        """The conversations and people whose id starts with one of ``beginnings``; everything when there is none."""
        wanted = tuple(beginnings)
        if not wanted:
            return self
        return Dataset(
            tuple(c for c in self.conversations if c.id.startswith(wanted)),
            tuple(p for p in self.people if p.id.startswith(wanted)),
        )


def _seconds(value: str) -> float:
    total = 0
    for part in value.split(':'):
        total = total * 60 + int(part)
    return float(total)


def parse_lines(text: str, voices: Iterable[str]) -> tuple[Line, ...]:
    rows = []
    for raw in text.strip().splitlines():
        if not raw.strip():
            continue
        match = _LINE.match(raw.strip())
        if not match:
            raise DatasetError(f'bad transcript line: {raw!r}')
        label = match['label'] or match['voice']
        for name in (match['voice'], label):
            if name not in voices:
                raise DatasetError(f'unknown voice {name!r} in {raw!r}')
        rows.append((_seconds(match['time']), match['voice'], label, match['text'].strip()))
    lines = []
    for index, (start, voice, label, words) in enumerate(rows):
        following = rows[index + 1][0] if index + 1 < len(rows) else None
        if following is not None and following < start:
            raise DatasetError(f'time runs backwards at {words!r}')
        spoken = max(1.0, transcript_word_count(words) / 2.5)
        end = start + spoken if following is None else min(start + spoken, max(following, start + 0.5))
        lines.append(Line(f's{index + 1}', voice, label, words, start, end))
    if not lines:
        raise DatasetError('empty transcript')
    return tuple(lines)


def _dates(value: Any) -> tuple[date | None, ...]:
    if value is None:
        return ()
    values = value if isinstance(value, list) else [value]
    if type(values[0]) is not date or any(entry is not None and type(entry) is not date for entry in values):
        raise DatasetError(f'due must be a date, or a list of dates that may end in null, got {value!r}')
    return tuple(values)


def _item(raw: dict[str, Any], lines: tuple[Line, ...], allowed: str) -> Item:
    unknown = set(raw) - {'say', 'match', *allowed.split()}
    if unknown:
        raise DatasetError(f'unknown fields {sorted(unknown)} in {raw!r}')
    say, expression = str(raw['say']).strip(), str(raw['match'])
    if not anchor(expression).hits(say):
        raise DatasetError(f'match {expression!r} does not find its own say {say!r}')
    quotes = raw.get('quote') or []
    quotes = tuple(str(q).strip() for q in (quotes if isinstance(quotes, list) else [quotes]))
    found = []
    for quote in quotes:
        holders = [line.id for line in lines if quote in line.text]
        if not holders:
            raise DatasetError(f'quote is not in any one line: {quote!r}')
        found += holders
    if 'quote' in allowed.split() and not quotes:
        raise DatasetError(f'no quote for {say!r}')
    return Item(
        say=say,
        match=expression,
        quote=quotes,
        lines=tuple(dict.fromkeys(found)),
        who=str(raw.get('who') or raw.get('owner') or ''),
        due=_dates(raw.get('due')),
        kind=str(raw.get('kind') or ''),
    )


def _conversation(raw: dict[str, Any], person: str = '') -> Conversation:
    unknown = set(raw) - set('id shape setting lang also at tz owner voices heard text answer'.split())
    if unknown:
        raise DatasetError(f'unknown fields {sorted(unknown)}')
    voices = {
        str(key): Voice(str(value['who']), str(value['call']), bool(value.get('media')))
        for key, value in raw['voices'].items()
    }
    owner = str(raw['owner'])
    if owner not in voices or voices[owner].media:
        raise DatasetError('owner must be one of the voices')
    lines = parse_lines(raw['text'], voices)
    timezone = str(raw['tz'])
    started = raw['at']
    if type(started) is not datetime:
        raise DatasetError('at must be a date and time')
    started = started.replace(tzinfo=ZoneInfo(timezone))
    answer = raw['answer']
    fields = {
        'points': 'quote',
        'never': 'kind',
        'tasks': 'quote owner due',
        'facts': 'quote',
        'others': 'quote who',
        'said': 'quote who',
        'optional': 'quote',
    }
    unknown = set(answer) - {'keep', 'title', *fields}
    if unknown:
        raise DatasetError(f'unknown answer fields {sorted(unknown)}')
    items = {name: tuple(_item(i, lines, allowed) for i in answer.get(name) or ()) for name, allowed in fields.items()}
    conversation = Conversation(
        id=str(raw['id']),
        language=str(raw['lang']),
        also=tuple(raw.get('also') or ()),
        shape=tuple(raw['shape']),
        setting=str(raw['setting']),
        started_at=started,
        timezone=timezone,
        voices=voices,
        owner=owner,
        heard=str(raw.get('heard') or 'labelled'),
        lines=lines,
        keep=bool(answer['keep']),
        title=_item(answer['title'], lines, '') if answer.get('title') else None,
        person=person,
        **items,
    )
    _check(conversation)
    return conversation


def _check(c: Conversation) -> None:
    if c.language not in LANGUAGES:
        raise DatasetError(f'unknown language {c.language}')
    if not c.shape or set(c.shape) - set(SHAPES):
        raise DatasetError(f'unknown shape {sorted(set(c.shape) - set(SHAPES))}')
    if c.heard not in HEARD:
        raise DatasetError(f'heard must be one of {HEARD}')
    if c.keep and not (c.title and c.points):
        raise DatasetError('a conversation worth keeping needs a title and points')
    if not c.keep and (c.title or c.points or c.tasks or c.facts or c.others or c.said):
        raise DatasetError('a conversation not worth keeping can only have never')
    owner_call = anchor(c.voices[c.owner].call)
    for item in c.tasks + c.others + c.said:
        if not item.who:
            raise DatasetError(f'nobody named for {item.say!r}')
        if item.who not in c.voices and not re.search(r'\w{2}|[^\x00-\x7f]', item.who):
            raise DatasetError(f'{item.who!r} is neither a voice nor a name')
    for item in c.said:
        if not anchor(c.call(item.who)).hits(item.say):
            raise DatasetError(f'said must name {item.who!r}: {item.say!r}')
        speakers = {line.voice for line in c.lines if line.id in item.lines}
        if item.who not in speakers:
            raise DatasetError(f'{item.who!r} did not say {item.quote!r}')
    for item in c.others:
        if item.who == c.owner:
            raise DatasetError(f'a fact about the owner belongs in facts: {item.say!r}')
        if not anchor(c.call(item.who)).hits(item.say):
            raise DatasetError(f'others must name {item.who!r}: {item.say!r}')
    for item in c.facts:
        if not owner_call.hits(item.say):
            raise DatasetError(f'facts must name the owner: {item.say!r}')
    for item in c.never:
        if item.kind not in NEVER_KINDS:
            raise DatasetError(f'never needs a kind, one of {NEVER_KINDS}: {item.say!r}')
    truths = ([c.title] if c.title else []) + [*c.points, *c.tasks, *c.facts, *c.others, *c.said, *c.optional]
    for wrong in c.never:
        for truth in truths:
            if anchor(wrong.match).hits(truth.say):
                raise DatasetError(f'never {wrong.match!r} also catches the correct {truth.say!r}')
    for name in ('points', 'tasks', 'facts', 'others'):
        group = getattr(c, name)
        for first in group:
            for second in group:
                if first is not second and anchor(first.match).hits(second.say):
                    raise DatasetError(f'{name}: {first.match!r} also catches {second.say!r}; make it narrower')
    for task in c.tasks:
        for day in filter(None, task.due):
            if not -1 <= (day - c.started_at.date()).days <= 400:
                raise DatasetError(f'due {day} is far from the conversation: {task.say!r}')


def _read(path: Path) -> Any:
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    return yaml.load(path.read_text(encoding='utf-8'), Loader=loader)


def _build(raw: dict[str, Any], person: str = '') -> Conversation:
    try:
        return _conversation(raw, person)
    except (DatasetError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise DatasetError(f'{raw.get("id", "?")}: {type(exc).__name__}: {exc}') from exc


def load_person(path: Path) -> Person:
    raw = _read(path)
    defaults = {'tz': raw['tz'], 'lang': raw['lang'], 'owner': raw['owner']}
    conversations = tuple(
        _build({**defaults, **row, 'voices': {**raw['voices'], **(row.get('voices') or {})}}, raw['id'])
        for row in raw['conversations']
    )
    known = {c.id for c in conversations}
    beliefs = []
    for row in raw['beliefs']:
        say, expression = str(row['say']), str(row['match'])
        old = tuple(Item(str(o['say']), str(o['match'])) for o in row.get('old') or ())
        for item in (Item(say, expression), *old):
            if not anchor(item.match).hits(item.say):
                raise DatasetError(f'{raw["id"]}: match {item.match!r} does not find its own say {item.say!r}')
        for item in old:
            if anchor(item.match).hits(say) or anchor(expression).hits(item.say):
                raise DatasetError(f'{raw["id"]}: old and current answer catch each other: {item.say!r} / {say!r}')
        if not row['in'] or set(row['in']) - known:
            raise DatasetError(f'{raw["id"]}: belief {say!r} cites unknown conversations')
        cited = [c for c in conversations if c.id in row['in']]
        facts = [item for c in cited for item in c.facts]
        rest = [item for c in cited for item in (*c.others, *c.points, *c.said, *c.tasks)]
        about_owner = any(anchor(expression).hits(item.say) for item in facts)
        if not about_owner and not any(anchor(expression).hits(item.say) for item in rest):
            raise DatasetError(f'{raw["id"]}: no answer of {row["in"]} says {say!r}')
        beliefs.append(Belief(say, expression, tuple(row['in']), old, about_owner))
    if [c.started_at for c in conversations] != sorted(c.started_at for c in conversations):
        raise DatasetError(f'{raw["id"]}: conversations are not in order')
    return Person(raw['id'], raw['lang'], str(raw['about']), tuple(beliefs), conversations)


def load(root: Path = DATA) -> Dataset:
    conversations = tuple(_build(raw) for path in sorted(root.glob('*.yaml')) for raw in _read(path))
    people = tuple(load_person(path) for path in sorted((root / 'people').glob('*.yaml')))
    dataset = Dataset(conversations, people)
    ids = [c.id for c in dataset.all]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise DatasetError(f'repeated ids: {repeated}')
    texts: dict[str, str] = {}
    for c in dataset.all:
        words = fold(' '.join(line.text for line in c.lines))
        if words in texts:
            raise DatasetError(f'{c.id} repeats the transcript of {texts[words]}')
        texts[words] = c.id
    return dataset
