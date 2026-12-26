"""Script counting and token joining for the re-transcription preview. Pure: no I/O.

CJK means Han ideographs (extensions A, B and compatibility), Japanese kana and Hangul syllables.
A Latin word is a run of ASCII letters, with an inner apostrophe allowed (``don't``).
"""

from __future__ import annotations

import re
from typing import Iterable

CJK_CHAR = re.compile(r'[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿\U00020000-\U0002a6df]')
LATIN_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*")
_LATIN_ALNUM = re.compile(r'[A-Za-z0-9]')


def cjk_chars(text: str) -> int:
    return len(CJK_CHAR.findall(text or ''))


def latin_words(text: str) -> int:
    return len(LATIN_WORD.findall(text or ''))


def profile(text: str) -> dict[str, int]:
    """Counts for one transcript: CJK characters and Latin words."""
    return {'cjk_chars': cjk_chars(text), 'latin_words': latin_words(text)}


def _wordy(char: str) -> bool:
    return bool(_LATIN_ALNUM.fullmatch(char) or CJK_CHAR.fullmatch(char))


def join_tokens(tokens: Iterable[str]) -> str:
    """Join word or segment tokens into one transcript.

    Two CJK characters that meet at a token boundary join with no space, as Chinese is written. A Latin
    word meeting another word or a CJK character gets one space, so English never runs together and
    code-switched text reads as ``我们 roadmap 今天``. Empty tokens are dropped; each token is stripped at
    its edges only.
    """
    out = ''
    for token in tokens:
        token = (token or '').strip()
        if not token:
            continue
        if out and _wordy(out[-1]) and _wordy(token[0]):
            both_cjk = CJK_CHAR.fullmatch(out[-1]) and CJK_CHAR.fullmatch(token[0])
            if not both_cjk:
                out += ' '
        out += token
    return out


def is_code_switched(profile_: dict[str, int]) -> bool:
    return profile_['cjk_chars'] > 0 and profile_['latin_words'] > 0
