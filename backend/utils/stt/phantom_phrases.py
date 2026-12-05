"""Subtitle-credit phrases that Whisper-family recognizers write on near-silent audio.

Velma (Modulate) in ``multi`` mode, given a file with little or no speech, returns video-subtitle
credits learned from its training data: "Norsk teksting av Nicolai Winther", "Terima kasih telah
menonton!", "Субтитры сделал DimaTorzok", "Thank you for watching", "ご視聴ありがとうございました".
Nobody wearing an Omi says them; they reached Home as conversation text and, through the provider's
language vote, set conversation languages to Norwegian or Japanese.

The list is closed and phrase-level: a match removes the credit phrase only, never the utterance's other
words, and never text in a script on its own (real Japanese, Chinese or Russian speech is kept).
Kill switch: ``STT_PHANTOM_PHRASE_FILTER_ENABLED`` (on unless set to a false word).
"""

from __future__ import annotations

import re

from prometheus_client import Counter

from config.refactor_modes import default_on

FILTER_ENV = 'STT_PHANTOM_PHRASE_FILTER_ENABLED'

PHANTOM_PHRASES_DROPPED = Counter(
    'omi_batch_pipeline_phantom_phrase_dropped_total',
    'Subtitle-credit phrases removed from vendor transcripts (utterances touched), by provider and outcome',
    ['provider', 'outcome'],
)

# Each alternative is one whole credit phrase, and it must be a whole sentence: a credit is removed only when
# it is everything between sentence punctuation, so "thank you for watching my kids" is never touched. A
# trailing name is bounded to four tokens (a dot only inside a token, as in "Amara.org").
_TOKEN = r"[^\s.!?。！？]+(?:\.[^\s.!?。！？]+)*"
_NAME = r"(?:\s+" + _TOKEN + r"){1,4}"
_PATTERNS = (
    r"(?:norsk\s+)?teksting\s+av" + _NAME,
    r"(?:norske\s+)?undertekster\s+(?:av|laget\s+av)" + _NAME,
    r"takk\s+for\s+at\s+du\s+(?:så|ser)\s+på",
    r"terima\s+kasih\s+(?:telah|sudah)\s+menonton",
    r"субтитры\s+(?:сделал|сделаны|подготовил|создавал|делал)" + _NAME,
    r"редактор\s+субтитров" + _NAME,
    r"продолжение\s+следует",
    r"thanks?\s+(?:you\s+)?(?:so\s+much\s+)?for\s+watching",
    r"(?:please\s+)?(?:like\s+and\s+)?subscribe\s+to\s+(?:my|our|the)\s+channel",
    r"subtitles?\s+(?:by|created\s+by|made\s+by)" + _NAME,
    r"(?:transcribed|translated)\s+by\s+amara\.org(?:\s+community)?",
    r"amara\.org",
    r"sous-titr(?:age|es)\s+(?:réalisés?\s+)?(?:par|st')" + _NAME,
    r"untertitel\s+(?:von|der|im\s+auftrag\s+des)" + _NAME,
    r"subtítulos\s+(?:realizados\s+)?por" + _NAME,
    r"legendas\s+(?:pela|por)" + _NAME,
    r"ご視聴ありがとうございました",
    r"チャンネル登録(?:よろしくお願いします|お願いします)?",
    r"字幕(?:由\S{1,12}?(?:提供|制作|製作)|(?:製作|制作)\s*[:：]\s*\S{1,12})",
    r"시청해\s*주셔서\s*감사합니다",
    r"mbc\s*뉴스\s*[^\s.]{0,8}입니다",
)
_CREDIT = re.compile(r"(?:" + "|".join(_PATTERNS) + r")[\s.!?,。！？、…]*", re.IGNORECASE)
# Sentence ends: Latin punctuation followed by a space (not "Amara.org"), or CJK punctuation.
_SENTENCES = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？])\s*")


def filter_enabled() -> bool:
    return default_on(FILTER_ENV)


def strip_credit_phrases(text: str) -> str:
    """``text`` without its subtitle-credit sentences; '' when nothing but credits remain."""
    if not text or not filter_enabled():
        return text
    sentences = [part for part in _SENTENCES.split(text.strip()) if part]
    kept = [sentence for sentence in sentences if not _CREDIT.fullmatch(sentence)]
    return text if len(kept) == len(sentences) else ' '.join(kept)


def note_dropped(provider: str, *, whole: bool) -> None:
    try:
        PHANTOM_PHRASES_DROPPED.labels(provider, 'utterance' if whole else 'partial').inc()
    except Exception:
        pass  # Telemetry never changes a transcript.
