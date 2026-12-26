"""Tell a stray fragment in another writing system from a voice question.

A clip of room noise that passes VAD can come back from an auto-detecting recognizer as a stock word in an
unrelated language. The provider's language label is unreliable on text this short, so only the script counts:
Latin text is never judged, and neither is anything longer than one short word.
"""

from typing import FrozenSet, Mapping

import regex

from config.stt_provider_policy import canonical_language

MAX_FRAGMENT_LETTERS = 8
# Written without spaces, or a syllable per letter: a handful of letters is already a whole question.
COMPACT_SCRIPTS = ('Han', 'Hiragana', 'Katakana', 'Hangul', 'Thai')
MAX_COMPACT_FRAGMENT_LETTERS = 3

SCRIPT_LANGUAGES: Mapping[str, FrozenSet[str]] = {
    'Han': frozenset({'zh', 'yue', 'ja'}),
    'Hiragana': frozenset({'ja'}),
    'Katakana': frozenset({'ja'}),
    'Hangul': frozenset({'ko'}),
    'Cyrillic': frozenset({'az', 'be', 'bg', 'kk', 'ky', 'mk', 'mn', 'ru', 'sr', 'tg', 'uk'}),
    'Greek': frozenset({'el'}),
    'Hebrew': frozenset({'he', 'iw', 'yi'}),
    # canonical_language() maps Urdu to Hindi, so Hindi stands for both scripts.
    'Arabic': frozenset({'ar', 'az', 'fa', 'hi', 'kk', 'pa', 'ps', 'sd', 'ug', 'ur'}),
    'Devanagari': frozenset({'hi', 'mr', 'ne', 'sa'}),
    'Bengali': frozenset({'as', 'bn'}),
    'Gujarati': frozenset({'gu'}),
    'Gurmukhi': frozenset({'pa'}),
    'Kannada': frozenset({'kn'}),
    'Malayalam': frozenset({'ml'}),
    'Tamil': frozenset({'ta'}),
    'Telugu': frozenset({'te'}),
    'Thai': frozenset({'th'}),
}
_NONE: FrozenSet[str] = frozenset()
_LETTER = regex.compile(r'\p{L}')
_WORD = regex.compile(r'[\p{L}\p{M}]+')
# Script extensions, so a letter shared by two scripts (the long-vowel mark in "えー") still counts as theirs.
_SCRIPT_LETTERS = {script: regex.compile(rf'\p{{Script_Extensions={script}}}') for script in SCRIPT_LANGUAGES}


def _letter_languages(letter: str) -> FrozenSet[str]:
    return next(
        (languages for script, languages in SCRIPT_LANGUAGES.items() if _SCRIPT_LETTERS[script].match(letter)),
        _NONE,
    )


def written_languages(text: str) -> FrozenSet[str]:
    """Languages that fit every letter of a listed script in ``text``; other letters are ignored."""
    fits = [languages for letter in _LETTER.findall(text) if (languages := _letter_languages(letter))]
    return fits[0].intersection(*fits) if fits else _NONE


def is_fragment(text: str) -> bool:
    """Whether ``text`` is one short word, said once or repeated."""
    words = {word.casefold() for word in _WORD.findall(text)}
    if len(words) != 1:
        return False
    letters = _LETTER.findall(words.pop())
    compact = any(_SCRIPT_LETTERS[script].match(letter) for script in COMPACT_SCRIPTS for letter in letters)
    return len(letters) <= (MAX_COMPACT_FRAGMENT_LETTERS if compact else MAX_FRAGMENT_LETTERS)


def stray_fragment_languages(text: str) -> FrozenSet[str]:
    """Languages a fragment can be in; empty when it is longer or holds a letter of any other script."""
    if not is_fragment(text) or not all(_letter_languages(letter) for letter in _LETTER.findall(text)):
        return _NONE
    return written_languages(text)


def speaks_any(languages: FrozenSet[str], spoken: FrozenSet[str]) -> bool:
    return not {canonical_language(code) for code in languages}.isdisjoint(canonical_language(code) for code in spoken)
