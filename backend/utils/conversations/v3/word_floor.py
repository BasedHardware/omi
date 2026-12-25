"""Count transcript words for the v3 processing and Home minimums."""

from collections.abc import Iterable
from unicodedata import normalize

import regex

MIN_TASK_WORDS = 20
MIN_HOME_WORDS = 150
# Letters of unspaced script that make a stretch of speech rather than a greeting (``main_unspaced_language``).
MIN_STRETCH_LETTERS = 10
# Home reasons of a finished automatic conversation under the word minimum (visibility.project).
BELOW_MINIMUM_REASONS = frozenset({'below_word_minimum', 'uncertain_background_below_word_minimum'})

# Scripts written without spaces between words, plus Hangul. backend-go/internal/platform/scriptwords counts the same.
_SCRIPT_LETTER = regex.compile(
    r'(?V1)[\p{L}&&[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}'
    r'\p{scx=Thai}\p{scx=Lao}\p{scx=Khmer}\p{scx=Myanmar}\p{scx=Tibetan}]]'
)


def has_unspaced_script(text: str) -> bool:
    return not text.isascii() and _SCRIPT_LETTER.search(text) is not None


def text_word_count(text: str) -> int:
    """Count each target-script letter and each intervening whitespace word."""
    tokens = text.split()
    if not has_unspaced_script(text):
        return len(tokens)
    count = 0
    for token in tokens:
        # NFC keeps a decomposed Hangul syllable equivalent to a composed one.
        parts = _SCRIPT_LETTER.split(normalize('NFC', token))
        if len(parts) == 1:
            count += 1
        else:
            count += len(parts) - 1
            count += sum(any(char.isalnum() for char in part) for part in parts)
    return count


def main_unspaced_language(spoken: Iterable[tuple[str, str, float]]) -> str | None:
    """The language whose unspaced-script speech is over half of a recording's speech time, or None.

    ``spoken`` is ``(language, text, duration)`` per utterance. A vote by whitespace words hears one word in a whole
    Thai or Japanese sentence, so this answers first; under ``MIN_STRETCH_LETTERS`` such letters it never does.
    backend-go/internal/platform/scriptwords decides the same.
    """
    total = 0.0
    speech: dict[str, tuple[int, float]] = {}
    for language, text, duration in spoken:
        total += duration
        if language and has_unspaced_script(text):
            letters, time = speech.get(language, (0, 0.0))
            speech[language] = (letters + len(_SCRIPT_LETTER.findall(normalize('NFC', text))), time + duration)
    for language, (letters, time) in speech.items():
        if letters >= MIN_STRETCH_LETTERS and 2 * time > total:
            return language
    return None
