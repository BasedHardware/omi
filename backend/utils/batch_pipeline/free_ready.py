"""Ready text of a free owner: released only as a whole recording that still fits that month's minutes.

The backlog release publishes finished text of paid owners on its list. A free owner on the list passes too while in the
``free-ready-text`` cohort. Each piece goes through the same checks (``backlog_release_checks``), and then:

- The unit is a recording: pending pieces up to the pause that ends a conversation on Home, closed over whole
  uploads, because an upload is charged as one. It goes whole or not at all: while one piece of it cannot go yet, or its
  month has no room, all of it is passed over and looked at again a day later.
- A piece the checks refuse for good is left out, as for a paid owner. What is left of the recording is judged without it.
- A piece is charged to the month ``prepare_accounting`` picks, for old audio the month it was recorded in. Its
  whole length counts here, the charge itself is the speech in it, so the charge is never larger.
- Everything else of the owner that is not charged yet is taken off the month too (``free_ready_unpaid``).
- The owner row keeps the pieces that were let through and are still to come. They need no second judgement, also when
  other uploads used the minutes meanwhile. One parked in quarantine for good is among them: it counts with its length,
  since a new recovery rule or an operator can bring it back.

The decision is made in the release's commit transaction, which also writes the grant. Any doubt refuses.

New audio does not wait for this: an upload that arrives while a recording is being released is admitted by the minutes
charged so far, as beside any other upload.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from config.conversations_v3_timing import boundary_seconds
from config.plan_catalog import allocation_limit
from config.rollout_cohorts import FREE_READY_TEXT_COHORT, in_rollout_cohort
from config.subscription_promo import PROMO_FIELD, effective_promo_subscription_payload
from database._client import get_data_plane_firestore_client
from database.funded_usage_session import read_month
from models.users import Subscription
from utils.batch_pipeline import free_ready_unpaid as unpaid
from utils.batch_pipeline.backlog_release_checks import TEMPORARY
from utils.batch_pipeline.free_ready_unpaid import FIELD, measured, place
from utils.batch_pipeline.held_terminal import held_without_recovery

logger = logging.getLogger(__name__)
FREE_PLAN = 'basic'
MAX_ROWS = 100
MAX_SIBLINGS = 300  # Read while the release gate and the owner are locked.
PAGE_ROWS = 100
PARKED_SECONDS = 86400  # No piece is longer.
UNREAD = 'free_unread'  # The next attempt has the answer of ``free_ready_unpaid``.


def in_cohort(owner_id: str) -> bool:
    return in_rollout_cohort(owner_id, FREE_READY_TEXT_COHORT)


def judge(
    tx, owner: dict, job: dict, reason: str | None, user: dict, now: float, early: Callable[[dict], str | None], store
) -> tuple[str | None, tuple[float, str] | None]:
    """Why this piece stays held, or None, and the last piece that is passed over with it.

    ``reason`` is what the checks of the piece said, ``early`` asks the first of them about another piece. The grant is
    left on ``owner`` for the caller to write. Without a place the account waits: nothing of it can be judged now.
    """
    if unpaid.gone(job):
        reason = 'gone'
    grant = owner.get(FIELD)
    if grant and job['segment_id'] in grant['pieces']:
        if reason not in TEMPORARY:  # It goes now, or never.
            owner[FIELD] = {**grant, 'pieces': [piece for piece in grant['pieces'] if piece != job['segment_id']]}
        return reason, place(job)
    if reason and reason not in TEMPORARY:
        return reason, place(job)
    if not _free(user, now):
        return 'unpaid', None
    # Parking and its release both write this row. Read before the pending pieces, so none changes sides in between.
    parked = tx.get('allowance_holds', job['owner_key'])
    owed = unpaid.answer(job['owner_id'], owner, parked)
    if owed is None:
        return UNREAD, None
    if owed.uploads is None or len(owed.waiting) > MAX_ROWS:
        return 'free_uncounted', None
    rows, whole = _recording(tx, owner, job, early, whole=reason is None)
    last = place(rows[-1])
    rows = [row for row in rows if measured(row)]
    if not whole or (parked and _parked(tx, store, rows)):
        return reason or 'free_unfinished', last
    reason = _no_room(tx, owner, job, rows, owed.uploads, owed.waiting, now)
    return reason, last if reason else place(job)


def _no_room(tx, owner: dict, job: dict, rows: list[dict], unpaid_uploads: dict, coming, now: float) -> str | None:
    """Why the recording does not fit its month, or None with the grant written."""
    client, owner_id = get_data_plane_firestore_client(), job['owner_id']
    uploads = {row['projection_binding']['content_id']: row['projection_binding']['segment_ids'] for row in rows}
    together = {row['segment_id'] for row in rows}

    def counts(row: dict) -> bool:
        # A pending piece in front of this one was refused for good: it takes no minutes.
        if unpaid.gone(row):
            return False
        return row['segment_id'] in together or not row.get('merge_pending') or unpaid.comes(owner, row)

    pieces = {segment for segments in uploads.values() for segment in segments}
    unpaid.load(tx, 'jobs', pieces)
    unpaid.load(tx, 'results', pieces)
    own = []
    for content, segments in uploads.items():
        own += unpaid.uncharged(tx, unpaid.ledger(client, owner_id, content), segments, counts)
    limit = allocation_limit(FREE_PLAN, 'transcription')
    if limit is None:
        return 'free_minutes'
    others = [months for content, months in unpaid_uploads.items() if content not in uploads]
    for month, seconds in unpaid.by_month(tx, owner, own, now).items():
        room = limit - _used(client, owner_id, month)  # Read last: a charge is in the rows above or in this.
        if seconds > room:
            return 'free_minutes'
        if seconds + sum(months.get(month, 0.0) for months in others) > room:
            return 'free_uncharged'
    waiting = {place(row) for row, _ in own if row['state'] != 'committed'} | set(coming)
    owner[FIELD] = {'at': now, 'pieces': [piece for _, piece in sorted(waiting) if piece != job['segment_id']]}
    return None


def _free(user: dict, now: float) -> bool:
    """No paid plan or trial stored and no other recogniser chosen. Unreadable is no."""
    try:
        if (user.get('transcription_preferences') or {}).get('uses_custom_stt'):
            return False
        stored = dict(user.get('subscription') or {'plan': FREE_PLAN})
        if stored.get('plan') == 'free':
            stored['plan'] = FREE_PLAN
        subscription = Subscription.model_validate(stored)
        if (subscription.trial_end or 0) > now:
            return False
        clock = datetime.fromtimestamp(now, timezone.utc)
        effective = effective_promo_subscription_payload(subscription.model_dump(), user.get(PROMO_FIELD), now=clock)
        return effective['plan'] == FREE_PLAN
    except Exception as error:
        logger.warning('event=free_ready outcome=plan_unavailable exception_type=%s', type(error).__name__)
        return False


def _recording(
    tx, owner: dict, job: dict, early: Callable[[dict], str | None], *, whole: bool
) -> tuple[list[dict], bool]:
    """The pending pieces of the recording from this one on, and whether all of them can go now.

    Its end is found also when it cannot go, so that none of its later pieces is taken for the start of another. When
    its uploads have more pieces than can be read here, it ends at the next pause: what comes of them later is passed
    over in the same way. One that came into a recording already let through ends at the next piece of that, which goes
    in any case.
    """
    rows: list[dict] = []
    siblings: set[str] = set()  # All pieces of the uploads met so far,
    wanted: set[str] = set()  # and those of them that were not met yet.
    end, page, gap = 0.0, [job], boundary_seconds(cohesion=True)[0]
    while True:
        for row in page:
            if unpaid.gone(row):
                continue
            through = row['segment_id'] in unpaid.granted(owner)
            if through or (rows and row['capture_at'] - end > gap):
                more, back = _siblings(tx, wanted, rows)
                whole = whole and not back
                if through or not more:
                    return rows, whole and not more
            rows.append(row)
            if not measured(row):  # The checks refuse it for good. If they do not, how much would go cannot be told.
                whole = whole and early(row) not in (None, *TEMPORARY)
                end = max(end, row['capture_at'])
                continue
            whole = whole and len(rows) <= MAX_ROWS and (row is job or early(row) not in TEMPORARY)
            new = set(row['projection_binding']['segment_ids']) - siblings
            siblings |= new
            wanted |= new
            if len(siblings) > MAX_SIBLINGS:
                whole = False
                wanted.clear()
            end = max(end, row['capture_at'] + row['duration_seconds'])
        page = tx.pending_page(job['owner_key'], PAGE_ROWS, after=place(page[-1]))
        if not page:
            return rows, whole and not _siblings(tx, wanted, rows)[1]


def _siblings(tx, wanted: set[str], rows: list[dict]) -> tuple[bool, bool]:
    """Whether a piece of these uploads waits further on, and whether one that does not wait can still come.

    By the rule that lets ``prepare_accounting`` charge the upload without it, and for pieces that ended for good. Pieces
    parked for the allowance or still in recovery are not ``merge_pending``, but they come back.
    """
    wanted -= {row['segment_id'] for row in rows}
    unpaid.load(tx, 'jobs', wanted)
    unpaid.load(tx, 'results', wanted)
    more = back = False
    for segment in sorted(wanted):
        row = tx.get('jobs', segment)
        if not unpaid.gone(row):
            if row.get('merge_pending'):
                more = more or place(row) > place(rows[-1])  # One in front of the recording was refused for good.
                continue
            back = back or not ((held_without_recovery(row) and measured(row)) or tx.get('results', segment))
        wanted.discard(segment)
    return more, back


def _parked(tx, store, rows: list[dict]) -> bool:
    """Whether a piece parked for the allowance, of any upload, belongs to this recording. It is not pending."""
    key, gap = rows[0]['owner_key'], boundary_seconds(cohesion=True)[0]
    start = rows[0]['capture_at'] - gap
    end = max(row['capture_at'] + row['duration_seconds'] for row in rows) + gap
    page = store.allowance_page(key, (start - PARKED_SECONDS, ''), PAGE_ROWS, before=end)
    held = (tx.get('jobs', segment) for segment in page)
    return len(page) == PAGE_ROWS or any(
        row['capture_at'] + (row.get('duration_seconds') or 0) >= start for row in held
    )


def _used(client, owner_id: str, month: str) -> float:
    begin = datetime.strptime(month, '%Y-%m').replace(tzinfo=timezone.utc)
    hours = [row for _, row in read_month(owner_id, begin, begin, firestore_client=client)]
    return max(sum(row.get(name, 0) for row in hours) for name in ('transcription_seconds', 'speech_seconds'))
