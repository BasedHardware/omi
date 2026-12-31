"""Project Home visibility from classification, wearer evidence, and validated Finish intent."""

import logging
import math
import re
from datetime import datetime, timedelta, timezone

from config.conversations_v3 import home_lists_short, junk_loop_guards_enabled, unresolved_loop_guard_enabled
from config.refactor_modes import default_on

from utils.conversations.admission import fragment_title, user_curated
from utils.conversations.fragment_visibility import is_relevance_discarded
from utils.conversations.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS, MIN_HOME_WORDS

logger = logging.getLogger(__name__)

# A listed short conversation this close to a listed full one is a fragment of the same talk (hide_short_beside).
SHORT_BESIDE_REACH = timedelta(minutes=5)
UNCERTAIN_FRAGMENT_WORDS = 20
# Keep unowned background clips below the word minimum hidden even when short cards are listed.
BACKGROUND_CLIP_SECONDS = 60
HOME_FRAGMENT_FILTER_ENV = 'CONVERSATIONS_V3_HOME_FRAGMENT_FILTER'
# A titled card that ended longer ago than this keeps its place on Home when its window is rebuilt (keep_settled).
SETTLED_AGE = timedelta(days=1)
KEEP_SETTLED_ENV = 'CONVERSATIONS_V3_KEEP_SETTLED_CARDS'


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
    clip_seconds=None,
):
    """``(kind, hidden, reason)``. ``list_short`` keeps a finished automatic conversation under the word
    minimum on Home: it was listed while in progress, so hiding it at the end reads as a lost conversation.
    Its reason still names the minimum, which is what keeps it out of conversation-created delivery.
    ``clip_seconds`` (``unowned_clip_seconds``) is the card's length when nobody on it is recognised or labelled: the
    outline's background verdict then hides a clip under ``BACKGROUND_CLIP_SECONDS`` only below the configured word minimum.
    """
    uncertain = kind == 'background' and not any(
        recordings[rid].get('_v3_wearer_recognized')
        or any(s.get('is_user') is True for s in recordings[rid].get('transcript_segments') or [])
        for rid in recording_ids
    )
    if uncertain:
        count = words if own_words is None else own_words
        kind = 'conversation'
        clip = clip_seconds is not None and clip_seconds < BACKGROUND_CLIP_SECONDS
        if finished and not manual_end and count < uncertain_background_min_words:
            return (
                kind,
                clip or not list_short or (count < UNCERTAIN_FRAGMENT_WORDS and fragment_filter_enabled()),
                'uncertain_background_below_word_minimum',
            )
    if kind in {'media', 'background'}:
        reason = 'media' if kind == 'media' else 'background_wearer_recognized'
        return kind, not manual_end, reason
    if finished and not manual_end and words < MIN_HOME_WORDS:
        return kind, not list_short, 'below_word_minimum'
    return kind, False, 'wearer_recognition_uncertain' if uncertain else 'manual_end' if manual_end else 'conversation'


def unowned_clip_seconds(segments, seconds):
    """``seconds`` for ``project``'s short-clip rule, or None where it does not apply."""
    from utils.conversations.v3 import pre_filter

    return seconds if unresolved_loop_guard_enabled() and pre_filter.unowned(segments) else None


def unowned_junk(segments, language):
    """The Home hide reason of an automatic card nobody is recognised or labelled on whose own words prove it is not a
    talk (``CONVERSATIONS_V3_UNRESOLVED_LOOP_GUARD``), or None. A missing owner alone never hides a card."""
    from utils.conversations.v3 import pre_filter

    if not unresolved_loop_guard_enabled():
        return None
    if pre_filter.hallucination_loop(segments, language):
        return 'recognizer_loop'
    return 'transit_announcement' if pre_filter.transit_announcements(segments) else None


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


def _listed_short(row):
    return (
        _span(row) is not None
        and row.get('home_hidden') is False
        and row.get('home_hidden_reason') in BELOW_MINIMUM_REASONS
        and not row.get('manual_end')
        and not row.get('deleted')
        and not row.get('discarded')
        and not user_curated(row)
    )


def _carries_action_items(row):
    structured = row.get('structured') or {}
    items = (
        structured.get('action_items') if isinstance(structured, dict) else getattr(structured, 'action_items', None)
    )
    count = row.get('action_items_count')
    return bool(items) or bool(row.get('action_items')) or (type(count) is int and count > 0)


def _words(row):
    from utils.conversations.v3.word_floor import text_word_count

    return sum(text_word_count(str(s.get('text') or '')) for s in row.get('transcript_segments') or [])


def _owner_speech(segment):
    return segment.get('is_user') is True or segment.get('speaker_identity_status') == 'user'


def _fragment_words(row):
    """``_words`` as ``hide_fragments`` weighs them (``CONVERSATIONS_V3_JUNK_LOOP_GUARDS``); the transcript keeps
    every word, only Home's count changes. A one- or two-word loop (``pre_filter.SHORT_REPEAT_MIN_RUN``+ copies)
    counts once only where ``pre_filter`` collapses it: speakers positively proved not the owner
    (``pre_filter.positively_not_owner``). An unresolved loop may be the wearer and counts in full; a long one
    ("Takk." forty times over eleven minutes) leaves Home as a hollow envelope (``admission.home_hide_reason``).
    Then a card with no recognised or hand-labelled owner speech, labelled with a spaced language (never
    ``multi`` or none), whose unspaced-script letters come slower than ``pre_filter.ISLAND_MAX_RATE`` a second over
    the card, counts only its other words. That is the sparse script a recognizer writes over near-silence
    (``pre_filter``'s islands), here also when speaker resolution abstained. Real speech in that script is denser."""
    from utils.conversations.v3 import pre_filter, quality_guards
    from utils.conversations.v3.word_floor import text_word_count

    if not junk_loop_guards_enabled():
        return _words(row)
    segments = [s for s in row.get('transcript_segments') or [] if isinstance(s, dict)]

    def unowned(segment):
        return not (
            pre_filter.default_is_owner(segment)
            or segment.get('speaker_label_source') in pre_filter.MANUAL_LABEL_SOURCES
        )

    owner_compared = quality_guards.compared_owner(row.get('speaker_resolution'))

    def proven(segment):  # the transcript projection's collapse test, never wider
        return pre_filter.positively_not_owner(segment, pre_filter.default_is_owner, owner_compared)

    counted, _ = pre_filter.collapse_short_runs(segments, proven)
    texts = [pre_filter.collapse_text(str(s.get('text') or ''), short=proven(s))[0] for s in counted]
    words = sum(text_word_count(text) for text in texts)
    span = _span(row)
    language = str(row.get('language') or '').lower().replace('_', '-').split('-')[0]
    if span is None or language in {'', 'multi', *pre_filter.UNSPACED_LANGUAGES} or not all(map(unowned, segments)):
        return words
    split = [pre_filter.script_split(text) for text in texts]
    script = sum(letters for letters, _ in split)
    seconds = (span[1] - span[0]).total_seconds()
    if not script or seconds <= 0 or script / seconds >= pre_filter.ISLAND_MAX_RATE:
        return words
    return sum(text_word_count(rest) for _, rest in split)


def _title_key(row):
    structured = row.get('structured') or {}
    title = structured.get('title') if isinstance(structured, dict) else None
    return ' '.join(re.sub(r'[^\w]+', ' ', str(title or '').casefold()).split())


def hide_fragments(rows, existing, reach=SHORT_BESIDE_REACH):
    """Hide a listed automatic short conversation of this pass that is a fragment by itself: under
    ``UNCERTAIN_FRAGMENT_WORDS`` own words (``_fragment_words``; the uncertain-background floor), or with no
    owner speech and the title of a media conversation within ``reach`` (the same audio, split off). A manual end
    and a card carrying an action item stay listed. The row keeps its reason. Returns the ids it hid."""
    planned = {row.get('id') for row in rows}
    media = [
        (key, span)
        for row in [*rows, *(row for rid, row in (existing or {}).items() if rid not in planned)]
        if row.get('kind') == 'media'
        and not row.get('deleted')
        and (key := _title_key(row))
        and (span := _span(row)) is not None
    ]
    hidden = []
    for row in rows:
        if not _listed_short(row) or _carries_action_items(row) or (span := _span(row)) is None:
            continue
        start, end = span
        key = _title_key(row)
        if _fragment_words(row) < UNCERTAIN_FRAGMENT_WORDS or (
            key
            and not any(_owner_speech(s) for s in row.get('transcript_segments') or [])
            and any(other == key and m[0] - reach < end and start < m[1] + reach for other, m in media)
        ):
            row['home_hidden'] = True
            hidden.append(row.get('id'))
    return hidden


def hide_short_chains(rows, reach=SHORT_BESIDE_REACH):
    """Hide all but one listed short conversation of each chain this pass plans: shorts whose spans lie within
    ``reach`` of one another with no full card beside them (``hide_short_beside`` ran first). Home keeps every
    member carrying action items, else the one with the most words, so each chain keeps a listed card and no
    hidden card holds a task. A short with no short within reach is untouched; a manual end is never hidden.
    Stored rows never take part: this pass may still remove or retire them. Rows keep their reason. Returns the
    ids it hid."""
    members = sorted(((span, row) for row in rows if _listed_short(row) and (span := _span(row))), key=lambda m: m[0])
    chains: list[list[dict]] = []
    reach_end = None
    for (start, end), row in members:
        if reach_end is None or start >= reach_end:
            chains.append([row])
            reach_end = end + reach
        else:
            chains[-1].append(row)
            reach_end = max(reach_end, end + reach)
    hidden = []
    for chain in chains:
        if len(chain) < 2:
            continue
        keep = [row for row in chain if _carries_action_items(row)] or [
            max(chain, key=lambda row: (_words(row), str(row.get('id'))))
        ]
        for row in chain:
            if not any(row is kept for kept in keep):
                row['home_hidden'] = True
                hidden.append(row.get('id'))
    return hidden


def reproject_after_omission(live, all_rows, existing, omitted, now, reach=SHORT_BESIDE_REACH):
    """Recalculate short-beside and short-chain visibility for surviving cards after omitted targets are dropped.

    Returns the set of surviving row IDs whose ``home_hidden`` changed.
    """
    if not home_lists_short():
        return set()
    omitted_rows = [row for row in all_rows if row.get('id') in omitted]
    omitted_full = [span for row in omitted_rows if _listed_full(row) and (span := _span(row)) is not None]
    omitted_short = fragment_filter_enabled() and any(
        row.get('home_hidden_reason') in BELOW_MINIMUM_REASONS and not row.get('manual_end') for row in omitted_rows
    )
    if not omitted_full and not omitted_short:
        return set()
    candidates = []
    for row in live:
        span = _span(row)
        if (
            span is None
            or row.get('home_hidden') is not True
            or row.get('home_hidden_reason') not in BELOW_MINIMUM_REASONS
            or row.get('manual_end')
        ):
            continue
        start, end = span
        if omitted_short or any(other[0] - reach < end and start < other[1] + reach for other in omitted_full):
            candidates.append(row)
    if not candidates:
        return set()
    before = {row['id']: row.get('home_hidden') for row in live if row.get('id')}
    for row in candidates:
        row['home_hidden'] = False
    surviving_existing = {cid: row for cid, row in (existing or {}).items() if cid not in omitted}
    keep_settled(with_short_beside_hidden(live, surviving_existing), surviving_existing, now)
    return {row['id'] for row in live if row.get('id') and row.get('home_hidden') != before.get(row['id'])}


def with_short_beside_hidden(rows, existing):
    """A builder pass's rows, with ``hide_short_beside`` (then ``hide_fragments`` and ``hide_short_chains`` under
    the fragment filter) applied while short conversations are listed."""
    if home_lists_short():
        hidden = hide_short_beside(rows, existing)
        if hidden:
            logger.info('event=v3_short_beside_hidden rows=%d', len(hidden))
        if fragment_filter_enabled():
            if fragments := hide_fragments(rows, existing):
                logger.info('event=v3_short_fragment_hidden rows=%d', len(fragments))
            if chained := hide_short_chains(rows):
                logger.info('event=v3_short_chain_hidden rows=%d', len(chained))
    return rows


def _timestamp(value):
    """Parse a timezone-aware ``datetime`` or positive finite epoch seconds into UTC ``datetime``, else ``None``."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return datetime.fromtimestamp(value, timezone.utc)
    return None


def _settled_on_home(card, now):
    """Whether the stored ``card`` is a completed automatic conversation that Home has listed under a real title
    for more than ``SETTLED_AGE``. Checks wall-clock settlement age on every present stamp
    (``summary_completed_at``, ``v3_first_title_at``, ``terminal_family_at``) so offline-sync and backfilled cards
    written minutes ago from older audio are still judged fresh; unstamped backfilled rows count as fresh, and older
    non-backfilled rows lacking all three stamps fall back to ``finished_at``. Missing, naive, malformed or reversed
    times: False."""
    from database.conversations import is_visible_conversation

    if not card or not default_on(KEEP_SETTLED_ENV) or (span := _span(card)) is None:
        return False
    start, end = span
    if not isinstance(now, datetime) or now.tzinfo is None or start.tzinfo is None or end.tzinfo is None:
        return False
    if start > end or now - end <= SETTLED_AGE:
        return False
    stamped = False
    for stamp_field in ('summary_completed_at', 'v3_first_title_at', 'terminal_family_at'):
        if (raw := card.get(stamp_field)) is not None:
            stamped = True
            settled_at = _timestamp(raw)
            if settled_at is None or now - settled_at <= SETTLED_AGE:
                return False
    if not stamped and card.get('backfilled'):
        return False
    structured = card.get('structured') if isinstance(card.get('structured'), dict) else {}
    title = str(card.get('user_title') or '').strip() or str(structured.get('title') or '').strip()
    return (
        bool(card.get('v3_derived'))
        and card.get('home_hidden') is False
        and card.get('status') == 'completed'
        and not card.get('v3_process_pending')
        and not card.get('v3_backfill_process_pending')
        and card.get('data_protection_level') not in {'private', 'e2ee'}
        and not card.get('v3_unlocked')
        and not card.get('manual_end')
        and not card.get('sync_merged_into')
        and not is_relevance_discarded(card)
        and is_visible_conversation(card, presentation=True, hide_home=True)
        and bool(title)
        and not fragment_title(title)
    )


def _timed(card):
    """The card's segments on the recorded clock (epoch seconds)."""
    origin = card['started_at'].timestamp()
    for s in card.get('transcript_segments') or []:
        if isinstance(s, dict) and s.get('text'):
            try:
                start = float(s.get('start') or 0)
                end = max(start, float(s.get('end') or start))
            except (TypeError, ValueError):
                continue
            yield {**s, 'start': origin + start, 'end': origin + end}


def _shown_by_others(card, others):
    """Whether most of ``card``'s words are on other listed cards at the same recorded time: its speech
    moved there, or a fuller copy of it landed there. Same line (``planner.present_in``), or the same run of words
    under other line breaks (``sync_repeats.hide``). A card without words or valid bounds shows nothing: True."""
    from utils.conversations.v3 import planner, sync_repeats

    card_span = _span(card)
    if card_span is None or card_span[0].tzinfo is None or card_span[1].tzinfo is None:
        return True
    own = list(_timed(card))
    start, end = card_span
    near = [
        o
        for o in others
        if (span := _span(o)) is not None
        and span[0].tzinfo is not None
        and span[1].tzinfo is not None
        and span[0] < end
        and start < span[1]
    ]
    lines = [line for other in near for line in _timed(other)]
    if own and not lines:
        return False

    def at(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc)

    present = planner.present_in(lines)
    left = [
        {'start': at(s['start']), 'end': at(s['end']), 'text': s['text'], 'segment': {'speaker_id_scope': 'sync:'}}
        for s in own
        if not present(s)
    ]
    covers = [sync_repeats.Cover(at(s['start']), at(s['end']), s['text']) for s in lines]
    return 2 * planner.word_count(sync_repeats.hide(left, covers)) <= planner.word_count(own)


def keep_settled(rows, existing, now):
    """The last word on Home for a builder pass: a rebuilt card that was settled on Home (``_settled_on_home``) and
    that this pass would hide gets its stored Home fields back, so late audio never takes a card away that the
    person has seen for more than a day. Nothing else on the row changes, and a card stored hidden stays hidden.

    It still leaves Home when it has no words left or other listed cards show most of them (``_shown_by_others``).
    Two settled copies of one talk are decided in turn, wordiest first, so one of them always stays. A continuation
    (``planner.HOME_OWNER_FIELD``) keeps showing as its owner does."""
    from database.conversations import is_visible_conversation
    from utils.conversations.v3 import planner

    kept, planned = {}, {row.get('id') for row in rows}
    stored = [row for cid, row in existing.items() if cid not in planned]
    hidden = [
        row
        for row in rows
        if row.get('home_hidden')
        and row.get('home_hidden_reason') != 'source_unavailable'
        and not is_pre_pairing_quarantined(row)
        and not row.get('deleted')
        and not row.get('discarded')
        and not row.get('sync_merged_into')
        and row.get('data_protection_level') not in {'private', 'e2ee'}
        and _settled_on_home(existing.get(row.get('id')), now)
    ]
    for row in sorted(hidden, key=lambda row: (-_words(row), str(row.get('id')))):
        listed = (
            other
            for other in [*rows, *stored]
            if other is not row and is_visible_conversation(other, presentation=True, hide_home=True)
        )
        prior = existing[row['id']]
        if not _words(row) or _shown_by_others(row, listed):
            continue
        row.update({field: prior.get(field) for field in ('home_hidden', 'home_hidden_reason', 'kind')})
        kept[row['id']] = row
    for row in rows:
        if (
            (owner := kept.get(row.get(planner.HOME_OWNER_FIELD))) is not None
            and row.get('home_hidden_reason') != 'source_unavailable'
            and not is_pre_pairing_quarantined(row)
            and not row.get('deleted')
            and not row.get('discarded')
            and not row.get('sync_merged_into')
            and row.get('data_protection_level') not in {'private', 'e2ee'}
        ):
            row.update({field: owner.get(field) for field in ('home_hidden', 'home_hidden_reason')})
    if kept:
        logger.info('event=v3_settled_card_kept path=rebuild rows=%d', len(kept))
    return rows


def neighbour_patches(rows, existing, now, *, exclude=()):
    """Only Home bits for already-loaded, unplanned shorts beside a completed full card of this pass. A settled card
    (``keep_settled``) stays unless the cards this pass lists show most of its words."""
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
        and not is_pre_pairing_quarantined(row)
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
    hidden = _hide_near(shorts, full, SHORT_BESIDE_REACH)
    listed = [r for r in rows if is_visible_conversation(r, presentation=True, hide_home=True)]
    kept = {c for c in hidden if _settled_on_home(existing[c], now) and not _shown_by_others(existing[c], listed)}
    if kept:
        logger.info('event=v3_settled_card_kept path=neighbour rows=%d', len(kept))
    return {cid: home_visibility_index.stamp({'home_hidden': True}, existing[cid]) for cid in hidden if cid not in kept}
