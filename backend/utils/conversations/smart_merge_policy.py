"""Deterministic rules for folding a conversation into its predecessor.

Everything here is pure: it reads decoded conversation dicts (transcripts
already decrypted by the database adapter) and returns verdicts or write
payloads. The Firestore transaction in ``database/smart_merge.py`` calls
``absorb_payloads`` with rows it re-read inside the transaction, so every
precondition is checked against current data, not the caller's snapshot.

Partition, exclusions and gap arithmetic follow the sync bridge
(``utils/sync/live_overlap.compatible_capture`` / ``assignment.auto_mergeable`` and
``models/conversation_continuity``) so the two merge paths agree on what a
device partition and a user-managed row are.
"""

from __future__ import annotations

from utils.sync import processing_hold
from config.merge_before_processing import (
    enabled as merge_before_processing_enabled,
    already_processed,
    v3_excluded,
    v3_owned,
)
from utils.conversations.summary_delivery import present as summary_present

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional, Sequence

from config.sync_live_dedupe import sync_live_dedupe_active_for
from utils.sync.donor_dedupe import DonorDedupe, dedupe_donor, live_reference
from utils.sync.bridge_observation import bridge_observation
import config.speaker_match_scores as match_scores
from config.conversation_smart_merge import (
    ELIGIBLE_SOURCES,
    LEDGER_OVERVIEW_CHARS,
    LEDGER_TITLE_CHARS,
    MAX_FRAGMENTS,
    MAX_GAP_SECONDS,
    MAX_MERGED_SEGMENTS,
    MAX_MERGED_SPAN_SECONDS,
    MAX_STRETCH_FRAGMENTS,
    MIN_GAP_SECONDS,
    MIN_WORDS,
    STRETCH_LINK_SECONDS,
    smart_merge_flatten_enabled,
)
from database.go_conversation_purge import merged_cloud_sync
from utils.conversations.smart_merge_state import Fragment
from utils.conversations.wake_word import find_wake_word_matches
from utils.sync.clock_run import SYNC_CLOCK_RUN_FIELD
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator

SMART_MERGE_FIELD = 'smart_merge'
DECISION_FIELD = 'smart_merge_decision'
ROLE_SURVIVOR = 'survivor'
ROLE_DONOR = 'donor'

# Rows a person has curated, shared, or grouped keep their identity and content.
_USER_MANAGED_FLAGS = (
    'user_title',
    'starred',
    'folder_user_set',
    'sync_relevance_user_kept',
    'has_photos',
    'is_locked',
    'manual_speaker_assignments',
    'has_transcript_corrections',
    'capture_group',
)


class SkipReason:
    """Bounded reasons a pair never reaches Jev (metric label values)."""

    NOT_ELIGIBLE_SOURCE = 'not_eligible_source'
    NOT_CAPTURE_END = 'not_capture_end'
    CONVERSATION_NOT_ELIGIBLE = 'conversation_not_eligible'
    USER_MANAGED = 'user_managed'
    WAKE_WORD = 'wake_word'
    NO_PREDECESSOR = 'no_predecessor'
    PREDECESSOR_NOT_COMPLETED = 'predecessor_not_completed'
    PREDECESSOR_USER_ENDED = 'predecessor_user_ended'
    PREDECESSOR_REFRESH_PENDING = 'predecessor_refresh_pending'
    GAP_OUT_OF_WINDOW = 'gap_out_of_window'
    TOO_FEW_WORDS = 'too_few_words'
    SPAN_CAP = 'span_cap'
    SEGMENT_CAP = 'segment_cap'
    FRAGMENT_CAP = 'fragment_cap'
    REFRESH_UNAVAILABLE = 'refresh_unavailable'
    FLATTEN_ANCESTOR_INVALID = 'flatten_ancestor_invalid'
    FLATTEN_ANCESTOR_USER_MANAGED = 'flatten_ancestor_user_managed'
    FLATTEN_ANCESTOR_CAP = 'flatten_ancestor_cap'
    FLATTEN_CONTENT_CHANGED = 'flatten_content_changed'
    WALLCLOCK_GAP_NEGATIVE = 'wallclock_gap_negative'
    WALLCLOCK_TIME_INVALID = 'wallclock_time_invalid'
    INTERVENING_DISCARDED = 'intervening_discarded'
    V3_OWNED = 'v3_owned'


def smart_merge_state(row: Mapping[str, Any]) -> Mapping[str, Any]:
    value = row.get(SMART_MERGE_FIELD)
    return value if isinstance(value, Mapping) else {}


def is_donor(row: Mapping[str, Any]) -> bool:
    return smart_merge_state(row).get('role') == ROLE_DONOR


def revision(row: Mapping[str, Any]) -> int:
    return int(smart_merge_state(row).get('revision') or 0)


def refreshed_revision(row: Mapping[str, Any]) -> int:
    return int(smart_merge_state(row).get('refreshed_revision') or 0)


def refresh_owed(row: Mapping[str, Any]) -> bool:
    """A survivor whose transcript changed after its last completed refresh."""
    return refreshed_revision(row) < revision(row)


def partition(row: Mapping[str, Any]) -> tuple[Any, Any, bool, Any]:
    """Unknown device is its own partition, never a wildcard (same rule as sync).

    So is an estimated-clock run: its recorded gap to any other row is fiction.
    """
    return (
        row.get('source'),
        row.get('client_device_id'),
        bool(row.get('is_locked')),
        row.get(SYNC_CLOCK_RUN_FIELD),
    )


def user_managed(row: Mapping[str, Any]) -> bool:
    if any(row.get(flag) for flag in _USER_MANAGED_FLAGS):
        return True
    if row.get('visibility', 'private') not in (None, 'private'):
        return True
    external = row.get('external_data')
    return isinstance(external, Mapping) and bool(external.get('duplicate_capture_of'))


def user_ended(row: Mapping[str, Any]) -> bool:
    """The user stopped this capture themselves: a split we honor."""
    decision = row.get('relevance_decision')
    return isinstance(decision, Mapping) and decision.get('trigger') == 'client_finalize'


def has_wake_word(segments: Sequence[Mapping[str, Any]]) -> bool:
    return bool(find_wake_word_matches(segments))


def word_count(segments: Iterable[Mapping[str, Any]]) -> int:
    return sum(len(str(segment.get('text') or '').split()) for segment in segments)


def _epoch(value: Any) -> Optional[float]:
    return value.timestamp() if isinstance(value, datetime) else None


def speech_bounds(row: Mapping[str, Any], segments: Sequence[Mapping[str, Any]]) -> Optional[tuple[float, float]]:
    """Absolute first-speech start and last-speech end, as sync assignment computes them."""
    origin = _epoch(row.get('started_at'))
    starts = [float(value) for value in (s.get('start') for s in segments) if isinstance(value, (int, float))]
    ends = [float(value) for value in (s.get('end') for s in segments) if isinstance(value, (int, float))]
    if origin is None or not starts or not ends:
        return None
    return origin + min(starts), origin + max(ends)


def fragment_of(row: Mapping[str, Any]) -> Optional[Fragment]:
    from utils.conversations.recorded_time import conversation_span

    span = conversation_span(row)
    started, finished = (span.recorded_start, span.recorded_end) if span else (None, None)
    if not isinstance(started, datetime) or not isinstance(finished, datetime) or not row.get('id'):
        return None
    stored = row.get('structured')
    structured: Mapping[str, Any] = stored if isinstance(stored, Mapping) else {}
    return Fragment(
        id=str(row['id']),
        started_at=started,
        finished_at=finished,
        title=str(structured.get('title') or '')[:LEDGER_TITLE_CHARS],
        overview=str(structured.get('overview') or '')[:LEDGER_OVERVIEW_CHARS],
    )


def ledger_fragments(row: Mapping[str, Any]) -> list[Fragment]:
    """The fragments a row represents: its ledger once it absorbed any, else itself."""
    entries = smart_merge_state(row).get('fragments')
    if isinstance(entries, list) and entries:
        fragments = [Fragment.from_ledger_entry(entry) for entry in entries if isinstance(entry, Mapping)]
        return sorted((f for f in fragments if f is not None), key=lambda f: f.started_at)
    own = fragment_of(row)
    return [own] if own is not None else []


def newest_wallclock_fragment(row: Mapping[str, Any]) -> Optional[Fragment]:
    """The ledger fragment that finished last, by server wall time.

    ``started_at`` drifts on rollover generations, so the ledger's sort order
    cannot be trusted to name the newest fragment; ``finished_at`` is a server
    wall clock and does not drift. Ties resolve to the later ledger position.
    An over-budget or malformed ledger proves nothing (``None``), leaving the
    caller on the exact legacy policy — the fragment cap is never hidden by
    truncation.
    """
    entries = smart_merge_state(row).get('fragments')
    if not isinstance(entries, list) or not entries:
        return fragment_of(row)
    if len(entries) > MAX_FRAGMENTS:
        return None
    fragments = []
    for entry in entries:
        fragment = Fragment.from_ledger_entry(entry) if isinstance(entry, Mapping) else None
        if fragment is None:
            return None
        fragments.append(fragment)
    best = max(range(len(fragments)), key=lambda index: (fragments[index].finished_at, index))
    return fragments[best]


_FRAGMENT_ID = re.compile(r'[A-Za-z0-9_.:\-]{1,128}')


def valid_fragment_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_FRAGMENT_ID.fullmatch(value)) and value not in ('.', '..')


def live_recording_origin(row: Mapping[str, Any]) -> Optional[str]:
    """The client recording id proving a row is a live rollover generation.

    Live captures stamp ``external_data.recording_session_id`` per server
    generation and ``recording_origin_id`` for the client's whole recording
    (routers/listen/conversations.py). Both must be nonempty strings for the
    origin to mean anything; sync rows carry neither.
    """
    external = row.get('external_data')
    if not isinstance(external, Mapping):
        return None
    session = external.get('recording_session_id')
    origin = external.get('recording_origin_id')
    if not isinstance(session, str) or not session.strip():
        return None
    if not isinstance(origin, str) or not origin.strip():
        return None
    return origin


def fragment_segments(
    row: Mapping[str, Any], segments: Sequence[Mapping[str, Any]], fragment: Fragment
) -> list[Mapping[str, Any]]:
    """The survivor's segments that belong to one fragment (by absolute start time)."""
    origin = _epoch(row.get('started_at'))
    if origin is None:
        return list(segments)
    floor = fragment.started_at.timestamp()
    return [s for s in segments if isinstance(s.get('start'), (int, float)) and origin + float(s['start']) >= floor]


def stretch_before(a: Fragment, candidates: Iterable[Fragment]) -> list[Fragment]:
    """Up to four fragments that chain into A with gaps under 30 minutes, oldest first."""
    earlier = sorted(
        {f.id: f for f in candidates if f.id != a.id and f.started_at < a.started_at}.values(),
        key=lambda f: f.started_at,
    )
    chain: list[Fragment] = []
    head = a
    for fragment in reversed(earlier):
        if (head.started_at - fragment.finished_at).total_seconds() >= STRETCH_LINK_SECONDS:
            break
        chain.insert(0, fragment)
        head = fragment
    return chain[-MAX_STRETCH_FRAGMENTS:]


def new_conversation_skip(
    row: Mapping[str, Any], segments: Sequence[Mapping[str, Any]], *, capture_end: bool, before_processing: bool = False
) -> Optional[str]:
    """Why the just-finished conversation cannot join anything, or ``None``."""
    if row.get('source') not in ELIGIBLE_SOURCES:
        return SkipReason.NOT_ELIGIBLE_SOURCE
    if not capture_end:
        return SkipReason.NOT_CAPTURE_END
    # A merge target never becomes a donor: its own donors would outlive it
    # (the deletion purge follows one level of ``sync_merged_from``).
    if (
        row.get('status') not in ({'processing', 'completed'} if before_processing else {'completed'})
        or (before_processing and (already_processed(row) or user_ended(row)))
        or row.get('deleted')
        or row.get('discarded')
        or row.get('processing_deferred')
        or smart_merge_state(row)
        or (row.get('sync_merged_from') and not smart_merge_flatten_enabled())
        or not segments
    ):
        return SkipReason.CONVERSATION_NOT_ELIGIBLE
    if row.get('uses_custom_stt'):
        return SkipReason.REFRESH_UNAVAILABLE
    if user_managed(row):
        return SkipReason.USER_MANAGED
    if has_wake_word(segments):
        return SkipReason.WAKE_WORD
    return None


def predecessor_status_skip(row: Mapping[str, Any]) -> Optional[str]:
    """Checks that need only the projected metadata row."""
    if row.get('deleted') or row.get('discarded') or is_donor(row):
        return SkipReason.PREDECESSOR_NOT_COMPLETED
    if row.get('status') != 'completed' or row.get('processing_deferred'):
        return SkipReason.PREDECESSOR_NOT_COMPLETED
    if row.get('uses_custom_stt'):
        return SkipReason.REFRESH_UNAVAILABLE
    if user_managed(row):
        return SkipReason.USER_MANAGED
    if user_ended(row):
        return SkipReason.PREDECESSOR_USER_ENDED
    return None


@dataclass(frozen=True)
class PairCheck:
    reason: Optional[str]  # None when Jev may be asked
    gap_seconds: Optional[float] = None
    speech_gap_seconds: Optional[float] = None
    same_recording: bool = False


def check_pair(
    survivor: Mapping[str, Any],
    survivor_segments: Sequence[Mapping[str, Any]],
    new: Mapping[str, Any],
    new_segments: Sequence[Mapping[str, Any]],
    *,
    wallclock_gap: bool = False,
    last_fragment_row: Optional[Mapping[str, Any]] = None,
) -> PairCheck:
    """Full deterministic gate for (survivor, new), both decoded and current.

    With ``wallclock_gap`` the recorded/speech-gap window is replaced by the
    server wall clock, but only for a pair proven to be generations of one
    client recording: the newest-``finished_at`` ledger fragment's own row must
    carry ``external_data`` live stamps whose ``recording_origin_id`` equals
    the new row's. Any absent or mismatched proof falls back to the exact
    legacy policy; ``last_fragment_row`` supplies the fragment's decoded row
    when the newest fragment is a donor tombstone rather than the survivor.
    """
    reason = predecessor_status_skip(survivor)
    if reason is not None:
        return PairCheck(reason)
    if v3_excluded() and (v3_owned(survivor) or v3_owned(new)):
        # Rechecked on current rows inside the absorb transaction: a legacy redirect or survivor rewrite
        # would move v3 boundaries without moving v3 claims.
        return PairCheck(SkipReason.V3_OWNED)
    if partition(survivor) != partition(new):
        return PairCheck(SkipReason.NO_PREDECESSOR)
    if refresh_owed(survivor) and not (
        processing_hold.enabled_for(survivor)
        and int(smart_merge_state(survivor).get('delegated_revision') or 0) >= revision(survivor)
    ):
        return PairCheck(SkipReason.PREDECESSOR_REFRESH_PENDING)
    if has_wake_word(survivor_segments):
        return PairCheck(SkipReason.WAKE_WORD)
    legacy = _check_pair_legacy(survivor, survivor_segments, new, new_segments)
    if legacy.reason is None or not wallclock_gap:
        return legacy
    check = _check_pair_wallclock(survivor, survivor_segments, new, new_segments, last_fragment_row)
    if check is not None:
        return check
    return legacy


def _check_pair_legacy(
    survivor: Mapping[str, Any],
    survivor_segments: Sequence[Mapping[str, Any]],
    new: Mapping[str, Any],
    new_segments: Sequence[Mapping[str, Any]],
) -> PairCheck:
    survivor_speech = speech_bounds(survivor, survivor_segments)
    new_speech = speech_bounds(new, new_segments)
    from utils.conversations.recorded_time import conversation_span

    a = conversation_span(dict(survivor, transcript_segments=list(survivor_segments)))
    b = conversation_span(dict(new, transcript_segments=list(new_segments)))
    survivor_end, new_start = a.recorded_end if a else None, b.recorded_start if b else None
    if survivor_speech is None or new_speech is None or not isinstance(survivor_end, datetime):
        return PairCheck(SkipReason.GAP_OUT_OF_WINDOW)
    if a is None or b is None or not isinstance(new_start, datetime):
        return PairCheck(SkipReason.GAP_OUT_OF_WINDOW)
    gap = (new_start - survivor_end).total_seconds()
    speech_gap = new_speech[0] - survivor_speech[1]
    check = PairCheck(None, gap, speech_gap)
    if not MIN_GAP_SECONDS <= gap <= MAX_GAP_SECONDS or speech_gap < MIN_GAP_SECONDS:
        return PairCheck(SkipReason.GAP_OUT_OF_WINDOW, gap, speech_gap)
    fragments = ledger_fragments(survivor)
    last = fragments[-1] if fragments else None
    a_segments = fragment_segments(survivor, survivor_segments, last) if last else survivor_segments
    if word_count(a_segments) < MIN_WORDS or word_count(new_segments) < MIN_WORDS:
        return PairCheck(SkipReason.TOO_FEW_WORDS, gap, speech_gap)
    if (max(a.recorded_end, b.recorded_end) - a.recorded_start).total_seconds() > MAX_MERGED_SPAN_SECONDS:
        return PairCheck(SkipReason.SPAN_CAP, gap, speech_gap)
    if len(survivor_segments) + len(new_segments) > MAX_MERGED_SEGMENTS:
        return PairCheck(SkipReason.SEGMENT_CAP, gap, speech_gap)
    if len(fragments) + 1 > MAX_FRAGMENTS:
        return PairCheck(SkipReason.FRAGMENT_CAP, gap, speech_gap)
    return check


def _wall_times(row: Mapping[str, Any]) -> Optional[tuple[datetime, datetime]]:
    from utils.conversations.recorded_time import conversation_span

    span = conversation_span(row)
    created, finished = (span.recorded_start, span.recorded_end) if span else (None, None)
    if not isinstance(created, datetime) or not isinstance(finished, datetime) or finished < created:
        return None
    return created, finished


def _last_fragment_row_eligible(row: Mapping[str, Any], survivor_id: str) -> bool:
    """A retained donor row proves lineage only as a completed row or as the
    genuine smart-merge tombstone this survivor already absorbed."""
    if not row.get('deleted') and not row.get('discarded'):
        return row.get('status') == 'completed'
    state = smart_merge_state(row)
    return (
        row.get('deleted') is True
        and row.get('discarded') is True
        and row.get('sync_merged_into') == survivor_id
        and state.get('role') == ROLE_DONOR
        and state.get('survivor_id') == survivor_id
    )


def _check_pair_wallclock(
    survivor: Mapping[str, Any],
    survivor_segments: Sequence[Mapping[str, Any]],
    new: Mapping[str, Any],
    new_segments: Sequence[Mapping[str, Any]],
    last_fragment_row: Optional[Mapping[str, Any]],
) -> Optional[PairCheck]:
    """Same-recording wall-clock gate; ``None`` means no proof, run legacy."""
    origin = live_recording_origin(new)
    if origin is None:
        return None
    last = newest_wallclock_fragment(survivor)
    if last is None:
        return None
    if last.id == str(survivor.get('id')):
        last_row = survivor
        last_segments = fragment_segments(survivor, survivor_segments, last)
    else:
        last_row = last_fragment_row
        if not isinstance(last_row, Mapping):
            return None
        if str(last_row.get('id')) != last.id or not valid_fragment_id(last.id):
            return None
        if partition(last_row) != partition(survivor):
            return None
        if not _last_fragment_row_eligible(last_row, str(survivor.get('id'))):
            return None
        segments = last_row.get('transcript_segments')
        last_segments = [s for s in segments if isinstance(s, Mapping)] if isinstance(segments, list) else []
    if live_recording_origin(last_row) != origin:
        return None
    survivor_times = _wall_times(survivor)
    new_times = _wall_times(new)
    last_times = _wall_times(last_row)
    if survivor_times is None or new_times is None or last_times is None:
        return PairCheck(SkipReason.WALLCLOCK_TIME_INVALID, same_recording=True)
    survivor_created, survivor_finished = survivor_times
    new_created, new_finished = new_times
    _, last_finished = last_times
    gap = (new_created - last_finished).total_seconds()
    if gap < 0:
        return PairCheck(SkipReason.WALLCLOCK_GAP_NEGATIVE, gap, same_recording=True)
    if gap > MAX_GAP_SECONDS:
        return PairCheck(SkipReason.GAP_OUT_OF_WINDOW, gap, same_recording=True)
    if word_count(last_segments) < MIN_WORDS or word_count(new_segments) < MIN_WORDS:
        return PairCheck(SkipReason.TOO_FEW_WORDS, gap, same_recording=True)
    span = (max(survivor_finished, new_finished) - survivor_created).total_seconds()
    if span > MAX_MERGED_SPAN_SECONDS or span < 0:
        return PairCheck(SkipReason.SPAN_CAP, gap, same_recording=True)
    if len(survivor_segments) + len(new_segments) > MAX_MERGED_SEGMENTS:
        return PairCheck(SkipReason.SEGMENT_CAP, gap, same_recording=True)
    if len(ledger_fragments(survivor)) + 1 > MAX_FRAGMENTS:
        return PairCheck(SkipReason.FRAGMENT_CAP, gap, same_recording=True)
    return PairCheck(None, gap, None, same_recording=True)


def _stronger_protection(*levels: Optional[str]) -> str:
    # Missing means the default, which is enhanced (database/helpers.py).
    # Preserve 'e2ee' above 'enhanced' above 'standard' so smart merge can never
    # downgrade an e2ee conversation to plaintext 'standard' or weaken its exclusion.
    resolved = [level or 'enhanced' for level in levels]
    if 'e2ee' in resolved:
        return 'e2ee'
    return 'enhanced' if 'enhanced' in resolved else 'standard'


def rebase_donor_segments(
    survivor: Mapping[str, Any],
    survivor_segments: Sequence[Mapping[str, Any]],
    donor: Mapping[str, Any],
    donor_segments: Sequence[Mapping[str, Any]],
    *,
    uid: str | None = None,
    observations: list[dict] | None = None,
) -> list[dict[str, Any]]:
    """Survivor transcript followed by the donor's, on the survivor's absolute timeline.

    Conversation-local speaker numbers are reallocated so a donor voice can
    never collapse into a different survivor voice with the same number; the
    refresh's speaker resolution may later unify genuinely equal voices.
    Segment ids are kept, so an undo can remove exactly the donor's segments.
    """
    offset = donor['started_at'].timestamp() - survivor['started_at'].timestamp()
    transferred = [dict(item) for item in deepcopy(list(donor_segments))]
    # uid is supplied only at the transactional persistence boundary, after
    # eligibility/planning, so policy checks and fragment/undo custody use the
    # original donor. Reallocation touches only retained segments.
    if uid is not None and sync_live_dedupe_active_for(uid) and not live_reference(dict(donor)):
        reference = dict(survivor, transcript_segments=list(survivor_segments))
        original = [dict(item, timestamp=donor['started_at'].timestamp() + item['start']) for item in transferred]
        report = dedupe_donor(original, dict(donor), reference) if live_reference(reference) else DonorDedupe(original)
        transferred = [{key: value for key, value in item.items() if key != 'timestamp'} for item in report.kept]
        if observations is not None:
            observations.append(
                bridge_observation(
                    reference,
                    [(original, report)],
                    operation='smart_absorb',
                    target_kind='live' if live_reference(reference) else 'sync',
                )
            )
    allocator = ConversationSpeakerIdAllocator()
    allocator.hydrate(survivor_segments)
    merged = [dict(segment) for segment in deepcopy(list(survivor_segments))]
    for segment in transferred:
        if not segment.get('speaker_id_scope'):
            segment['speaker_id_scope'] = f"legacy-conversation:{donor['id']}:{segment.get('speaker_id')}"
        allocator.assign(segment)
        segment['start'] = float(segment.get('start') or 0.0) + offset
        segment['end'] = float(segment.get('end') or 0.0) + offset
        merged.append(segment)
    merged.sort(key=lambda segment: float(segment.get('start') or 0.0))
    return merged


def absorb_payloads(
    survivor: Mapping[str, Any],
    survivor_segments: Sequence[Mapping[str, Any]],
    donor: Mapping[str, Any],
    donor_segments: Sequence[Mapping[str, Any]],
    *,
    merged_at: datetime,
    decision: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Decoded survivor update and donor tombstone update for one absorb."""
    fragments = ledger_fragments(survivor)
    donor_fragment = fragment_of(donor)
    if donor_fragment is not None:
        fragments.append(donor_fragment)
    next_revision = revision(survivor) + 1
    state = dict(smart_merge_state(survivor))
    state.update(
        {
            'role': ROLE_SURVIVOR,
            'revision': next_revision,
            'refreshed_revision': refreshed_revision(survivor),
            'fragments': [fragment.as_ledger_entry() for fragment in fragments],
            'last_merged_at': merged_at,
        }
    )
    state.pop('refresh_lease', None)
    survivor_update: dict[str, Any] = {
        'transcript_segments': rebase_donor_segments(survivor, survivor_segments, donor, donor_segments),
        'finished_at': max(survivor['finished_at'], donor['finished_at']),
        'has_content': True,
        'private_cloud_sync_enabled': merged_cloud_sync([survivor, donor]),
        'data_protection_level': _stronger_protection(
            survivor.get('data_protection_level'), donor.get('data_protection_level')
        ),
        'sync_merged_from': sorted({*(survivor.get('sync_merged_from') or []), str(donor['id'])}),
        SMART_MERGE_FIELD: state,
    }
    score_union = match_scores.aggregate([survivor, donor])
    if score_union is not None:
        survivor_update[match_scores.FIELD] = score_union
    # The processor's existing transcript fence is sync_content_revision. Stamp
    # live survivors too: a processor started before this absorb must not write
    # its old transcript or summary over the newly joined occasion.
    survivor_update['sync_content_revision'] = int(survivor.get('sync_content_revision') or 0) + 1
    merge_hold = merge_before_processing_enabled() and decision.get('processing_stage') == 'before_notes'
    if merge_hold or (
        processing_hold.enabled() and (processing_hold.sync_sourced(survivor) or processing_hold.sync_sourced(donor))
    ):
        baseline = dict(survivor)
        if merge_hold:
            hold = dict(survivor.get(processing_hold.FIELD) or {})
            hold['merge_first'] = True
            # This donor never ran full processing, so even a small append must
            # refresh the canonical notes and derived effects.
            hold['unprocessed_donor'] = True
            # The survivor already owns its first notes. Count only material
            # late content; never give every absorb a fresh paid-run budget.
            if not hold.get('full_snapshot') and summary_present(survivor.get('structured')):
                hold['full_snapshot'] = processing_hold.content_snapshot(
                    dict(survivor, transcript_segments=survivor_segments)
                )
            baseline[processing_hold.FIELD] = hold
        survivor_update[processing_hold.FIELD] = processing_hold.activity_patch(baseline, merged_at.timestamp())
    donor_update: dict[str, Any] = {
        'deleted': True,
        # Hide the redirect from discarded == False list indexes, exactly like a
        # sync bridge donor; include_discarded readers drop it via is_soft_deleted.
        'discarded': True,
        'sync_merged_into': str(survivor['id']),
        'sync_content_revision': int(donor.get('sync_content_revision') or 0) + 1,
        SMART_MERGE_FIELD: {
            'role': ROLE_DONOR,
            'survivor_id': str(survivor['id']),
            'survivor_revision': next_revision,
            'merged_at': merged_at,
        },
        DECISION_FIELD: dict(decision),
    }
    from config.occasion_relevance import enabled as occasion_relevance_enabled

    if occasion_relevance_enabled():
        donor_update['relevance_decision'] = {
            'verdict': 'absorbed',
            'decided_by': 'policy',
            'reason': 'smart_merge',
            'neighbor_id': str(survivor['id']),
            'trigger': decision.get('trigger', 'capture_end'),
        }
    return survivor_update, donor_update
