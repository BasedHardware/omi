"""Cohere CTC needs character boundaries that the transcript does not display."""

import re

_CHARACTER = r'[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U000323af]'
_TOKEN = rf'({_CHARACTER}[。、！？；：，,.!?]*)'
_ALIGN = re.compile(_TOKEN)
_JOIN = re.compile(rf'{_TOKEN} (?={_CHARACTER})')


def alignment_text(text: str) -> str:
    # The native Japanese/Chinese tokenizer can drop incomplete byte pieces.
    # Align complete characters, keeping Latin words and numbers intact.
    return ' '.join(_ALIGN.sub(r' \1 ', text).split())


def segment_text(text: str) -> str:
    # Only undo separators inside a character run, after speaker and time splits.
    return _JOIN.sub(r'\1', text)
