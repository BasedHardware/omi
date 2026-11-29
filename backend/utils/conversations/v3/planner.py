"""Boundary and late-speech policy for derived conversations."""

from config.conversations_v3 import transcript_size_cap_enabled
from utils.conversations.v3.finish_stamp import FINALIZATION_JOB_PATH
from utils.conversations.v3.live import FINISH_RECORDING_FIELD, FINISH_STAMP_FIELD, FINISH_WINDOW_FIELD
from utils.conversations.v3 import policy, visibility
from utils.conversations.v3.outline import SILENCE, playback_origin, sitdown as is_sitdown
from utils.conversations.v3.word_floor import text_word_count

import base64
import json
import logging
import random
import zlib

from collections.abc import Iterator
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5
from difflib import SequenceMatcher
from itertools import groupby
from typing import Any
from utils.conversations.final_pass_split import unsplit_lines
from utils.conversations.speaker_grouping_storage import FIELD as GROUPING_SIDECAR, protect_segments

CAP = timedelta(hours=2)
TRANSCRIPT_BUDGET = 900 * 1024
# A window the estimate would cut stays whole when its probed stored field is at most this. The probe is a
# pre-routing estimate (custody routing can restore dropped evidence), so the reconcile pass also checks the
# real row before it writes and falls back to the estimate's cuts (service._gate_overflow).
REAL_SIZE_BUDGET = 384 * 1024
# Real-size probes per stretch per planning pass, and the longest window probed; beyond either, main's cut.
PROBE_LIMIT = 2
PROBE_MAX_LINES = 2000
# Shadow-prediction expiry inside a probe copy: a fixed value (same length as a live one) keeps the probe
# independent of wall time.
PROBE_NOW = 1_800_000_000.123456
# Stretch keys whose windows a gate kept whole where the estimate alone would cut (a frozenset on a window).
SIZE_GATE_FIELD = '_size_gate'
_GATE = '_size_probe'
logger = logging.getLogger(__name__)


def _transcript_bytes(line):
    # The write codec compresses JSON and may hex-encode and base64-encrypt
    # it (8/3 expansion). Budget without assuming any compression savings.
    segment = {**line['segment'], 'start': 0.0, 'end': 0.0}
    return 3 * (len(json.dumps(segment)) + 64)


def _stored_transcript_bytes(lines):
    """Length of the inline ``transcript_segments`` field the derived-row writer stores for these lines.

    The real ``protect_segments`` runs strictly on a deep copy (speaker provenance moves into encrypted
    sidecars; any failure but capacity raises), then zlib JSON and the enhanced length
    ``4 * ceil((2C + 28) / 3)``, the larger encoding, for every row. Sidecar ciphertext is replaced by
    same-length seeded filler and shadow expiries are fixed, so the measure depends only on the lines. A
    capacity drop can still under-measure a subset; the real row check before the write covers that.
    """
    start = lines[0]['start']
    segments = []
    for line in lines:
        segment = deepcopy(line['segment'])
        segment.update(start=(line['start'] - start).total_seconds(), end=(line['end'] - start).total_seconds())
        segments.append(segment)
    protect_segments(segments, 'v3-transcript-size-probe', probe=True, now=PROBE_NOW)
    for segment in segments:
        sidecar = segment.get(GROUPING_SIDECAR)
        if isinstance(sidecar, str):
            filler = random.Random(f"{segment.get('id')}:{len(sidecar)}").randbytes(len(sidecar))
            segment[GROUPING_SIDECAR] = base64.b64encode(filler).decode()[: len(sidecar)]
    compressed = len(zlib.compress(json.dumps(segments).encode('utf-8')))
    return 4 * -(-(2 * compressed + 28) // 3)


def _line_key(line):
    return line['conversation_id'], line['segment'].get('id'), line['start']


class SizeGate:
    """One stretch's real-size gate for a planning pass.

    At most ``PROBE_LIMIT`` distinct windows (exact line keys) per stretch per planning pass; asking for
    the same window again (cohesion's second ``_capped`` call) is free. ``memo`` (line keys -> fits) is
    shared with a re-plan, which asks the same windows in the same order, so it repeats each decision
    without encoding again. ``waived`` records that the gate kept a window whole where the estimate alone
    would cut. A disabled gate, an over-long window or a spent budget says no.
    """

    def __init__(self, key, memo, *, enabled=True):
        self.key, self.memo, self.enabled = key, memo, enabled
        self.asked, self.waived = set(), False

    def fits(self, lines):
        if not self.enabled or not lines or len(lines) > PROBE_MAX_LINES:
            return False
        key = tuple(map(_line_key, lines))
        if key not in self.asked:
            if len(self.asked) >= PROBE_LIMIT:
                return False
            self.asked.add(key)
        if key not in self.memo:
            try:
                size = _stored_transcript_bytes(lines)
            except Exception:
                size = 0  # Any failed measure keeps the estimate's cut.
            self.memo[key] = 0 < size <= REAL_SIZE_BUDGET
        return self.memo[key]


def _time_cut(lines, offset):
    # The end of the window starting at ``offset`` that only the two-hour cap would cut.
    limit = lines[offset]['start'] + CAP
    latest = lines[offset]['end']
    for i in range(offset + 1, len(lines)):
        if latest > limit:
            return i - 1
        latest = max(latest, lines[i]['end'])
    return len(lines) - 1 if latest > limit else len(lines)


def word_count(lines):
    return sum(text_word_count(line.get('text') or '') for line in lines)


def late_rewrite(*, previous_words, new_words, ended_at, now, rewrites):
    return (
        rewrites == 0
        and new_words > 0
        and timedelta(0) <= now - ended_at <= timedelta(days=1)
        and (new_words >= 100 or new_words >= previous_words * 0.1)
    )


def _capped(lines, sections=(), ownership=None, *, size_cap=False, gate=None):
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
    """
    parts, offset = [], 0
    sizes = list(map(_transcript_bytes, lines)) if size_cap else []
    remaining = sum(sizes)
    # The estimate cuts; ``gate`` (a ``SizeGate``) may keep a window it would cut whole if it stores small.
    while remaining > TRANSCRIPT_BUDGET or max(line['end'] for line in lines[offset:]) - lines[offset]['start'] > CAP:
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
        sized = size_cap
        for i in range(offset + 1, len(lines)):
            if latest > limit:
                break
            cut = i
            next_size = sizes[i] if size_cap else 0
            if sized and size + next_size > TRANSCRIPT_BUDGET:
                if gate is None or not gate.fits(lines[offset : _time_cut(lines, offset)]):
                    logger.info('event=v3_transcript_size_cap_split')
                    break
                gate.waived = True
                sized = False
            size += next_size
            latest = max(latest, lines[i]['end'])
        else:
            if size_cap and not sized and latest <= limit:
                break  # the stored rest fits: only the estimate was over the budget
        if cut is None and len(lines) - offset == 1 and latest <= limit:
            break  # a source segment is atomic
        if cut is None:
            raise ValueError('single_transcript_segment_exceeds_two_hours')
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
    for index, entry in enumerate(entries):
        joinable = entry['kind'] == 'conversation' or (
            entry['kind'] == 'voice_work'
            and counts[entry['first_line']] < visibility.MIN_HOME_WORDS
            and 0 < index < len(entries) - 1
            and entries[index - 1]['kind'] == 'conversation'
            and entries[index + 1]['kind'] == 'conversation'
        )
        if joinable and runs and runs[-1][-1].get('_sitdown_joinable') and not _different_people(runs[-1][-1], entry):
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


def _cohesive_manual_group(group):
    return group.get('after_manual_end') or group.get(
        'legacy_manual_end', group.get('manual_end') and not group.get('native_manual_end')
    )


def _cohesive_groups(
    groups, outlines, sitdown=False, ownership=None, *, size_cap=False
) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]]]]:
    for group, entries in zip(groups, outlines):
        if not entries:
            continue
        manual = _cohesive_manual_group(group)
        cut_points = [entry['first_line'] - 1 for entry in entries]
        cut_points.extend(
            section['first_line'] - 1
            for entry in entries
            for section in entry.get('sections') or []
            if isinstance(section.get('first_line'), int)
        )
        parts = _capped(group['lines'], cut_points, ownership, size_cap=size_cap, gate=group.get(_GATE))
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


def windows(
    groups,
    outlines,
    *,
    cohesion=False,
    silence_gap=SILENCE,
    defer_topic_lock=False,
    ownership=None,
    gate_memo=None,
    ungated=frozenset(),
):
    """``ownership``: an ``Ownership`` over the loaded rows; the two-hour cap reuses locked rows' cuts.

    ``gate_memo`` (a dict) turns on the real-size gate, only for a caller that checks every gated row
    before writing it: each window it widened carries ``SIZE_GATE_FIELD`` (its stretch keys), and a
    stretch whose key is in ``ungated`` gets exactly the estimate's cuts.
    """
    result = []
    sitdown = is_sitdown(silence_gap)
    size_cap = transcript_size_cap_enabled()
    if size_cap and gate_memo is not None:
        gated: list[dict[str, Any]] = [
            {**group, _GATE: SizeGate(key, gate_memo, enabled=key not in ungated)}
            for group in groups
            for key in [stretch_key(group)]
        ]
        groups = gated
    pairs = (
        _cohesive_groups(groups, outlines, sitdown, ownership, size_cap=size_cap) if cohesion else zip(groups, outlines)
    )
    for group, entries in pairs:
        first_result = len(result)
        gate = group.get(_GATE)
        touched = []
        native_tail = (
            group['lines'][-1] if group.get('native_manual_end') and not group.get('legacy_manual_end') else None
        )
        if len(entries) > 1 and _cohesive_manual_group(group):
            entries = _as_sections(entries)
        for index, entry in enumerate(entries):
            begin = entry['first_line'] - 1
            end = entries[index + 1]['first_line'] - 1 if index + 1 < len(entries) else len(group['lines'])
            lines = group['lines'][begin:end]
            sections = [
                s['first_line'] - 1 - begin for s in entry.get('sections', []) if isinstance(s.get('first_line'), int)
            ]
            capped = _capped(lines, sections, ownership, size_cap=size_cap, gate=gate)
            for part_index, part in enumerate(capped):
                candidate = {
                    **entry,
                    'lines': part,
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
                over = bool(
                    prior
                    and size_cap
                    and entry.get('resumes_previous')
                    and sum(map(_transcript_bytes, (*prior['lines'], *part))) > TRANSCRIPT_BUDGET
                )
                mergeable = bool(
                    prior
                    and (not (cohesion or group.get('after_window_cap')) or len(result) > first_result)
                    and entry.get('resumes_previous')
                    and not prior.get('manual_end')
                    and prior['kind'] == candidate['kind']
                    and prior.get('people') == candidate.get('people')
                    and max(timedelta(0), part[0]['start'] - max(line['end'] for line in prior['lines'])) < silence_gap
                    and max(max(line['end'] for line in prior['lines']), max(line['end'] for line in part))
                    - prior['lines'][0]['start']
                    <= CAP
                )
                # Probe only a merge every other rule allows.
                waived = bool(prior and over and mergeable and gate is not None and gate.fits([*prior['lines'], *part]))
                if over and not waived:
                    # The size budget, not the outline, keeps this resumed topic a separate card.
                    logger.info('event=v3_transcript_size_cap_split')
                if prior is not None and mergeable and (not over or waived):
                    if waived and gate is not None:
                        gate.waived = True
                    touched.append(prior)
                    if cohesion:
                        prior['sections'] = _as_sections([prior, candidate], primary=prior)[0]['sections']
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
                    touched.append(candidate)
        if gate is not None and gate.waived:
            for window in touched:
                window[SIZE_GATE_FIELD] = window.get(SIZE_GATE_FIELD, frozenset()) | {gate.key}
    return result


def stretch_key(group):
    """A stretch's gate key: its first line's identity."""
    return _line_key(group['lines'][0])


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


def ending_cut(finished_at, cuts, silence_gap):
    """The owner-level cut that ends a stretch whose last speech is ``finished_at``; None when none does.

    The same test ``outline.stretches`` applies: the first cut at or after the last speech, and only
    while the stretch is still open at that cut (less than ``silence_gap`` after its last speech).
    """
    cut = next((c for c in sorted(cuts or ()) if c >= finished_at), None)
    return cut if cut is not None and cut - finished_at < silence_gap else None


def build(uid, window, recordings, existing=None, *, allocated=None, manual_end_home_visible=True):
    lines = window['lines']
    start, end = lines[0]['start'], max(line['end'] for line in lines)
    if existing and (not is_unlocked(existing) or window.get('_held_provisional')):
        held_end = end
        start, end = existing['started_at'], existing['finished_at']
        if isinstance(existing.get(CUT_FIELD), datetime) and existing.get('manual_end'):
            # Experiment end_open_conversation: speech from before the End that landed late is inside
            # this conversation, so its end follows that speech (it started before the stored cut).
            end = max(end, held_end)
    cid = existing['id'] if existing else str(uuid5(NAMESPACE_URL, f'v3:{uid}:{start.isoformat()}'))
    first = recordings[lines[0]['conversation_id']]
    segments = []
    for line in lines:
        segment = deepcopy(line['segment'])
        segment.update(start=(line['start'] - start).total_seconds(), end=(line['end'] - start).total_seconds())
        segments.append(segment)
    pieces, files, claims = [], [], {}
    published = window.get('_published', {})
    retained = existing and not is_unlocked(existing)
    for rid in dict.fromkeys(line['conversation_id'] for line in lines):
        recording = recordings[rid]
        owned = [line for line in lines if line['conversation_id'] == rid]
        left, right = min(l['start'] for l in owned), max(l['end'] for l in owned)
        occupied = published.get(rid, {})
        held = [(c['start'], c['end']) for c in recording.get('claims') or [] if c['conversation_id'] == cid]
        if (retained or window.get('_held_provisional')) and held:
            spans = sorted(set(held))
        else:
            blocked_claims = [*occupied.get('claims', ()), *(allocated or {}).get(rid, ())]
            spans = list(_unowned_spans(left, right, blocked_claims))
            if left == right and not any(a <= left < b for a, b in blocked_claims):
                spans = [(left, right)]
        claims[rid] = [{'start': a, 'end': b} for a, b in spans]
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
    if existing is not None and retained:
        # Finished copies own user edits and mixed-source merge speech. Append
        # new recorded lines rather than rebuilding away those edits/windows.
        old_segments = deepcopy(existing.get('transcript_segments') or [])
        keys = {(s.get('id'), s.get('start'), s.get('end')) for s in old_segments}
        # A line the batch final pass split is still present: by its id and span, or by its pieces' joined text.
        whole_lines = unsplit_lines(old_segments)
        keys.update((line['id'], line['start'], line['end']) for line in whole_lines)
        comparable = old_segments + whole_lines

        def already_present(segment):
            if (segment.get('id'), segment.get('start'), segment.get('end')) in keys:
                return True
            text = ' '.join(segment.get('text', '').casefold().split())
            # Same words are a duplicate only when they overlap the stored line in time; a speaker
            # repeating a sentence a few seconds later is new speech.
            return any(
                segment['start'] <= old.get('end', old['start']) + 2
                and segment.get('end', segment['start']) >= old['start'] - 2
                and (
                    text == ' '.join(old.get('text', '').casefold().split())
                    or (
                        len(text.split()) >= 6
                        and SequenceMatcher(None, text, ' '.join(old.get('text', '').casefold().split())).ratio()
                        >= 0.92
                    )
                )
                for old in comparable
            )

        segments = old_segments + [s for s in segments if not already_present(s)]
        segments.sort(key=lambda s: s['start'])
        previous_pieces = existing.get('recording_pieces') or []
        if existing.get('v3_refined'):
            pieces = nonoverlapping_pieces([*previous_pieces, *pieces])
        else:
            pieces.extend(piece for piece in previous_pieces if piece not in pieces)
        known_files = {af['id'] for af in files}
        files.extend(af for af in existing.get('audio_files') or [] if af['id'] not in known_files)
    prior = existing or {}
    structured = prior.get('structured', {})
    preview = bool(window.get('_title_preview') or prior.get('v3_unlocked'))
    title_locked = bool(prior.get('title_locked') and (not preview or prior.get('user_title')))
    title = (prior.get('user_title') if preview else None) or (
        structured.get('title') if title_locked else window['title']
    )
    # Carry the title-only preview through new speech until an outline or user title wins.
    keep_live_title = prior.get(policy.LIVE_TITLE_STATE) == 'published' and not window['finished'] and not title
    if keep_live_title:
        title = structured.get('title')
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
    words = window['_stretch_words'] if '_stretch_words' in window else word_count(segments)
    if (
        existing is not None
        and retained
        and window.get('_stretch_partition') is not None
        and existing.get('home_hidden') is False
        and existing.get('home_hidden_reason') in {'conversation', 'wearer_recognition_uncertain'}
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
        manual_end_home_visible=manual_end_home_visible and bool(legacy_manual_end),
    )
    row: dict[str, Any] = {
        **(existing or {}),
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
        'private_cloud_sync_enabled': bool(first.get('private_cloud_sync_enabled')),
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
            **(existing or {}).get('structured', {}),
            'title': title or '',
            'overview': (window['line'] if preview else structured.get('overview')) or window['line'],
            'emoji': structured.get('emoji') if title_locked else window.get('emoji', '💬'),
        },
    }
    if prior.get(policy.LIVE_TITLE_STATE) == 'published' and not keep_live_title:
        row[policy.LIVE_TITLE_STATE] = 'attempted'
    if not (existing or {}).get('summary_covers_through'):
        row['structured']['sections'] = [
            {'heading': str(s.get('title') or '')[:120], 'body_markdown': ''} for s in window.get('sections') or []
        ]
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
    tail_recording = recordings[lines[-1]['conversation_id']]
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

    def __init__(self, existing, recordings=None):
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
        self._keys = {r['id']: _segment_keys(r) for r in self.rows}
        self._claims: dict[str, Any] = {}
        for rid, recording in (recordings or {}).items():
            if recording.get('claims') is None:
                continue
            by_row = self._claims.setdefault(rid, {})
            for claim in recording['claims']:
                by_row.setdefault(claim['conversation_id'], []).append((claim['start'], claim['end']))
        self._seen: dict[int, tuple[Any, Any]] = {}
        # Reliability experiment end_open_conversation: a locked row the person ended carries the instant
        # of that End (``CUT_FIELD``, written only with the experiment on). It keeps owning unclaimed speech
        # that starts before that instant, even after its last published line: audio the phone was still
        # holding at End. The reach stops at the next row's start. Without the field (the baseline) every
        # row's reach is its own window.
        self._reach: dict[str, Any] = {}
        ended = [row for row in self.rows if isinstance(row.get(CUT_FIELD), datetime)]
        starts = sorted(r['started_at'] for r in self.rows) if ended else []
        for row in ended:
            cut = row[CUT_FIELD]
            if row['id'] not in self.locked_ids or not row.get('manual_end'):
                continue
            later = next((s for s in starts if s > row['started_at'] and s >= row['finished_at']), None)
            self._reach[row['id']] = cut if later is None else min(cut, later)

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
        if (
            owner is None
            and self._reach
            # Unclaimed speech only: no stored claim of its recording overlaps the line.
            and (
                claims is None
                or not any(a < line['end'] and line['start'] < b for spans in claims.values() for a, b in spans)
            )
        ):
            # Held audio: after the ended row's last line, before the End that closed it.
            owner = next(
                (
                    r
                    for r in self.rows
                    if r['id'] in self._reach and r['finished_at'] <= line['start'] < self._reach[r['id']]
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


def preserve_finished_windows(planned, existing, recordings=None, *, protect_provisional=False, ownership=None):
    """Late speech cannot move a published finished conversation's boundaries.

    ``ownership``: the plan's ``Ownership`` (the one the two-hour cap used); built here when omitted.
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
    for window in planned:
        gaps = []
        partition = window.get('_stretch_partition')
        for line in window['lines']:
            # The same owner the two-hour cap saw (Ownership). Only a protected owner retains the
            # line; one an open row owns stays in the planned window that row continues.
            owner = ownership.owner_of(line)
            if owner is not None and owner['id'] not in protected:
                owner = None
            if partition is not None and partition not in published_partitions:
                spans = published.get(line['conversation_id'], {}).get('claims', ())
                if owner or any(a < line['end'] and line['start'] < b for a, b in spans):
                    published_partitions.add(partition)
            if owner:
                if gaps and not window.get('_keep_unmatched_together'):
                    fresh.append(
                        {
                            **window,
                            **fresh_metadata,
                            'lines': gaps,
                            'manual_end': False,
                            'native_manual_end': False,
                            'finished': True,
                        }
                    )
                    gaps = []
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
                target['finished'] = target['finished'] or window['finished']
                if not window.get('_defer_lock'):
                    target['_defer_lock'] = False
                if line is window['lines'][-1] and window.get('manual_end'):
                    target['manual_end'] = True
                    target['_finalization_finish_source'] = window.get('_finalization_finish_source')
                    if line is window.get('_native_manual_tail'):
                        target['_native_manual_tail'] = line
                        target['native_manual_end'] = True
            else:
                gaps.append(line)
        if gaps:
            # Only a fragment reaching the original window's final line can stay open.
            reaches_end = gaps[-1] is window['lines'][-1]
            fresh.append(
                {
                    **window,
                    **fresh_metadata,
                    'lines': gaps,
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
