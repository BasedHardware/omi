"""Non-owner repeat collapse for the v3 card projection (``CONVERSATIONS_V3_QUALITY_GUARDS``, default on).

Three or more consecutive repeats of one sentence or clause of at least three words, in any script (ASCII and
non-ASCII alike), collapse to one occurrence. It applies inside a segment and across a run of consecutive
segments. Owner speech is never dropped or rewritten. Pure: no IO. Only the card's projected transcript is
filtered; recording segments and audio never change.

Unspaced script (Han, kana, Hangul, Thai) with no clause punctuation between copies is one clause, so a loop there
is a phrase of at least ``LOOP_MIN_CHARS`` characters said ``REPEAT_MIN_RUN`` or more times in a row: it collapses
to one copy. A positively non-owner, not manually labelled segment that is mostly such script (``ISLAND_MIN_SHARE``) at under
``ISLAND_MAX_RATE`` script characters a second, in a card whose other speech is Latin script
(``ISLAND_LATIN_SHARE``), is left out: the legacy sync provider writes it over stretches of non-speech. Real
Mandarin measures 3.0 characters a second at its 10th percentile. A card in an unspaced-script language or a
segment whose speaker identity is still unresolved (``unknown``, ``ambiguous``, or ``no_match`` without an owner
voiceprint comparison) keeps it.

A clause of one or two words said ``SHORT_REPEAT_MIN_RUN`` or more times in a row by speakers positively proved not
the owner (``Takk.`` forty times over eleven minutes of quiet audio) is a recognizer loop too, not a conversation: it
keeps one copy, inside a segment and across consecutive segments that say nothing else
(``CONVERSATIONS_V3_JUNK_LOOP_GUARDS``, default on). A segment whose identity is unresolved keeps every copy (it may be
the owner's real speech); Home's fragment floor counts such a loop once instead (``visibility._fragment_words``).
Fewer copies are real backchannel and stay.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import regex

from config.conversations_v3 import junk_loop_guards_enabled
from utils.conversations.admission import NON_OWNER_STATUSES
from utils.conversations.v3.word_floor import has_unspaced_script, text_word_count

REPEAT_MIN_RUN = 3
REPEAT_MIN_WORDS = 3
# A run of a clause shorter than REPEAT_MIN_WORDS collapses only at this length: "yeah. yeah. yeah." is backchannel.
SHORT_REPEAT_MIN_RUN = 8
LOOP_MIN_CHARS = 3
ISLAND_MIN_SHARE = 0.8
ISLAND_MAX_RATE = 1.5
ISLAND_LATIN_SHARE = 0.9
# Languages written in an unspaced script (word_floor): their cards keep sparse script segments.
UNSPACED_LANGUAGES = frozenset({'zh', 'ja', 'ko', 'th', 'yue', 'cmn', 'wuu'})
MANUAL_LABEL_SOURCES = frozenset({'manual', 'carried'})
# ``hallucination_loop``: some clause is said this often, and repeated clauses hold this share of the words. A run of
# one unspaced-script character (フフフフ), noise on a spaced-language card, lowers the share.
HALLUCINATION_MIN_COPIES = 3
HALLUCINATION_SHARE = 0.6
HALLUCINATION_NOISE_SHARE = 0.4
# ``transit_announcements``: this many different announcement phrases, in sentences holding this share of the words.
TRANSIT_MIN_CUES = 3
TRANSIT_SHARE = 0.5

_CLAUSES = re.compile(r'[^.!?。！？,，;；]+[.!?。！？,，;；]*')
_CLAUSE_MARK = re.compile(r'[.!?。！？,，;；]')  # the clause rule's own marks (an enumeration 、 is not one)
_LOOP = regex.compile(r'(\S.{1,100}?\S)(?:\s*\1){2,}')
_SCRIPT = regex.compile(r'(?V1)[\p{L}&&[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}]]')
_LATIN = regex.compile(r'\p{scx=Latin}')
_LETTER = regex.compile(r'\p{L}')
_ASCII_LETTER = re.compile(r'[A-Za-z]')
_SCRIPT_NOISE = regex.compile(r'([\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}])\1{3,}')
_SENTENCES = re.compile(r'[^.!?\n]+')
_TRANSIT_CUES = tuple(
    re.compile(cue)
    for cue in (
        r'\bstand clear of the closing doors?\b',
        r'\bthis is an? .{0,60}\b(?:bound|local|express)\b.{0,20}\btrain\b',
        r'\b(?:the )?next (?:stop|station) (?:is|will be)\b',
        r'\b(?:stand|step|stay) (?:back|away|behind)\b.{0,30}\bplatform\b',
        r'\btransfers? (?:is|are) available\b',
        r'\b(?:let|allow) (?:the )?(?:passengers|customers|riders)\b.{0,20}\b(?:exit|off)\b',
        r'\b(?:keep|take) (?:all )?(?:of )?your (?:personal )?belongings\b',
        r'\bif you see something\b',
        r'\btrains? (?:is|are|will) not (?:be )?stop(?:ping)?\b',
        r'\b(?:airline|airport) terminals\b',
    )
)
# Every cue above requires one of these lowercase substrings in the normalized sentence. Most sentences in a
# long transcript hold none, so check the cheap substring before running the ten regular expressions.
_TRANSIT_CUE_HINTS = (
    'stand clear of the closing door',
    'train',
    'next stop',
    'next station',
    'platform',
    'transfer',
    'passenger',
    'customer',
    'rider',
    'belongings',
    'if you see something',
    'stop',
    'terminal',
)


def script_split(text: str) -> tuple[int, str]:
    """``(unspaced-script letters, the text without them)``."""
    return len(_SCRIPT.findall(text)), _SCRIPT.sub(' ', text)


def segment_field(segment: Any, name: str, default: Any = None) -> Any:
    return segment.get(name, default) if isinstance(segment, Mapping) else getattr(segment, name, default)


def normalize(text: str) -> str:
    folded = unicodedata.normalize('NFKC', text).casefold()
    return ' '.join(re.sub(r'[.!?。！？,，;；"“”\'‘’]+', ' ', folded).split())


def default_is_owner(segment: Any) -> bool:
    """Confident owner speech: ``is_user`` or a positive ``user`` identity decision."""
    status = segment_field(segment, 'speaker_identity_status')
    return segment_field(segment, 'is_user') is True or str(getattr(status, 'value', status)) == 'user'


def _primitive(phrase: str) -> bool:
    """Not itself a repeat of a shorter unit ("哈哈哈" is three copies of one character, not a phrase)."""
    return all(phrase != phrase[:size] * (len(phrase) // size) for size in range(1, len(phrase) // 2 + 1))


def collapse_script_loop(text: str) -> tuple[str, int]:
    """``(text, removed)``: a phrase of unspaced script (LOOP_MIN_CHARS+ characters, at least one of them script,
    no clause punctuation) repeated REPEAT_MIN_RUN+ times in a row with nothing but spaces between copies keeps one
    copy. Punctuated copies are the clause rule's; spaced-script text is left."""
    if not text or not has_unspaced_script(text):
        return text, 0
    removed = 0

    def once(match: Any) -> str:
        nonlocal removed
        phrase = match.group(1)
        if (
            len(''.join(phrase.split())) < LOOP_MIN_CHARS
            or not _SCRIPT.search(phrase)
            or _CLAUSE_MARK.search(phrase)
            or not _primitive(phrase)
        ):
            return match.group(0)
        removed += len(regex.findall(regex.escape(phrase), match.group(0))) - 1
        return phrase

    collapsed = _LOOP.sub(once, text)
    return (collapsed, removed) if removed else (text, 0)


def _min_run(key: str, short: bool) -> float:
    """Copies in a row that prove a loop of the normalized clause ``key``; infinity when none can. A clause under
    REPEAT_MIN_WORDS words is a loop only when ``short`` allows it, and never in unspaced script (はい, 对: real
    backchannel in Japanese and Chinese)."""
    if text_word_count(key) >= REPEAT_MIN_WORDS:
        return REPEAT_MIN_RUN
    if short and junk_loop_guards_enabled() and not has_unspaced_script(key):
        return SHORT_REPEAT_MIN_RUN
    return float('inf')


def short_loop_unit(text: str) -> tuple[str, int] | None:
    """``(clause key, copies)`` when ``text`` is nothing but copies of one clause of under REPEAT_MIN_WORDS words."""
    keys = [normalize(clause) for clause in _CLAUSES.findall(text or '') if clause.strip()]
    if not keys or not keys[0] or any(key != keys[0] for key in keys) or text_word_count(keys[0]) >= REPEAT_MIN_WORDS:
        return None
    return keys[0], len(keys)


def collapse_text(text: str, *, short: bool = False) -> tuple[str, int]:
    """``(text, removed)``: runs of REPEAT_MIN_RUN+ identical clauses (>= REPEAT_MIN_WORDS words) kept once, and
    an unpunctuated script loop (``collapse_script_loop``) kept once. With ``short``, a run of SHORT_REPEAT_MIN_RUN+
    copies of a shorter clause is kept once too."""
    looped, loops = collapse_script_loop(text)
    clauses = [clause for clause in _CLAUSES.findall(looped or '') if clause.strip()]
    if len(clauses) < REPEAT_MIN_RUN:
        return looped, loops
    out: list[str] = []
    removed = 0
    index = 0
    while index < len(clauses):
        key = normalize(clauses[index])
        end = index + 1
        while end < len(clauses) and normalize(clauses[end]) == key:
            end += 1
        run = end - index
        if key and run >= _min_run(key, short):
            out.append(clauses[index])
            removed += run - 1
        else:
            out.extend(clauses[index:end])
        index = end
    if not removed:
        return looped, loops
    return ' '.join(clause.strip() for clause in out), removed + loops


def _letters(text: str) -> tuple[int, int, int]:
    """``(letters, unspaced-script letters, Latin letters)``."""
    if text.isascii():
        letters = len(_ASCII_LETTER.findall(text))
        return letters, 0, letters
    return len(_LETTER.findall(text)), len(_SCRIPT.findall(text)), len(_LATIN.findall(text))


def positively_not_owner(segment: Any, is_owner: Callable[[Any], bool], owner_compared: bool) -> bool:
    """True only when speaker resolution positively proved this segment is not the wearer (#27687)."""
    if is_owner(segment) or segment_field(segment, 'speaker_label_source') in MANUAL_LABEL_SOURCES:
        return False
    status = segment_field(segment, 'speaker_identity_status')
    label = str(getattr(status, 'value', status))
    return label in NON_OWNER_STATUSES or (owner_compared and label == 'no_match')


def unowned(segments: Sequence[Any]) -> bool:
    """No segment is the wearer's, hand labelled or matched to a known person. Speaker resolution may have abstained,
    so this alone never makes speech junk."""
    return not any(
        default_is_owner(segment)
        or segment_field(segment, 'speaker_label_source') in MANUAL_LABEL_SOURCES
        or segment_field(segment, 'person_id')
        for segment in segments
    )


def _one_voice(segments: Sequence[Any]) -> bool:
    """The final diarization pass (``final:`` scope) gave every segment the same speaker. A missing number, a default
    ``SPEAKER_00`` or a provider without diarization proves nothing about how many people spoke."""
    # Batch gaps inherit the final scope and parse as speaker zero despite having no diarization match.
    if any(
        segment_field(s, 'speaker_match_source') == 'batch_abstention'
        or str(segment_field(s, 'speaker') or '').startswith('BATCH_UNASSIGNED_')
        for s in segments
    ):
        return False
    voices = {(segment_field(s, 'speaker_id_scope'), segment_field(s, 'speaker_id')) for s in segments}
    scope, speaker = next(iter(voices), (None, None))
    return len(voices) == 1 and str(scope or '').startswith('final:') and isinstance(speaker, int) and speaker >= 0


def hallucination_loop(segments: Sequence[Any], language: Any) -> bool:
    """One diarized ``unowned`` voice on a spaced-language card that mostly says the same clauses again, in any order: what a
    recognizer writes over near-silence. ``collapse_segments`` keeps such text, because its copies are not in a row
    or its speaker is unresolved. A card in an unspaced script, ``multi`` or without a language never qualifies."""
    base = str(language or '').lower().replace('_', '-').split('-')[0]
    if base in {'', 'multi', *UNSPACED_LANGUAGES} or not unowned(segments) or not _one_voice(segments):
        return False
    text = ' '.join(str(segment_field(segment, 'text', '') or '') for segment in segments)
    clauses = [(key, text_word_count(key)) for clause in _CLAUSES.findall(text) if (key := normalize(clause))]
    copies = Counter(key for key, words in clauses if words >= REPEAT_MIN_WORDS)
    if max(copies.values(), default=0) < HALLUCINATION_MIN_COPIES:
        return False
    repeated = sum(words for key, words in clauses if copies[key] > 1)
    share = HALLUCINATION_NOISE_SHARE if _SCRIPT_NOISE.search(text) else HALLUCINATION_SHARE
    return repeated >= share * sum(words for _, words in clauses)


def transit_announcements(segments: Sequence[Any]) -> bool:
    """``unowned`` speech that is mostly train and station announcements. Riders talking over a few announcements
    hold most of the words, so their card stays."""
    if not segments or not unowned(segments):
        return False
    cues: set[int] = set()
    announced = total = 0
    for segment in segments:
        for sentence in _SENTENCES.findall(str(segment_field(segment, 'text', '') or '')):
            words = text_word_count(sentence)
            total += words
            key = normalize(sentence)
            if any(hint in key for hint in _TRANSIT_CUE_HINTS):
                if found := {index for index, cue in enumerate(_TRANSIT_CUES) if cue.search(key)}:
                    cues |= found
                    announced += words
    return len(cues) >= TRANSIT_MIN_CUES and announced >= TRANSIT_SHARE * total


def _script_islands(
    segments: Sequence[Any], is_owner: Callable[[Any], bool], language: Any, owner_compared: bool = False
) -> set[int]:
    """Positions of the sparse script segments ``collapse_segments`` leaves out of a Latin-script card."""
    base = str(language or '').lower().replace('_', '-').split('-')[0]
    if not base or base == 'multi' or base in UNSPACED_LANGUAGES:
        return set()  # an unlabelled or code-switched card may be real CJK speech: never drop it from the transcript
    texts = [str(segment_field(segment, 'text', '') or '') for segment in segments]
    if not any(map(has_unspaced_script, texts)):  # an island holds script letters; skip counting a card without
        return set()
    counts = [_letters(text) for text in texts]
    letters, latin = sum(c[0] for c in counts), sum(c[2] for c in counts)
    islands = set()
    for position, (segment, (mine, script, own_latin)) in enumerate(zip(segments, counts)):
        if not script or script < ISLAND_MIN_SHARE * mine or not isinstance(segment, Mapping):
            continue
        if not positively_not_owner(segment, is_owner, owner_compared):
            continue
        start, end = segment_field(segment, 'start'), segment_field(segment, 'end')
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or end <= start:
            continue
        others = letters - mine
        if script / (end - start) < ISLAND_MAX_RATE and others and latin - own_latin >= ISLAND_LATIN_SHARE * others:
            islands.add(position)
    return islands


def collapse_short_runs(segments: list[Any], loops: Callable[[Any], bool]) -> tuple[list[Any], int]:
    """``(segments, removed)``: a run of consecutive segments that ``loops`` admits and that say nothing but one
    short clause (``short_loop_unit``) with SHORT_REPEAT_MIN_RUN+ copies in all keeps its first segment, holding one
    copy. A clause in unspaced script never collapses here."""
    kept: list[Any] = []
    removed = 0
    index = 0
    while index < len(segments):
        segment = segments[index]
        unit = None
        if isinstance(segment, Mapping) and loops(segment):
            unit = short_loop_unit(str(segment_field(segment, 'text', '') or ''))
            if unit and has_unspaced_script(unit[0]):
                unit = None  # はい / 对 backchannels are real speech in Japanese and Chinese; never collapsed here
        end, copies = index + 1, unit[1] if unit else 0
        while unit and end < len(segments):
            other = segments[end]
            if not isinstance(other, Mapping) or not loops(other):
                break
            more = short_loop_unit(str(segment_field(other, 'text', '') or ''))
            if more is None or more[0] != unit[0]:
                break
            copies += more[1]
            end += 1
        if unit and copies >= SHORT_REPEAT_MIN_RUN:
            first = next(c for c in _CLAUSES.findall(str(segment.get('text') or '')) if c.strip())
            kept.append({**segment, 'text': first.strip()})
            removed += copies - 1
        else:
            kept.extend(segments[index:end])
        index = end
    return kept, removed


def collapse_segments(
    segments: Sequence[Any],
    *,
    is_owner: Callable[[Any], bool] = default_is_owner,
    language: Any = None,
    owner_compared: bool = False,
) -> tuple[list[Any], int]:
    """``(segments, removed)``: sparse script islands of a Latin-script card are left out (``_script_islands``;
    ``language`` is the card's, ``owner_compared`` is True when a resolved receipt compared the owner voiceprint),
    intra-segment loops collapse, then runs of 3+ consecutive non-owner segments with the same text keep their first.
    Owner segments pass untouched (and end a run). One- and two-word loops collapse only in segments positively not
    the owner (``positively_not_owner``)."""

    def proven(segment: Any) -> bool:
        return positively_not_owner(segment, is_owner, owner_compared)

    islands = _script_islands(segments, is_owner, language, owner_compared=owner_compared)
    remaining = [segment for position, segment in enumerate(segments) if position not in islands]
    remaining, removed = collapse_short_runs(remaining, proven) if junk_loop_guards_enabled() else (remaining, 0)
    kept: list[Any] = []
    removed += len(islands)
    run_key, run_len = None, 0
    for segment in remaining:
        if is_owner(segment):
            kept.append(segment)
            run_key, run_len = None, 0
            continue
        text = str(segment_field(segment, 'text', '') or '')
        collapsed, inner = collapse_text(text, short=proven(segment)) if isinstance(segment, Mapping) else (text, 0)
        if inner:
            # Only a mapping row (the planner's projection) is rewritten; other rows keep their text uncounted.
            removed += inner
            segment = {**segment, 'text': collapsed}
        key = normalize(collapsed)
        if key and key == run_key and text_word_count(key) >= REPEAT_MIN_WORDS:
            run_len += 1
            if run_len == REPEAT_MIN_RUN:
                # A third copy proves a loop: the run collapses to its first segment.
                kept.pop()
                removed += 2
                continue
            if run_len > REPEAT_MIN_RUN:
                removed += 1
                continue
        else:
            run_key, run_len = key, 1
        kept.append(segment)
    return kept, removed
