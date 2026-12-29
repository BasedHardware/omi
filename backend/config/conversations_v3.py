"""Per-owner admission. Downstream work follows the stored recording marker."""

import hashlib
import logging
import os
import re

from config.flag_evaluations import record as record_evaluation
from config.refactor_modes import default_off, default_on
from config.rollout_cohorts import (
    V3_HOLDOUT_COHORT,
    RolloutCohortUnavailable,
    cohort_admits,
    in_rollout_cohort,
    parse_cohort,
    valid_uid,
)
from utils.conversations.v3 import client_capability
from utils.conversations import beta_client_marker
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def v3_intake_held_out(uid: str) -> bool:
    """Owner is in the ``conversations-v3-holdout`` cohort: their NEW captures keep legacy intake.

    Ask only after ``conversations_v3_enabled`` admitted the owner, and only where new intake is
    decided (``triggers.mark_new``, manual cuts, Home's read mode, ``/live`` with no active window).
    Stage admission itself never consults it, so Finish, ``/live`` and builders still reach existing
    v3 work. ``CONVERSATIONS_V3_HOLDOUT=off`` skips the read. Unknown membership admits (fails open)
    and is counted: failing closed would move every owner's new captures to legacy during a
    membership-store outage, and a cold cache can therefore still admit a held-out owner.
    """
    if not default_on('CONVERSATIONS_V3_HOLDOUT'):
        return False
    try:
        return in_rollout_cohort(uid, V3_HOLDOUT_COHORT)
    except RolloutCohortUnavailable:
        record_fallback(
            component='feature_flags',
            from_mode='v3_holdout',
            to_mode='admitted',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def conversations_v3_enabled(uid: str) -> bool:
    """``beta``: TestFlight-seen owners with a v3-capable app. ``all``: owners with a v3-capable app.

    Neither admits an owner whose apps all predate v3: those builds show the raw recording a capture
    ends with as a blank card that 404s (utils/conversations/v3/client_capability.py). The episodes
    marker alone is not proof: code before #25500 also wrote it for store-channel episode callers.
    New-intake callers also ask ``v3_intake_held_out`` after this returns True.
    """
    if not uid or os.getenv('CONVERSATIONS_V3', '').strip().lower() == 'off':
        return False
    stage = os.getenv('CONVERSATIONS_V3_STAGE', 'beta').strip().lower()
    if stage == 'beta' and beta_client_marker.client_seen_cached(uid) and client_capability.capable_cached(uid):
        return True
    if stage == 'all' and client_capability.capable_cached(uid):
        return True
    return in_rollout_cohort(uid, 'conversations-v3')


def skip_unchanged_writes_enabled() -> bool:
    return default_on('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES')


def bounded_pending_enabled() -> bool:
    return default_on('CONVERSATIONS_V3_BOUNDED_PENDING')


WAKE_COALESCE_ENV = 'CONVERSATIONS_V3_WAKE_COALESCE'
WAKE_COALESCE_PASSES = 'passes'
WAKE_COALESCE_ON_PERCENT_ENV = 'CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT'


def pass_wakes_coalesced() -> bool:
    """Both passes and on enable C2 and C3 for every builder pass."""
    if os.getenv(WAKE_COALESCE_ENV, '').strip().lower() == WAKE_COALESCE_PASSES:
        record_evaluation(WAKE_COALESCE_ENV, True)
        return True
    return default_off(WAKE_COALESCE_ENV)


def wake_coalesce_cohort(cid: str) -> str | None:
    """Select C1 owed-write names consistently across producers. Zero restores passes."""
    if not pass_wakes_coalesced() or not cid:
        return None
    try:
        percent = int(os.getenv(WAKE_COALESCE_ON_PERCENT_ENV, '0'))
    except ValueError:
        percent = 0
    selected = 0 < percent <= 100 and int(hashlib.sha256(cid.encode()).hexdigest(), 16) % 100 < percent
    record_evaluation(WAKE_COALESCE_ON_PERCENT_ENV, selected)
    return 'on' if selected else WAKE_COALESCE_PASSES


def commit_lease_renewal_enabled() -> bool:
    """Default on: a multi-batch projection commit renews the pass's lease before each later batch."""
    return default_on('CONVERSATIONS_V3_COMMIT_LEASE_RENEWAL')


def transcript_size_cap_enabled() -> bool:
    return default_on('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP')


def multipart_backfill_bound(row: dict) -> bool:
    """Exclude ambiguous lineage and directly undo-removable copies from multipart publication."""
    return any(row.get(key) for key in ('backfilled', 'v3_backfill_run', '_v3_backfill_run', 'v3_backfill_prior'))


def conversation_headroom_enabled() -> bool:
    return default_off('CONVERSATION_HEADROOM_WRITES')


def multipart_transcript_write_enabled(uid: str) -> bool:
    return default_off('CONVERSATIONS_V3_MULTIPART_WRITES') and cohort_admits(
        uid, os.getenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT')
    )


def multipart_transcript_reclamation_enabled() -> bool:
    """Requires explicit activation after bounded readers are serving and drained. It does not
    follow the write switch: a conversation already in parts keeps retiring parts while new
    promotions are off, and its queue of at most 128 must keep draining."""
    return default_off('CONVERSATIONS_V3_MULTIPART_RECLAIM')


def released_audio_purge_paused() -> bool:
    """Keep stored sound that outlives a deleted conversation until it is checked for speech no card shows.

    Paused, the sweep leaves ``v3_audio_purge_pending`` owed, and a conversation delete leaves an upload original that
    other conversations are linked to. Account erasure and operator erasures never ask. ``false`` resumes both.
    """
    return default_on('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED')


def size_quarantine_enabled() -> bool:
    """A one-seed pass Firestore rejects for size sets the seed and the pending sources its rejected commit
    writes aside, so the rest of the backlog drains."""
    return default_on('CONVERSATIONS_V3_SIZE_QUARANTINE')


def size_quarantine_filters() -> bool:
    """Whether live seeding skips held ids: load filters only on a bounded (UnlockedPage) pass, which needs
    CONVERSATIONS_V3_BOUNDED_PENDING. The sweep and the pass chain skip held ids under exactly this condition."""
    return size_quarantine_enabled() and bounded_pending_enabled()


def head_set_aside_enabled() -> bool:
    """Default off. A pending recording whose own closure keeps overflowing a closure budget, alone in its pass and
    in time, is set aside like a size-quarantined one so the recordings behind it are placed. The same for one
    that alone keeps planning a new conversation under a deleted id (target_deleted)."""
    return default_off('CONVERSATIONS_V3_HEAD_SET_ASIDE')


def head_set_aside_filters() -> bool:
    """Whether such heads are set aside and skipped: the size quarantine's list and skips carry them."""
    return head_set_aside_enabled() and size_quarantine_filters()


def finish_no_pointer_enabled() -> bool:
    return os.getenv('CONVERSATIONS_V3_FINISH_NO_POINTER', 'on').strip().lower() not in {'off', 'false', '0', 'no'}


def finish_newer_capture_enabled() -> bool:
    """Default on. A live-window Finish cuts a capture that sealed after the window's last speech and
    no window holds yet. Off cuts the window tail as before and skips the recent-capture read."""
    return os.getenv('CONVERSATIONS_V3_FINISH_NEWER_CAPTURE', 'on').strip().lower() not in {'off', 'false', '0', 'no'}


def live_recap_enabled(uid: str) -> bool:
    """Only explicit authenticated testers. Empty or invalid config closes the whole cohort."""
    raw = os.getenv('CONVERSATIONS_V3_LIVE_RECAP_COHORT', '')
    if not valid_uid(uid) or not all(token.strip().lower().startswith('uid:') for token in raw.split(',')):
        return False
    parsed = parse_cohort(raw)
    if parsed is None:
        return False
    members, _ = parsed
    return not any(set(member) & set('*?[]') for member in members) and uid in members


def live_title_enabled() -> bool:
    return os.getenv('CONVERSATIONS_V3_LIVE_TITLE', 'on').strip().lower() == 'on'


ROTATION_COHORT = 'v3-recording-rotation'
ROTATION_DEFAULTS = (180.0, 300.0)


def recording_rotation_enabled(uid: str) -> bool:
    """Listen seals long v3 recordings at short pauses. ``off`` (default), ``cohort`` or ``on``."""
    mode = os.getenv('CONVERSATIONS_V3_RECORDING_ROTATION', 'off').strip().lower()
    if mode == 'on':
        return True
    return mode == 'cohort' and in_rollout_cohort(uid, ROTATION_COHORT)


def rotation_seconds() -> tuple[float, float]:
    """(minimum age, hard cap) of a rotated recording; an invalid pair keeps the defaults."""
    try:
        age = float(os.getenv('CONVERSATIONS_V3_ROTATION_MIN_SECONDS', str(ROTATION_DEFAULTS[0])))
        cap = float(os.getenv('CONVERSATIONS_V3_ROTATION_MAX_SECONDS', str(ROTATION_DEFAULTS[1])))
    except ValueError:
        return ROTATION_DEFAULTS
    if not 60 <= age <= cap <= 3600:
        return ROTATION_DEFAULTS
    return age, cap


def uncertain_background_min_words() -> int:
    """Set to zero or ``off`` to restore stretch-based Home visibility."""
    raw = os.getenv('CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS', '150').strip().lower()
    if raw in {'off', 'false', 'no'}:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning('invalid CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS; using 150')
        return 150


def home_lists_short() -> bool:
    """On: a finished automatic conversation under the Home word minimum stays listed on Home."""
    return os.getenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'off').strip().lower() == 'on'


def capture_continuity_enabled() -> bool:
    """Default on. A stream gap inside one capture origin is not silence, and a manual-end cut waits
    (bounded) for the batch transcript of its own or a preceding sealed recording. Off restores the
    previous cut and gap rules and skips the predecessor read."""
    return os.getenv('CONVERSATIONS_V3_CAPTURE_CONTINUITY', 'on').strip().lower() not in {
        'off',
        'false',
        '0',
        'no',
    }


def absorb_late_speech_enabled() -> bool:
    """Default on. Late speech that the outline plans into the same conversation as a published card, before
    or inside it, joins that card (one notes rewrite under ``planner.late_rewrite``) instead of becoming a
    card of its own. Off restores separate late cards."""
    return default_on('CONVERSATIONS_V3_ABSORB_LATE_SPEECH')


def pending_capture_hold_enabled() -> bool:
    """Default on. An automatic stretch does not lock while a capture beside it still owes its transcript
    (``v3/pending_hold.py``), so its speech joins the card instead of starting one seconds later. Off restores the
    plain lock delay."""
    return default_on('CONVERSATIONS_V3_PENDING_CAPTURE_HOLD')


def open_capture_hold_visible_enabled() -> bool:
    """Default on. A pass that placed no speech from a capture still owing its transcript leaves it pending until the
    end of its hold, so later passes load it and ``pending_hold`` sees it. Off clears the mark on the first pass."""
    return default_on('CONVERSATIONS_V3_OPEN_CAPTURE_HOLD_VISIBLE')


def outline_tail_bleed_guard_enabled() -> bool:
    """Default on. Speech after a published card never inherits that card's outline title or line
    (``outline_reuse.growth_reuse``, ``planner.preserve_finished_windows``), and an outline-only overview goes with
    the title it came with (``planner.build``). Off restores the shared outline and the sticky overview."""
    return default_on('CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD')


def sitdown_at_default_enabled() -> bool:
    """Default on. Sit-down cutting (gap marks, ``outline.SITDOWN_RULE``, ``planner._join_sitdown``) applies at the
    default five-minute silence gap too, not only above it: topic turns inside one continuous stretch stay one
    card. Off restores hard topic boundaries at the default gap."""
    return default_on('CONVERSATIONS_V3_SITDOWN_AT_DEFAULT')


def stretch_cohesion_enabled() -> bool:
    return os.getenv('CONVERSATIONS_V3_STRETCH_COHESION', 'on').strip().lower() not in {'off', 'false', '0', 'no'}


def settle_on_landing_enabled(*, custom_timing: bool, cohesion: bool, derive: bool) -> bool:
    return custom_timing or (cohesion and not derive and default_on('CONVERSATIONS_V3_SETTLE_ON_LANDING'))


SETTLE_OLDER_OWNERS_ENV = 'CONVERSATIONS_V3_SETTLE_OLDER_OWNERS'


# Surgical pipeline quality (ruling: R-20261026-02). Each is a kill switch: on unless set to a false word, read
# per call, so an env edit reverts its surface on the next pass with no deploy.
SURGICAL_COHESION_ENV = 'CONVERSATIONS_V3_SURGICAL_COHESION'
SETTLE_OLDER_DEFAULT_ENV = 'CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT'
R20261026_02_GATE_ENV = 'CONVERSATIONS_R20261026_02_V3_GATE'
QUALITY_GUARDS_ENV = 'CONVERSATIONS_V3_QUALITY_GUARDS'
DAILY_SYNTHESIS_ENV = 'CONVERSATIONS_DAILY_SYNTHESIS_V2'


def surgical_cohesion_enabled() -> bool:
    """One wear stretch is one card (outline rule, sit-down join across people, no forced word floor) and the
    outline reads clock times in the owner's capture timezone."""
    return default_on(SURGICAL_COHESION_ENV)


def r20261026_02_gate_enabled() -> bool:
    """Hidden, media, background, bystander and noise cards stay out of every life-graph consumer."""
    return default_on(R20261026_02_GATE_ENV)


def quality_guards_enabled() -> bool:
    """Zero-owner memory/task guard, non-owner repeat collapse and write-time hollow/fragment Home hide."""
    return default_on(QUALITY_GUARDS_ENV)


# SCA-6050, both read per call. The instant_live_text follow-up of a refused write-driven wake reads the owner's
# listen presence and counts it (omi_conversations_v3_late_follow_up_presence_total). Measurement is a kill
# switch (on unless off). Suppression is opt-in (off unless on): on, no follow-up is enqueued while every live
# listen session of the owner reports its transcript hidden; it needs the measurement on.
LATE_FOLLOW_UP_PRESENCE_READ_ENV = 'CONVERSATIONS_V3_LATE_FOLLOW_UP_PRESENCE_READ'
LATE_FOLLOW_UP_PRESENCE_SKIP_ENV = 'CONVERSATIONS_V3_LATE_FOLLOW_UP_PRESENCE_SKIP'


def late_follow_up_presence_read_enabled() -> bool:
    return default_on(LATE_FOLLOW_UP_PRESENCE_READ_ENV)


def late_follow_up_presence_skip_enabled() -> bool:
    return default_off(LATE_FOLLOW_UP_PRESENCE_SKIP_ENV)


# SCA-6050 (Margin 50). A hidden owner's relaxed follow-up is due at the start of the next minute, when that minute's
# first write (or the builder's own continuation, due at least a minute after its pass) creates the minute's ordinary
# task (``<prefix>-<minute>``). Both passes ran, about a second apart, and the second mostly re-read what the first
# had just grouped. On, the follow-up takes that
# minute's ordinary name, so the next write joins it (refused name, its own follow-up as before) instead of
# buying a second pass. Same due second, queue, route and payload as the ``-late-`` follow-up it replaces. Kill
# switch: on unless off; read per call. Off restores the ``<task>-late-<second>`` name.
LATE_FOLLOW_UP_MINUTE_NAME_ENV = 'CONVERSATIONS_V3_LATE_FOLLOW_UP_MINUTE_NAME'


def late_follow_up_minute_name_enabled() -> bool:
    return default_on(LATE_FOLLOW_UP_MINUTE_NAME_ENV)


# Margin 50 W2D. The instant_live_text follow-up is due at the end of a 15 s slot (triggers.FOLLOW_UP_SLOT_SECONDS),
# so sustained speech buys up to four extra builder passes a minute. When every live listen session of the owner
# reports its transcript hidden (the presence read above answers ``hidden``) nobody can see that text sooner, and
# the follow-up is due at the end of a 60 s slot instead: one per minute, never skipped. Every other answer (visible,
# unknown, stale, no_entry, error, unconfigured, measurement off) keeps the 15 s slot. Kill switch: on unless off;
# read per call. Off restores the 15 s slot for every owner.
LATE_CADENCE_RELAX_ENV = 'CONVERSATIONS_V3_LATE_CADENCE_RELAX'


def late_cadence_relax_enabled() -> bool:
    return default_on(LATE_CADENCE_RELAX_ENV)


# Margin 50 row #20. A conversation the builder creates stores ``has_photos: False``, like every other create path
# (database.conversations). Without the marker each later get_conversation runs an empty photos subcollection query
# (database.helpers.with_photos), one billed read per conversation read. Photos are only ever added to an existing
# conversation, by a transaction that sets the marker True. Kill switch: on unless off; read per commit. Off stores
# new rows without the marker, as before.
NEW_ROW_PHOTO_MARKER_ENV = 'CONVERSATIONS_V3_NEW_ROW_PHOTO_MARKER'


def new_row_photo_marker_enabled() -> bool:
    return default_on(NEW_ROW_PHOTO_MARKER_ENV)


def daily_synthesis_enabled() -> bool:
    """The admitted-only daily synthesis replaces the legacy daily summary prompt (fallback on any failure)."""
    return default_on(DAILY_SYNTHESIS_ENV)


# Card cohesion and junk cleanup (2026-12-14). Each is a kill switch: on unless set to a false word, read per call.
JUNK_LOOP_GUARDS_ENV = 'CONVERSATIONS_V3_JUNK_LOOP_GUARDS'
UNRESOLVED_LOOP_GUARD_ENV = 'CONVERSATIONS_V3_UNRESOLVED_LOOP_GUARD'
STALE_OVERVIEW_RESET_ENV = 'CONVERSATIONS_V3_STALE_OVERVIEW_RESET'
FOLLOWUPS_SKIP_DICTATION_ENV = 'CONVERSATIONS_V3_FOLLOWUPS_SKIP_DICTATION'


def junk_loop_guards_enabled() -> bool:
    """Long runs of a one- or two-word non-owner clause collapse on the card (``pre_filter``), and a short card whose
    only real words are sparse unspaced script from no recognised owner leaves Home (``visibility.hide_fragments``)."""
    return default_on(JUNK_LOOP_GUARDS_ENV)


def unresolved_loop_guard_enabled() -> bool:
    """A card nobody is recognised or labelled on leaves Home when it is a one-voice recognizer loop, mostly transit
    announcements, or a background clip under a minute and below the word minimum
    (``visibility.unowned_junk``, ``visibility.project``)."""
    return default_on(UNRESOLVED_LOOP_GUARD_ENV)


def stale_overview_reset_enabled() -> bool:
    """A rebuilt card that lost most of the span its notes summarized drops those notes (``planner.build``)."""
    return default_on(STALE_OVERVIEW_RESET_ENV)


def followups_skip_dictation_enabled() -> bool:
    """Voice-work cards (dictation to an agent or software) get no "Follow-ups mentioned" notes section."""
    return default_on(FOLLOWUPS_SKIP_DICTATION_ENV)


OWNER_PERSPECTIVE_GUARD_ENV = 'CONVERSATIONS_V3_OWNER_PERSPECTIVE_GUARD'
MEMORY_HYGIENE_ENV = 'CONVERSATIONS_V3_MEMORY_HYGIENE'


def owner_perspective_guard_enabled() -> bool:
    return default_on(OWNER_PERSPECTIVE_GUARD_ENV)


def memory_hygiene_enabled() -> bool:
    return default_on(MEMORY_HYGIENE_ENV)


DELETED_EDGE_EXCEPT_ENV = 'CONVERSATIONS_V3_DELETED_EDGE_EXCEPT'


def deleted_edge_enabled(uid) -> bool:
    """Whether words on the edge of a conversation this owner deleted are left out too (``outline._deleted``).

    The list names the owners who keep the plain comparison: full sha256(uid), by comma, or ``none`` for nobody.
    Without a list, or with one entry of another shape, everybody keeps it: a list that did not arrive whole must
    not act on an owner it was to name. Read per pass."""
    listed = [entry.strip().lower() for entry in os.getenv(DELETED_EDGE_EXCEPT_ENV, '').split(',')]
    if not uid or listed != ['none'] and not all(re.fullmatch('[0-9a-f]{64}', entry) for entry in listed):
        return False
    return hashlib.sha256(str(uid).encode()).hexdigest() not in listed


def settle_older_owner(uid) -> bool:
    """Whether an older stretch of this owner's device-sync files settles on landing too (#26771): the hold, its
    off-page sibling lookup and its settlement wakes. On for every owner while
    ``CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT`` is on (default); off restores the allowlist: owner tags
    (sha256(uid)[:12]) or ``*``, read per pass, so an env edit applies on the next one."""
    if bool(uid) and default_on(SETTLE_OLDER_DEFAULT_ENV):
        return True
    listed = {tag.strip().lower() for tag in os.getenv(SETTLE_OLDER_OWNERS_ENV, '').split(',')}
    listed.discard('')
    return bool(uid) and ('*' in listed or hashlib.sha256(str(uid).encode()).hexdigest()[:12] in listed)


def settle_older_enabled(uid) -> bool:
    """The one gate of #26771's behaviour for this owner (the hold, the sibling lookup, settlement wakes and their
    task route, has_pending's held sources): on the allowlist, ``CONVERSATIONS_V3_SETTLE_ON_LANDING`` not off (at
    any timing: off is #26771's kill switch, while main's builder keeps landing at custom timing), and the live
    builder settles on landing, as ``service.reconcile`` decides it."""
    if not settle_older_owner(uid) or not default_on('CONVERSATIONS_V3_SETTLE_ON_LANDING'):
        return False
    cohesion = stretch_cohesion_enabled()
    timing = boundary_seconds(cohesion=cohesion)
    return settle_on_landing_enabled(
        custom_timing=timing != (DEFAULT_BOUNDARY_SECONDS, DEFAULT_BOUNDARY_SECONDS), cohesion=cohesion, derive=False
    )


DEFAULT_BOUNDARY_SECONDS = 300
DEFAULT_MAX_WINDOW_SECONDS = 10800
HISTORICAL_SITDOWN_TIMING = (900, 3600)
# Stamped by the transaction that makes new recording speech visible. Live stretch cohesion settles from it
# (default timing under CONVERSATIONS_V3_SETTLE_ON_LANDING, custom timing always).
SPEECH_LANDED_FIELD = 'v3_speech_landed_at'


def _boundary_seconds(key: str, maximum: int) -> int:
    try:
        value = int(os.getenv(key, str(DEFAULT_BOUNDARY_SECONDS)))
    except ValueError:
        return DEFAULT_BOUNDARY_SECONDS
    return value if 120 <= value <= maximum else DEFAULT_BOUNDARY_SECONDS


def boundary_seconds(*, cohesion: bool) -> tuple[int, int]:
    if not cohesion:
        return DEFAULT_BOUNDARY_SECONDS, DEFAULT_BOUNDARY_SECONDS
    return (
        _boundary_seconds('CONVERSATIONS_V3_SILENCE_GAP_SECONDS', 1800),
        _boundary_seconds('CONVERSATIONS_V3_LOCK_SECONDS', 3600),
    )


def max_window_seconds() -> int:
    raw = os.getenv('CONVERSATIONS_V3_MAX_WINDOW_SECONDS', '').strip().lower()
    if raw == 'off':
        return 0
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_WINDOW_SECONDS
    return value if value == 0 or 120 <= value <= DEFAULT_MAX_WINDOW_SECONDS else DEFAULT_MAX_WINDOW_SECONDS


OUTLINE_POLICIES = ('off', 'key', 'key_np')


def outline_policy() -> str:
    """``OMI_V3_OUTLINE_POLICY``: how the v3 builder stores and finds a stretch's outline.

    ``key`` (default, and any unknown value): the stretch's own messages, including its pinned language rule,
    and the preceding conversation's title and line. The account background (profile, bound people, the day's
    earlier titles) is out of the key and is read only for a model call. ``key_np``: ``key``, with the preceding
    conversation also left out of the key (it stays in the prompt). ``off``: the kill switch, the earlier key
    over the whole prompt.
    """
    value = os.getenv('OMI_V3_OUTLINE_POLICY', 'key').strip().lower()
    return value if value in OUTLINE_POLICIES else 'key'


def backfill_enabled() -> bool:
    return os.getenv('CONVERSATIONS_V3_BACKFILL', 'off').strip().lower() == 'on'


def episode_build_bucket(raw: str) -> str:
    boundary = os.getenv('CONVERSATIONS_V3_FIRST_APP_BUILD', '').strip()
    if not boundary.isdecimal() or not raw.isdecimal() or int(boundary) <= 0 or int(raw) <= 0:
        return 'unknown'
    return 'v3_capable' if int(raw) >= int(boundary) else 'pre_v3'
