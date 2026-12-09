"""Numeric quality measurements of Pipeline Lab artifacts. Input rows stay private."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations, pairwise
from math import ceil, isfinite
from pathlib import Path
from statistics import median
from typing import Any, Iterable, Mapping
from unicodedata import normalize

import regex

from testing.pipeline_lab.quality_schema import Numbers
from testing.pipeline_lab.stack.io import parse_time
from testing.pipeline_lab.store import atomic_write_json, read_json, read_jsonl, safe_segment
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS, text_word_count

_PASSIVE = {'media', 'background'}
_GENERIC = {
    '',
    'untitled',
    'untitled conversation',
    'conversation',
    'new conversation',
    'conversation in progress',
    'processing',
    'processing conversation',
    'recording',
    'new recording',
    'audio recording',
    'notes',
    'no title',
    'unknown',
}
_WORDS = regex.compile(
    r'(?V1)[\p{L}&&[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}]]'
    r'|[\p{L}\p{M}\p{N}--[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}]]+'
)


def _tokens(text: str) -> list[str]:
    return _WORDS.findall(normalize('NFKC', text).casefold())


_SECOND_PERSON = regex.compile(r"\b(you|your|you're|you've|you'll|you'd|yourself)\b", regex.I)
_PLACEHOLDER_TITLE = regex.compile(
    r'^\s*(?:recording\s*[·-]|(?:unclear|fragmentary|unintelligible)\b|'
    r'(?:norwegian|indonesian|danish|japanese)\b.*\b(?:credits?|sign[\s-]?offs?|fragments?)\b)',
    regex.I,
)
# A title that joins two subjects ("X and Y", "X, Y", "X & Y").
_COMPOUND_TITLE = regex.compile(r'\band\b|,|&', regex.I)
# A language named anywhere in a title; scored only on cards under the fragment word ceiling.
_LANGUAGE_TITLE = regex.compile(
    r'\b(?:english|spanish|french|german|italian|portuguese|dutch|norwegian|danish|swedish|finnish|icelandic|'
    r'polish|czech|russian|ukrainian|greek|turkish|arabic|hebrew|persian|farsi|hindi|urdu|bengali|tamil|'
    r'japanese|chinese|mandarin|cantonese|korean|vietnamese|thai|indonesian|malay|tagalog|filipino|'
    r'multilingual|foreign[\s-]language)\b',
    regex.I,
)
_LANGUAGE_TITLE_MAX_WORDS = 60
_DENSE_LABEL_MIN_SEGMENTS = 300
_DENSE_LABEL_MIN_RATIO = 0.3
_NON_LATIN_LETTER = regex.compile(r'(?V1)[\p{L}--[\p{scx=Latin}\p{sc=Common}\p{sc=Inherited}]]')


def _speaker(segment: Mapping[str, Any]) -> object:
    # Prefer the diarizer label; display names can change as people are identified.
    for key in ('speaker', 'speaker_id', 'person_id', 'speaker_name'):
        if segment.get(key) not in (None, ''):
            return segment[key]
    return None


def _echo_pairs(segments: list[dict[str, Any]]) -> int:
    count = 0
    for left, right in pairwise(segments):
        a, b = left.get('start'), right.get('start')
        if not all(type(t) in (int, float) and isfinite(t) for t in (a, b)) or abs(b - a) > 2:
            continue
        speakers = (_speaker(left), _speaker(right))
        if None in speakers or speakers[0] == speakers[1]:
            continue
        x, y = (_tokens(seg.get('text') or '') for seg in (left, right))
        if min(len(x), len(y)) < 3:
            continue
        xs, ys = set(x), set(y)
        # Containment always equals or exceeds Jaccard for nonempty token sets.
        count += len(xs & ys) / min(len(xs), len(ys)) >= 0.75
    return count


def _duplicate_pairs(texts: Iterable[str], minimum: int) -> int:
    groups = [set(words) for text in texts if len(words := _tokens(text)) >= minimum]
    return sum(len(left & right) / len(left | right) >= 0.75 for left, right in combinations(groups, 2))


def item_metrics(actions: list[dict], memories: list[dict], *, language: str | None = None) -> Numbers:
    descriptions = [item.get('description') or '' for item in actions]
    english = (language or 'en').strip().casefold() == 'en'
    return {
        'action_item_duplicate_pairs': _duplicate_pairs(descriptions, 2),
        'action_item_non_latin_count': sum(bool(_NON_LATIN_LETTER.search(s)) for s in descriptions) if english else 0,
        'memory_duplicate_pairs': _duplicate_pairs((item.get('content') or '' for item in memories), 3),
        'memory_third_party_count': sum(
            'third_party' in (item.get('subject_attribution'), item.get('attribution')) for item in memories
        ),
    }


def repeat_loops(tokens: list[str], min_period: int = 1) -> int:
    """Count disjoint runs of at least three copies of a phrase, starting with the shortest period.

    ``min_period`` passes over runs whose repeating unit is shorter (backchannel repeats, single CJK characters)
    without counting them."""
    starts: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for index in range(len(tokens) - 2):
        starts[tuple(tokens[index : index + 3])].append(index)
    count = index = 0
    while index + 9 <= len(tokens):
        matches = starts[tuple(tokens[index : index + 3])]
        for candidate in range(bisect_right(matches, index + 2), len(matches)):
            period = matches[candidate] - index
            if index + 3 * period > len(tokens):
                index += 1
                break
            phrase = tokens[index : index + period]
            if (
                phrase != tokens[index + period : index + 2 * period]
                or phrase != tokens[index + 2 * period : index + 3 * period]
            ):
                continue
            if min_period > 1:
                # The run's own phrase may repeat a shorter unit ("ha ha ha" three times is a period-1 run).
                period = next(
                    d for d in range(1, period + 1) if period % d == 0 and phrase == phrase[:d] * (period // d)
                )
                phrase = phrase[:period]
            index += 3 * period
            while tokens[index : index + period] == phrase:
                index += period
            count += period >= min_period
            break
        else:
            index += 1

    return count


@dataclass(frozen=True)
class Card:
    start: datetime | None
    end: datetime | None
    shown: bool
    words: int
    owner_words: int
    generic: bool
    second_person: bool
    placeholder: bool
    echoes: int
    loops: int
    uncertain_background_promoted: bool
    passive: bool
    voice_work: bool
    memories: int
    actions: int
    loops_min3: int = 0
    short: bool = False
    compound_title: bool = False
    language_title: bool = False
    sections_exceed_segments: bool = False
    dense_labels: bool = False

    @property
    def duration(self) -> float | None:
        if self.start is None or self.end is None or self.end < self.start:
            return None
        return (self.end - self.start).total_seconds()


def card_facts(row: Mapping[str, Any], *, shown: bool, memories: int, actions: int) -> Card:
    segments = row.get('segments', row.get('transcript_segments')) or []
    texts = [str(segment.get('text') or '') for segment in segments]
    counts = [text_word_count(text) for text in texts]
    v3 = row.get('v3') or row
    kinds = {v3.get('kind'), v3.get('outline_kind')}
    structured = row.get('structured') or {}
    title = str(structured.get('title') or '')
    generic = ' '.join(_tokens(title)) in _GENERIC
    words = sum(counts)
    sections = structured.get('sections') or row.get('v3_sections') or []
    labels = {label for segment in segments if (label := _speaker(segment)) is not None}
    return Card(
        start=parse_time(row.get('started_at')),
        end=parse_time(row.get('finished_at')),
        shown=shown,
        words=words,
        owner_words=sum(count for count, segment in zip(counts, segments) if segment.get('is_user') is True),
        generic=generic,
        second_person=shown
        and any(_SECOND_PERSON.search(structured.get(k) or '') for k in ('title', 'overview', 'gist')),
        placeholder=generic or bool(_PLACEHOLDER_TITLE.search(title)),
        echoes=_echo_pairs(segments) if shown else 0,
        loops=repeat_loops(_tokens(' '.join(texts))) if shown else 0,
        uncertain_background_promoted=v3.get('kind') not in _PASSIVE and v3.get('outline_kind') in _PASSIVE,
        passive=v3.get('kind') in _PASSIVE or v3.get('home_hidden_reason') in _PASSIVE,
        voice_work='voice_work' in kinds,
        memories=memories,
        actions=actions,
        loops_min3=repeat_loops(_tokens(' '.join(texts)), 3) if shown else 0,
        short=v3.get('home_hidden_reason') in BELOW_MINIMUM_REASONS,
        compound_title=bool(_COMPOUND_TITLE.search(title)),
        language_title=words < _LANGUAGE_TITLE_MAX_WORDS and bool(_LANGUAGE_TITLE.search(title)),
        sections_exceed_segments=isinstance(sections, list) and len(sections) > len(segments),
        dense_labels=len(segments) >= _DENSE_LABEL_MIN_SEGMENTS
        and len(labels) / len(segments) >= _DENSE_LABEL_MIN_RATIO,
    )


def _overlap_seconds(cards: Iterable[Card]) -> float:
    # Every interval between endpoints contributes once for each live pair.
    changes: dict[datetime, int] = defaultdict(int)
    for card in cards:
        if card.duration and card.start is not None and card.end is not None:
            changes[card.start] += 1
            changes[card.end] -= 1
    previous = None
    active = 0
    total = 0.0
    for instant in sorted(changes):
        if previous is not None:
            total += (instant - previous).total_seconds() * (active * (active - 1) // 2)
        active += changes[instant]
        previous = instant
    return total


def summarize(cards: list[Card], *, summary: Mapping[str, Any] | None = None, hidden_in_recap: int = 0) -> Numbers:
    shown = [card for card in cards if card.shown]
    hidden = [card for card in cards if not card.shown]
    durations = [duration for card in cards if (duration := card.duration) is not None]
    words = sum(card.words for card in shown)
    hidden_memories = sum(card.memories > 0 for card in hidden)
    hidden_actions = sum(card.actions > 0 for card in hidden)
    media_shown = sum(card.passive for card in shown)
    zero_owner = [card for card in shown if card.owner_words == 0]
    ungrounded = sum(card.second_person for card in zero_owner)
    summary = summary or {}
    fields = [summary.get(key) for key in ('title', 'overview')]
    for highlight in summary.get('highlights') or []:
        fields.extend(
            (highlight.get('topic'), highlight.get('summary')) if isinstance(highlight, dict) else [highlight]
        )
    chars = sum(len(value) for value in fields if isinstance(value, str))
    return {
        'zero_owner_shown_cards': len(zero_owner),
        'ungrounded_second_person_cards': ungrounded,
        'ungrounded_second_person_rate': round(ungrounded / len(zero_owner), 4) if zero_owner else 0.0,
        'echo_duplicate_segments_shown': sum(card.echoes for card in shown),
        'language_or_placeholder_title_shown_count': sum(card.placeholder for card in shown),
        'cards_total': len(cards),
        'cards_shown_on_home': len(shown),
        'cards_hidden': len(hidden),
        'cards_under_30s': sum(seconds < 30 for seconds in durations),
        'cards_under_2m': sum(seconds < 120 for seconds in durations),
        'median_card_duration_s': median(durations) if durations else 0,
        'pairwise_overlap_minutes': round(_overlap_seconds(shown) / 60, 6),
        'placeholder_or_generic_title_shown_count': sum(card.generic for card in shown),
        'hollow_envelope_shown_count': sum((card.duration or 0) >= 600 and card.words < 50 for card in shown),
        'consecutive_repeat_loops_shown': sum(card.loops for card in shown),
        'total_words_shown': words,
        'owner_word_share': sum(card.owner_words for card in shown) / words if words else 0,
        'r20261026_02_hidden_with_memories': hidden_memories,
        'r20261026_02_hidden_with_action_items': hidden_actions,
        'r20261026_02_hidden_in_daily_summary': hidden_in_recap,
        'uncertain_background_promoted_shown': sum(card.uncertain_background_promoted for card in shown),
        'r20261026_02_media_or_bg_shown': media_shown,
        'r20261026_02_total_leaks': hidden_memories + hidden_actions + hidden_in_recap + media_shown,
        'memories_from_zero_owner_cards': sum(card.memories for card in cards if not card.owner_words),
        'action_items_from_zero_owner_cards': sum(card.actions for card in cards if not card.owner_words),
        'action_items_from_voice_work_cards': sum(card.actions for card in cards if card.voice_work),
        'memories_total': sum(card.memories for card in cards),
        'action_items_total': sum(card.actions for card in cards),
        'daily_summary_present': int(bool(chars)),
        'daily_summary_chars': chars,
        'repeat_loops_min3_shown': sum(card.loops_min3 for card in shown),
        'short_shown_cards': sum(card.short for card in shown),
        'compound_title_shown_count': sum(card.compound_title for card in shown),
        'language_named_title_shown_count': sum(card.language_title for card in shown),
        'sections_exceed_segments_shown': sum(card.sections_exceed_segments for card in shown),
        'zero_owner_dense_label_shown': sum(card.dense_labels for card in zero_owner),
    }


_TITLE = {'conversation_v3_live_title', 'conversation_v3_end_title', 'conversation_v3_preview', 'v3_title'}
_OUTLINE = {'conversation_v3_outline', 'v3_outline'}
_NOTES = {
    'conversation_v3_summary',
    'conversation_v3_summary_open',
    'v3_summary',
    'conv_structure',
    'conversation_processing',
}


def _stage(call: Mapping[str, Any]) -> str | None:
    feature, stage = call.get('feature'), call.get('stage')
    if feature in _TITLE or stage in _TITLE:
        return 'title'
    if feature in _OUTLINE or stage in _OUTLINE:
        return 'outline'
    if feature in _NOTES or stage in _NOTES or (not feature and stage == 'v3_notes'):
        return 'notes'
    return None


def _ms(call: Mapping[str, Any], field: str) -> float | None:
    value = call.get(field)
    return float(value) if type(value) in (int, float) and isfinite(value) and value >= 0 else None


def _percentile(samples: list[float], fraction: float) -> float:
    return round(sorted(samples)[ceil(len(samples) * fraction) - 1], 3) if samples else 0


def llm_metrics(calls: list[dict[str, Any]], shown_cards: list[Mapping[str, Any]]) -> Numbers:
    """Replay each card's outline, title and notes costs in dependency order.

    Repeated calls in a stage accumulate. Unrelated embeddings, memory and recap calls only
    contribute to run totals. Old cassettes without timings remain untimed.
    """
    by_card: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_id = {}
    for call in calls:
        owners = set(call.get('recording_ids') or [])
        if call.get('conversation_id'):
            owners.add(str(call['conversation_id']))
        for owner in owners:
            by_card[owner].append(call)
        if call.get('id'):
            by_id[str(call['id'])] = call
    attributed = depth = 0
    title_ttft: list[float] = []
    notes_latency: list[float] = []
    for row in shown_cards:
        linked = {
            call['id']: call
            for cid in [row.get('id'), *(row.get('recordings') or [])]
            for call in by_card.get(str(cid), [])
            if call.get('id')
        }
        linked.update({cid: by_id[cid] for cid in row.get('llm_call_ids') or [] if cid in by_id})
        attributed += len(linked)
        stages: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for call in linked.values():
            if stage := _stage(call):
                stages[stage].append(call)
        depth = max(depth, len(stages))
        # Outline provides the title when the arm has no explicit title call. Measure the first
        # response in request order. Cached calls retain the original first-byte cost.
        candidates = stages.get('title') or stages.get('outline') or []
        if candidates:
            first = min(candidates, key=lambda call: str(call.get('at') or ''))
            if (ttft := _ms(first, 'ttft_ms')) is not None:
                title_ttft.append(ttft)
        if stages.get('notes'):
            durations = [_ms(call, 'upstream_ms') for group in stages.values() for call in group]
            if all(duration is not None for duration in durations):
                notes_latency.append(sum(duration for duration in durations if duration is not None))
    return {
        'llm_calls_total': len(calls),
        'llm_spend_usd': round(sum(float(call.get('usd') or 0) for call in calls), 9),
        'llm_input_tokens': sum(int(call.get('tokens_in') or 0) for call in calls),
        'llm_output_tokens': sum(int(call.get('tokens_out') or 0) for call in calls),
        'llm_calls_per_shown_card': attributed / len(shown_cards) if shown_cards else 0,
        'p50_title_ttft_ms': _percentile(title_ttft, 0.5),
        'p95_title_ttft_ms': _percentile(title_ttft, 0.95),
        'p50_notes_latency_ms': _percentile(notes_latency, 0.5),
        'p95_notes_latency_ms': _percentile(notes_latency, 0.95),
        'total_llm_wall_ms': round(sum(_ms(call, 'upstream_ms') or 0 for call in calls), 3),
        'max_serial_stages_per_card': depth,
        'llm_timed_calls': sum(_ms(call, 'upstream_ms') is not None for call in calls),
        'title_ttft_samples': len(title_ttft),
        'notes_latency_samples': len(notes_latency),
    }


def firestore_metrics(ops: Mapping[str, Any]) -> Numbers:
    return {key: int(ops[key]) for key in ('reads', 'writes', 'noop_writes') if key in ops}


def day_cards(run_dir: Path) -> list[dict[str, Any]]:
    return [
        row
        for path in sorted((run_dir / 'conversations').glob('*.json'))
        if (row := read_json(path)) and not (row.get('v3') or {}).get('deleted')
    ]


def contract_card(row: Mapping[str, Any]) -> Card:
    return card_facts(
        row,
        shown=bool(row.get('shown_on_home', (row.get('v3') or {}).get('visible', not row.get('discarded')))),
        memories=len(row.get('memories') or []),
        actions=len(row.get('action_items') or []),
    )


def _corpus_language(corpus_dir: Path) -> str | None:
    corpus = read_json(corpus_dir / 'day.json') or {}
    meta = read_json(corpus_dir / 'start_state' / 'meta.json') or {}
    return corpus.get('user_language') or corpus.get('language') or (meta.get('profile') or {}).get('language')


def day_memory_metrics(day: Mapping[str, Any]) -> Numbers:
    """The day's newly written memories from ``day.json``'s memory delta. Memories link to recording ids, so the
    per-card join (``memories_total``) can miss them; this counts every memory the replay added."""
    delta = day.get('memory_delta') if isinstance(day.get('memory_delta'), Mapping) else {}
    added = [item for item in delta.get('added') or [] if isinstance(item, Mapping)]
    scored = item_metrics([], added)
    return {
        'memories_added': len(added),
        'day_memory_duplicate_pairs': scored['memory_duplicate_pairs'],
        'day_memory_third_party_count': scored['memory_third_party_count'],
    }


def day_metrics(run_dir: Path) -> Numbers:
    rows = day_cards(run_dir)
    cards = [contract_card(row) for row in rows]
    day = read_json(run_dir / 'day.json') or {}
    audit = read_json(run_dir / 'quality_inputs.json') or {}
    language = audit.get('language') or day.get('user_language') or day.get('language')
    if not language and run_dir.parent.name == 'runs':
        # Runs written before quality_inputs.json can still have their original corpus profile.
        record = read_json(run_dir / 'run.json') or {}
        if day_id := record.get('day_id'):
            language = _corpus_language(run_dir.parents[1] / 'corpus' / safe_segment(day_id))
    calls_path = run_dir / 'llm_calls.jsonl'
    costs = llm_metrics(read_jsonl(calls_path), [row for row, card in zip(rows, cards) if card.shown])
    if not calls_path.is_file():
        stored = read_json(run_dir / 'quality.json') or {}
        costs.update(
            {
                key: value
                for key in costs
                if (value := stored.get(key)) is not None and type(value) in (int, float) and isfinite(value)
            }
        )
        costs['llm_spend_usd'] = 0
    return {
        **summarize(cards, summary=day.get('daily_summary'), hidden_in_recap=int(audit.get('hidden_in_recap') or 0)),
        **item_metrics(
            [item for row in rows for item in row.get('action_items') or []],
            [item for row in rows for item in row.get('memories') or []],
            language=language,
        ),
        **day_memory_metrics(day),
        'daily_summary_inputs_observed': int(audit.get('summary_inputs_observed') or 0),
        **costs,
        **firestore_metrics(read_json(run_dir / 'firestore_ops.json') or {}),
    }


def write_day_quality(run_dir: Path, corpus_dir: Path) -> Numbers:
    # Freeze the scoring language with the run so a standalone directory scores identically.
    day = read_json(run_dir / 'day.json') or {}
    language = day.get('user_language') or day.get('language') or _corpus_language(corpus_dir)
    path = run_dir / 'quality_inputs.json'
    atomic_write_json(path, {**(read_json(path) or {}), 'language': language or 'en'})
    values = day_metrics(run_dir)
    atomic_write_json(run_dir / 'quality.json', values)
    return values
