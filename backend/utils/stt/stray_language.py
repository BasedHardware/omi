"""Tell a voice question from room noise, and from a short question the recognizer put in the wrong language.

A clip of room noise that passes VAD, such as a press by accident, can come back from an auto-detecting
recognizer as words in an unrelated language. So can a short question in the user's own language. The text
alone cannot settle it, so the rules here also weigh how much speech the clip held.
"""

from typing import FrozenSet, Mapping, Optional

import regex

from config.stt_provider_policy import canonical_language, reported_language

# Speech that strict VAD finds in a knock, a cough or a clock tick. One spoken word can be as short, so this
# never decides on a text in the user's own language.
NOISE_SPEECH_SECONDS = 0.6
# Below this, a second hearing in the user's language only invents a sentence.
FAINT_SPEECH_SECONDS = 0.25
# From here on the recognizer names the language of a question reliably.
CLEAR_SPEECH_SECONDS = 2.0
MAX_WORDS_PER_SPEECH_SECOND = 6
# What a recognizer writes for a sound that is not a word.
SOUNDS = frozenset({'ah', 'cough', 'ha', 'hm', 'hmm', 'mm', 'oh', 'uh', 'um'})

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


def written_languages(text: str, *, allow_mixed: bool = False) -> FrozenSet[str]:
    """A fragment must fit a single language. A longer chat message can show several."""
    seen = current = _NONE
    for letter in _LETTER.findall(text):
        languages = _letter_languages(letter)
        if not languages:
            continue
        # Han plus kana narrows to Japanese. An unrelated script starts a new run in history.
        if current and current.isdisjoint(languages):
            if not allow_mixed:
                return _NONE
            seen = seen | current
            current = _NONE
        current = current & languages if current else languages
    return seen | current


def is_fragment(text: str) -> bool:
    """Whether the entire transcript is one short word, said once or repeated."""
    # Tokenizing letters alone would turn a calculation like "1+1等于几？" into a stock word.
    if any(char.isnumeric() for char in text):
        return False
    words = {word.casefold() for word in _WORD.findall(text)}
    if len(words) != 1:
        return False
    letters = _LETTER.findall(words.pop())
    compact = any(_SCRIPT_LETTERS[script].match(letter) for script in COMPACT_SCRIPTS for letter in letters)
    return len(letters) <= (MAX_COMPACT_FRAGMENT_LETTERS if compact else MAX_FRAGMENT_LETTERS)


def stray_fragment_languages(text: str) -> FrozenSet[str]:
    """Languages a fragment can be in; empty when it is longer or holds a letter of any other script."""
    return written_languages(text) if is_fragment(text) and in_other_script(text) else _NONE


def speaks_any(languages: FrozenSet[str], spoken: FrozenSet[str]) -> bool:
    return not {canonical_language(code) for code in languages}.isdisjoint(canonical_language(code) for code in spoken)


def is_only_sounds(text: str) -> bool:
    """Whether the text says nothing: punctuation alone, or only a sound such as "Oh." """
    words = {word.casefold() for word in _WORD.findall(text)}
    return words <= SOUNDS and not any(char.isnumeric() for char in text)


def question_languages(text: str, reported: Optional[str]) -> FrozenSet[str]:
    """Languages other than English a question can be in: by its script, else as the recognizer reported."""
    written = written_languages(text, allow_mixed=True)
    if written:
        return written
    code = reported_language(reported)
    return frozenset({code}) if code and code != 'en' and _LETTER.search(text) else _NONE


def in_other_script(text: str) -> bool:
    """Whether every letter belongs to a script in ``SCRIPT_LANGUAGES``, so none is Latin."""
    letters = _LETTER.findall(text)
    return bool(letters) and all(_letter_languages(letter) for letter in letters)


def fits_speech(text: str, speech_seconds: float) -> bool:
    """Whether this much speech can hold the text. A recognizer told the language may write a sentence for a click."""
    letters = _LETTER.findall(text)
    compact = sum(any(_SCRIPT_LETTERS[script].match(letter) for script in COMPACT_SCRIPTS) for letter in letters)
    words = compact / MAX_COMPACT_FRAGMENT_LETTERS if compact else len(_WORD.findall(text))
    return 0 < words <= 1 + MAX_WORDS_PER_SPEECH_SECOND * speech_seconds
