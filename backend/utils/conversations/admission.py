"""One life-graph admission predicate for every derived consumer (ruling: R-20261026-02).

A card that Home hides, or whose kind or content kind is media, background, bystander or noise, never reaches the
life graph: memories, action items, short tasks, summary eligibility, L1 admission and the daily summary or recap
all ask ``excluded_by_r20261026_02``. It is independent of ``MEDIA_NOISE_MODE``. It never touches the card's audio
or transcript and never sets ``discarded``. ``CONVERSATIONS_R20261026_02_V3_GATE=off`` admits everything again.

``CONVERSATIONS_V3_QUALITY_GUARDS`` (default on) adds the zero-owner guard for personal extraction and the
write-time Home hide of hollow envelopes and fragment-titled cards. Pure: no IO.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from config.conversations_v3 import quality_guards_enabled, r20261026_02_gate_enabled
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.user_authority import protected_from_stored_media
from utils.conversations.v3.word_floor import (
    BELOW_MINIMUM_REASONS,
    MIN_HOME_WORDS,
    has_unspaced_script,
    text_word_count,
)

PASSIVE_KINDS = frozenset({'media', 'background', 'bystander', 'noise'})
PASSIVE_CONTENT_KINDS = frozenset({'media', 'noise'})
# Consumers that write personal facts or commitments: the zero-owner guard applies to them.
PERSONAL_CONSUMERS = frozenset({'memories', 'action_items', 'short_tasks'})
# Explicit non-owner labels are also used by transcript admission, which has no resolver receipt.
NON_OWNER_STATUSES = frozenset({'not_user'})

HOLLOW_REASON = 'hollow_envelope'
FRAGMENT_TITLE_REASON = 'fragment_title'
HOLLOW_MIN_SECONDS = 600
HOLLOW_MAX_WORDS = 50
FRAGMENT_MAX_WORDS = 60
# Home hide reasons this rule owns: a later automatic write that no longer finds the card hollow or a fragment
# (a WAL append brought real speech) shows it again. Other rules' hide reasons are never touched.
OWNED_HIDE_REASONS = frozenset({HOLLOW_REASON, FRAGMENT_TITLE_REASON})
# Generic placeholder titles the outline and notes give a card with nothing to say. Anchored at both ends: a real
# title that merely starts with one of these words ("Background check timeline") never matches.
_FRAGMENT_TITLE = re.compile(
    r'^\s*(?:'
    r'(?:brief\s+)?(?:unclear|fragmentary|unintelligible|indistinct|mixed\s+background|background|nearby\s+room)'
    r'(?:\s+(?:room|background|nearby))?'
    r'\s+(?:speech|audio|fragments?|conversation|chatter|talk|playback|remarks?|noise|discussion|exchange)'
    r'(?:\s+fragments?)?'
    r'|unclear\s+(?:(?:japanese|swedish|norwegian|chinese|mandarin|korean|english)(?:\s+and\s+'
    r'(?:japanese|swedish|norwegian|chinese|mandarin|korean|english))?|multilingual|foreign[- ]language)'
    r'\s+(?:speech|fragments?|audio)|brief\s+multilingual\s+room\s+talk'
    r'|unclear|fragmentary|unintelligible'
    r')\s*[.!]?\s*$',
    re.IGNORECASE,
)


def _field(row: Any, name: str, default: Any = None) -> Any:
    value = row.get(name, default) if isinstance(row, Mapping) else getattr(row, name, default)
    return getattr(value, 'value', value)


def excluded_by_r20261026_02(conversation: Any) -> bool:
    """True when this card stays out of the life graph (always False while the gate is off).

    Current user authority (kept or restored, a user title, photos, manually labelled owner speech) outranks a
    passive classification, exactly as it outranks a stored media kind in ``relevance_content``.
    """
    if is_pre_pairing_quarantined(conversation):
        return True
    if conversation is None or not r20261026_02_gate_enabled():
        return False
    passive = bool(
        _field(conversation, 'home_hidden') is True
        or _field(conversation, 'kind') in PASSIVE_KINDS
        or _field(conversation, 'content_kind') in PASSIVE_CONTENT_KINDS
    )
    return passive and not _user_authority(conversation)


def _user_authority(conversation: Any) -> bool:
    return protected_from_stored_media(conversation)


def admit_to_life_graph(conversation: Any) -> bool:
    """The positive form of ``excluded_by_r20261026_02``."""
    return not excluded_by_r20261026_02(conversation)


def is_fragment(conversation: Any) -> bool:
    """Under the Home word minimum, and neither a task in it nor its owner says that it matters."""
    return bool(
        _field(conversation, 'home_hidden_reason') in BELOW_MINIMUM_REASONS
        and not _field(_field(conversation, 'structured'), 'action_items')
        and not user_curated(conversation)
        and not protected_from_stored_media(conversation)
    )


def owner_absence_conclusive(segments: Any, resolution: Any = None) -> bool:
    """Require an explicit non-owner decision for every segment (ruling: R-20261026-02).

    A resolved receipt allows ``no_match`` to decide because the pass included the owner voiceprint.
    Missing ``speaker_identity_status`` (for example, unenrolled users or legacy segments where
    ``is_user`` defaults to False), ``unknown``, and ``ambiguous`` all abstain so personal
    extraction is never silently blocked without positive non-owner evidence.
    """
    rows = list(segments or ())
    if not rows:
        return False
    owner_compared = _field(resolution, 'status') == 'resolved' and _field(resolution, 'owner_profile_compared') is True
    for segment in rows:
        if _field(segment, 'is_user') is True:
            return False
        status = _field(segment, 'speaker_identity_status')
        if status not in NON_OWNER_STATUSES and not (status == 'no_match' and owner_compared):
            return False
    return True


def short_manual_self_note(conversation: Any) -> bool:
    """A short manual Finish with one voice and no explicit non-owner label: the owner's own voice note."""
    if _field(conversation, 'manual_end') is not True:
        return False
    segments = list(_field(conversation, 'transcript_segments') or ())
    if not segments or any(_field(s, 'speaker_identity_status') in NON_OWNER_STATUSES for s in segments):
        return False
    voices = {
        _field(s, 'speaker_id') if _field(s, 'speaker_id') is not None else _field(s, 'speaker') for s in segments
    }
    words = sum(text_word_count(str(_field(s, 'text') or '')) for s in segments)
    return len(voices) == 1 and words < MIN_HOME_WORDS


def blocks_personal_extraction(conversation: Any, consumer: str) -> bool:
    """Memories / action items / short tasks: R-20261026-02 plus a conclusive zero-owner card.

    A short single-voice manual note (``short_manual_self_note``) abstains from the zero-owner guard only: the owner
    chose to capture it, and a voiceprint ``no_match`` on a seconds-long note is a likely false reject, not proof the
    owner was absent. A long or multi-voice manual capture keeps the guard, and a manual-end card the gate calls
    media, background or hidden stays excluded by R-20261026-02 above.
    """
    if excluded_by_r20261026_02(conversation):
        return True
    if consumer not in PERSONAL_CONSUMERS or not quality_guards_enabled() or conversation is None:
        return False
    if (
        _field(conversation, 'source') == 'external_integration'
        or short_manual_self_note(conversation)
        or _user_authority(conversation)
    ):
        return False
    return owner_absence_conclusive(
        _field(conversation, 'transcript_segments'), _field(conversation, 'speaker_resolution')
    )


def fragment_title(title: Any) -> bool:
    return bool(title) and _FRAGMENT_TITLE.fullmatch(str(title)) is not None


def _sparse_script_placeholder(segments, words, seconds):
    # Calibrated on real Velma near-silence cards (0.06–0.71 script-words/s, 19–56% timestamp
    # coverage across 25 s spans, <60 whitespace tokens) vs real CJK speech (>=1.56 script-words/s).
    if not seconds or seconds < 90 or not 1 <= len(segments) <= 20 or words / seconds > 0.75:
        return False
    duration = previous = 0.0
    texts = []
    for segment in segments:
        start, end = _field(segment, 'start'), _field(segment, 'end')
        if (
            type(start) not in (int, float)
            or type(end) not in (int, float)
            or not previous - 0.05 <= start < end <= seconds + 0.5
        ):
            return False
        duration += end - start
        previous = end
        texts.append(str(_field(segment, 'text', '') or ''))
    text = ' '.join(texts)
    return duration <= seconds * 0.6 and len(text.split()) < FRAGMENT_MAX_WORDS and has_unspaced_script(text)


def home_hide_reason(
    *, title: Any, words: int, seconds: float | None, manual_end: bool, segments=(), outline_kind: Any = None
) -> str | None:
    """The write-time Home hide of an automatic card with nothing to show, or None.

    A hollow envelope (at least ten minutes, fewer than fifty words) or a generic placeholder title over fewer
    than sixty words. Sparse short script utterances with no owner speech are hidden whatever the title: under
    sixty words, or under the Home minimum when the outline already called the card background (real speech in
    that script is several times denser). A manual Finish always stays on Home. Callers decide at write time
    only, so Home list reads never decode a transcript to judge a row.
    """
    if manual_end or not quality_guards_enabled():
        return None
    if seconds is not None and seconds >= HOLLOW_MIN_SECONDS and words < HOLLOW_MAX_WORDS:
        return HOLLOW_REASON
    if fragment_title(title) and (words < FRAGMENT_MAX_WORDS or _sparse_script_placeholder(segments, words, seconds)):
        return FRAGMENT_TITLE_REASON
    if (
        (words < FRAGMENT_MAX_WORDS or (outline_kind == 'background' and words < MIN_HOME_WORDS))
        and not any(_owner_speech(segment) for segment in segments)
        and _sparse_script_placeholder(segments, words, seconds)
    ):
        return FRAGMENT_TITLE_REASON
    return None


def _owner_speech(segment: Any) -> bool:
    return (
        _field(segment, 'is_user') is True
        or _field(segment, 'speaker_identity_status') == 'user'
        or _field(segment, 'speaker_label_source') == 'manual'
    )


def _judgeable(conversation: Any) -> bool:
    """A processed, kept conversation whose transcript is decoded in memory: never judge an undecoded one."""
    return (
        conversation is not None
        and not _field(conversation, 'discarded')
        and isinstance(_field(conversation, 'transcript_segments'), (list, tuple))
    )


def user_curated(conversation: Any) -> bool:
    """Durable user authority the Home quality guard never overrides: the life-graph authority (kept or restored,
    a user title, photos, manually labelled owner speech, as ``relevance_salience.finalize_salience`` keeps photos
    and a user title on Home) or a star."""
    if is_pre_pairing_quarantined(conversation):
        return False
    return _field(conversation, 'starred') is True or _user_authority(conversation)


def processed_home_hide(conversation: Any) -> str | None:
    """``home_hide_reason`` for a processed conversation (decoded transcript in memory), or None.

    A user-curated card (photos, a user title, a star, kept) is never hollow or a fragment to Home: None, so a
    card this rule hid earlier shows again once it gains that authority."""
    if not _judgeable(conversation) or user_curated(conversation):
        return None
    start, end = _field(conversation, 'started_at'), _field(conversation, 'finished_at')
    seconds = (end - start).total_seconds() if isinstance(start, datetime) and isinstance(end, datetime) else None
    segments = _field(conversation, 'transcript_segments')
    words = sum(text_word_count(str(_field(segment, 'text', '') or '')) for segment in segments)
    structured = _field(conversation, 'structured')
    title = _field(structured, 'title') if structured is not None else None
    return home_hide_reason(
        segments=segments,
        title=title,
        words=words,
        seconds=seconds,
        manual_end=_field(conversation, 'manual_end') is True,
    )


# Automatic first-processing triggers: a user action on the row (reprocess, merge, open) never hides it.
_AUTOMATIC_TRIGGERS = frozenset({'capture_end', 'client_finalize', 'sync_update'})


def apply_at_write(conversation: Any, trigger: Any, *, user_kept: bool) -> None:
    """Processed-conversation write: hide a legacy (non-v3) hollow or fragment card from Home, or show it again
    once a later write (a WAL append with real speech) no longer finds it so, then strip notes tasks from any card
    the gate keeps out of the life graph, so the card agrees with the action-item store.

    Only this rule's own hide reasons are set or cleared; a card another rule hid keeps that rule's verdict.
    v3 cards get their Home hide from the planner (``planner.build``), which owns their visibility.
    """
    automatic = str(getattr(trigger, 'value', trigger)) in _AUTOMATIC_TRIGGERS
    if automatic and not user_kept and not _field(conversation, 'v3_derived') and _judgeable(conversation):
        reason = processed_home_hide(conversation)
        hidden = _field(conversation, 'home_hidden') is True
        owned = _field(conversation, 'home_hidden_reason') in OWNED_HIDE_REASONS
        if reason is not None and (not hidden or owned):
            conversation.home_hidden, conversation.home_hidden_reason = True, reason
        elif reason is None and hidden and owned:
            conversation.home_hidden, conversation.home_hidden_reason = False, None
    structured = _field(conversation, 'structured')
    if structured is not None and structured.action_items and blocks_personal_extraction(conversation, 'action_items'):
        structured.action_items = []
