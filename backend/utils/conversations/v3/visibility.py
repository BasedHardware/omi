"""Project Home visibility from classification, wearer evidence, and validated Finish intent."""

import logging
from datetime import datetime, timedelta

from config.conversations_v3 import home_lists_short
from config.refactor_modes import default_on

from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS, MIN_HOME_WORDS

logger = logging.getLogger(__name__)

# A listed short conversation this close to a listed full one is a fragment of the same talk (hide_short_beside).
SHORT_BESIDE_REACH = timedelta(minutes=5)
UNCERTAIN_FRAGMENT_WORDS = 20
HOME_FRAGMENT_FILTER_ENV = 'CONVERSATIONS_V3_HOME_FRAGMENT_FILTER'


def fragment_filter_enabled():
    return default_on(HOME_FRAGMENT_FILTER_ENV)


def hydrate_recognition(uid, recordings, windows):
    from utils.speakers.evidence import get_evidence, project_labels

    ids = {line['conversation_id'] for w in windows if w['kind'] == 'background' for line in w['lines']}
    for rid in ids:
        row = recordings[rid]
        segments = row.get('transcript_segments') or []
        recognized = any(s.get('is_user') is True for s in segments)
        if not recognized:
            evidence = get_evidence(uid, rid)
            if evidence is not None:
                labels = project_labels(evidence, row.get('manual_speaker_assignments') or {})
                recognized = any(labels.get(s.get('id'), (False, None))[0] for s in segments)
        # Transient input, never a new identity decision or a persisted claim.
        row['_v3_wearer_recognized'] = recognized


def project(
    kind,
    recordings,
    recording_ids,
    *,
    words,
    finished,
    manual_end,
    own_words=None,
    uncertain_background_min_words=150,
    list_short=False,
):
    """``(kind, hidden, reason)``. ``list_short`` keeps a finished automatic conversation under the word
    minimum on Home: it was listed while in progress, so hiding it at the end reads as a lost conversation.
    Its reason still names the minimum, which is what keeps it out of conversation-created delivery."""
    uncertain = kind == 'background' and not any(
        recordings[rid].get('_v3_wearer_recognized')
        or any(s.get('is_user') is True for s in recordings[rid].get('transcript_segments') or [])
        for rid in recording_ids
    )
    if uncertain:
        count = words if own_words is None else own_words
        kind = 'conversation'
        if finished and not manual_end and count < uncertain_background_min_words:
            return (
                kind,
                not list_short or (count < UNCERTAIN_FRAGMENT_WORDS and fragment_filter_enabled()),
                'uncertain_background_below_word_minimum',
            )
    if kind in {'media', 'background'}:
        reason = 'media' if kind == 'media' else 'background_wearer_recognized'
        return kind, not manual_end, reason
    if finished and not manual_end and words < MIN_HOME_WORDS:
        return kind, not list_short, 'below_word_minimum'
    return kind, False, 'wearer_recognition_uncertain' if uncertain else 'manual_end' if manual_end else 'conversation'


def _span(row):
    start, end = row.get('started_at'), row.get('finished_at')
    return (start, end) if isinstance(start, datetime) and isinstance(end, datetime) else None


def _listed_full(row):
    """A full conversation Home shows: Home's own reader predicate, then not under a word minimum."""
    from database.conversations import is_visible_conversation

    return (
        bool(row.get('v3_derived'))
        and is_visible_conversation(row, presentation=True, hide_home=True)
        and row.get('home_hidden_reason') not in BELOW_MINIMUM_REASONS
        and _span(row) is not None
    )


def hide_short_beside(rows, existing, reach=SHORT_BESIDE_REACH):
    """Hide each listed short conversation of this pass (``list_short``) that a listed full conversation lies
    within ``reach`` of. Measured on an owner's three days, 211 of 273 short rows sat beside a full card
    (fragments of a talk Home already shows) and 62 stood alone (a talk Home would otherwise lose). The full
    neighbour is one this pass plans or one the loader read: it reads every derived row within its margin (at
    least 20 minutes) of the speech it plans. The row keeps its reason, so it still owes no created delivery.
    Returns the ids it hid."""
    planned = {row.get('id') for row in rows}
    candidates = [row for row in rows if _listed_full(row)]
    candidates += [row for rid, row in (existing or {}).items() if rid not in planned and _listed_full(row)]
    full = [(row.get('id'), span) for row in candidates if (span := _span(row)) is not None]  # narrows the type
    return _hide_near(rows, full, reach)


def _hide_near(rows, full, reach):
    hidden = []
    for row in rows:
        span = _span(row)
        if (
            span is None
            or row.get('home_hidden') is not False
            or row.get('home_hidden_reason') not in BELOW_MINIMUM_REASONS
            or row.get('manual_end')
        ):
            continue
        start, end = span
        if any(cid != row.get('id') and other[0] - reach < end and start < other[1] + reach for cid, other in full):
            row['home_hidden'] = True
            hidden.append(row.get('id'))
    return hidden


def with_short_beside_hidden(rows, existing):
    """A builder pass's rows, with ``hide_short_beside`` applied while short conversations are listed."""
    if home_lists_short():
        hidden = hide_short_beside(rows, existing)
        if hidden:
            logger.info('event=v3_short_beside_hidden rows=%d', len(hidden))
    return rows


def neighbour_patches(rows, existing, *, exclude=()):
    """Only Home bits for already-loaded, unplanned shorts beside a completed full card of this pass."""
    from config.record_wal_duplicate import has_retained_custody
    from database import home_visibility_index
    from database.conversations import is_visible_conversation
    from utils.conversations.v3.word_floor import text_word_count

    if not home_lists_short() or not fragment_filter_enabled():
        return {}
    occupied = set(exclude) | {r['id'] for r in rows} | {cid for r in rows for cid in r.get('_v3_absorbed', ())}
    shorts = [
        dict(row)
        for cid, row in existing.items()
        if cid not in occupied
        and not row.get('v3_home_owner')
        and 'v3_home_owner_cut' not in row
        and row.get('v3_derived')
        and row.get('status') == 'completed'
        and row.get('home_hidden_reason') in BELOW_MINIMUM_REASONS
        and not has_retained_custody(row)
        and is_visible_conversation(row, presentation=True, hide_home=True)
    ]
    if not shorts:
        return {}
    full = [
        (r['id'], _span(r))
        for r in rows
        if r.get('status') == 'completed'
        and _listed_full(r)
        and sum(text_word_count(s.get('text') or '') for s in r.get('transcript_segments') or []) >= MIN_HOME_WORDS
    ]
    if not full:
        return {}
    return {
        cid: home_visibility_index.stamp({'home_hidden': True}, existing[cid])
        for cid in _hide_near(shorts, full, SHORT_BESIDE_REACH)
    }
