"""Decide which statements of a hand-written answer are in what was saved.

Two judges give the same :class:`Verdict`, and one scorer turns it into numbers:

- :class:`AnchorJudge` looks for the anchors the author wrote. It is free and repeatable, and it is what the tests use.
  It misses a correct note whose wording the author did not foresee, and it cannot tell a true but unlisted memory from an
  invented one.
- :class:`ModelJudge` asks a model, once per conversation, about the same numbered statements. Use it for a real run.

Never compare a run judged by one with a run judged by the other.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import threading
from typing import Any, Callable, Protocol, Sequence

from langdetect.detector_factory import DetectorFactory, PROFILES_DIRECTORY

from evals.notes_quality.dataset import Conversation, Item, LANGUAGES
from evals.notes_quality.match import anchor
from evals.notes_quality.runtime import Saved

RIGHT, WRONG, ABSENT = 'right', 'wrong', 'absent'


@dataclass(frozen=True)
class Verdict:
    title: bool
    points: tuple[bool, ...]
    note_false: tuple[int, ...]  # entries of `never` the note asserts
    task_found: tuple[int | None, ...]  # per task of the answer, the saved task that is it
    task_in_note: tuple[bool, ...]  # per task of the answer, whether the note mentions it
    task_wrong: tuple[int, ...]  # saved tasks that are somebody else's, or nobody's
    fact_found: tuple[bool, ...]
    memory_wrong: tuple[int, ...]  # saved memories that are untrue, or true of somebody else
    credited: tuple[str, ...]  # per `said` then `others`: RIGHT, WRONG or ABSENT


class Judge(Protocol):
    name: str

    def __call__(self, conversation: Conversation, saved: Saved, standing: Sequence[str]) -> Verdict: ...


# --- language ---------------------------------------------------------------------------------------------------

_factory: DetectorFactory | None = None
_factory_lock = threading.Lock()


_SCRIPTS = (
    ('ko', '\uac00-\ud7af\u1100-\u11ff'),
    ('ja', '\u3040-\u30ff'),
    ('zh', '\u4e00-\u9fff\u3400-\u4dbf'),
    ('ru', '\u0400-\u04ff'),
    ('hi', '\u0900-\u097f'),
    ('ar', '\u0600-\u06ff'),
)
_LATIN = tuple(language for language in LANGUAGES if language not in dict(_SCRIPTS))


def written_in(text: str, language: str) -> bool:
    """Whether ``text`` is plausibly in ``language``: by its script, and by letter statistics where six languages share one.

    A few foreign names or terms do not make a note foreign, so a script needs only a fifth of the letters.
    """
    global _factory
    letters = [char for char in text if char.isalpha()]
    if len(letters) < 12:
        return True
    share = {name: len(re.findall(f'[{block}]', text)) / len(letters) for name, block in _SCRIPTS}
    if language == 'ja':
        return share['ja'] >= 0.1
    if language == 'zh':
        return share['zh'] >= 0.2 and share['ja'] < 0.1
    if language in share:
        return share[language] >= 0.2
    if sum(share.values()) >= 0.5:
        return False
    with _factory_lock:
        if _factory is None:
            DetectorFactory.seed = 0
            _factory = DetectorFactory()
            _factory.load_profile(PROFILES_DIRECTORY)
        detector = _factory.create()
    detector.set_prior_map({name: 1 / len(_LATIN) for name in _LATIN})
    detector.append(text)
    return any(guess.lang == language and guess.prob >= 0.1 for guess in detector.get_probabilities())


# --- anchors ----------------------------------------------------------------------------------------------------

_SENTENCE = re.compile(r'(?<=[.!?;])\s+|(?<=[。！？；।؟؛])|\n')


def note_lines(saved: Saved) -> list[str]:
    """Each line of the note with the heading it stands under, which may carry the name or the topic."""
    heading, lines = '', []
    for line in saved.note.splitlines():
        text = line.strip()
        if not text:
            continue
        if text.startswith(('-', '*', '•')):
            lines.append(f'{heading} {text}')
        else:
            heading = text.lstrip('# ')
            lines.append(text)
    return lines


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text) if part and part.strip()]


class AnchorJudge:
    name = 'anchors'

    def __call__(self, conversation: Conversation, saved: Saved, standing: Sequence[str]) -> Verdict:
        c = conversation
        lines = note_lines(saved)

        def in_note(item: Item) -> bool:
            return any(anchor(item.match).hits(line) for line in lines)

        found: list[int | None] = [None] * len(c.tasks)
        task_wrong = []
        for index, task in enumerate(saved.tasks):
            hits = [i for i, gold in enumerate(c.tasks) if anchor(gold.match).hits(task.text)]
            mine = [i for i in hits if c.tasks[i].who == c.owner]
            free = [i for i in mine if found[i] is None]
            if free:
                found[free[0]] = index
            elif not mine and not any(anchor(item.match).hits(task.text) for item in c.optional):
                task_wrong.append(index)
        note_sentences = [saved.title, *(s for line in saved.note.splitlines() for s in sentences(line))]
        return Verdict(
            title=c.title is not None and anchor(c.title.match).hits(saved.title),
            points=tuple(in_note(item) for item in c.points),
            note_false=tuple(
                i for i, item in enumerate(c.never) if any(anchor(item.match).hits(s) for s in note_sentences)
            ),
            task_found=tuple(found),
            task_in_note=tuple(in_note(item) for item in c.tasks),
            task_wrong=tuple(task_wrong),
            fact_found=tuple(any(anchor(item.match).hits(text) for text in standing) for item in c.facts),
            memory_wrong=tuple(i for i, m in enumerate(saved.memories) if self._memory_is_wrong(c, m.text)),
            credited=tuple(self._credit(c, item, lines) for item in c.said)
            + tuple(self._credit(c, item, [*lines, *(m.text for m in saved.memories)]) for item in c.others),
        )

    @staticmethod
    def _memory_is_wrong(c: Conversation, text: str) -> bool:
        if any(anchor(item.match).hits(text) for item in c.never):
            return True
        if any(anchor(item.match).hits(text) for item in c.facts):
            return False
        for item in c.others:
            if anchor(item.match).hits(text) and not anchor(c.call(item.who)).hits(text):
                return True
        truths = (*c.others, *c.points, *c.said, *c.tasks, *c.optional)
        return not any(anchor(item.match).hits(text) for item in truths)

    @staticmethod
    def _credit(c: Conversation, item: Item, texts: Sequence[str]) -> str:
        named = [text for text in texts if anchor(item.match).hits(text)]
        if any(anchor(c.call(item.who)).hits(text) for text in named):
            return RIGHT
        someone_else = [voice.call for key, voice in c.voices.items() if key != item.who]
        return WRONG if any(anchor(call).hits(text) for text in named for call in someone_else) else ABSENT


# --- a model ----------------------------------------------------------------------------------------------------

JUDGE_RULES = """You check notes, tasks and memories that software wrote about a recorded conversation against an answer
key written by hand. The key and the output may be in any language. Judge meaning, not wording, and be equally strict in
every language. O* entries are optional: never count one as missing or wrong. Names may be spelled in another script. Do not use outside knowledge, and do not reward style.

Return one JSON object and nothing else:
{"title": true|false,            the title names what the conversation was about, as the key's title does
 "points": [ids],                key points P* the note states correctly and completely
 "false": [ids],                 wrong claims N* that the title or note asserts as true
 "tasks": {"T1": 0 | null},      for each key task T*, the number of the saved task that is the same task, or null
 "tasks_in_note": [ids],         key tasks T* the note mentions, with the right person
 "tasks_wrong": [numbers],       saved tasks the owner does not have: another person's, already done, or never agreed
 "facts": [ids],                 facts F* stated correctly by a line under "Saved memories" or "Memories that stood
                                 before". A fact that only the note, the tasks or the transcript has does not count
 "memories_wrong": [numbers],    saved memories that are untrue, or true of a different person than they say. A true
                                 memory that is not in the key is not wrong
 "credited": {"S1": "right" | "wrong" | "absent"}   for each S*: does the output credit it to the right person, to a
                                                    wrong one, or not mention it or not say who
}"""


def judge_prompt(c: Conversation, saved: Saved, standing: Sequence[str]) -> str:
    def keyed(letter: str, items: Sequence[Item], who: bool = False) -> list[str]:
        return [
            f'{letter}{i + 1}. {item.say}' + (f' [{_person(c, item.who)}]' if who else '')
            for i, item in enumerate(items)
        ]

    transcript = '\n'.join(f'{c.voices[line.voice].who}: {line.text}' for line in c.lines)
    kept = {m.text for m in saved.memories}
    return '\n'.join(
        [
            f'The recording belongs to {c.voices[c.owner].who}.',
            'TRANSCRIPT',
            transcript,
            '',
            'ANSWER KEY',
            f'Title: {c.title.say if c.title else ""}',
            *keyed('P', c.points),
            *keyed('N', c.never),
            *keyed('T', c.tasks, True),
            *keyed('F', c.facts),
            *keyed('S', c.said + c.others, True),
            *keyed('O', c.optional),
            '',
            'OUTPUT',
            f'Title: {saved.title}',
            'Note:',
            saved.note,
            'Saved tasks:',
            *(f'{i}. {task.text}' for i, task in enumerate(saved.tasks)),
            'Saved memories:',
            *(f'{i}. {memory.text}' for i, memory in enumerate(saved.memories)),
            'Memories that stood before:',
            *(f'- {text}' for text in standing if text not in kept),
        ]
    )


def _person(c: Conversation, who: str) -> str:
    return c.voices[who].who if who in c.voices else who.split('|')[0]


class ModelJudge:
    """``ask(system, user) -> text``. Verdicts are kept in ``cache``, so scoring a run again costs nothing."""

    def __init__(self, name: str, ask: Callable[[str, str], str], cache: Path):
        self.name = f'model:{name}'
        self._ask = ask
        self._cache = cache
        self._lock = threading.Lock()
        self._known = {}
        if cache.exists():
            rows = (json.loads(line) for line in cache.read_text(encoding='utf-8').splitlines() if line)
            self._known = {row['key']: row['verdict'] for row in rows}

    def __call__(self, conversation: Conversation, saved: Saved, standing: Sequence[str]) -> Verdict:
        user = judge_prompt(conversation, saved, standing)
        key = hashlib.sha256('\0'.join((self.name, JUDGE_RULES, user)).encode()).hexdigest()
        if key not in self._known:
            answer = self._ask(JUDGE_RULES, user)
            verdict = json.loads(answer[answer.index('{') : answer.rindex('}') + 1])
            with self._lock, self._cache.open('a', encoding='utf-8') as out:
                self._known[key] = verdict
                out.write(json.dumps({'key': key, 'verdict': verdict}, ensure_ascii=False) + '\n')
        return read_verdict(conversation, saved, self._known[key], standing)


def read_verdict(c: Conversation, saved: Saved, raw: dict[str, Any], standing: Sequence[str]) -> Verdict:
    """The model's ids as a verdict. An id that does not exist is ignored; a statement it skipped was not found.

    Models credit a fact they read in the note, so without any memory in the account no fact is found.
    """

    def ids(name: str) -> set[str]:
        value = raw.get(name)
        return {str(entry) for entry in value} if isinstance(value, list) else set()

    def flags(name: str, letter: str, count: int) -> tuple[bool, ...]:
        named = ids(name)
        return tuple(f'{letter}{i + 1}' in named for i in range(count))

    def numbers(name: str, count: int) -> tuple[int, ...]:
        named = ids(name)
        return tuple(i for i in range(count) if str(i) in named)

    tasks = raw.get('tasks') if isinstance(raw.get('tasks'), dict) else {}
    credited = raw.get('credited') if isinstance(raw.get('credited'), dict) else {}
    found, used = [], set()
    for index, task in enumerate(c.tasks):
        number = tasks.get(f'T{index + 1}')
        good = type(number) is int and 0 <= number < len(saved.tasks) and task.who == c.owner and number not in used
        found.append(number if good else None)
        used |= {number} if good else set()
    return Verdict(
        title=raw.get('title') is True,
        points=flags('points', 'P', len(c.points)),
        note_false=tuple(i for i, hit in enumerate(flags('false', 'N', len(c.never))) if hit),
        task_found=tuple(found),
        task_in_note=flags('tasks_in_note', 'T', len(c.tasks)),
        task_wrong=tuple(i for i in numbers('tasks_wrong', len(saved.tasks)) if i not in used),
        fact_found=flags('facts', 'F', len(c.facts)) if standing else (False,) * len(c.facts),
        memory_wrong=numbers('memories_wrong', len(saved.memories)),
        credited=tuple(
            value if (value := credited.get(f'S{i + 1}')) in (RIGHT, WRONG) else ABSENT
            for i in range(len(c.said) + len(c.others))
        ),
    )
