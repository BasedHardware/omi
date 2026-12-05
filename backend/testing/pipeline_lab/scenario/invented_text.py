"""Invented-text metric: transcript text no one spoke (subtitle credits, unexpected scripts, foreign function words).

Ported from omi-workspace ``data/run-2026-12-04-audio-hallucination/tools/phantom.py``. A multilingual recognizer
given near-silent audio answers with phrases from its training subtitles ("Thank you for watching.",
"Norsk teksting av ...", "ご視聴ありがとうございました") or with text in a script nobody in the recording speaks. The
classifier reads text only; it never proves speech. A segment is *invented* when its class is not ``ok``.

:func:`invented_report` counts invented segments and words, and conversations whose every non-empty segment is
invented (an invented-only card on Home), broken down by ``words_provider`` and ``stage``. It returns numbers and
short labels only, never the text (lab ``AGENTS.md``, Privacy).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Iterable, Mapping

import regex

CREDIT = re.compile(
    r"(teksting|tekstet|undertekster|nicolai winther|takk for at du så|terima kasih telah menonton|"
    r"субтитр|dimatorzok|продолжение следует|thanks? (you )?for watching|please subscribe|subtitles? by|amara\.org|"
    r"sous-titr|untertitel|ご視聴ありがとうございました|チャンネル登録|字幕|mbc 뉴스|시청해주셔서|感谢观看|請不吝點贊|"
    r"gracias por ver|obrigad[oa] por assistir|grazie per la visione|bedankt voor het kijken)",
    re.I,
)
NONLATIN = regex.compile(
    r'[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}\p{scx=Arabic}'
    r'\p{scx=Devanagari}\p{scx=Hebrew}]'
)
LATIN_OR_CYR = regex.compile(r'[\p{scx=Latin}\p{scx=Cyrillic}]')
EN = set(
    "the a an and or but i you he she it we they is are was were be to of in on for with that this what so just "
    "like yeah okay ok know not do have my me your can it's i'm don't that's".split()
)
NB = set("og det er ikke jeg du vi en et på til med som har for av så å".split())
ID = set("dan yang ini itu tidak saya kamu kita ada untuk dengan telah".split())

INVENTED_CLASSES = ('credit', 'script', 'latin_foreign')


def classify(text: str, *, spoken_scripts: Iterable[str] = ()) -> str:
    """``empty``, ``credit``, ``script``, ``latin_foreign`` or ``ok``.

    ``spoken_scripts`` (``'cjk'``) exempts the CJK scripts for a recording whose truth says they were spoken
    (an English plus Chinese speaker); credit phrases stay invented whatever was spoken.
    """
    t = unicodedata.normalize('NFKC', text or '').strip()
    if not t:
        return 'empty'
    if CREDIT.search(t):
        return 'credit'
    nonlatin = len(NONLATIN.findall(t))
    latin = len(LATIN_OR_CYR.findall(t))
    if nonlatin and nonlatin >= latin and 'cjk' not in set(spoken_scripts):
        return 'script'
    words = re.findall(r"[\w']+", t.lower())
    if len(words) >= 2:
        english = sum(w in EN for w in words)
        foreign = max(sum(w in NB for w in words), sum(w in ID for w in words))
        if foreign >= 2 and foreign > english:
            return 'latin_foreign'
    return 'ok'


def _word_count(text: str) -> int:
    """Space-separated words, plus one per character of a script written without spaces (kana, Han, Hangul...)."""
    t = unicodedata.normalize('NFKC', text or '')
    return len(re.findall(r"[\w']+", NONLATIN.sub(' ', t))) + len(NONLATIN.findall(t))


def invented_report(
    segments: Iterable[Mapping], *, conversation_key: str = 'conversation_id', spoken_scripts: Iterable[str] = ()
) -> dict[str, int]:
    """Flat counts over projected segments (each with ``text``, ``words_provider``, ``stage``).

    Keys: ``segments``, ``invented_segments``, ``invented_words``, ``conversations``,
    ``invented_only_conversations``, ``invented_segments.<class>``, ``invented_segments.provider.<words_provider>``,
    ``invented_segments.stage.<stage>``, ``invented_words.provider.<words_provider>``,
    ``invented_words.stage.<stage>``.
    """
    counts: Counter[str] = Counter()
    per_conversation: dict[str, list[bool]] = {}
    scripts = tuple(spoken_scripts)
    for segment in segments:
        label = classify(str(segment.get('text') or ''), spoken_scripts=scripts)
        if label == 'empty':
            continue
        invented = label in INVENTED_CLASSES
        per_conversation.setdefault(str(segment.get(conversation_key) or ''), []).append(invented)
        counts['segments'] += 1
        if not invented:
            continue
        words = _word_count(str(segment.get('text') or ''))
        provider = str(segment.get('words_provider') or 'unknown')
        stage = str(segment.get('stage') or 'unknown')
        counts['invented_segments'] += 1
        counts['invented_words'] += words
        counts[f'invented_segments.{label}'] += 1
        counts[f'invented_segments.provider.{provider}'] += 1
        counts[f'invented_segments.stage.{stage}'] += 1
        counts[f'invented_words.provider.{provider}'] += words
        counts[f'invented_words.stage.{stage}'] += words
    counts['conversations'] = len(per_conversation)
    counts['invented_only_conversations'] = sum(1 for flags in per_conversation.values() if flags and all(flags))
    for key in ('segments', 'invented_segments', 'invented_words'):
        counts.setdefault(key, 0)
    return dict(sorted(counts.items()))
