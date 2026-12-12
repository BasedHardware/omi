"""Timings and synthetic account plans for the push-wakes whole-chain worlds.

``Timing`` holds every duration a world runs with. ``PRODUCTION`` is what production runs (the paced
intervals are the values meant for it); ``COMPRESSED`` shortens the ones that have a setting so a whole
run fits a CI job. What each mode scales, and what no setting can scale, is spelled out on the class.
"""

from dataclasses import dataclass
from uuid import uuid4

from testing.batch_push_chain.common import serving_page_rows

CLASSES = ('clean', 'dead', 'aged', 'slow', 'held')
UNIT_SECONDS = 15.0


@dataclass(frozen=True)
class Timing:
    """Durations of one mode, seconds.

    Set through the product's own settings: ``head_wait`` (BATCH_PIPELINE_MERGE_HEAD_WAIT_SECONDS),
    ``recent_window`` (BATCH_PIPELINE_PROJECTION_RECENT_DISCOVERY_SECONDS), ``idle_poll`` (the worker's
    empty-lane back-off ceiling, BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS).

    ``stock_interval`` and ``followup_interval``: the pace of the two scans in a world where rule
    batch_scan_pace is on. The product has one default for both (``push_pace.SCAN_PACE_SECONDS``, 300 s);
    a compressed world names a shorter one on the rule's payload (``common.connect``). The product takes
    ``interval_seconds`` from 10 to 900 s from that payload; a missing or invalid value, or one outside
    those bounds, falls back to 300 s.

    ``serving_tick`` is the pause between serving passes (BATCH_PIPELINE_SERVING_TICK_SECONDS; the
    product clamps it to 10 s or more). ``tick``, when set, is a shorter pause put on the instance's loop
    directly, past that clamp.

    ``hold`` is how long a policy-held unit stays away. The scheduler never re-offers a refused unit
    sooner than 30 s, so 30 s is the shortest a compressed world can use. The units behind the held
    one pass it once they have waited out the head wait, so the hold has to outlast their own commit
    by a margin that survives a loaded runner: a compressed world uses 90 s against a 10 s head wait,
    because CI run 46809256962 attempt 1 saw a follower's commit slip past a 30 s hold on a loaded
    runner and the held unit then logged first.

    Not scalable, real in every mode: the wake's settle delay (0.5 s) and busy retries (0.5, 1, 2, 4 s),
    the head-wait timer's margin (1 s), spread (0-2 s) and retries (2 s, 5 s), the pump's maintenance
    cadence (5 s) and lane poll (2 s), the first retry of a failed unit (5 s), the leader leases (30 s
    worker, 60 s serving), the owner claim's lease (300 s).
    """

    name: str
    head_wait: float
    hold: int
    serving_tick: int
    tick: float | None
    recent_window: int
    stock_interval: float
    followup_interval: float
    idle_poll: float
    # The pump's concurrency: flights per process (BATCH_PIPELINE_WORKER_PIPELINE_DEPTH) and concurrent
    # publications after a flight (BATCH_PIPELINE_PUBLISH_CONCURRENCY).
    flights: int
    publish: int
    # Shape of the measured load in an arm. ``stuck_*``: old uploads that can never close (one per account:
    # a second would wait the head wait behind the first one's unfinished unit before it is even committed).
    owners_per_cell: int
    units_per_owner: int
    spacing: float
    stuck_owners: int
    stuck_uploads: int

    @property
    def pass_period(self) -> float:
        return float(self.serving_tick) if self.tick is None else self.tick

    def settings(self) -> dict[str, str]:
        return {
            'BATCH_PIPELINE_MERGE_HEAD_WAIT_SECONDS': str(self.head_wait),
            'BATCH_PIPELINE_SERVING_TICK_SECONDS': str(self.serving_tick),
            'BATCH_PIPELINE_PROJECTION_RECENT_DISCOVERY_SECONDS': str(self.recent_window),
            'BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS': str(self.idle_poll),
            'BATCH_PIPELINE_WORKER_PIPELINE_DEPTH': str(self.flights),
            'BATCH_PIPELINE_PUBLISH_CONCURRENCY': str(self.publish),
        }


# Flights and publication concurrency are 1 in both modes. The Firestore emulator locks a whole collection
# for the length of any transaction that ran a query on it (production locks the rows read), and the
# ordered commit queries the job rows: two commits that overlap, for any two accounts, block each other
# until the emulator's 2 s lock timeout. With production's concurrency (4 flights, 4 publications) that
# artifact, not the code under test, decides every timing.
PRODUCTION = Timing(
    name='production',
    head_wait=60.0,
    hold=180,
    serving_tick=20,
    tick=None,
    recent_window=120,
    stock_interval=300.0,
    followup_interval=300.0,
    idle_poll=10.0,
    flights=1,  # 4 on the production worker chart; see above
    publish=1,  # 4 by default; see above
    owners_per_cell=3,
    units_per_owner=8,
    spacing=20.0,
    stuck_owners=60,
    stuck_uploads=1,
)

COMPRESSED = Timing(
    name='compressed',
    head_wait=10.0,  # 60 s in production: 6x
    hold=90,  # 180 s in production; 30 s is the scheduler's floor, but the held unit must outlast a
    # loaded runner's delay of the followers behind it (CI run 46809256962 attempt 1 beat a 30 s hold)
    serving_tick=10,
    tick=2.0,  # 20 s in production: 10x
    recent_window=12,  # 120 s in production: 10x
    stock_interval=20.0,  # 300 s meant for production: 15x
    followup_interval=20.0,  # 300 s meant for production: 15x
    idle_poll=2.0,  # 10 s in production: 5x
    flights=1,
    publish=1,
    owners_per_cell=2,
    units_per_owner=2,
    spacing=12.0,
    stuck_owners=6,
    stuck_uploads=1,
)


def owner_id(run: str, kind: str, admitted: bool, index: int) -> str:
    """``admitted`` accounts are the ones a world's rules are on for (see ``common.cohort``)."""
    return f'pw-{run}-{kind}-{"on" if admitted else "off"}-{index:02d}'


def unit(owner: str, kind: str, at: float, capture: float, **extra) -> dict:
    role = extra.get('role', 'plain')
    label = kind if role == 'plain' else f'{kind}{role}'
    return {'at': round(at, 3), 'owner': owner, 'sid': f'u-{label}-{uuid4().hex[:10]}', 'capture': capture, **extra}


FOLLOW_SECONDS = 1.5


def account(owner: str, kind: str, timing: Timing, *, units: int, start: float, spacing: float) -> list:
    """One account's units, captured in order ``UNIT_SECONDS`` apart.

    ``clean``, ``dead``, ``aged``: admitted ``spacing`` apart.
    ``slow``: pairs. The first of a pair fails once on the GPU and returns on the scheduler's own retry
    (5 s); the second is admitted ``FOLLOW_SECONDS`` after it, so it is ready while the first is away.
    ``held``: the first unit is refused once by a policy hold and returns after ``timing.hold``; the
    second follows ``FOLLOW_SECONDS`` later and the rest ``spacing`` apart, all behind the held one. The
    second names the first as ``behind``, so the worker admits it only once the head is parked: the class
    exercises a skip that reads a head which cannot arrive, and on a loaded runner admission and the head's
    first flight otherwise race, leaving the follower its head wait in one arm and not the other.
    """
    times, extras = [], []
    for index in range(units):
        extra = {}
        if kind == 'slow':
            pair, second = divmod(index, 2)
            at = start + pair * 2 * spacing + (FOLLOW_SECONDS if second else 0.0)
            if not second and index + 1 < units:
                extra = {'fail': 1, 'role': 'head'}
        elif kind == 'held':
            at = start if index == 0 else start + FOLLOW_SECONDS + (index - 1) * spacing
            if index == 0:
                extra = {'hold': timing.hold, 'role': 'head'}
        else:
            at = start + index * spacing
        times.append(at)
        extras.append(extra)
    return _behind(
        [
            unit(owner, kind, times[index], -(units - index) * UNIT_SECONDS - 20.0, **extras[index])
            for index in range(units)
        ]
    )


def _behind(units: list) -> list:
    """``held``: the follower is admitted only once the head is parked (see ``account``)."""
    if len(units) > 1 and units[0].get('hold'):
        units[1]['behind'] = units[0]['sid']
    return units


def arm_plan(run: str, timing: Timing) -> dict:
    """The measured load of an arm: every class, admitted and not admitted accounts side by side."""
    owners, units = [], []
    cells = [(kind, admitted) for kind in CLASSES for admitted in (True, False)]
    total = len(cells) * timing.owners_per_cell
    slot = 0
    for index in range(timing.owners_per_cell):
        for kind, admitted in cells:
            uid = owner_id(run, kind, admitted, index)
            owners.append({'id': uid, 'kind': kind, 'old': 1 + index % 3})
            # Held units first: their hold is the longest wait of the run. The others spread over ``spacing``.
            start = 1.5 * slot / total if kind == 'held' else timing.spacing * slot / total
            units += account(uid, kind, timing, units=timing.units_per_owner, start=start, spacing=timing.spacing)
            slot += 1
    for index in range(timing.stuck_owners):
        owners.append({'id': owner_id(run, 'stuck', False, index), 'kind': 'stuck', 'old': timing.stuck_uploads})
    return {'owners': owners, 'units': units}


def stuck_upload_size(owner: dict) -> int:
    """Units of one seeded ``stuck`` upload: the finished prefix and the last unit that never finishes."""
    return max(2, int(owner.get('units', 2)))


def result_rows(plan: dict) -> int:
    """Rows a stock read has to walk to reach a fresh one: the plan's own units and the finished units of
    its seeded ``stuck`` uploads. Only a result row is on that page, so a ``dead``, ``aged`` or ``vendor``
    unit (a job with no result) and a ``stuck`` upload's last unit never count."""
    return len(plan['units']) + sum(
        int(owner.get('old', 1)) * (stuck_upload_size(owner) - 1)
        for owner in plan['owners']
        if owner['kind'] == 'stuck'
    )


def stock_page_rows(page_rows: int) -> int:
    """Rows of the stock scan one pass advances.

    A pass that reads the newest commits spends half its limit there: ``ProjectionDiscovery.next`` reads
    ``limit // 2`` in ``recent_page`` and gives the read what is left (``limit - read``), so a successful
    recent read of a full half page leaves at most the other half for the cursor read."""
    return max(1, page_rows - page_rows // 2)


def stock_reads(plan: dict, page_rows: int | None = None) -> int:
    """Stock reads a row the newest-commits read missed can wait for.

    The scan advances one stock page per read, and a row committed after that cursor waits out the pages
    between the two. One read covers a stock page; one more keeps the ceiling off the exact page a process
    happens to run with (the deploy literal above is what the harness sets, not a guarantee of the reader).
    The newest-commits read of the same pass can take a full half page, so budget the other half: a plan
    whose rows need three whole serving pages needs four reads at the page the reader actually walks."""
    page = serving_page_rows() if page_rows is None else page_rows
    return -(-result_rows(plan) // stock_page_rows(page)) + 1


def text_ceiling(plan: dict, timing: Timing, *, paced: bool = True) -> float:
    """The longest a row of an account without a wake may wait for its text.

    Where the scans are paced, the newest-commits read samples a random half page inside its window on every
    pass, so a row it did not offer during its window is carried by the paced stock scan: that window, the
    stock reads that reach it, two serving passes and the fixed slack. Unpaced, the same stock read runs on
    every pass and one stock interval covers the row."""
    if not paced:
        return timing.stock_interval + 2 * timing.pass_period + 2
    return timing.recent_window + stock_reads(plan) * timing.stock_interval + 2 * timing.pass_period + 2


def small_plan(
    run: str, timing: Timing, cells: list[tuple[str, bool, int]], *, spacing=None, first: int = 0, gate: str = ''
) -> dict:
    """A scenario's handful of accounts: ``cells`` is (class, admitted, units) per account.

    ``first`` numbers the accounts from there on (two plans of one world must not share ids); ``gate``
    makes the worker hold these units until the driver opens that gate."""
    owners, units = [], []
    spacing = timing.spacing if spacing is None else spacing
    for index, (kind, admitted, count) in enumerate(cells):
        uid = owner_id(run, kind, admitted, first + index)
        owners.append({'id': uid, 'kind': kind, 'old': 1 + index % 2})
        units += account(uid, kind, timing, units=count, start=0.3 * index, spacing=spacing)
    for made in units if gate else []:
        made['gate'] = gate
    return {'owners': owners, 'units': units}
