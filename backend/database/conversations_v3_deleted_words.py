"""Whether a text beside a deleted conversation names something only that conversation said.

A word counts when the deleted conversation spoke it and the living one did not. A word that only its notes used counts
together with a second one: notes on any two talks share a word or two that nobody said.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
import unicodedata

import regex

from utils.conversations.v3.word_floor import has_unspaced_script

_MIN_LETTERS = 4
# With its combining marks: without them a Hindi, Bengali or Tamil word falls apart at every vowel sign.
_WORD = regex.compile(r'[\p{L}\p{N}\p{M}]+')
_JOINERS = '\u200c\u200d'
_NOTED_TOGETHER = 2
# How far the clocks of two devices may lie apart when both heard one line.
_CLOCKS = timedelta(seconds=5)
# Words of any title or summary. They name nothing that was said.
_EVERYDAY = frozenset(
    'about action actions address addressed addresses addressing advance advice advised after afternoon again agree '
    'agreed agrees ahead also alternative always another approach april around arrange arranged arrangements asked assess '
    'assessed august available because been before begin begins being better between both brief came change changes chat come comes '
    'concern concerned concerns confirm confirmed consider considered considering conversation coordinate coordinated '
    'could cover covered covering covers current currently daily december decided decision decisions describe described '
    'describes details different discuss discussed discusses discussing discussion does doing done down during each '
    'early else emphasized enough even evening every everybody everything example exchange exchanged expect expected '
    'expects experience explained explains explore explored express expressed february feel felt find first focus '
    'focused focuses focusing follow followed following found friday from full further future gave give given goes going '
    'gone good group hard have having here high highlight highlighted hour hours idea ideas identified identify immediate '
    'immediately important include included includes including individual initial into involve involved issue issues '
    'january july june just keep kept knew know known large last late later leave left less like little long look looked '
    'looking lower made main make many march matter maybe means meet meeting members mentioned might mind minute minutes '
    'monday month monthly months more morning most much must name near need needed needs never next night noted notes '
    'november october offer offered okay once ones only open order other others outline outlined outlining over part '
    'people place plan planned planning plans plus points possible potential practical prefer prepare prepared pretty '
    'previous probably problem problems process progress propose proposed provide question questions quite raise raised '
    'rather real really reason recent recently recommend recommended reflect reflected regarding related remain request '
    'requested result results review right said same saturday saying says schedule scheduled seem seems september several '
    'share shared should side since situation small some someone something soon speaker speakers specific start started '
    'starting step steps still such suggest suggested suggestions suggests summarized summary sunday support sure take '
    'taken talk talked talking talks team tell than that their them then there these they thing things think this those '
    'three through thursday time today together told tomorrow took topic topics tried trying tuesday turn under until '
    'upcoming update updated updates used user using very want wants ways wednesday week weekend weekly weeks well went '
    'were what when where whether which while whole will wish with within without work working would wrong yeah year '
    'yesterday your yourself'.split()
)


def _form(word: str) -> str:
    """One form for "plan", "plans" and "planning"."""
    if not word.isascii() or len(word) < 5:
        return word
    for ending in ('ings', 'ing', 'ed', 's'):
        if word.endswith(ending) and len(word) - len(ending) >= _MIN_LETTERS:
            word = word[: -len(ending)]
            break
    if len(word) > _MIN_LETTERS and word[-1] == 'e':
        word = word[:-1]
    if len(word) > _MIN_LETTERS and word[-1] == word[-2]:
        word = word[:-1]
    return word


def _split(text: Any) -> list[str]:
    folded = unicodedata.normalize('NFKC', str(text or '')).casefold()
    # Joiners and the points of Arabic and Hebrew are written or left out at will.
    plain = ''.join(c for c in folded if c not in _JOINERS and not 10 <= unicodedata.combining(c) <= 35)
    return _WORD.findall(plain)


def words(texts: Iterable[Any]) -> frozenset[str]:
    """The words of ``texts`` that can name something."""
    found: set[str] = set()
    for word in (word for text in texts for word in _split(text)):
        if has_unspaced_script(word):  # no spaces to split at: compare pairs of letters
            found.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif (len(word) >= _MIN_LETTERS or any(map(str.isdigit, word))) and word not in _EVERYDAY:
            found.add(_form(word))
    return frozenset(found)


def strings(value: Any) -> Iterable[str]:
    """Every text inside a stored value, without the ids that lie beside them."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        yield from (text for key, part in value.items() if not str(key).endswith('id') for text in strings(part))
    elif isinstance(value, (list, tuple)):
        yield from (text for part in value for text in strings(part))


def _speech(text: Any) -> tuple[str, ...]:
    """Keep word order, using graphemes for speech without spaces."""
    return tuple(
        part for word in _split(text) for part in (regex.findall(r'\X', word) if has_unspaced_script(word) else [word])
    )


def _runs(line: tuple[str, ...], size: int) -> set[tuple[str, ...]]:
    return {line[i : i + size] for i in range(len(line) - size + 1)}


@dataclass(frozen=True)
class Said:
    """What a deleted conversation said, and the words of its notes. In memory only."""

    spoken: frozenset[str]
    noted: frozenset[str]
    lines: tuple[tuple[datetime, datetime, tuple[str, ...]], ...] = ()

    @classmethod
    def of(cls, row: Mapping[str, Any], notes: Iterable[Any]) -> 'Said':
        origin, lines = row.get('started_at'), []
        segments = row.get('transcript_segments') or []
        if origin:
            for segment in segments:
                start, end = (origin + timedelta(seconds=float(segment.get(key) or 0)) for key in ('start', 'end'))
                lines.append((start, end, _speech(segment.get('text'))))
        return cls(words(segment.get('text') for segment in segments), words(notes), tuple(lines))

    def named_in(self, texts: Iterable[Any], own: Collection[str] = frozenset()) -> bool:
        """``own``: the words of the living conversation itself."""
        found = words(texts).difference(own)
        return bool(found & self.spoken) or len(found & self.noted) >= _NOTED_TOGETHER

    def heard_in(self, text: Any, start: datetime, end: datetime) -> bool:
        """A quarter of the triples in order, or half the pairs for a short line, at the same time."""
        near = [line for line in self.lines if line[0] - _CLOCKS <= end and line[1] + _CLOCKS >= start]
        middle = start + (end - start) / 2
        if not any(first - _CLOCKS <= middle <= last + _CLOCKS for first, last, _ in near):
            return False
        line = _speech(text)
        size, share = (2, 2) if len(line) <= 5 else (3, 4)
        mine = _runs(line, size)
        if not mine:
            return False
        same = mine.intersection(run for _, _, other in near for run in _runs(other, size))
        if share * len(same) >= len(mine):
            return True
        # A short fragment may add only filler around the repeated pair.
        if size != 2 or not same:
            return False
        content = words(line)
        return bool(content) and content <= words(word for pair in same for word in pair)
