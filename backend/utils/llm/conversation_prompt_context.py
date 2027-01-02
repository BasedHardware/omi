"""Pure production conversation context builder, independent of cache-route clients."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional

from models.calendar_context import CalendarMeetingContext
from models.conversation_photo import ConversationPhoto
from utils.conversations.prompt_budget import LLM_TEXT_LIMIT, bound_llm_text, bounded_turns, render_turns
from utils.conversations.meeting_participants import (
    MeetingRoster,
    is_silent_recorder,
    bind_speakers_with_roster,
    looks_like_ai_agent_name,
)
from utils.llm.meeting_notes_validation import strip_speaker_placeholders
from utils.llm.prompt_cache import EXPLICIT_CACHE_BREAKPOINT, has_cacheable_prefix
from utils.llm.shaped_agent import route_for_uid
from utils.model_text import DisplayClock, format_instant

from utils.llm.conversation_notes_prompts import SHARED_CONVERSATION_PREAMBLE
from utils.speakers.display import prompt_speaker_map


@dataclass(frozen=True)
class ConversationPromptPrefix:
    """Rendered prefix bytes plus the per-conversation routing key.

    Consumers append their own instructions after these messages. Keeping this
    value immutable prevents feature-specific text from leaking before the
    explicit cache breakpoint.
    """

    conversation_id: str
    context: str
    # The IDs come from the source conversation, not from parsing untrusted
    # transcript text.  Consumers use this set to validate model-authored
    # evidence references.
    transcript_segment_ids: frozenset[str] = frozenset()
    has_usable_content: bool = True
    shaped_context: Optional[str] = None

    # Non-owner people bound to a speaker cluster who said enough to name in the
    # title (#3602), most-spoken first, plus the account owner's bound name(s).
    # Neither is rendered into ``context``, so the shared prefix bytes and cache
    # key are unchanged; the notes task carries them in its volatile suffix.
    title_people: tuple[str, ...] = ()
    owner_names: tuple[str, ...] = ()
    # Task-specific ownership metadata, including rich notes where title naming
    # uses a roster. Never render it into the shared prefix or capture evidence.
    account_owner_name: Optional[str] = None
    # Account vocabulary is volatile context, outside the shared cache boundary.
    known_spellings: str = ''
    # Server-owned identity inputs, outside the rendered/cacheable prompt bytes.
    speaker_names: tuple[tuple[str, Optional[str]], ...] = ()
    meeting_names: tuple[str, ...] = ()
    transcript_body: str = ''
    # Notes-only elimination needs an actually captured owner, never a profile guess.
    owner_call_speaker: Optional[str] = None
    call_tile_names: tuple[str, ...] = ()
    call_tile_agent_names: tuple[str, ...] = ()
    call_identity_ambiguous: bool = False

    @property
    def cache_key(self) -> str:
        return f'omi-conv-{self.conversation_id}'

    @property
    def cache_eligible(self) -> bool:
        return has_cacheable_prefix(f'{SHARED_CONVERSATION_PREAMBLE}\n{self.context}')

    def messages(self, *, cache_enabled: bool) -> List[dict[str, Any]]:
        context_block: dict[str, Any] = {'type': 'text', 'text': bound_llm_text(self.context)}
        if cache_enabled and self.cache_eligible:
            context_block['prompt_cache_breakpoint'] = EXPLICIT_CACHE_BREAKPOINT
        messages = [
            {'role': 'system', 'content': SHARED_CONVERSATION_PREAMBLE},
            {'role': 'system', 'content': [context_block]},
        ]
        if self.known_spellings:
            messages.append({'role': 'system', 'content': self.known_spellings})
        return messages


def _transcript_has_source_content(transcript: str, source_ids: frozenset[str]) -> bool:
    """True when the compact transcript carries text beyond its structural headers.

    A ``[<segment-id> <cluster>]`` opener only counts as a header when the id is
    one of the conversation's own segment ids; the same bracketed shape for an
    unknown id is user text.
    """
    if not source_ids:
        return bool(transcript.strip())
    id_pattern = '|'.join(re.escape(segment_id) for segment_id in source_ids)
    header = re.compile(rf'^\[(?:{id_pattern})(?:\s+\S+)?\]')
    for line in transcript.splitlines():
        remainder = header.sub('', line, count=1) if line.startswith('[') else line
        if remainder.strip():
            return True
    return False


_ROSTER_KIND_LABELS = {'owner': 'owner', 'human': 'human', 'ai_agent': 'ai agent'}


# A bound person must have spoken at least this share of the conversation's talk
# to be named in its title; a one-word greeting is not what the conversation was.
TITLE_PERSON_MIN_TALK_SHARE = 0.1

# Identity key for the account owner; no casefolded name can equal it.
_OWNER_IDENTITY = '\x00owner'


def _one_line(name: str) -> str:
    """A stored name as one line of plain text, so it cannot add a line to the prompt."""
    return ' '.join(''.join(' ' if unicodedata.category(ch) == 'Cc' else ch for ch in name).split())


def _title_people(source_map: Optional[Mapping[Any, Optional[str]]]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return ``(title_people, owner_names)`` for the general notes path.

    Only the hard voice/tag bindings an owner-aware ``SpeakerMap`` (from
    ``conversation_transcript_and_speaker_map``) records can name someone: a bare
    mapping names nobody rather than risk titling a note with its owner's name,
    and a calendar name bound by elimination never reaches the title.

    ``owner_names`` is the real profile name whenever one is known, even with no
    ``is_user`` cluster: the owner can be addressed by name in any transcript.
    The profile holds only a first name, so a person record whose name or first
    token matches it is the owner's own record (a namesake is left unnamed too).

    The rendered ``spk`` lines key on ``speaker_id`` alone while clusters are
    ``(speaker_id_scope, speaker_id)``: an id that is the owner anywhere, or whose
    clusters name different people, is never named; other ids still are. Talk
    share is speech time, or words when no segment carries timing.
    """
    clusters = getattr(source_map, 'clusters', None)
    if clusters is None:
        return (), ()
    owner_name = _one_line(getattr(source_map, 'owner_name', None) or '')
    owner_fold = unicodedata.normalize('NFC', owner_name).casefold()
    owner_first = owner_fold.split()[0] if owner_fold else ''

    def identity(name: str) -> str:
        fold = unicodedata.normalize('NFC', name).casefold()
        return _OWNER_IDENTITY if owner_first and (fold == owner_fold or fold.split()[0] == owner_first) else fold

    identities: dict[int, set[str]] = {}
    for cluster in clusters:
        folds = identities.setdefault(cluster.speaker_id, set())
        folds.update(identity(name) for name in cluster.names)
        if cluster.owner:
            folds.add(_OWNER_IDENTITY)
    nameable = {key for key, folds in identities.items() if len(folds) == 1 and _OWNER_IDENTITY not in folds}
    timed = any(cluster.speech_seconds > 0 for cluster in clusters)

    def talk(cluster: Any) -> float:
        return cluster.speech_seconds if timed else cluster.words

    total = sum(talk(cluster) for cluster in clusters)
    spoken: dict[str, float] = {}
    display: dict[str, str] = {}
    for cluster in clusters:
        if cluster.speaker_id not in nameable or not cluster.names:
            continue
        name = _one_line(cluster.names[0])
        if not name or strip_speaker_placeholders(name) != name:
            continue
        fold = unicodedata.normalize('NFC', name).casefold()
        display.setdefault(fold, name)
        spoken[fold] = spoken.get(fold, 0) + talk(cluster)
    # No talk at all names nobody: a share of nothing is no evidence of who spoke.
    people = [fold for fold in spoken if total and spoken[fold] / total >= TITLE_PERSON_MIN_TALK_SHARE]
    people.sort(key=lambda fold: -spoken[fold])  # stable: ties keep first-appearance order
    return tuple(display[fold] for fold in people), (owner_name,) if owner_name else ()


def _speaker_metadata_lines(
    speaker_names: Mapping[Any, Optional[str]],
    roster: MeetingRoster,
    desktop_meeting_capture: bool,
) -> List[str]:
    bound_names = {name.casefold() for name in speaker_names.values() if name}
    remote = [entry for entry in roster.entries if entry.kind != 'owner' and not is_silent_recorder(entry)]
    unbound_remote_labels = [
        entry.display_name or entry.email or 'unknown'
        for entry in remote
        if not (entry.display_name and entry.display_name.casefold() in bound_names)
        and not (entry.email and entry.email.casefold() in bound_names)
    ]
    annotate_remote = desktop_meeting_capture and len(remote) > 1 and bool(unbound_remote_labels)
    lines: List[str] = []
    for key, name in speaker_names.items():
        if name:
            lines.append(f'spk {key} {name}')
        elif annotate_remote:
            lines.append(
                f'spk {key} ? (remote audio channel; may contain several people: '
                f'{", ".join(unbound_remote_labels)})'
            )
        else:
            lines.append(f'spk {key} ?')
    return lines


def build_conversation_prompt_prefix(
    *,
    conversation_id: str,
    transcript: str,
    started_at: datetime,
    timezone_name: str,
    language_code: str,
    calendar_context: Optional[CalendarMeetingContext] = None,
    photos: Optional[List[ConversationPhoto]] = None,
    speaker_map: Optional[Mapping[Any, Optional[str]]] = None,
    transcript_segment_ids: Optional[Iterable[str]] = None,
    roster: Optional[MeetingRoster] = None,
    desktop_meeting_capture: bool = False,
    uid: Optional[str] = None,
    known_spellings: str = '',
) -> ConversationPromptPrefix:
    """Render the shared context prefix for conversation-wide LLM tasks.

    ``speaker_map`` (from ``conversation_transcript_and_speaker_map``) is rendered
    once as compact ``spk <cluster> <name|?>`` metadata lines, so the transcript
    below it can key turns by cluster instead of carrying ``Speaker N:`` labels the
    model copies into titles (SCA-454).

    ``roster`` (the normalized ``MeetingRoster``) is the rich-meeting-notes path:
    it replaces the calendar participant line with a factual PARTICIPANTS block
    and uses the stricter speaker-binding guard. ``None`` renders the original
    metadata byte-identically. ``desktop_meeting_capture`` marks the remote
    audio channel as mixed, so a bound cluster is demoted to ``?`` when several
    remote participants could share it.
    """
    display_clock = DisplayClock.from_name(timezone_name)
    aware_started_at = started_at if started_at.tzinfo else started_at.replace(tzinfo=timezone.utc)
    started_at_local = format_instant(aware_started_at, display_clock)
    # External audio and owner-safe memory renders can bypass the compact renderer.
    if not speaker_map:
        transcript = bound_llm_text(transcript)
    transcript, speaker_names = prompt_speaker_map(transcript, speaker_map or {})
    source_speaker_names = dict(speaker_names)
    authoritative_roles = getattr(speaker_map, 'role_evidence_authoritative', False)
    metadata_lines = [
        f'- Captured at: {started_at_local}',
    ]
    account_owner_name = _one_line(getattr(speaker_map, 'owner_name', None) or '')
    if roster is not None:
        if roster.display_title:
            metadata_lines.append(f'- Meeting title: {roster.display_title}')
        if calendar_context:
            metadata_lines.extend(
                [
                    f'- Platform: {calendar_context.platform or "Not specified"}',
                    f'- Meeting notes: {bound_llm_text(calendar_context.notes or "Not specified")}',
                ]
            )
        bind_speakers_with_roster(speaker_names, roster, desktop_meeting_capture)
        if authoritative_roles:
            # Retain remote-channel demotion, but a roster cannot fill an
            # identity the shared evidence map deliberately left unbound.
            for key, name in source_speaker_names.items():
                if name is None:
                    speaker_names[key] = None
        if speaker_names:
            metadata_lines.extend(_speaker_metadata_lines(speaker_names, roster, desktop_meeting_capture))
        if roster.entries:
            metadata_lines.append('PARTICIPANTS')
            metadata_lines.extend(
                f'- {entry.display_name or entry.email or "unknown"} | {entry.organization or "-"} '
                f'| {_ROSTER_KIND_LABELS.get(entry.kind, entry.kind)} | via {entry.source}'
                for entry in roster.entries
            )
    elif calendar_context:
        participants = ', '.join(
            filter(
                None,
                [
                    (
                        f'{participant.name} <{participant.email}>'
                        if participant.name and participant.email
                        else participant.name or participant.email
                    )
                    for participant in calendar_context.participants
                ],
            )
        )
        metadata_lines.extend(
            [
                f'- Meeting title: {calendar_context.title}',
                f'- Participants: {participants or "Not specified"}',
                f'- Platform: {calendar_context.platform or "Not specified"}',
                f'- Meeting notes: {bound_llm_text(calendar_context.notes or "Not specified")}',
            ]
        )

        # One-name rename guard (SCA-454), keyed off the spk map rather than a
        # ``Speaker N:`` dialogue label: when exactly one cluster is unresolved and
        # exactly one calendar participant is not already bound, that participant
        # names the cluster. Anything less certain stays ``?`` — never invented.
        unresolved_keys = [key for key, name in speaker_names.items() if not name]
        bound_names = {name.casefold() for name in speaker_names.values() if name}
        remaining_names = [
            participant.name
            for participant in calendar_context.participants
            if participant.name and participant.name.casefold() not in bound_names
        ]
        if not authoritative_roles and len(unresolved_keys) == 1 and len(remaining_names) == 1:
            speaker_names[unresolved_keys[0]] = remaining_names[0]

    if roster is None and speaker_names:
        metadata_lines.extend(f'spk {key} {name}' if name else f'spk {key} ?' for key, name in speaker_names.items())

    if authoritative_roles:
        # Current notes also embed their spk table in the transcript. A remote
        # demotion must agree there and in shaped evidence, not just metadata.
        table = re.match(r'(?:\[Diarization marked [^\n]*\]\n)?(?:spk [^\n]*\n)+', transcript)
        if table:
            header = re.sub(
                r'(?m)^spk (\S+) [^\n]*$',
                lambda match: (
                    f'spk {match[1]} {speaker_names[match[1]] or "?"}' if match[1] in speaker_names else match[0]
                ),
                table[0],
            )
            transcript = header + transcript[table.end() :]
        source_speaker_names = dict(speaker_names)

    context_parts = ['CONVERSATION METADATA\n' + '\n'.join(metadata_lines), f'FULL TRANSCRIPT\n{transcript.strip()}']
    photo_descriptions = (
        ConversationPhoto.photos_as_string(photos, include_timestamps=True, clock=display_clock) if photos else ''
    )
    photo_descriptions = bound_llm_text(photo_descriptions)
    if photo_descriptions and photo_descriptions != 'None':
        context_parts.append(f'CAPTURED PHOTO DESCRIPTIONS\n{photo_descriptions}')

    # Apps and memory extraction share one context block. Reserve space for
    # the surrounding evidence before selecting turns, without parsing user text.
    context = '\n\n'.join(context_parts)
    raw_turns = getattr(speaker_map, 'compact_turns', None)
    turns = list(raw_turns) if raw_turns else []
    rendered_turns = render_turns(turns) if turns else ''
    turns_match_transcript = bool(turns) and (
        transcript == rendered_turns or transcript.startswith(rendered_turns + '\n')
    )
    trailing_transcript_suffix = transcript[len(rendered_turns) :] if turns_match_transcript else ''
    context_selected_turns = None
    if len(context) > LLM_TEXT_LIMIT and turns_match_transcript:
        metadata = bound_llm_text(context_parts[0], LLM_TEXT_LIMIT // 4)
        photos_block = bound_llm_text('\n\n'.join(context_parts[2:]), LLM_TEXT_LIMIT // 4)
        before = metadata + '\n\nFULL TRANSCRIPT\n'
        bounded_suffix = (
            bound_llm_text(trailing_transcript_suffix, LLM_TEXT_LIMIT // 8) if trailing_transcript_suffix else ''
        )
        after = bounded_suffix + ('\n\n' + photos_block if photos_block else '')
        context_selected_turns = bounded_turns(turns, LLM_TEXT_LIMIT - len(before) - len(after))
        context = before + render_turns(context_selected_turns) + after

    shaped_context = None
    shaped_selected_turns = None
    if uid is not None and route_for_uid(uid) != 'old':
        # Build from the original map, never the roster/calendar-bound copy above.
        # Calendar invitees are expected; screen listings are observed UI data.
        # Neither listing establishes attendance or speaker identity.
        evidence: dict[str, Any] = {
            'started_at': format_instant(started_at, display_clock),
            'timezone': timezone_name,
            'language': language_code,
            'speaker_map': source_speaker_names,
            'expected_calendar': None,
            'observed_screen_listing': None,
            'photo_descriptions': photo_descriptions,
        }
        if calendar_context:
            primary_key = (
                'observed_screen_listing'
                if calendar_context.calendar_source == 'screen_activity'
                else 'expected_calendar'
            )
            sources = calendar_context.participants_by_source()
            for key, participants in (
                ('expected_calendar', sources.expected_calendar),
                ('observed_screen_listing', sources.observed_screen_listing),
            ):
                if participants is None:
                    continue
                # Scalar metadata describes the winning source only. Never copy
                # the legacy participant union into either source's evidence.
                source_context = (
                    calendar_context.model_dump(mode='json', exclude={'participants', 'participant_sources'})
                    if key == primary_key
                    else {}
                )
                if source_context.get('notes'):
                    source_context['notes'] = bound_llm_text(source_context['notes'])
                source_context['participants'] = [participant.model_dump(mode='json') for participant in participants]
                evidence[key] = source_context
        shaped_transcript = transcript.strip()
        shaped_header = json.dumps(evidence, ensure_ascii=False) + '\nFULL TRANSCRIPT\n'
        shaped_context = shaped_header + shaped_transcript
        if len(shaped_context) > LLM_TEXT_LIMIT:
            if evidence.get('photo_descriptions'):
                evidence['photo_descriptions'] = bound_llm_text(evidence['photo_descriptions'], LLM_TEXT_LIMIT // 4)
            for key in ('expected_calendar', 'observed_screen_listing'):
                source_context = evidence.get(key)
                if isinstance(source_context, dict) and source_context.get('notes'):
                    source_context['notes'] = bound_llm_text(source_context['notes'], LLM_TEXT_LIMIT // 8)
            shaped_header = json.dumps(evidence, ensure_ascii=False) + '\nFULL TRANSCRIPT\n'
            bounded_suffix = (
                bound_llm_text(trailing_transcript_suffix.rstrip(), LLM_TEXT_LIMIT // 8)
                if trailing_transcript_suffix
                else ''
            )
            transcript_budget = LLM_TEXT_LIMIT - len(shaped_header) - len(bounded_suffix)
            if turns_match_transcript and transcript_budget > 0:
                shaped_selected_turns = bounded_turns(turns, transcript_budget)
                shaped_transcript = render_turns(shaped_selected_turns) + bounded_suffix
                shaped_context = shaped_header + shaped_transcript
            elif transcript_budget > 0:
                shaped_context = shaped_header + bound_llm_text(shaped_transcript, transcript_budget)
            else:
                shaped_context = bound_llm_text(shaped_header + shaped_transcript, LLM_TEXT_LIMIT)

    source_ids = frozenset(segment_id for segment_id in (transcript_segment_ids or ()) if segment_id)
    rendered_ids = getattr(speaker_map, 'source_segment_ids', None)
    if shaped_selected_turns is not None:
        rendered_ids = frozenset(turn.source_id for turn in shaped_selected_turns)
    elif context_selected_turns is not None:
        rendered_ids = frozenset(turn.source_id for turn in context_selected_turns)
    if rendered_ids is not None:
        source_ids = source_ids & rendered_ids
    # Rich meeting notes name people through their roster rules instead.
    title_people, owner_names = _title_people(speaker_map) if roster is None else ((), ())
    owner_call_speaker = None
    clusters = getattr(speaker_map, 'clusters', ())
    if (
        desktop_meeting_capture
        and len(clusters) == 2
        and len({cluster.scope for cluster in clusters}) == 1
        and len({cluster.speaker_id for cluster in clusters}) == 2
        and sum(cluster.owner for cluster in clusters) == 1
        and len(source_speaker_names) == 2
        and 'others' not in source_speaker_names
    ):
        owner_cluster = next(cluster for cluster in clusters if cluster.owner)
        keys = [cluster.prompt_key for cluster in clusters]
        owner_key = owner_cluster.prompt_key
        owner_labels = {(account_owner_name or 'You').casefold(), 'you'}
        owner_display_name = source_speaker_names.get(owner_key)
        if (
            set(keys) == set(source_speaker_names)
            and owner_key in source_speaker_names
            and (not owner_display_name or owner_display_name.casefold() in owner_labels)
            and not any(
                name and name.casefold() in owner_labels
                for key, name in source_speaker_names.items()
                if key != owner_key
            )
        ):
            owner_call_speaker = owner_key

    def remote_human(name: Optional[str]) -> bool:
        return (
            not name
            or not name.strip()
            or (
                not looks_like_ai_agent_name(name)
                and name.strip().casefold() not in {(account_owner_name or 'You').strip().casefold(), 'you'}
            )
        )

    # Count people before names are deduplicated: namesakes can share a channel.
    ambiguous = bool(roster and sum(entry.kind == 'human' for entry in roster.entries) > 1)
    if calendar_context:
        sources = calendar_context.participants_by_source()
        ambiguous = ambiguous or any(
            sum(remote_human(p.name) for p in participants or ()) > 1
            for participants in (
                calendar_context.participants,
                sources.expected_calendar,
                sources.observed_screen_listing,
            )
        )
    observed_tiles = calendar_context.participants_by_source().observed_call_tiles if calendar_context else None
    return ConversationPromptPrefix(
        conversation_id=conversation_id,
        context=context,
        transcript_segment_ids=source_ids,
        has_usable_content=_transcript_has_source_content(transcript, source_ids)
        or bool(photo_descriptions and photo_descriptions != 'None'),
        shaped_context=shaped_context,
        title_people=title_people,
        owner_names=owner_names,
        account_owner_name=account_owner_name or None,
        known_spellings=known_spellings,
        speaker_names=tuple(source_speaker_names.items()),
        meeting_names=(
            tuple(participant.name for participant in calendar_context.participants if participant.name)
            if calendar_context
            else ()
        ),
        transcript_body=transcript,
        owner_call_speaker=owner_call_speaker,
        call_identity_ambiguous=ambiguous,
        call_tile_names=tuple(p.name for p in observed_tiles or () if p.name and not looks_like_ai_agent_name(p.name)),
        call_tile_agent_names=tuple(
            p.name for p in observed_tiles or () if p.name and looks_like_ai_agent_name(p.name)
        ),
    )
