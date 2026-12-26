"""Lines that recognizers invent on near-silence: subtitle credits, video sign-offs and silence markers."""

import re
import unicodedata

SILENCE_MARKERS = frozenset(('[blank_audio]', '[silence]', '[no speech]', '(silence)', '[music]'))
CREDITS = re.compile(
    r'^(?:caption\s+credit\s+for|(?:subtitles?|captions?)\s+(?:by|provided by|created by)|'
    r'subtitl(?:es|ing)\s+(?:and|&)\s+(?:translat(?:ion|ed)|captions?)\s+by)\s+[^.!?。！？]{1,100}[.!?。！？]?$',
    re.I,
)
RECOVERY_CREDIT = re.compile(
    r'(?:takk for at du så på|(?:thanks|thank you) for watching|ご視聴ありがとうございました|'
    r'(?:norsk teksting av|subtitles by) [\w-]+(?: [\w-]+){0,3})[.!?。！？]?',
    re.I,
)


def is_credit_line(text: str) -> bool:
    """The whole text is such a line. The words alone never prove that nobody said them."""
    text = ' '.join(unicodedata.normalize('NFKC', text).split())
    return text.casefold() in SILENCE_MARKERS or bool(CREDITS.fullmatch(text) or RECOVERY_CREDIT.fullmatch(text))
