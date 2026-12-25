"""Count transcript words for the v3 processing and Home minimums."""

from unicodedata import normalize

import regex

MIN_TASK_WORDS = 20
MIN_HOME_WORDS = 150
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
