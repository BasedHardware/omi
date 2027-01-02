"""Render conversation transcripts for LLM prompts with the configured user name.

#5319: ``TranscriptSegment.segments_as_string`` defaults missing ``user_name`` to
``"You"``. Callers that feed transcripts into summary / summarization-app LLMs
must pass the profile name from ``get_user_name`` so the model never sees the
generic label when the user has configured one.

SCA-454: action-item transcripts use the compact cluster-key render. Turns are
``[<segment-id> <cluster>] text`` (run-length: the key is omitted on consecutive
same-cluster turns) and speaker identity is paid for once as ``spk`` map lines in
the shared prompt prefix metadata — never as ``Speaker N:`` dialogue labels, which
summarizer LLMs copy verbatim into titles and overviews.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Iterable, List, Optional, Protocol, Sequence

from config.memory_l1_admission import memory_l1_owner_inference_enabled
from utils.conversations.prompt_budget import LLM_TEXT_LIMIT, bound_llm_text, head_tail_sizes
from utils.conversations.transcript_repeats import canonical_prompt_segments
from database.auth import get_user_name
from models.other import Person
from models.transcript_segment import TranscriptSegment
from utils.conversations.owner_attribution import (
    OwnerAttributionEvidence,
    may_attribute_to_owner,
    confident_owner_segments,
    speaker_role_projection,
    speaker_cluster_key,
    UNKNOWN_ROLE,
    SpeakerRoleMap,
)
from utils.conversations.wake_word import WAKE_WORD_MARKER, escape_spoken_wake_word_marker, find_wake_word_segment_ids
from utils.speakers.display import DisplayParticipants, display_participants


class _TranscriptSource(Protocol):
    def get_transcript(
        self, include_timestamps: bool, people: Optional[List[Person]] = None, user_name: Optional[str] = None
    ) -> str: ...


@dataclass(frozen=True)
class SpeakerCluster:
    """Hard identity evidence for one ``(speaker_id_scope, speaker_id)`` cluster (#3602).

    ``speaker_id`` is storage-only evidence, never the rendered prompt key; ``scope`` is the
    segment's ``speaker_id_scope``. Merged and multi-source transcripts reuse
    ids across scopes, so evidence is tallied per scope and never pooled.
    ``owner`` is set when a segment is ``is_user``; ``names`` are the stripped,
    distinct names of the people its segments are tagged with, first seen first.
    ``speech_seconds`` sums each segment's ``max(0, end - start)`` (talk share in
    any script); ``words`` counts whitespace words for transcripts without timing.
    """

    speaker_id: int
    scope: Optional[str]
    owner: bool
    names: tuple[str, ...]
    speech_seconds: float
    words: int
    prompt_key: Optional[str] = None


class SpeakerMap(dict[str, Optional[str]]):
    """``cluster -> bound name`` mapping that also carries owner-aware identity evidence.

    It is the plain mapping every caller already reads, and the rendered ``spk``
    lines are unchanged. ``owner_name`` is the account owner's real profile name
    (``None`` when only the ``'You'`` fallback is known) and ``clusters`` the
    per-scope ``SpeakerCluster`` evidence in first-appearance order, so title
    naming (#3602) uses only voice/tag bindings and can tell the account owner
    from the people worth naming.
    """

    def __init__(
        self,
        *args: Any,
        owner_name: Optional[str] = None,
        clusters: Iterable[SpeakerCluster] = (),
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.owner_name = owner_name
        self.source_segment_ids: Optional[frozenset[str]] = None
        self.role_evidence_authoritative = False
        self.clusters: tuple[SpeakerCluster, ...] = tuple(clusters)


def _speech_seconds(segment: Any) -> float:
    try:
        seconds = float(getattr(segment, 'end', 0.0) or 0.0) - float(getattr(segment, 'start', 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


def _speaker_map(
    segments: List[Any],
    user_name: str,
    people_map: dict[str, str],
    *,
    owner_name: Optional[str] = None,
    display: DisplayParticipants | None = None,
    roles: Optional[SpeakerRoleMap] = None,
) -> SpeakerMap:
    """Cluster -> bound display name (None = unresolved), ordered by first appearance.

    A cluster is bound only through hard evidence: ``is_user`` (profile name) or a
    matched ``person_id`` (person name). Names are never invented.
    """
    speaker_map = SpeakerMap(owner_name=owner_name)
    display = display or display_participants(segments, names=people_map, owner_name=user_name)
    roles = roles if roles is not None else speaker_role_projection(segments)
    speaker_map.role_evidence_authoritative = roles is not None
    cluster_bindings: dict[tuple[Optional[str], int], set[Optional[str]]] = {}
    tallies: dict[tuple[Optional[str], int], tuple[bool, list[str], float, int]] = {}
    prompt_keys: dict[tuple[Optional[str], int], set[str]] = {}
    for segment in segments:
        speaker_id = getattr(segment, 'speaker_id', None)
        if speaker_id is None:
            continue
        person_name = display.for_segment(segment).name
        if person_name and person_name.startswith('likely '):
            person_name = None
        prompt_key = display.for_segment(segment).key
        key = (getattr(segment, 'speaker_id_scope', None), speaker_id)
        prompt_keys.setdefault(key, set()).add(prompt_key)
        owner, names, seconds, words = tallies.get(key, (False, [], 0.0, 0))
        tagged = (person_name or '').strip()
        if not getattr(segment, 'is_user', False) and tagged and tagged not in names:
            names.append(tagged)
        tallies[key] = (
            owner or getattr(segment, 'is_user', False),
            names,
            seconds + _speech_seconds(segment),
            words + len((getattr(segment, 'text', '') or '').split()),
        )
        name = display.for_segment(segment).name
        if roles is not None:
            cluster_key = speaker_cluster_key(segment)
            role = roles.clusters.get(cluster_key, UNKNOWN_ROLE) if cluster_key is not None else UNKNOWN_ROLE
            expected_name = role.name(user_name, people_map)
            # Reuse the display policy's name qualification without widening
            # identity authority or importing its private formatting helper.
            name = expected_name if name and ' '.join(name.split()) == expected_name else None
            cluster_bindings.setdefault(key, set()).add(name)
        if prompt_key not in speaker_map:
            speaker_map[prompt_key] = name
        elif roles is not None and speaker_map[prompt_key] != name:
            speaker_map[prompt_key] = None
    clusters = []
    for (scope, speaker_id), (owner, names, seconds, words) in tallies.items():
        if roles is not None:
            role = roles.clusters.get((scope, speaker_id), UNKNOWN_ROLE)
            owner = role.role == 'primary_user'
            bindings = cluster_bindings.get((scope, speaker_id), set())
            name = role.name(user_name, people_map) if role.person_id else None
            name = name if name and bindings == {name} else None
            names = [name] if name else []
        clusters.append(
            SpeakerCluster(
                speaker_id=speaker_id,
                scope=scope,
                owner=owner,
                names=tuple(names),
                speech_seconds=seconds,
                words=words,
                prompt_key=(
                    next(iter(prompt_keys[(scope, speaker_id)])) if len(prompt_keys[(scope, speaker_id)]) == 1 else None
                ),
            )
        )
    speaker_map.clusters = tuple(clusters)
    return speaker_map


def conversation_action_item_speaker_labels(
    uid: str,
    conversation: Any,
    people: Optional[List[Person]] = None,
) -> list[dict[str, str]]:
    """Return the same stable labels rendered into the action-item transcript."""

    user_name = get_user_name(uid, use_default=False) or 'You'
    people_map = {person.id: person.name for person in people} if people else {}
    segments = getattr(conversation, 'transcript_segments', None) or []
    roles = speaker_role_projection(segments)
    rendered = owner_safe_transcript_segments(segments)[0] if roles is not None else segments
    display = display_participants(rendered, names=people_map, owner_name=user_name)
    labels: list[dict[str, str]] = []
    for segment, prompt_row in zip(segments, rendered):
        if not getattr(segment, 'id', None):
            continue
        labels.append(
            {
                'segment_id': str(segment.id),
                'speaker_label': display.label(prompt_row),
                'speaker_role': (
                    roles.for_segment(segment).role
                    if roles is not None
                    else 'primary_user' if segment.is_user else 'other'
                ),
            }
        )
    return labels


def owner_voice_unlabelled(segments: Sequence[Any]) -> bool:
    """No segment carries an owner label and the extractor may judge who the owner is (kill switch).

    Weak or contradictory labels are not "unlabelled": they keep the untrusted-identity path.
    """
    return memory_l1_owner_inference_enabled() and not any(_owner_evidence_view(s).is_user for s in segments)


def memory_transcript_from_segments(
    segments: List[TranscriptSegment],
    *,
    user_name: Optional[str] = None,
    people: Optional[List[Person]] = None,
) -> str:
    """Render memory evidence without turning ambiguous diarization into identity.

    Copies are local to this render; summaries and action items retain their
    existing presentation and the original transcript segments are untouched.
    """
    rendered_segments, owner_note = owner_safe_transcript_segments(segments)
    if owner_note and owner_voice_unlabelled(segments):
        owner_note = (
            '[No voice is labelled as the account owner: the voice match is missing, so any speaker may be the owner]'
        )
    transcript = TranscriptSegment.segments_as_string(rendered_segments, user_name=user_name, people=people)
    return f"{owner_note}\n{transcript}" if owner_note and transcript else transcript


def _owner_evidence_view(segment: Any) -> Any:
    """Adapt mapping rows to the attribute shape consumed by the shared owner gate."""
    if not isinstance(segment, Mapping):
        return segment
    return SimpleNamespace(
        speaker_id=segment.get('speaker_id'),
        speaker_id_scope=segment.get('speaker_id_scope'),
        is_user=bool(segment.get('is_user', False)),
        _speaker_id_synthesized=bool(segment.get('_speaker_id_synthesized', False)),
    )


def _clear_owner_claim(segment: Any) -> Any:
    """Copy a segment before removing an untrusted owner attribution."""
    if isinstance(segment, Mapping):
        copied = dict(segment)
        copied['is_user'] = False
        copied['person_id'] = None
        return copied
    if hasattr(segment, 'model_copy'):
        return segment.model_copy(update={'is_user': False, 'person_id': None})
    copied = SimpleNamespace(**vars(segment))
    copied.is_user = False
    copied.person_id = None
    return copied


def _with_role(segment: Any, role: Any) -> Any:
    updates = {'is_user': role.role == 'primary_user', 'person_id': role.person_id}
    if isinstance(segment, Mapping):
        return {**segment, **updates}
    if hasattr(segment, 'model_copy'):
        return segment.model_copy(update=updates)
    return SimpleNamespace(**{**vars(segment), **updates})


def owner_safe_transcript_segments(
    segments: Sequence[Any], *, evidence_segments: Optional[Sequence[Any]] = None
) -> tuple[list[Any], str]:
    """Strip weak owner labels using the same speaker-cluster rule as memory transcripts.

    ``evidence_segments`` lets a transcript excerpt use the complete conversation as its owner
    evidence. The returned header is empty when the owner has a unique supported cluster.
    """
    selected = list(segments)
    evidence_rows = list(evidence_segments) if evidence_segments is not None else selected
    evidence = OwnerAttributionEvidence.from_segments([_owner_evidence_view(row) for row in evidence_rows])
    roles = speaker_role_projection(evidence_rows)
    if roles is not None:
        rendered = [_with_role(row, roles.for_segment(row)) for row in selected]
        if any(_owner_evidence_view(row).is_user for row in rendered):
            return rendered, ''
        if any(
            str(row.get('text', '') if isinstance(row, Mapping) else getattr(row, 'text', '')).strip()
            for row in rendered
        ):
            return rendered, (
                f'[Diarization marked {evidence.owner_speaker_ids} of {evidence.distinct_speaker_ids} speaker clusters '
                'as the account owner; owner identity is UNTRUSTED in this transcript — '
                'treat first-person statements as unattributed]'
            )
        return rendered, ''
    rendered = [
        (
            _clear_owner_claim(segment)
            if bool(_owner_evidence_view(segment).is_user)
            and not may_attribute_to_owner(evidence, segment=_owner_evidence_view(segment))
            else segment
        )
        for segment in selected
    ]
    has_text = any(
        (
            str(row.get('text') or '').strip()
            if isinstance(row, Mapping)
            else str(getattr(row, 'text', '') or '').strip()
        )
        for row in rendered
    )
    if has_text and not may_attribute_to_owner(evidence):
        return rendered, (
            f"[Diarization marked {evidence.owner_speaker_ids} of {evidence.distinct_speaker_ids} speaker clusters "
            "as the account owner; owner identity is UNTRUSTED in this transcript — "
            "treat first-person statements as unattributed]"
        )
    return rendered, ''


def conversation_transcript_for_llm(
    uid: str,
    conversation: _TranscriptSource,
    people: Optional[List[Person]] = None,
    *,
    include_timestamps: bool = False,
) -> str:
    """Build a transcript string for LLM prompts using the user's configured name."""
    user_name = get_user_name(uid, use_default=False)
    segments = getattr(conversation, 'transcript_segments', None)
    canonical = canonical_prompt_segments(segments) if segments else []
    if segments and (len(canonical) != len(segments) or speaker_role_projection(segments) is not None):
        safe, note = (
            owner_safe_transcript_segments(canonical, evidence_segments=segments)
            if speaker_role_projection(segments) is not None
            else (canonical, '')
        )
        text = TranscriptSegment.segments_as_string(
            safe, include_timestamps=include_timestamps, people=people, user_name=user_name
        )
        if note:
            text = f'{note}\n{text}'
    else:
        text = conversation.get_transcript(include_timestamps, people=people, user_name=user_name)
    return bound_llm_text(text)


_UNSET = object()


def conversation_transcript_and_speaker_map(
    uid: str,
    conversation: Any,
    people: Optional[List[Person]] = None,
    *,
    mark_wake_words: bool = False,
) -> tuple[str, dict[str, Optional[str]]]:
    """Render the compact cluster-key transcript plus its ``spk`` map (SCA-454).

    Turns are ``[<segment-id> <cluster>] text``; consecutive turns by the same
    cluster omit the key (``[<segment-id>] text``). There are no timestamps and no
    ``Name:`` labels — citations key on the segment id, and speaker identity is
    delivered once through the map (``spk <cluster> <name|?>`` metadata lines in
    the shared prompt prefix), so the summarizer never sees a copyable
    ``Speaker N:`` dialogue label. Bound names still appear in the map and may be
    used in prose.
    """
    segments = getattr(conversation, 'transcript_segments', None) or []
    if not segments:
        return conversation_transcript_for_llm(uid, conversation, people), {}

    segments = canonical_prompt_segments(segments)
    profile_name = get_user_name(uid, use_default=False)
    people_map = {person.id: person.name for person in people} if people else {}
    segments, _ = (
        owner_safe_transcript_segments(segments) if speaker_role_projection(segments) is not None else (segments, '')
    )
    display = display_participants(
        segments,
        names=people_map,
        owner_name=profile_name or 'You',
        resolution=getattr(conversation, 'speaker_resolution', None),
    )
    speaker_map = _speaker_map(segments, profile_name or 'You', people_map, owner_name=profile_name, display=display)
    wake_word_segment_ids = find_wake_word_segment_ids(segments) if mark_wake_words else frozenset()
    lines: list[str] = []
    turns: list[tuple[str, str, str]] = []
    previous_speaker: Any = _UNSET
    for segment in segments:
        segment_id = getattr(segment, 'id', None)
        if not segment_id:
            continue
        segment_id = str(segment_id)
        marker = f'{WAKE_WORD_MARKER} ' if segment_id in wake_word_segment_ids else ''
        segment_text = segment.text.strip()
        if mark_wake_words:
            segment_id = escape_spoken_wake_word_marker(segment_id)
            segment_text = escape_spoken_wake_word_marker(segment_text)
        speaker_key = display.for_segment(segment).key
        header = f'[{segment_id}]' if speaker_key == previous_speaker else f'[{segment_id} {speaker_key}]'
        body = f'{marker}{segment_text}'
        lines.append(f'{header} {body}')
        turns.append((segment_id, speaker_key, body))
        previous_speaker = speaker_key
    # Select whole turns, never parse headers from untrusted spoken text. The
    # first retained tail turn needs its own key even if the original omitted it.
    if sum(map(len, lines)) + 2 * (len(lines) - 1) > LLM_TEXT_LIMIT:
        head_budget, tail_budget = head_tail_sizes(LLM_TEXT_LIMIT)
        end = 0
        while end < len(lines) and len(lines[end]) + 2 <= head_budget:
            head_budget -= len(lines[end]) + 2
            end += 1
        start = len(lines)
        while start > end:
            segment_id, key, body = turns[start - 1]
            if len(f'[{segment_id} {key}] {body}') > tail_budget:
                break
            start -= 1
            tail_budget -= len(lines[start]) + 2
        if start < len(lines):
            segment_id, key, body = turns[start]
            lines[start] = f'[{segment_id} {key}] {body}'
        lines = lines[:end] + lines[start:]
        speaker_map.source_segment_ids = frozenset(row[0] for row in turns[:end] + turns[start:])
    return '\n\n'.join(lines), speaker_map


def conversation_transcript_for_action_items(
    uid: str,
    conversation: Any,
    people: Optional[List[Person]] = None,
    *,
    mark_wake_words: bool = False,
) -> str:
    """Render stable segment IDs so extracted tasks can retain exact transcript provenance."""
    return conversation_transcript_and_speaker_map(uid, conversation, people, mark_wake_words=mark_wake_words)[0]


def conversation_transcripts_for_llm(
    uid: str,
    conversation: Any,
    people: Optional[List[Person]] = None,
) -> tuple[str, str, dict[str, Optional[str]]]:
    """Return the normal transcript, the compact task transcript, and its speaker map."""
    normal_transcript = conversation_transcript_for_llm(uid, conversation, people)
    compact_transcript, speaker_map = conversation_transcript_and_speaker_map(
        uid, conversation, people, mark_wake_words=True
    )
    return normal_transcript, compact_transcript, speaker_map


__all__ = [
    'SpeakerCluster',
    'SpeakerMap',
    'memory_transcript_from_segments',
    'owner_safe_transcript_segments',
    'conversation_action_item_speaker_labels',
    'conversation_transcript_and_speaker_map',
    'conversation_transcript_for_action_items',
    'conversation_transcript_for_llm',
    'conversation_transcripts_for_llm',
]


def render_cluster_transcript(
    segments: Sequence[Any],
    *,
    names: Mapping[str, str],
    owner_name: Optional[str] = None,
    evidence: Any = None,
    mark_wake_words: bool = False,
    resolution_available: bool = True,
) -> tuple[str, SpeakerMap]:
    """The notes/moments renderer: scoped voice keys, one owner gate and evidence bands.

    Copies are prompt-only. It never rewrites stored segment labels or infers an
    identity from calendar, contacts, story content or a numeric speaker key.
    """
    rows = [SimpleNamespace(**{'is_user': False, **dict(row)}) if isinstance(row, Mapping) else row for row in segments]
    roles = speaker_role_projection(rows, evidence=evidence, resolution_available=resolution_available)
    if roles is None:
        trusted_owner_rows = {id(row) for row in confident_owner_segments(rows)}
        rows = [
            _clear_owner_claim(row) if getattr(row, 'is_user', False) and id(row) not in trusted_owner_rows else row
            for row in rows
        ]
    else:
        rows = [_with_role(row, roles.for_segment(row)) for row in rows]
    rows, owner_note = owner_safe_transcript_segments(rows)
    display = display_participants(
        rows,
        names=names,
        owner_name=owner_name or 'You',
        evidence=evidence,
        resolution={'status': 'resolved' if resolution_available else 'unavailable'},
        allow_automatic_names=resolution_available,
    )
    labels = SpeakerMap(owner_name=owner_name)
    bindings = _speaker_map(rows, owner_name or 'You', dict(names), display=display, roles=roles)
    labels.role_evidence_authoritative = bindings.role_evidence_authoritative
    labels.clusters = bindings.clusters
    labels.source_segment_ids = frozenset(str(row.id) for row in rows if getattr(row, 'id', None))
    turns = []
    wake_ids = find_wake_word_segment_ids(rows) if mark_wake_words else frozenset()
    for index, row in enumerate(rows):
        text = str(getattr(row, 'text', '') or '').strip()
        if not text:
            continue
        segment_id = str(getattr(row, 'id', None) or f'moment-{index}')
        participant = display.for_segment(row)
        key, name = participant.key, participant.name
        if roles is not None:
            name = bindings.get(key)
        if name and name.startswith('likely '):
            # Suggestions remain useful on speaker-review surfaces, but do not
            # become a named speaker binding in summaries.
            name = None
        # If a fallback cluster has contradictory labels, retain no named claim.
        if key in labels and labels[key] != name:
            labels[key] = None
        elif key not in labels:
            labels[key] = name
        marker = f'{WAKE_WORD_MARKER} ' if segment_id in wake_ids else ''
        if mark_wake_words:
            text = escape_spoken_wake_word_marker(text)
            segment_id = escape_spoken_wake_word_marker(segment_id)
        turns.append(f'[{segment_id} {key}] {marker}{text}')
    metadata = '\n'.join(f'spk {key} {name or "?"}' for key, name in labels.items())
    return '\n'.join(part for part in (owner_note, metadata, '\n\n'.join(turns)) if part), labels
