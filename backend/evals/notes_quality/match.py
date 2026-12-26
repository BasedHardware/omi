"""Compare text with hand-written anchors, the same way in every language.

An anchor is written next to the answer it checks: ``"Lisbon|Lisboa & kids|children ! Dan"``.
``&`` joins groups that must all appear, ``|`` separates the ways to say one group, and whatever follows ``!`` must
not appear. There is no tokenizer, stemmer, stop-word list or word-boundary rule, because each of those works for
some of the twelve languages and not for others: the author lists the word forms instead. Text is only folded for
width and case. A number is the one exception, so that ``3`` is not found inside ``13``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata


def fold(value: object) -> str:
    text = unicodedata.normalize('NFKC', str(value or '')).casefold()
    return ' '.join(text.replace('’', "'").split())


@dataclass(frozen=True)
class Anchor:
    groups: tuple[tuple[str, ...], ...]
    excluded: tuple[str, ...] = ()

    def hits(self, text: object) -> bool:
        folded = fold(text)
        return all(any(_contains(folded, option) for option in group) for group in self.groups) and not any(
            _contains(folded, option) for option in self.excluded
        )


def _contains(folded: str, option: str) -> bool:
    if not (option[0].isdigit() or option[-1].isdigit()):
        return option in folded
    before = r'(?<!\d)' if option[0].isdigit() else ''
    after = r'(?!\d)' if option[-1].isdigit() else ''
    return re.search(before + re.escape(option) + after, folded) is not None


def _options(text: str) -> tuple[str, ...]:
    return tuple(option for option in (fold(part) for part in text.split('|')) if option)


@lru_cache(maxsize=None)
def anchor(expression: str) -> Anchor:
    wanted, _, excluded = expression.partition('!')
    groups = tuple(_options(group) for group in wanted.split('&'))
    if not groups or not all(groups):
        raise ValueError(f'anchor has an empty group: {expression!r}')
    return Anchor(groups, _options(excluded))
