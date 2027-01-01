"""Cohere CTC needs character boundaries that the transcript does not display."""

import re

# Exclude Katakana punctuation (U+30A0 double hyphen, U+30FB middle dot) from
# standalone spoken characters so CTC forced alignment does not drop them.
_CHARACTER = r'[\u3040-\u309f\u30a1-\u30fa\u30fc-\u30ff\u3400-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U000323af]'
_OPEN = r'[\(\[\{\（\「\『\【\《\〈\“\‘]'
_CLOSE = r'[。、！？；：，,.!?゠・·\)\]\}\）\」\』\】\》\〉\”\’—…]'
_TOKEN = rf'({_OPEN}*{_CHARACTER}{_CLOSE}*)'
_ALIGN = re.compile(_TOKEN)
# Keep these boundaries in sync with backend-go/internal/batch/rules/assign_join.go.
_CJK = re.compile(
    r'[\u2e80-\u2fdf\u3000-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff'
    r'\uf900-\ufaff\ufe00-\ufe0f\ufe30-\ufe4f\uff01-\uff9f\U00020000-\U000323af\U000e0100-\U000e01ef]'
)
_SHARED = '·—‘’“”…'


def alignment_text(text: str) -> str:
    # The native Japanese/Chinese tokenizer can drop incomplete byte pieces.
    # Align complete characters, keeping Latin words and numbers intact.
    return ' '.join(_ALIGN.sub(r' \1 ', text).split())


def segment_text(text: str) -> str:
    # Only undo separators inside a character run, after speaker and time splits.
    parts = text.split(' ')
    joined = [parts[0]]
    for word in parts[1:]:
        left = joined[-1]
        lead = left.rstrip(_SHARED)[-1:]
        right = word[:1]
        if not (
            left
            and word
            and (
                (_CJK.match(lead) and (_CJK.match(right) or right in _SHARED))
                or (left[-1] in _SHARED and _CJK.match(right))
            )
        ):
            joined.append(' ')
        joined[-1] += word
    return ''.join(joined)
