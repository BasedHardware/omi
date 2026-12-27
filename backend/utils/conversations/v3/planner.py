"""Boundary and late-speech policy for derived conversations."""

from config import batch_pipeline_ambient as ambient
from config.conversations_v3 import (
    SPEECH_LANDED_FIELD,
    absorb_late_speech_enabled,
    home_lists_short,
    outline_tail_bleed_guard_enabled,
    quality_guards_enabled,
    stale_overview_reset_enabled,
    surgical_cohesion_enabled,
    transcript_size_cap_enabled,
    uncertain_background_min_words,
)
from database.go_conversation_purge import stored_cloud_sync
from utils.conversations.v3.finish_stamp import FINALIZATION_JOB_PATH
from utils.conversations.v3.live import FINISH_RECORDING_FIELD, FINISH_STAMP_FIELD, FINISH_WINDOW_FIELD
from utils.conversations.v3 import (
    late_sync,
    metrics,
    policy,
    receipt_copy,
    sync_repeats,
    visibility,
)
import utils.conversations.v3.quality_guards as quality_guards
import utils.conversations.v3.section_clip as section_clip
from utils.conversations.v3.late_absorb import ABSORB_REACH, absorb_unowned
from utils.conversations.v3.outline import SILENCE, playback_origin, sitdown as is_sitdown, utc
from utils.conversations.admission import user_curated, home_hide_reason
from utils.conversations.pre_pairing_quarantine import OPENED_FIELD, settle_quarantine
from utils.conversations.v3.word_floor import text_word_count

import json
import logging

from collections.abc import Iterator, Mapping
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5
from difflib import SequenceMatcher
from itertools import groupby
from typing import Any
from utils.conversations.final_pass_split import expand_split, split_segment_id, unsplit_lines
from utils.conversations import speaker_grouping_storage as grouping_storage

CAP = timedelta(hours=2)
# The estimate below over-counts stored speech several times. Twice main's original 900 KiB keeps ordinary long
# conversations whole; every row is still sized with the commit codec before it is written, and a stretch with a
# row that would not store is planned with MAIN_TRANSCRIPT_BUDGET instead (v3/size_check).
MAIN_TRANSCRIPT_BUDGET = 900 * 1024
TRANSCRIPT_BUDGET = 2 * MAIN_TRANSCRIPT_BUDGET
# A row also cuts before its speaker evidence, counted exactly as the storage's timing fallback serializes it,
# passes this share of each of the fallback's hard caps, so a longer row never drops provenance a smaller one keeps.
EVIDENCE_SHARE = 0.95
# Persisted: a card whose published lines once exceeded MAIN_TRANSCRIPT_BUDGET under the size cap (one only the larger
# budget creates). Kept across live rewrites; a re-outline never cuts through such a card while it is open.
SIZE_EXTENDED_FIELD = 'v3_size_extended'
# Transient (``_v3_``): the stretch a window (and the row built from it) was planned in.
STRETCH_FIELD = '_v3_stretch'
# Transient: that stretch's outline entries as the outline wrote them, each anchored on its first line.
TOPICS_FIELD = '_v3_topics'
logger = logging.getLogger(__name__)


def _transcript_bytes(line):
    # The write codec compresses JSON and may hex-encode and base64-encrypt
    # it (8/3 expansion). Budget without assuming any compression savings.
    segment = {**line['segment'], 'start': 0.0, 'end': 0.0}
    return 3 * (len(json.dumps(segment)) + 64)


def line_key(line):
    """A line's identity across planning passes: a boundary is named by the first line after it."""
    return line['conversation_id'], line['segment'].get('id'), line['start']


def stretch_key(group):
    return group.get(STRETCH_FIELD) or line_key(group['lines'][0])


def _evidence_cost(line):
    """(segment id, unit scope, timing store, compact record bytes, envelope bytes) the timing fallback stores for
    a line: the compact ``_timing_record`` the decoded total counts, and the unit envelope it serializes for the
    line's unit when the line is that unit's first member; None when the line has no timing-eligible evidence."""
    segment = line['segment']
    sid = segment.get('id')
    if not isinstance(sid, str):
        return None
    compact = grouping_storage._timing_record(  # pyright: ignore[reportPrivateUsage]
        {'id': sid, 'values': {'provider_speaker': segment.get('provider_speaker')}}
    )
    if compact is None:
        return None
    provider = compact['values']['provider_speaker']
    member = {sid: {'id': provider['id'], 'provider': provider['provider']}}
    envelope = {
        'id': sid,
        'timing_unit': {'scope': provider['scope'], 'timing_store': provider['timing_store'], 'segments': member},
    }
    return (
        sid,
        provider['scope'],
        provider['timing_store'],
        len(json.dumps(compact).encode()),
        len(json.dumps(envelope).encode()),
        # A later member adds its ``"sid": {...}`` entry and the ``, `` separator to the envelope.
        len(json.dumps(member).encode()),
    )


def _encrypted(size):
    return 4 * -(-(size + 28) // 3)  # utils.encryption: base64 of the 12-byte nonce, ciphertext and 16-byte tag


class _Evidence:
    """A window's speaker evidence as ``_protect_timing_markers`` stores it, against ``EVIDENCE_SHARE`` of each of
    its hard caps. Counts only grow as lines are appended, so cuts stay append-only.

    Per unit: the serialized envelope (``MAX_BYTES``, encrypted ``MAX_ENCODED_BYTES``). In total: the compact
    records (``MAX_TIMING_TOTAL_BYTES``), the envelopes (``MAX_TIMING_TOTAL_BYTES``) and their encryption
    (``MAX_TIMING_TOTAL_ENCODED_BYTES``), and the unit count (``MAX_TIMING_UNITS``). A unit stamped with two timing
    stores is dropped by the storage, and labels bind by segment id, so either also ends the window.
    """

    def __init__(self, share=None):
        storage = grouping_storage
        share = EVIDENCE_SHARE if share is None else share
        self.unit_cap, self.unit_encoded_cap = share * storage.MAX_BYTES, share * storage.MAX_ENCODED_BYTES
        self.total_cap = share * storage.MAX_TIMING_TOTAL_BYTES
        self.encoded_cap = share * storage.MAX_TIMING_TOTAL_ENCODED_BYTES
        self.units_cap = share * storage.MAX_TIMING_UNITS
        self.compact = self.payload = self.encoded = 0
        self.units = {}  # scope -> (timing store, envelope bytes)
        self.ids = set()

    def _grown(self, cost):
        # A first member serializes the whole envelope; each later one adds ``, "sid": {...}`` (its entry plus 2).
        _, scope, _, _, envelope, member = cost
        previous = self.units.get(scope)
        return previous, (envelope if previous is None else previous[1] + member)

    def admits(self, cost):
        if cost is None:
            return True
        sid, _, store, compact, _, _ = cost
        previous, unit = self._grown(cost)
        before = 0 if previous is None else previous[1]
        return (
            sid not in self.ids
            and (previous is None or previous[0] == store)
            and unit <= self.unit_cap
            and _encrypted(unit) <= self.unit_encoded_cap
            and self.compact + compact <= self.total_cap
            and self.payload - before + unit <= self.total_cap
            and self.encoded - (0 if previous is None else _encrypted(before)) + _encrypted(unit) <= self.encoded_cap
            and len(self.units) + (previous is None) <= self.units_cap
        )

    def add(self, cost):
        if cost is None:
            return
        sid, scope, store, compact, _, _ = cost
        previous, unit = self._grown(cost)
        before = 0 if previous is None else previous[1]
        self.ids.add(sid)
        self.compact += compact
        self.payload += unit - before
        self.encoded += _encrypted(unit) - (0 if previous is None else _encrypted(before))
        self.units[scope] = (store, unit)

    def admits_all(self, costs):
        for cost in costs:
            if not self.admits(cost):
                return False
            self.add(cost)
        return True


def _as_heard(segment):
    """The line with the words it was heard with. A loaded card shows its corrected lines corrected."""
    heard = segment.get('original_text')
    return segment if heard is None else {**segment, 'text': heard}


def _place(segment):
    """Id and span. Moving a card's start leaves rounding noise in the times of its stored lines."""
    times = (segment.get('start'), segment.get('end'))
    return (segment.get('id'), *(None if at is None else round(at, 6) for at in times))


def present_in(old_segments, *, recordings=None):
    """The append dedupe of a retained row: whether a segment (timed from the row's start) is already in it."""
    corrected = [s for s in old_segments if s.get('original_text') not in (None, s.get('text'))]
    # The same speech recognised again can say what was heard before or what the owner corrected it to.
    as_corrected = [*corrected, *unsplit_lines(old_segments)] if corrected else []
    old_segments = [_as_heard(s) for s in old_segments]
    keys = {_place(s) for s in old_segments}
    # A line the batch final pass split is still present: by its id and span, or by its pieces' joined text.
    whole_lines = unsplit_lines(old_segments)
    keys.update(_place(line) for line in whole_lines)
    comparable = old_segments + whole_lines + as_corrected
    # A device-sync line never changes once transcribed, but sync_repeats may show it whole or trimmed (its
    # stored id with other text and span), and the kill switch can flip between the two. A finished copy keeps
    # the variant it stored (sync_repeats.stored_segments may only shrink it); appending another shows it twice.
    sync_ids = {
        s.get('id')
        for rec in (recordings or {}).values()
        for s in rec.get('transcript_segments') or ()
        if isinstance(s, dict) and s.get('id') and sync_repeats.is_sync(s, rec)
    }
    stored_sync_ids = {
        s.get('id') for s in old_segments if s.get('id') and (sync_repeats.is_sync(s) or s.get('id') in sync_ids)
    }

    def already_present(segment, *, compare_text=True, fuzzy=True):
        segment = _as_heard(segment)
        if _place(segment) in keys:
            return True
        if segment.get('id') in stored_sync_ids and (sync_repeats.is_sync(segment) or segment.get('id') in sync_ids):
            return True
        if not compare_text:
            return False
        text = ' '.join(segment.get('text', '').casefold().split())
        # Same words are a duplicate only when they overlap the stored line in time; a speaker
        # repeating a sentence a few seconds later is new speech.
        return any(
            segment['start'] <= old.get('end', old['start']) + 2
            and segment.get('end', segment['start']) >= old['start'] - 2
            and (
                text == ' '.join(old.get('text', '').casefold().split())
                or (
                    fuzzy
                    and len(text.split()) >= 6
                    and SequenceMatcher(None, text, ' '.join(old.get('text', '').casefold().split())).ratio() >= 0.92
                )
            )
            for old in comparable
        )

    return already_present


def _revise_recovered_lines(stored, incoming):
    """Native IDs identify a turn by chunk and index, independent of its timing."""
    by_id = {s['id']: s for s in stored if s.get('id')}
    replaced = set()
    for new in incoming:
        sid = new.get('id')
        if sid not in by_id or not new.get('text'):
            continue
        chain = expand_split(sid, by_id)
        first, last = chain[0], chain[-1]
        if len(chain) > 1:
            # Replaying the whole line must leave the speaker boundaries alone.
            if _place(new) == _place(dict(first, end=last['end'])):
                continue
            if any(p.get('original_text') is not None for p in chain):
                # Preserve corrected pieces. Append only an identifiable continuation.
                if new['end'] > last['end']:
                    words = new['text'].split()
                    heard = ' '.join(_as_heard(p)['text'] for p in chain).split()
                    if len(words) > len(heard) and all(
                        a.casefold().rstrip('.,!?') == b.casefold().rstrip('.,!?') for a, b in zip(heard, words)
                    ):
                        stored.append(
                            dict(
                                new,
                                id=split_segment_id(sid, len(chain)),
                                start=last['end'],
                                text=' '.join(words[len(heard) :]),
                            )
                        )
                continue
            replaced.update(p['id'] for p in chain[1:])
        first.update(start=new['start'], end=new['end'])
        if first.get('original_text') is None:
            first['text'] = new['text']
    if replaced:
        stored[:] = [s for s in stored if s.get('id') not in replaced]
    return by_id.keys()


def append_dedupe(old_segments, lines, recordings):
    """``present_in`` for a segment and its line: what a rebuild of the retained row appends."""
    already_present = present_in(old_segments, recordings=recordings)
    # A corroborated receipt line was already trimmed to its own words; an uncorroborated one is appended
    # unless it exactly repeats a stored line, so its possible BLE-gap words are never lost to a near match.
    paired = receipt_copy.paired_sources(recordings.values()) if sync_repeats.enabled() else {}
    matched = receipt_copy.matched_ids(lines, recordings) if paired else set()

    def on_row(segment, line):
        return already_present(
            segment,
            compare_text=not (segment.get('id') and line['conversation_id'] in matched),
            fuzzy=line['conversation_id'] not in paired,
        )

    return on_row


def word_count(lines):
    """Words the lines show: a sync repeat ``sync_repeats`` hid is not shown, so it does not count."""
    return sum(text_word_count(line.get('text') or '') for line in lines if not line.get(sync_repeats.HIDDEN))


def _capped(lines, sections=(), ownership=None, *, size_cap=False, budget=None, size_cuts=None, evidence_cuts=None):
    """Cut a stretch over two hours after the longest prefix that ends within two hours of its start; repeat.

    Every part but the last locks. A cut that moved with later speech (the old middle cut) or with the
    outline (a topic boundary the first paid outline adds) froze a different prefix on each pass and
    stranded the lines between cuts as one-line cards. Line starts are append-only for live speech, so
    this cut stays put. ``sections`` is accepted for callers and ignored on purpose.

    ``ownership`` (an ``Ownership``) decides who owns each line, the same way
    ``preserve_finished_windows`` does. A part whose first line a locked row owns keeps that row's
    cut: it ends at the first line another row (open or locked) or no row owns, so rows locked by
    earlier code (main cut at the middle) or an earlier pass keep their cut when a turn straddles it
    or a held turn is revised, and the cap counts from there. A locked row that owns none of the
    stretch's lines never cuts it.

    With ``size_cap`` a part also ends before its estimate passes ``budget`` (default ``TRANSCRIPT_BUDGET``) or its
    speaker evidence passes ``_Evidence``; both sums only grow as lines are appended. ``size_cuts`` and
    ``evidence_cuts`` (sets) collect the ``line_key`` of the first line after each such cut.
    """
    parts, offset = [], 0
    budget = TRANSCRIPT_BUDGET if budget is None else budget
    sizes = list(map(_transcript_bytes, lines)) if size_cap else []
    costs = list(map(_evidence_cost, lines)) if size_cap else []
    remaining = sum(sizes)
    while (
        remaining > budget
        or max(line['end'] for line in lines[offset:]) - lines[offset]['start'] > CAP
        or (size_cap and not _Evidence().admits_all(costs[offset:]))
    ):
        cut = ownership.locked_run_end(lines, offset) if ownership is not None else None
        if cut is not None:
            if cut == len(lines):
                break  # the locked row owns the rest
            parts.append(lines[offset:cut])
            if size_cap:
                remaining -= sum(sizes[offset:cut])
            offset = cut
            continue
        # The longest prefix whose latest end (overlapping turns included) stays within the cap.
        limit = lines[offset]['start'] + CAP
        cut, latest = None, lines[offset]['end']
        size = sizes[offset] if size_cap else 0
        evidence = _Evidence()
        if size_cap:
            evidence.add(costs[offset])
        for i in range(offset + 1, len(lines)):
            if latest > limit:
                break
            cut = i
            next_size = sizes[i] if size_cap else 0
            if size + next_size > budget:
                logger.info('event=v3_transcript_size_cap_split')
                if size_cuts is not None:
                    size_cuts.add(line_key(lines[i]))
                break
            if size_cap and not evidence.admits(costs[i]):
                logger.info('event=v3_transcript_evidence_cap_split')
                if evidence_cuts is not None:
                    evidence_cuts.add(line_key(lines[i]))
                break
            if size_cap:
                evidence.add(costs[i])
            size += next_size
            latest = max(latest, lines[i]['end'])
        if cut is None:
            # A source segment is atomic, even if its own clock spans more than CAP.
            cut = offset + 1
            if cut == len(lines):
                break
        parts.append(lines[offset:cut])
        if size_cap:
            remaining -= sum(sizes[offset:cut])
        offset = cut
    parts.append(lines[offset:])
    return parts


def _as_sections(entries: list[dict[str, Any]], *, primary: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    first = entries[0]
    # Participating speech determines the card when it shares a stretch with passive audio.
    priority = {'conversation': 0, 'voice_work': 1}
    keep_later_primary_section = primary is None
    primary = primary or min(entries, key=lambda entry: priority.get(entry['kind'], 2))
    sections = []
    for entry in entries:
        if entry is not primary or (keep_later_primary_section and entry is not first):
            sections.append({'first_line': entry['first_line'], 'title': entry['title']})
        sections.extend(entry.get('sections') or [])
    return [
        {
            **primary,
            'first_line': first['first_line'],
            'line': primary.get('line') or next((entry['line'] for entry in entries if entry.get('line')), ''),
            'resumes_previous': (
                first.get('resumes_previous', False)
                if keep_later_primary_section
                else all(entry.get('resumes_previous') for entry in entries)
            ),
            'people': list(dict.fromkeys(name for entry in entries for name in entry.get('people') or [])),
            'sections': sections,
        }
    ]


def _fold_participating_topics(entries, counts):
    buckets: list[list[dict[str, Any]]] = []
    leading = []
    for entry in entries:
        if counts[entry['first_line']] >= visibility.MIN_HOME_WORDS:
            buckets.append([*leading, entry])
            leading = []
        elif buckets:
            buckets[-1].append(entry)
        else:
            leading.append(entry)
    if leading:
        buckets.append(leading)
    for bucket in buckets:
        if len(bucket) == 1:
            yield bucket[0]
        else:
            primary = max(bucket, key=lambda entry: counts[entry['first_line']])
            yield _as_sections(bucket, primary=primary)[0]


def _fold_short_topics(lines: list, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    starts = [entry['first_line'] - 1 for entry in entries]
    counts = {start + 1: word_count(lines[start:end]) for start, end in zip(starts, starts[1:] + [len(lines)])}
    result = []
    # Media and background retain their independent Home visibility and wearer evidence.
    for participating, topics in groupby(entries, key=lambda entry: entry['kind'] in {'conversation', 'voice_work'}):
        result.extend(_fold_participating_topics(topics, counts) if participating else topics)
    return result


def _different_people(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Both entries name people and share none: a change of company ends a sit-down."""
    names = lambda entry: {str(p).strip().lower() for p in entry.get('people') or () if str(p).strip()}
    first, second = names(left), names(right)
    return bool(first and second and not first & second)


def _join_sitdown(lines: list, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One sit-down is one conversation: neighbouring conversation entries of a stretch join.

    Under a long silence gap a stretch already ends where the sit-down does, so talk inside it with the
    same kind is one card; topics become sections. Entries that both name people and share none stay
    apart. Short dictation between two conversation entries (under the Home word minimum) joins as a
    section too; media, background and longer dictation stay their own cards.
    """
    starts = [entry['first_line'] - 1 for entry in entries]
    counts = {start + 1: word_count(lines[start:end]) for start, end in zip(starts, starts[1:] + [len(lines)])}
    runs: list[list[dict[str, Any]]] = []
    # CONVERSATIONS_V3_SURGICAL_COHESION: chapters of one stretch join (inside the caller's 2 h cap) across people.
    across_people = surgical_cohesion_enabled()
    for index, entry in enumerate(entries):
        joinable = entry['kind'] == 'conversation' or (
            entry['kind'] == 'voice_work'
            and counts[entry['first_line']] < visibility.MIN_HOME_WORDS
            and 0 < index < len(entries) - 1
            and entries[index - 1]['kind'] == 'conversation'
            and entries[index + 1]['kind'] == 'conversation'
        )
        split = runs and not across_people and _different_people(runs[-1][-1], entry)
        if joinable and runs and runs[-1][-1].get('_sitdown_joinable') and not split:
            runs[-1].append({**entry, '_sitdown_joinable': True})
        else:
            runs.append([{**entry, '_sitdown_joinable': joinable}])
    result = []
    for run in runs:
        run = [{k: v for k, v in entry.items() if k != '_sitdown_joinable'} for entry in run]
        conversations = [entry for entry in run if entry['kind'] == 'conversation']
        if len(run) == 1 or not conversations:
            result.extend(run)
            continue
        primary = max(conversations, key=lambda entry: counts[entry['first_line']])
        result.append(_as_sections(run, primary=primary)[0])
    return result


def _keep_published(group, entries, ownership, size_cap, held=None):
    """Outline entries with no topic start inside a protected card's claimed audio interval.

    Protected: stored, open and marked ``SIZE_EXTENDED_FIELD``, with the size cap on, unless released for size. Such a topic, whoever owns the
    neighbouring lines, becomes a section of the topic before it. On a finished stretch ``held`` receives the card,
    whose own lines ``preserve_finished_windows`` then retains apart, so an unowned turn inside gets its own row.
    """
    if not size_cap or ownership is None or len(entries) < 2:
        return entries
    lines = group['lines']
    spans = {}
    for row in ownership.rows:
        if (
            is_unlocked(row)
            and not row.get('deleted')
            and row.get(SIZE_EXTENDED_FIELD)
            and row['id'] not in ownership.released
        ):
            claimed = [span for rid in ownership._claims for span in ownership._claims[rid].get(row['id'], ())]
            if claimed:
                spans[row['id']] = (min(a for a, _ in claimed), max(b for _, b in claimed))
    result = []
    for entry in entries:
        index = entry['first_line'] - 1
        inside = [rid for rid, (a, b) in spans.items() if 0 < index < len(lines) and a < lines[index]['start'] < b]
        if result and inside:
            result[-1] = _as_sections([result[-1], entry], primary=result[-1])[0]
            if held is not None and group.get('finished'):
                held.update(inside)
            continue
        result.append(entry)
    return result


def _cohesive_manual_group(group):
    return group.get('after_manual_end') or group.get(
        'legacy_manual_end', group.get('manual_end') and not group.get('native_manual_end')
    )


def _cohesive_groups(
    groups, outlines, sitdown=False, ownership=None, *, size_cap=False, budgets=None, cuts=None
) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]]]]:
    for group, entries in zip(groups, outlines):
        if not entries:
            continue
        entries = _keep_published(group, entries, ownership, size_cap, _held(cuts))
        manual = _cohesive_manual_group(group)
        cut_points = [entry['first_line'] - 1 for entry in entries]
        cut_points.extend(
            section['first_line'] - 1
            for entry in entries
            for section in entry.get('sections') or []
            if isinstance(section.get('first_line'), int)
        )
        parts = _capped(group['lines'], cut_points, ownership, size_cap=size_cap, **_cut_args(group, budgets, cuts))
        start = 1
        for index, part in enumerate(parts):
            end = start + len(part)
            active = [entry for entry in entries if entry['first_line'] < end]
            first = max(i for i, entry in enumerate(active) if entry['first_line'] <= start)
            topics = [
                {
                    **entry,
                    'first_line': max(entry['first_line'], start) - start + 1,
                    'sections': [
                        {**section, 'first_line': section['first_line'] - start + 1}
                        for section in entry.get('sections') or []
                        if isinstance(section.get('first_line'), int) and start <= section['first_line'] < end
                    ],
                }
                for entry in active[first:]
            ]
            last = index == len(parts) - 1
            bounded = {
                **group,
                STRETCH_FIELD: stretch_key(group),
                'lines': part,
                'manual_end': bool(last and group.get('manual_end')),
                'native_manual_end': bool(last and group.get('native_manual_end')),
                '_keep_unmatched_together': bool(manual),
                'finished': group['finished'] or not last,
                'locked': group.get('locked', group['finished']) or not last,
                '_stretch_words': word_count(part),
            }
            if manual:
                yield bounded, _as_sections(topics)
            else:
                yield bounded, _fold_short_topics(part, _join_sitdown(part, topics) if sitdown else topics)
            start = end


def _held(cuts):
    return cuts[2] if cuts and len(cuts) > 2 else None


def _cut_args(group, budgets, cuts):
    # A stretch in ``budgets`` (stretch key -> estimate budget) is planned with that budget; ``cuts`` is
    # ``(size_cuts, evidence_cuts)``.
    size_cuts, evidence_cuts = (cuts or (None, None))[:2]
    budget = (budgets or {}).get(stretch_key(group))
    return {'budget': budget, 'size_cuts': size_cuts, 'evidence_cuts': evidence_cuts}


def windows(
    groups,
    outlines,
    *,
    cohesion=False,
    silence_gap=SILENCE,
    defer_topic_lock=False,
    ownership=None,
    budgets=None,
    cuts=None,
    size_cap=None,
):
    """``ownership``: an ``Ownership`` over the loaded rows; the two-hour cap reuses locked rows' cuts.

    ``budgets`` maps a stretch key to the estimate budget it is planned with (default ``TRANSCRIPT_BUDGET``);
    ``cuts`` is a ``(size_cuts, evidence_cuts)`` pair of sets that collect the size-driven boundaries. Every window
    carries its stretch key in ``STRETCH_FIELD``.
    """
    result = []
    sitdown = is_sitdown(silence_gap)
    size_cap = transcript_size_cap_enabled() if size_cap is None else size_cap
    topics = {
        stretch_key(group): section_clip.anchored(entries, group['lines']) for group, entries in zip(groups, outlines)
    }
    pairs = (
        _cohesive_groups(groups, outlines, sitdown, ownership, size_cap=size_cap, budgets=budgets, cuts=cuts)
        if cohesion
        else zip(groups, outlines)
    )
    for group, entries in pairs:
        args = _cut_args(group, budgets, cuts)
        budget = TRANSCRIPT_BUDGET if args['budget'] is None else args['budget']
        first_result = len(result)
        native_tail = (
            group['lines'][-1] if group.get('native_manual_end') and not group.get('legacy_manual_end') else None
        )
        entries = _keep_published(group, entries, ownership, size_cap, _held(cuts))
        if len(entries) > 1 and _cohesive_manual_group(group):
            entries = _as_sections(entries)
        for index, entry in enumerate(entries):
            begin = entry['first_line'] - 1
            end = entries[index + 1]['first_line'] - 1 if index + 1 < len(entries) else len(group['lines'])
            lines = group['lines'][begin:end]
            sections = [
                s['first_line'] - 1 - begin for s in entry.get('sections', []) if isinstance(s.get('first_line'), int)
            ]
            capped = _capped(lines, sections, ownership, size_cap=size_cap or args['budget'] is not None, **args)
            for part_index, part in enumerate(capped):
                candidate = {
                    **entry,
                    STRETCH_FIELD: stretch_key(group),
                    TOPICS_FIELD: topics.get(stretch_key(group), ()),
                    'lines': part,
                    'sections': section_clip.anchored(entry.get('sections'), group['lines']),
                    'manual_end': bool(
                        group.get('manual_end') and end == len(group['lines']) and part_index == len(capped) - 1
                    ),
                    '_native_manual_tail': native_tail,
                    '_finalization_finish_source': group.get('_finalization_finish_source'),
                    'native_manual_end': native_tail is not None and any(line is native_tail for line in part),
                    '_keep_unmatched_together': bool(
                        group.get('_keep_unmatched_together')
                        or group.get('manual_end')
                        or group.get('after_manual_end')
                    ),
                    'finished': (group['finished'] or end < len(group['lines']) or part_index < len(capped) - 1),
                }
                if defer_topic_lock and not group.get('locked', group['finished']) and part_index == len(capped) - 1:
                    candidate['_defer_lock'] = True
                    candidate['_lock_end'] = group.get('settle_from', group['end'])
                if cohesion:
                    # A sit-down stretch can span two hours of separate cards, so each card meets the Home
                    # word minimum on its own words; a five-minute stretch is judged whole (#25786).
                    candidate['_stretch_words'] = word_count(part) if sitdown else group['_stretch_words']
                    candidate['_stretch_partition'] = first_result
                # A model can undo a topic split within a stretch. Keep a cap boundary even without cohesion.
                prior = result[-1] if result else None
                oversize = bool(
                    prior
                    and size_cap
                    and entry.get('resumes_previous')
                    and (
                        sum(map(_transcript_bytes, (*prior['lines'], *part))) > budget
                        or not _Evidence().admits_all(map(_evidence_cost, (*prior['lines'], *part)))
                    )
                )
                if oversize:
                    # The size budget, not the outline, keeps this resumed topic a separate card.
                    logger.info('event=v3_transcript_size_cap_split')
                if (
                    prior
                    and (not (cohesion or group.get('after_window_cap')) or len(result) > first_result)
                    and entry.get('resumes_previous')
                    and not oversize
                    and not prior.get('manual_end')
                    and not (candidate['manual_end'] and len(result) == first_result)
                    and prior['kind'] == candidate['kind']
                    and prior.get('people') == candidate.get('people')
                    and max(timedelta(0), part[0]['start'] - max(line['end'] for line in prior['lines'])) < silence_gap
                    and max(max(line['end'] for line in prior['lines']), max(line['end'] for line in part))
                    - prior['lines'][0]['start']
                    <= CAP
                ):
                    if cohesion:
                        merged = _as_sections([prior, candidate], primary=prior)[0]['sections']
                        prior['sections'] = section_clip.anchor_rest(merged, part[0])
                    prior['lines'].extend(part)
                    if cohesion and sitdown:
                        prior['_stretch_words'] = word_count(prior['lines'])
                    prior['finished'] = candidate['finished']
                    prior['manual_end'] = candidate['manual_end']
                    prior['_finalization_finish_source'] = candidate['_finalization_finish_source']
                    if defer_topic_lock:
                        prior['_defer_lock'] = candidate.get('_defer_lock', False)
                        if candidate.get('_defer_lock'):
                            prior['_lock_end'] = candidate['_lock_end']
                    if candidate['native_manual_end']:
                        prior['_native_manual_tail'] = native_tail
                        prior['native_manual_end'] = True
                    else:
                        prior['native_manual_end'] = False
                else:
                    result.append(candidate)
    return result


def _unowned_spans(start, end, occupied):
    cursor = start
    for left, right in sorted(occupied):
        if left >= end:
            break
        if right <= cursor:
            continue
        if cursor < left:
            yield cursor, left
        cursor = max(cursor, right)
    if cursor < end:
        yield cursor, end


def _source_file_current(recordings, piece):
    """False only when the piece's loaded recording lists audio files and none is this one.

    A recording's file id follows its chunk group, so a group that grew under a later upload gets a new id;
    the planner then emits the new piece, and the old one would play the same span twice. A recording that
    is not loaded, or lists no files, keeps what the card already holds.
    """
    recording = recordings.get(piece.get('recording_id'))
    current = {af.get('id') for af in (recording or {}).get('audio_files') or []}
    return not current or piece.get('audio_file_id') in current


def nonoverlapping_pieces(pieces):
    result = []
    occupied = {}
    for piece in pieces:
        key = piece['recording_id'], piece['audio_file_id']
        spans = occupied.setdefault(key, [])
        for start, end in list(_unowned_spans(piece['start'], piece['end'], spans)):
            result.append({**piece, 'start': start, 'end': end})
            spans.append((start, end))
    return result


def is_unlocked(row):
    return row.get('status') == 'in_progress' or bool(row.get('v3_unlocked'))


# Reliability experiment end_open_conversation: the owner-level End instant that closed a conversation.
CUT_FIELD = 'v3_manual_cut_at'
# Persisted on a continuation the hard limits split from a locked row (v3/locked_append): that owner. It carries the
# owner's Home visibility, never its End.
HOME_OWNER_FIELD = 'v3_home_owner'
# Persisted with it, and kept when the link clears: the owner's End cut (or None), the receipt of an End it consumed.
HOME_CUT_FIELD = 'v3_home_owner_cut'
# Transient: that owner's End cut and Home fields, read by id when the pass did not load the owner itself.
HOME_OWNER_META = '_v3_home_owner'


def home_owner(row, *rows):
    """The owner of continuation ``row`` from the first of ``rows`` (id -> row) holding it, else as read by id;
    None when unresolved (or ``row`` is no continuation)."""
    oid = row.get(HOME_OWNER_FIELD)
    if not oid:
        return None
    return next((each[oid] for each in rows if each.get(oid) is not None), None) or row.get(HOME_OWNER_META)


def owner_gone(owner):
    return bool(owner.get('deleted') or owner.get('discarded'))


def _takes_end(row, line, existing):
    """Whether ``row``, owning a window's last ``line``, takes the window's End. A continuation, or a row that was
    one (``HOME_CUT_FIELD``), takes one only on proof of a distinct End: cut after its owner's, as resolved or as
    the receipt it keeps once the owner is gone."""
    if HOME_OWNER_FIELD not in row and HOME_CUT_FIELD not in row:
        return True
    home = home_owner(row, existing)
    if row.get(HOME_OWNER_FIELD) and home is None:
        return False
    cut = (home or {}).get(CUT_FIELD) or row.get(HOME_CUT_FIELD)
    return isinstance(cut, datetime) and line['start'] > cut


def ended_by_owner(row):
    """Whether ``row`` is a conversation its owner ended at a stored End (experiment end_open_conversation):
    it carries that End's instant. Such a row is the one conversation of that End."""
    return bool(row and row.get('manual_end') and isinstance(row.get(CUT_FIELD), datetime))


def ending_cut(lines, finished_at, cuts, silence_gap):
    """The owner-level cut that ends the stretch of ``lines`` whose last speech is ``finished_at``; None when none does.

    The test ``outline.stretches`` applies: the first cut after its last line starts (a line belongs to the side it
    starts on, even if it crosses the cut), and only less than ``silence_gap`` after the stretch's last speech.
    """
    cut = next((c for c in sorted(cuts or ()) if all(line['start'] < c for line in lines)), None)
    return cut if cut is not None and cut - finished_at < silence_gap else None


# Notes fields a rebuilt card drops with the notes it no longer matches (``_notes_lost_span``).
_NOTES_FIELDS = ('overview', 'sections', 'participants', 'gist')


def _notes_lost_span(existing, start, end):
    """Whether a rebuilt card no longer holds most of the speech its notes summarized: its new span covers under
    half of ``[started_at, summary_covers_through]`` (a split or shrink, or a card that moved off that speech).
    Its overview and sections then describe another card's talk (``CONVERSATIONS_V3_STALE_OVERVIEW_RESET``)."""
    began, covers = existing.get('started_at'), existing.get('summary_covers_through')
    if (
        not stale_overview_reset_enabled()
        or not isinstance(began, datetime)
        or not isinstance(covers, datetime)
        or existing.get('manual_end')
        or existing.get('backfilled')
        or user_curated(existing)
    ):
        return False
    summarized = covers - began
    if summarized <= timedelta(0):
        return False
    return min(end, covers) - max(start, began) < summarized / 2


def _apply_capture_time_provenance(
    row: dict[str, Any],
    contributing_ids: list[str],
    recordings: Mapping[str, Mapping[str, Any]],
    existing: Mapping[str, Any] | None,
) -> tuple[bool, list[Mapping[str, Any]]]:
    """Propagate or clear untrusted capture-time provenance across all contributing sources."""
    sources = [recordings[rid] for rid in contributing_ids if rid in recordings]
    missing_prior = any(rid not in recordings for rid in (existing or {}).get('v3_recording_ids', []))
    all_untrusted = (
        bool(sources)
        and all(source.get('capture_time_trust') == 'untrusted' for source in sources)
        and not (missing_prior and (existing or {}).get('capture_time_trust') != 'untrusted')
    )
    if all_untrusted:
        row['capture_time_trust'] = 'untrusted'
        row['clock'] = 'imported'
        clock_runs = [
            source.get('sync_clock_run')
            for source in sources
            if isinstance(source.get('sync_clock_run'), str) and source.get('sync_clock_run')
        ]
        expected_sources = len(sources)
        if missing_prior and existing:
            expected_sources += 1
            prior_run = existing.get('sync_clock_run')
            if isinstance(prior_run, str) and prior_run:
                clock_runs.append(prior_run)
        if len(clock_runs) == expected_sources and len(set(clock_runs)) == 1:
            row['sync_clock_run'] = clock_runs[0]
        else:
            row.pop('sync_clock_run', None)
    else:
        row.pop('capture_time_trust', None)
        row.pop('sync_clock_run', None)
        if row.get('clock') == 'imported':
            row.pop('clock', None)
    if all_untrusted and missing_prior and existing:
        # A source that is not at hand speaks through the card it is already on.
        sources.append({key: existing.get(key) for key in ('capture_time_trust', OPENED_FIELD)})
    return all_untrusted, sources


def recording_audio(rid, recording, left, right, spans, occupied):
    """Only alias the portions of this recording already assigned to this card."""
    pieces, files = [], []
    for af in recording.get('audio_files') or []:
        origin = playback_origin(af, recording)
        duration = float(af.get('duration') or 0)
        blocked = occupied.get('files', {}).get(af['id'], ())
        file_pieces = []
        for start_at, end_at in spans:
            a = max(0.0, (max(left, start_at) - origin).total_seconds())
            b = min(duration, (min(right, end_at) - origin).total_seconds())
            file_pieces.extend(_unowned_spans(a, b, blocked))
        if file_pieces:
            pieces.extend(
                {'recording_id': rid, 'audio_file_id': af['id'], 'start': a, 'end': b} for a, b in file_pieces
            )
            files.append(
                {
                    **af,
                    'id': str(uuid5(NAMESPACE_URL, rid + ':' + af['id'])),
                    'recording_id': rid,
                    'recording_file_id': af['id'],
                }
            )
    return pieces, files


def build(
    uid,
    window,
    recordings,
    existing=None,
    *,
    allocated=None,
    quarantine_anchor: datetime | None = None,
    quarantine_now: datetime | None = None,
):
    lines = window['lines']
    start, end = lines[0]['start'], max(line['end'] for line in lines)
    # Experiment end_open_conversation: a conversation its owner ended (``CUT_FIELD``, written only with the
    # experiment on) owns the unclaimed speech of the stretch that End closed (``Ownership``), and that
    # speech lands in pieces, in any order, timed by another recogniser than the End's live words. So the
    # row grows to each piece as a card grows to absorbed late speech: its start, its stored offsets and
    # its audio claim. Every other row keeps the rules below unchanged.
    grows = bool(window.get('_absorbed_late') or ended_by_owner(existing))
    if existing and (not is_unlocked(existing) or window.get('_held_provisional')):
        held_end, held_start = end, start
        start, end = existing['started_at'], existing['finished_at']
        if grows:
            # Late speech joined this published card (``absorb_late_speech_enabled``): its bounds grow to it.
            start, end = min(start, held_start), max(end, held_end)
        if isinstance(existing.get(CUT_FIELD), datetime) and existing.get('manual_end'):
            # Experiment end_open_conversation: speech from before the End that landed late is inside
            # this conversation, so its end follows that speech (it started before the stored cut).
            end = max(end, held_end)
    cid = existing['id'] if existing else str(uuid5(NAMESPACE_URL, f'v3:{uid}:{start.isoformat()}'))
    first = recordings[lines[0]['conversation_id']]
    retained = existing and not is_unlocked(existing)
    # A sync line whose words another capture already shows stays in the window (claims, pieces, ownership) but
    # not in the transcript. A new window of nothing else keeps them: a conversation always shows its speech.
    shown = [line for line in receipt_copy.shown(lines, recordings) if not line.get(sync_repeats.HIDDEN)]
    if not shown and not retained:
        shown = lines
    segments = []
    for line in shown:
        segment = deepcopy(line['segment'])
        segment.update(start=(line['start'] - start).total_seconds(), end=(line['end'] - start).total_seconds())
        segments.append(segment)
    pieces, files, claims = [], [], {}
    published = window.get('_published', {})
    for rid in dict.fromkeys(line['conversation_id'] for line in lines):
        recording = recordings[rid]
        owned = [line for line in lines if line['conversation_id'] == rid]
        left, right = min(l['start'] for l in owned), max(l['end'] for l in owned)
        occupied = published.get(rid, {})
        held = [(c['start'], c['end']) for c in recording.get('claims') or [] if c['conversation_id'] == cid]
        if (retained or window.get('_held_provisional')) and held:
            spans = sorted(set(held))
            if grows:
                # Absorbed late speech of a recording this card already claims: claim the rest of it too,
                # never speech another conversation claims.
                others = [(c['start'], c['end']) for c in recording.get('claims') or [] if c['conversation_id'] != cid]
                others.extend((allocated or {}).get(rid, ()))
                spans = sorted({*spans, *_unowned_spans(left, right, [*others, *spans])})
        else:
            blocked_claims = [*occupied.get('claims', ()), *(allocated or {}).get(rid, ())]
            spans = list(_unowned_spans(left, right, blocked_claims))
            if left == right and not any(a <= left < b for a, b in blocked_claims):
                spans = [(left, right)]
        if held and cid in recording.get('_v3_recovery_owners', ()):
            # Join touching extensions, keeping disjoint claims separate even on replay.
            merged = []
            for a, b in spans:
                if merged and a <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
                else:
                    merged.append((a, b))
            spans = merged
            left, right = spans[0][0], spans[-1][1]
        claims[rid] = [{'start': a, 'end': b} for a, b in spans]
        audio, aliases = recording_audio(rid, recording, left, right, spans, occupied)
        pieces.extend(audio)
        files.extend(aliases)
    if existing is not None and retained:
        # Finished copies own user edits and mixed-source merge speech. Append
        # new recorded lines rather than rebuilding away those edits/windows.
        old_segments = sync_repeats.stored_segments(existing, lines, recordings)  # a stored sync repeat may shrink
        shift = (existing['started_at'] - start).total_seconds() if grows else 0.0
        if shift:
            # The card now starts at absorbed earlier speech: stored offsets move to the new start.
            for old in old_segments:
                old['start'] = float(old.get('start') or 0) + shift
                if old.get('end') is not None:
                    old['end'] = float(old['end']) + shift
        recovering = cid in first.get('_v3_recovery_owners', ()) and all(
            line['conversation_id'] == lines[0]['conversation_id'] for line in lines
        )
        revised = ()
        if recovering and existing.get('v3_recovered_transcript'):
            revised = _revise_recovered_lines(old_segments, segments)
        on_row = append_dedupe(old_segments, lines, recordings)
        segments = old_segments + [
            segment
            for segment, line in zip(segments, shown)
            if segment.get('id') not in revised and not on_row(segment, line)
        ]
        segments.sort(key=lambda s: s['start'])
        previous_pieces = [
            piece for piece in existing.get('recording_pieces') or [] if _source_file_current(recordings, piece)
        ]
        if (
            existing.get('v3_refined')
            or existing.get('v3_transcript_unavailable')
            or existing.get('v3_recovered_transcript')
        ):
            if recovering:
                pieces = nonoverlapping_pieces([*pieces, *previous_pieces])
            else:
                pieces = nonoverlapping_pieces([*previous_pieces, *pieces])
        else:
            pieces.extend(piece for piece in previous_pieces if piece not in pieces)
        known_files = {af['id'] for af in files}
        files.extend(
            af
            for af in existing.get('audio_files') or []
            if af['id'] not in known_files
            and (
                not af.get('recording_id')
                or _source_file_current(
                    recordings,
                    {'recording_id': af['recording_id'], 'audio_file_id': af.get('recording_file_id') or af['id']},
                )
            )
        )
    prior = existing or {}
    structured = prior.get('structured', {})
    # A rebuilt card that lost the speech its notes describe is written again from its own outline.
    # The first stored speech replaces any legacy live-only notes, even
    # when the retained window has exactly the same boundaries.
    stale_notes = bool(
        existing
        and (
            (policy.awaiting_end_transcript(existing) and segments)
            or (not retained and _notes_lost_span(existing, start, end))
        )
    )
    if stale_notes:
        logger.info('event=v3_stale_notes_reset')
        structured = {k: v for k, v in structured.items() if k not in _NOTES_FIELDS}
        prior = {**prior, 'structured': structured, 'title_locked': False}
        for key in ('summary_covers_through', 'v3_notes_written'):
            prior.pop(key, None)
    preview = bool(window.get('_title_preview') or prior.get('v3_unlocked'))
    title_locked = bool(prior.get('title_locked') and (not preview or prior.get('user_title')))
    title = (prior.get('user_title') if preview else None) or (
        structured.get('title') if title_locked else window['title']
    )
    # Carry the title-only preview through new speech until an outline or user title wins.
    keep_live_title = prior.get(policy.LIVE_TITLE_STATE) == 'published' and not window['finished'] and not title
    if keep_live_title:
        title = structured.get('title')
    # An outline-only overview came with its title: a new outline title replaces both, never the title alone.
    renamed = bool(
        title
        and title == window['title'] != structured.get('title')
        and not prior.get('v3_notes_written')
        and not prior.get('summary_covers_through')
        and not user_curated(prior)
        and outline_tail_bleed_guard_enabled()
    )
    native_tail = window.get('_native_manual_tail') if window.get('native_manual_end') else None
    native_binding = policy.native_manual_binding(recordings[native_tail['conversation_id']]) if native_tail else None
    legacy_manual_end = (window.get('manual_end') and not window.get('native_manual_end')) or (
        (existing or {}).get('manual_end') and not (existing or {}).get(policy.NATIVE_MANUAL_BINDING)
    )
    # A real legacy marker keeps its precedence. An existing native marker is
    # retained only through the newly validated owner of the exact tail.
    manual_end = bool(legacy_manual_end or native_binding)
    recording_ids = list(dict.fromkeys(line['conversation_id'] for line in lines))
    visibility_receipt = (existing or {}).get(policy.NATIVE_MANUAL_NOTES_VISIBILITY)
    keeps_native_visibility = isinstance(visibility_receipt, dict) and visibility_receipt == (
        policy.native_manual_notes_window(
            {'id': cid, 'started_at': start, 'finished_at': end, 'v3_recording_ids': recording_ids},
            visibility_receipt.get('recording_id'),
        )
    )
    outline_kind = window.get('outline_kind', window['kind'])
    if quality_guards_enabled():
        # Non-owner loops and cross-speaker echoes are stored once, script islands left out; recordings never change.
        segments, _ = quality_guards.project_segments(
            segments, language=first.get('language'), resolution=prior.get('speaker_resolution')
        )
    own_words = word_count(segments)
    words = window.get('_stretch_words', own_words)
    if (
        existing is not None
        and retained
        and window.get('_stretch_partition') is not None
        and existing.get('home_hidden') is False
        and existing.get('home_hidden_reason') in {'conversation', 'wearer_recognition_uncertain'}
        and not surgical_cohesion_enabled()  # a shrunk card is judged on its own words
    ):
        # Finished visible speech already passed the word gate, possibly on its original stretch.
        # Passive, manual and wearer-recognition rules still apply to the current projection.
        words = max(words, visibility.MIN_HOME_WORDS)
    kind, hidden, reason = visibility.project(
        outline_kind,
        recordings,
        {line['conversation_id'] for line in lines},
        words=words,
        finished=window['finished'] and not window.get('_title_preview'),
        manual_end=manual_end or keeps_native_visibility,
        own_words=own_words,
        uncertain_background_min_words=uncertain_background_min_words(),
        list_short=home_lists_short(),
        clip_seconds=(
            None if user_curated(prior) else visibility.unowned_clip_seconds(segments, (end - start).total_seconds())
        ),
    )
    quality_hide = (
        None
        if hidden or not window['finished'] or window.get('_title_preview')
        else home_hide_reason(
            title=title,
            words=own_words,
            segments=segments,
            seconds=(end - start).total_seconds(),
            manual_end=manual_end or keeps_native_visibility,  # a valid native-Finish receipt counts as manual
            outline_kind=outline_kind,
        )
        or (
            None
            if manual_end or keeps_native_visibility
            else visibility.unowned_junk(segments, prior.get('language') or first.get('language'))
        )
    )
    if quality_hide and not user_curated(prior):
        hidden, reason = True, quality_hide
    row: dict[str, Any] = {
        **(existing or {}),
        **({'summary_covers_through': None, 'v3_notes_written': False} if stale_notes else {}),
        'id': cid,
        'v3_derived': True,
        'manual_end': manual_end,
        **(
            {policy.NATIVE_MANUAL_BINDING: None if legacy_manual_end else native_binding}
            if native_binding or policy.NATIVE_MANUAL_BINDING in (existing or {})
            else {}
        ),
        **(
            {policy.NATIVE_MANUAL_NOTES_VISIBILITY: visibility_receipt if keeps_native_visibility else None}
            if policy.NATIVE_MANUAL_NOTES_VISIBILITY in (existing or {})
            else {}
        ),
        'created_at': start,
        'started_at': start,
        'finished_at': end,
        'source': first.get('source', 'omi'),
        # Places and detail read the conversation, not the hidden recording: carry its location.
        'geolocation': (existing or {}).get('geolocation')
        or next(
            (
                recordings[rid]['geolocation']
                for rid in dict.fromkeys(l['conversation_id'] for l in lines)
                if recordings[rid].get('geolocation')
            ),
            None,
        ),
        'language': first.get('language'),
        # The copy keeps the strongest protection of any contributing recording (as sync merges do),
        # and never drops below what the conversation already has.
        'data_protection_level': (
            'enhanced'
            if any(
                level == 'enhanced'
                for level in [(existing or {}).get('data_protection_level')]
                + [
                    recordings[rid].get('data_protection_level')
                    for rid in dict.fromkeys(l['conversation_id'] for l in lines)
                ]
            )
            else first.get('data_protection_level', 'standard')
        ),
        # Custom-STT provenance follows the words: any contributing custom-STT recording marks the copy.
        'uses_custom_stt': bool(
            (existing or {}).get('uses_custom_stt')
            or any(recordings[l['conversation_id']].get('uses_custom_stt') for l in lines)
        ),
        **stored_cloud_sync(first),
        'is_locked': (
            existing['is_locked']
            if existing and 'is_locked' in existing
            else any(recordings[l['conversation_id']].get('is_locked', False) for l in lines)
        ),
        'status': 'processing' if window['finished'] else 'in_progress',
        'discarded': bool((existing or {}).get('discarded')),
        'kind': kind,
        'outline_kind': outline_kind,
        'home_hidden_reason': reason,
        'home_hidden': hidden,
        'title_locked': bool(
            title_locked
            or (
                not keep_live_title
                and not window.get('_title_preview')
                and title
                and (not hidden or not window['finished'])
                and kind not in {'media', 'background'}
            )
        ),
        'tile_state': 'writing' if window['finished'] and not window.get('_title_preview') else 'live',
        'v3_recording_ids': recording_ids,
        'transcript_segments': segments,
        'recording_pieces': pieces,
        'audio_files': files,
        'structured': {
            **structured,
            'title': title or '',
            # A manual Finish publishes its name before notes. The outline's one-line
            # topic is not the summary the user is waiting for.
            'overview': prior.get('user_overview')
            or (
                ''
                if manual_end
                and not (
                    prior.get('v3_notes_written')
                    or prior.get('summary_covers_through')
                    and prior['summary_covers_through'] >= end
                )
                else (window['line'] if preview or renamed else structured.get('overview')) or window['line']
            ),
            'emoji': structured.get('emoji') if title_locked else window.get('emoji', '💬'),
        },
    }
    # Keep the latest transcript-commit stamp of the contributing sources on the derived row for
    # summary latency. Retained windows can also keep speech whose recording is outside this load.
    if metrics.first_summary_store(row):
        sources = [recordings[rid] for rid in recording_ids]
        if retained or window.get('_held_provisional'):
            sources.append(prior)
        landed = [at for source in sources if isinstance(at := source.get(SPEECH_LANDED_FIELD), datetime)]
        if landed:
            row[SPEECH_LANDED_FIELD] = max(at if at.tzinfo else at.replace(tzinfo=timezone.utc) for at in landed)
        else:
            row.pop(SPEECH_LANDED_FIELD, None)
    if existing:
        # A card keeps what it was published with: speech absorbed before its first line never re-derives these.
        kept = ('source', 'language', 'private_cloud_sync_enabled')
        row.update({k: existing[k] for k in kept if existing.get(k) is not None})
    if transcript_size_cap_enabled() and not row.get(SIZE_EXTENDED_FIELD):
        if sum(_transcript_bytes({'segment': segment}) for segment in segments) > MAIN_TRANSCRIPT_BUDGET:
            row[SIZE_EXTENDED_FIELD] = True  # kept across live rewrites: the prior's fields carry into each build
    if prior.get(policy.LIVE_TITLE_STATE) == 'published' and not keep_live_title:
        row[policy.LIVE_TITLE_STATE] = 'attempted'
    # Stored sections have no line anchors. Keep the original metadata only on its own card.
    reused_outline = window.get('_deferred_outline_owner') == cid
    if not prior.get('summary_covers_through') and not reused_outline:
        # The user's own summary stands alone: shared pages show sections first.
        own = [] if prior.get('user_overview') else section_clip.own(window.get('sections'), lines)
        row['structured']['sections'] = [{'heading': str(s.get('title') or '')[:120], 'body_markdown': ''} for s in own]
        row['structured']['participants'] = [
            {'name': name, 'source': 'transcript'} for name in window.get('people') or []
        ]
    if existing and (
        segments != existing.get('transcript_segments')
        or row.get(policy.NATIVE_MANUAL_BINDING) != existing.get(policy.NATIVE_MANUAL_BINDING)
    ):
        row['sync_content_revision'] = int(existing.get('sync_content_revision') or 0) + 1
    elif not existing:
        row['sync_content_revision'] = 1
    row['v3_recording_ids'] = list(
        dict.fromkeys([*(existing or {}).get('v3_recording_ids', []), *row['v3_recording_ids']])
    )
    all_untrusted, contributing_sources = _apply_capture_time_provenance(
        row, row['v3_recording_ids'], recordings, existing
    )
    settle_quarantine(
        row,
        contributing_sources,
        quarantine_anchor,
        untrusted=all_untrusted,
        existing=existing,
        manual_end=manual_end,
        visibility=(hidden, reason),
        now=quarantine_now or datetime.now(timezone.utc),
    )
    tail_recording = recordings[lines[-1]['conversation_id']]
    if metrics.first_summary_store(row):
        clock = ambient.source_clock(tail_recording)
        if clock and not manual_end:
            row[ambient.CLOCK] = clock
        else:
            row.pop(ambient.CLOCK, None)
    # The recordings whose Finish cut this row: a recording-scoped cut on its tail, or a cut naming this window.
    finish_sources = [
        *(
            [tail_recording]
            if window.get('manual_end')
            and tail_recording.get(FINISH_RECORDING_FIELD)
            and tail_recording.get('v3_manual_end')
            else []
        ),
        *(
            recordings[rid]
            for rid in row['v3_recording_ids']
            if recordings.get(rid, {}).get(FINISH_WINDOW_FIELD) == cid and recordings[rid].get('v3_manual_end')
        ),
    ]
    if manual_end and (finish_sources or prior.get(FINISH_WINDOW_FIELD) == cid):
        row[FINISH_WINDOW_FIELD] = cid
        # The Finish stamp follows the cut to the card that shows it, once: a row keeps the first stamp it got.
        stamps = [
            stamp
            for source in finish_sources
            if isinstance(stamp := source.get(FINISH_STAMP_FIELD), dict) and stamp.get('path') != FINALIZATION_JOB_PATH
        ]
        if stamps and not row.get(FINISH_STAMP_FIELD):
            row[FINISH_STAMP_FIELD] = stamps[0]
    if manual_end and window.get('manual_end') and not row.get(FINISH_STAMP_FIELD):
        source_id = native_binding['recording_id'] if native_binding else window.get('_finalization_finish_source')
        stamp = recordings.get(source_id, {}).get(FINISH_STAMP_FIELD)
        if isinstance(stamp, dict) and stamp.get('path') == FINALIZATION_JOB_PATH:
            row[FINISH_STAMP_FIELD] = {**stamp, 'recording_id': source_id}
    row['_v3_claims'] = claims
    if retained or window.get('_held_provisional'):
        for rid in row['v3_recording_ids']:
            if rid not in claims:
                held = {
                    (c['start'], c['end'])
                    for c in recordings.get(rid, {}).get('claims') or []
                    if c['conversation_id'] == cid
                }
                if held:
                    claims[rid] = [{'start': a, 'end': b} for a, b in sorted(held)]
    if window['finished']:
        row.pop(policy.LIVE_SUMMARY_FIELD, None)
    row.pop('updated_at', None)
    return row


def unavailable_preview(row, recordings):
    """Settle an unprojectable preview without releasing any of its old audio claims."""
    return {
        **row,
        'status': 'completed',
        'tile_state': 'done',
        'home_hidden': True,
        'home_hidden_reason': 'source_unavailable',
        'v3_unlocked': False,
        'v3_process_pending': False,
        '_v3_claims': {
            rid: [
                {'start': claim['start'], 'end': claim['end']}
                for claim in recordings.get(rid, {}).get('claims') or ()
                if claim['conversation_id'] == row['id']
            ]
            for rid in row.get('v3_recording_ids') or ()
        },
    }


def _segment_keys(row):
    segments = row.get('transcript_segments') or []
    keys = {
        (s.get('id'), s.get('start'), s.get('end'), None if s.get('id') is not None else s.get('text'))
        for s in segments
    }
    # A segment the batch final pass split is still published: its pieces span the original timing.
    keys.update((line['id'], line['start'], line['end'], None) for line in unsplit_lines(segments))
    return keys


def _holds_line(row, line, keys=None):
    """The row published this exact segment (id and timing, or text when it has no id)."""
    if not (row['started_at'] <= line['start'] and line['end'] <= row['finished_at']):
        return False
    segment_id = line['segment'].get('id')
    start = (line['start'] - row['started_at']).total_seconds()
    end = (line['end'] - row['started_at']).total_seconds()
    text = None if segment_id is not None else line['segment'].get('text')
    return (segment_id, start, end, text) in (keys if keys is not None else _segment_keys(row))


class Ownership:
    """Who owns each planned line: one rule for the two-hour cap and ``preserve_finished_windows``.

    1. Exact hold first, across every loaded row (locked, then open): the row published this segment
       (id and timing, or text without an id). A row that names the line's recording in
       ``v3_recording_ids`` wins over a legacy row that names none.
    2. Only when no row holds it exactly: containment on the line's own recording, locked rows first
       (``_contains_line``: inside the row's window and its audio claim, or its window alone when the
       recording keeps no claims). A revised turn (new id, same audio) stays with its row.

    A deleted locked row (a tombstone) still owns its lines, so routing keeps the deleted speech in its
    own window (the builder skips it) and it never joins the valid speech either side. The cap never
    reuses a tombstone's cut (``locked_run_end``).
    """

    def __init__(self, existing, recordings=None, *, cuts=(), silence_gap=SILENCE):
        rows = [
            row
            for row in (existing or {}).values()
            if row.get('started_at')
            and row.get('finished_at')
            and not (row.get('v3_refined') and row.get('v3_claims_transferred_to'))
            # Tombstones count only where they are locked, as finished windows always did.
            and not (row.get('deleted') and is_unlocked(row))
        ]
        self.rows = [r for r in rows if not is_unlocked(r)] + [r for r in rows if is_unlocked(r)]
        self.tombstone_ids = {r['id'] for r in self.rows if r.get('deleted')}
        self.locked_ids = {r['id'] for r in self.rows if not is_unlocked(r)} - self.tombstone_ids
        self.released: set[str] = set()  # open rows past a hard limit: no stored extent or outline protection
        self._keys = {r['id']: _segment_keys(r) for r in self.rows}
        self._claims: dict[str, Any] = {}
        for rid, recording in (recordings or {}).items():
            if recording.get('claims') is None:
                continue
            by_row = self._claims.setdefault(rid, {})
            for claim in recording['claims']:
                by_row.setdefault(claim['conversation_id'], []).append((claim['start'], claim['end']))
        self._seen: dict[int, tuple[Any, Any]] = {}
        # Reliability experiment end_open_conversation: the End is the key. A locked row the person ended
        # carries the instant of that End (``CUT_FIELD``, written only with the experiment on) and is the one
        # conversation of that End, so it owns the unclaimed speech of the stretch the End closed, whenever
        # that speech lands and in whatever order: from ``_floor`` (the start of the stretch as far as the
        # loaded rows and Ends bound it) up to the End, stopping at the next row's start. That covers audio
        # the phone was still holding at End, a unit that lands after a later one, and the stored text of a
        # row written from live words (v3/end_record.py), which was timed by those words and has no line of
        # its own yet. Without the field (the baseline) every row's reach is its own window.
        self._reach: dict[str, Any] = {}
        self._reach_from: dict[str, Any] = {}
        ended = [row for row in self.rows if ended_by_owner(row) and row['id'] in self.locked_ids]
        # Historical duplicates may carry the same End. Unclaimed speech goes to the earliest End
        # that could own it, then to its first conversation, independently of the store's load order.
        self._ended = sorted(ended, key=lambda row: (row[CUT_FIELD], row['started_at'], row['id']))
        starts = sorted(r['started_at'] for r in self.rows) if ended else []
        for row in ended:
            cut = row[CUT_FIELD]
            later = next((s for s in starts if s > row['started_at'] and s >= row['finished_at']), None)
            self._reach[row['id']] = cut if later is None else min(cut, later)
            self._reach_from[row['id']] = self._floor(row, cuts, silence_gap)

    def _floor(self, row, cuts, silence_gap):
        """Where the reach of a row its owner ended starts: at most ``silence_gap`` before its start (speech
        can land from before the first line or live word the row was built on; a longer pause is another
        conversation), and never before the previous End or the end of a conversation that started earlier.
        Never after its own start."""
        cut, start = row[CUT_FIELD], row['started_at']
        bounds = [start - silence_gap]
        bounds.extend(other for other in cuts if other < cut)
        # The Ends the pass read may not go back that far (they start at its earliest recording): a loaded
        # conversation an earlier End closed carries that End itself.
        bounds.extend(r[CUT_FIELD] for r in self.rows if r is not row and ended_by_owner(r) and r[CUT_FIELD] < cut)
        bounds.extend(r['finished_at'] for r in self.rows if r is not row and r['started_at'] < start)
        return min(start, max(bounds))

    def owner_of(self, line):
        cached = self._seen.get(id(line))
        if cached is None or cached[0] is not line:
            cached = self._seen[id(line)] = (line, self._owner(line))
        return cached[1]

    def _owner(self, line):
        rid = line['conversation_id']
        exact = [row for row in self.rows if _holds_line(row, line, self._keys[row['id']])]
        sourced = next((row for row in exact if rid in (row.get('v3_recording_ids') or ())), None)
        if sourced is not None:
            return sourced
        legacy = next((row for row in exact if not row.get('v3_recording_ids')), None)
        if legacy is not None:
            return legacy
        claims = self._claims.get(rid)
        owner = next(
            (r for r in self.rows if _contains_line(r, line, None if claims is None else claims.get(r['id'], ()))),
            None,
        )
        if owner is None and self._reach:
            # The stretch an End closed: before that End, from the row's floor. Unclaimed speech only: no
            # other conversation's stored claim of its recording overlaps the line. The row's own claim
            # never keeps it from a line it reaches (a later piece can re-time a turn across the claim's
            # edge).
            taken = {
                cid
                for cid, spans in (claims or {}).items()
                if any(a < line['end'] and line['start'] < b for a, b in spans)
            }
            owner = next(
                (
                    r
                    for r in self._ended
                    if self._reach_from[r['id']] <= line['start'] < self._reach[r['id']] and not taken - {r['id']}
                ),
                None,
            )
        return owner

    def locked_run_end(self, lines, offset):
        """The index after the run of lines one locked row owns from ``offset``; None when it is unowned."""
        owner = self.owner_of(lines[offset])
        if owner is None or owner['id'] not in self.locked_ids:
            return None
        for i in range(offset + 1, len(lines)):
            if self.owner_of(lines[i]) is not owner:
                return i
        return len(lines)


def _contains_line(row, line, spans):
    inside_window = row['started_at'] <= line['start'] and line['end'] <= row['finished_at']
    if not inside_window:
        return False
    if spans is None or any(a <= line['start'] and line['end'] <= b for a, b in spans):
        return True
    # A previous pass may have published this segment with a clipped audio claim.
    # Its original timing and id still identify the segment on retry.
    if not any(a < line['end'] and line['start'] < b for a, b in spans):
        return False
    return _holds_line(row, line)


def _absorbing(owner, now, *, burst=False):
    """A published finished card that may take late speech: never a deleted or discarded one (its speech stays
    gone), never one still open (``is_unlocked``: ordinary planning and the size check own its extent), and only
    while its first late notes rewrite is available, unless ``burst``: a later burst still appends its transcript
    (``late_absorb``), and its notes are rewritten at most twice after publish (``late_absorb.late_rewrite``)."""
    if owner is None or owner.get('deleted') or owner.get('discarded') or is_unlocked(owner):
        return False
    ended = owner.get('finished_at')
    fresh = now is None or (ended is not None and timedelta(0) <= now - ended <= timedelta(days=1))
    return (burst or owner.get('v3_rewrites', 0) == 0) and fresh


def _absorb_unowned(owners, now=None, lines=None, recordings=None):
    """Late speech before or inside a published card of one planned window joins it (``late_absorb``). The outline
    planned the window as one conversation; speech after its last published line is the live continuation."""
    return absorb_unowned(owners, now, lines, recordings, absorbing=_absorbing)


def _fragment(window, lines):
    """``window`` cut down to the unowned ``lines`` around published cards. It keeps the window's name only when that
    topic starts on its lines; else it takes its own first topic's, or stays unnamed until its notes."""
    if len(lines) == len(window['lines']) or TOPICS_FIELD not in window or not outline_tail_bleed_guard_enabled():
        return {**window, 'lines': lines}
    topics = section_clip.own(window[TOPICS_FIELD], lines)
    if any(topic.get('title') == window['title'] for topic in topics):
        return {**window, 'lines': lines}
    named = topics[0] if topics else {}
    blank = {'title': '', 'line': '', 'people': [], 'emoji': '💬'}
    return {**window, 'lines': lines, **{key: named.get(key) or value for key, value in blank.items()}}


def crosses_deleted(source, start, end):
    return any(start < utc(span['end']) and utc(span['start']) < end for span in source.get('deleted_spans') or ())


def _recovery_owner(lines, owners, recordings, existing, silence_gap, cuts):
    """Extend a single reciprocal owner only within this planned stretch."""
    rid = lines[0]['conversation_id']
    source = (recordings or {}).get(rid, {})
    candidates = source.get('_v3_recovery_owners')
    if not candidates or not all(
        line['conversation_id'] == rid and source['started_at'] <= line['start'] <= line['end'] <= source['finished_at']
        for line in lines
    ):
        return None
    start, end = lines[0]['start'], max(line['end'] for line in lines)
    # A distant sibling may have arrived first. Test each card against the same
    # stretch boundaries, even when the new words start just past its claim.
    matches = []
    for cid in candidates:
        row = existing.get(cid)
        if not row or any(owner and owner['id'] != cid for owner in owners):
            continue
        left, right = row['started_at'], row['finished_at']
        lo, hi = min(left, start), max(right, end)
        if max(start - right, left - end) >= silence_gap or hi - lo > CAP:
            continue
        if ended_by_owner(row) and any(line['start'] >= row[CUT_FIELD] for line in lines):
            continue
        if any(lo < cut <= max(left, start) for cut in cuts or ()):
            continue
        if crosses_deleted(source, lo, hi):
            continue
        if any(c['conversation_id'] != cid and lo < c['end'] and c['start'] < hi for c in source['claims']):
            continue
        matches.append(cid)
    return matches[0] if len(matches) == 1 else None


def preserve_finished_windows(
    planned,
    existing,
    recordings=None,
    *,
    protect_provisional=False,
    silence_gap=SILENCE,
    owner_cuts=(),
    ownership=None,
    held=(),
    absorb_late=False,
    now=None,
):
    """Late speech cannot move a published finished conversation's boundaries.

    ``ownership``: the plan's ``Ownership`` (the one the two-hour cap used); built here when omitted.
    ``absorb_late``: the live builder passes True (re-derive and backfill never absorb): while
    ``absorb_late_speech_enabled``, late speech planned before or inside a published card joins it
    (``_absorb_unowned``).
    """
    finished = [
        row
        for row in existing.values()
        if not is_unlocked(row)
        and row.get('started_at')
        and row.get('finished_at')
        and not (row.get('v3_refined') and row.get('v3_claims_transferred_to'))
    ]
    # When an updated outline joins multiple provisional owners, retain their
    # custody independently until lock and ordinary merge-only refinement.
    provisional = set()
    if protect_provisional:
        open_rows = [row for row in existing.values() if row.get('v3_unlocked') and not row.get('deleted')]
        for window in planned:
            left = window['lines'][0]['start']
            right = max(line['end'] for line in window['lines'])
            overlaps = [row for row in open_rows if left < row['finished_at'] and row['started_at'] < right]
            if len(overlaps) > 1:
                provisional.update(row['id'] for row in overlaps)
        finished.extend(row for row in open_rows if row['id'] in provisional)
    # A protected open card an outline cut falls inside (``_keep_published``) keeps its own lines the same way.
    held_open = [existing[rid] for rid in held if rid in existing and rid not in provisional]
    provisional.update(row['id'] for row in held_open)
    finished.extend(held_open)
    protected = {r['id'] for r in finished}
    published_ids = set()
    published = {}
    for rid, recording in (recordings or {}).items():
        if recording.get('claims') is None:
            continue
        for claim in recording['claims']:
            if claim['conversation_id'] in protected:
                span = (claim['start'], claim['end'])
                published.setdefault(rid, {}).setdefault('claims', []).append(span)
                published_ids.add(claim['conversation_id'])
    for row in finished:
        for p in row.get('recording_pieces') or []:
            published_ids.add(row['id'])
            files = published.setdefault(p['recording_id'], {}).setdefault('files', {})
            files.setdefault(p['audio_file_id'], []).append((p['start'], p['end']))
    ownership = ownership if ownership is not None else Ownership(existing, recordings)
    retained, fresh = {}, []
    published_partitions = set()
    fresh_metadata = {'_published': published, '_published_ids': published_ids}
    absorb = absorb_late and absorb_late_speech_enabled()
    for window in planned:
        # ``gap_recordings``: the recordings of the open late run; ``crossed``: the recordings of protected lines
        # skipped while it was open.
        gaps, gap_recordings, crossed = [], set(), set()
        together = window.get('_keep_unmatched_together')

        def flush():
            nonlocal gaps
            fresh.append(
                {
                    **_fragment(window, gaps),
                    **fresh_metadata,
                    'manual_end': False,
                    'native_manual_end': False,
                    'finished': True,
                }
            )
            gaps = []
            gap_recordings.clear()
            crossed.clear()

        partition = window.get('_stretch_partition')
        owners = []
        for line in window['lines']:
            # The same owner the two-hour cap saw (Ownership). Only a protected owner retains the
            # line; one an open row owns stays in the planned window that row continues.
            owner = ownership.owner_of(line)
            owners.append(owner if owner is not None and owner['id'] in protected else None)
        # Only the first planned window can extend a notice. Assigning the entire
        # recording before planning would override pauses, manual Ends and the cap.
        absorbed = set()
        cid = _recovery_owner(window['lines'], owners, recordings, existing, silence_gap, owner_cuts)
        if cid in protected and cid not in retained:
            owners = [existing[cid]] * len(owners)
            absorbed.add(cid)
        if absorb and any(owners):
            filled = _absorb_unowned(owners, now, window['lines'], recordings)
            if recordings and not window.get('manual_end'):
                receipt_copy.assign(filled, window['lines'], recordings, ownership, lambda row: _absorbing(row, now))
                late_sync.extend_tail(
                    filled,
                    window['lines'],
                    recordings,
                    existing,
                    ownership,
                    eligible=lambda row: _absorbing(row, now),
                    burst_eligible=lambda row: _absorbing(row, now, burst=True),
                    reach=ABSORB_REACH,
                    cap=CAP,
                )
            absorbed |= {owner['id'] for before, owner in zip(owners, filled) if before is None and owner is not None}
            owners = filled
        for line, owner in zip(window['lines'], owners):
            if partition is not None and partition not in published_partitions:
                spans = published.get(line['conversation_id'], {}).get('claims', ())
                if owner or any(a < line['end'] and line['start'] < b for a, b in spans):
                    published_partitions.add(partition)
            rid = line['conversation_id']
            if owner:
                # A protected line of a recording the late run holds ends it. Another recording's line is concurrent
                # speech: closing the run there shredded a late file into one card per turn.
                if gaps and not together:
                    if rid in gap_recordings:
                        flush()
                    else:
                        crossed.add(rid)
                target = retained.setdefault(
                    owner['id'],
                    {
                        **window,
                        'lines': [],
                        'finished': owner['id'] not in provisional,
                        '_held_provisional': owner['id'] in provisional,
                        '_defer_lock': owner['id'] in provisional and window.get('_defer_lock', False),
                        'manual_end': False,
                        'native_manual_end': False,
                        'title': owner.get('structured', {}).get('title', ''),
                        'kind': owner.get('outline_kind') or owner.get('kind', 'conversation'),
                        'emoji': owner.get('structured', {}).get('emoji', '💬'),
                        'existing_id': owner['id'],
                    },
                )
                target.pop('_stretch_words', None)
                target['lines'].append(line)
                if owner['id'] in absorbed:
                    target['_absorbed_late'] = True
                target['finished'] = target['finished'] or window['finished']
                if not window.get('_defer_lock'):
                    target['_defer_lock'] = False
                if line is window['lines'][-1] and window.get('manual_end') and _takes_end(owner, line, existing):
                    target['manual_end'] = True
                    target['_finalization_finish_source'] = window.get('_finalization_finish_source')
                    if line is window.get('_native_manual_tail'):
                        target['_native_manual_tail'] = line
                        target['native_manual_end'] = True
            else:
                # Unowned speech of a recording whose protected line the run crossed is past that card on its own
                # recording (the live continuation): the late run ends before it and never stretches across the card.
                if gaps and not together and rid in crossed:
                    flush()
                gaps.append(line)
                gap_recordings.add(rid)
        if gaps:
            # Only a fragment reaching the original window's final line can stay open.
            reaches_end = gaps[-1] is window['lines'][-1]
            fresh.append(
                {
                    **_fragment(window, gaps),
                    **fresh_metadata,
                    'manual_end': bool(window.get('manual_end') and reaches_end),
                    'native_manual_end': bool(window.get('native_manual_end') and reaches_end),
                    'finished': window['finished'] or not reaches_end,
                }
            )
    # Even a separate fresh topic in the same stretch cannot qualify on published speech.
    for window in fresh:
        if window.get('_stretch_partition') in published_partitions:
            window.pop('_stretch_words', None)
    windows = sorted([*retained.values(), *fresh], key=lambda w: w['lines'][0]['start'])
    open_windows = [window for window in windows if not window['finished']]
    for window in open_windows[:-1]:
        window['finished'] = True
    return windows
