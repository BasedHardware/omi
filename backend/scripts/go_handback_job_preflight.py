# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/29267
"""Local admission checks for a proposed Release-controlled handback task.

No launcher or credential source. Inputs must be independently authenticated
by Release. A passing comparison cannot authorize a job or a database login.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re

from scripts.go_handback_continue import check_subject, require, valid_cursor
from scripts.go_handback_screen import member

JOB = 'backend-sync-handback-29267'
IDENTITY = 'handback-29267@based-hardware.iam.gserviceaccount.com'
SERVICES = frozenset(
    {
        'backend',
        'backend-sync',
        'backend-sync-backfill',
        'backend-integration',
        'apid',
        'backend-listen',
        'pusher',
        'listend',
        'pushd',
        'workerd',
    }
)
WINDOW = ('2026-12-22T11:15:00Z', '2026-12-22T13:15:00Z')
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')


def fingerprint(groups):
    """Bind the entire historical input, including owners ineligible today."""
    require(set(groups) == {'new', 'previous'})
    new, old = groups['new'], groups['previous']
    require(len(new) == 30 and len(old) == 207 and new.keys().isdisjoint(old))
    material = json.dumps([WINDOW, groups], sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(material.encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class Approval:
    # From immutable private control. Never supplied by a task override.
    attempt: str
    execution: str
    expires: int
    revision: str
    snapshot: str
    owner: tuple[str, int]
    canary: tuple[str, int] | None
    writers: dict[str, str]
    allowed: tuple[tuple[str, int], ...]
    wave: str
    count: int
    screened_at: int
    selected_at: int
    counts_pin: str
    excluded: tuple[str, int]
    # An explicitly re-approved recovery names the immutable prior attempt.
    prior: str | None = None
    reclaim_after: str | None = None


@dataclass(frozen=True, repr=False)
class Evidence:
    # Live inventory must include tagged, draining and zero-weight writers.
    observed: int
    execution: str
    identity: str
    image: str
    task_count: int
    parallelism: int
    retries: int
    sync_traffic: tuple[tuple[str, int], ...]
    active: dict[str, tuple[str, ...]]
    train_locked: bool
    inventory_complete: bool
    other_operators_drained: bool
    canary_verified: tuple[str, int] | None
    confirmed: frozenset[tuple[str, int]]
    blocked: bool
    personal_owner: str
    frozen_counts: tuple[int | None, ...]
    approved_roster: str
    excluded: tuple[str, int]
    approved_counts_pin: str


def roster(snapshot, allowed):
    require(len(allowed) == 65)
    material = json.dumps(['2026-12-23T02:38:00Z', snapshot, allowed], separators=(',', ':'))
    return hashlib.sha256(material.encode()).hexdigest()


def receipt_pin(membership, screened_at, counts, excluded):
    require(type(screened_at) is int and screened_at > datetime(2026, 12, 23, 2, 38, tzinfo=timezone.utc).timestamp())
    require(len(counts) == 65)
    require(counts.count(None) == 1 and counts.index(None) < 31)
    require(
        all(
            type(n) is int and (110 <= n <= 4002 if i < 31 else 0 <= n <= 100)
            for i, n in enumerate(counts)
            if n is not None
        )
    )
    material = json.dumps([membership, screened_at, counts, excluded], separators=(',', ':'))
    return hashlib.sha256(material.encode()).hexdigest()


def _positive_epoch(pair):
    uid, epoch = pair
    require(type(epoch) is int and epoch > 0)
    check_subject(uid, epoch)
    return pair


def check(approval, evidence, groups, env, *, project, account, now):
    """Refuse ambiguous observations before even reading a SQL snapshot."""
    require(type(now) is type(approval.expires) is type(evidence.observed) is int)
    require(0 <= now - evidence.observed <= 30 and 0 < approval.expires - now <= 900)
    require(valid_cursor(approval.attempt) and approval.snapshot == fingerprint(groups))
    require(project == 'based-hardware' and account == evidence.identity == IDENTITY)
    require(env.get('GOOGLE_CLOUD_PROJECT') == 'based-hardware' and env.get('FIRESTORE_DATABASE_ID') == 'omi-uc1')
    require(env.get('OMI_ENV_STAGE') == 'prod')
    protected = env.get('GO_BATCH_SESSION_UID_ALLOWLIST')
    require(protected and ',' not in protected and protected.strip() == protected)
    require(type(evidence.personal_owner) is str and evidence.personal_owner.strip())
    require('K_SERVICE' not in env and 'K_REVISION' not in env)
    require(
        not any(
            k in env
            for k in (
                'DATABASE_URL',
                'GO_QUEUE_ERASE_RECOVERY_DATABASE_URL',
                'SERVICE_ACCOUNT_JSON',
                'GOOGLE_APPLICATION_CREDENTIALS',
                'GCE_METADATA_HOST',
                'GCE_METADATA_IP',
                'FIRESTORE_EMULATOR_HOST',
                'PYTHONINSPECT',
                'PYTHONOPTIMIZE',
                'GRPC_TRACE',
            )
        )
    )
    require(env.get('CLOUD_RUN_JOB') == JOB)
    require(re.fullmatch(JOB + r'-[a-z0-9]+', approval.execution))
    require(env.get('CLOUD_RUN_EXECUTION') == evidence.execution == approval.execution)
    require(env.get('CLOUD_RUN_TASK_COUNT') == '1' and env.get('CLOUD_RUN_TASK_INDEX') == '0')
    require(env.get('CLOUD_RUN_TASK_ATTEMPT') == '0')
    require(type(evidence.task_count) is type(evidence.parallelism) is type(evidence.retries) is int)
    require((evidence.task_count, evidence.parallelism, evidence.retries) == (1, 1, 0))
    require(evidence.train_locked is True and evidence.other_operators_drained is True)
    require(
        evidence.inventory_complete is True and frozenset(approval.writers) == SERVICES == frozenset(evidence.active)
    )
    require(re.fullmatch(r'backend-sync-[a-z0-9-]+', approval.revision))
    require(evidence.sync_traffic == ((approval.revision, 100),))
    require(evidence.image == approval.writers['backend-sync'])
    for name, digest in approval.writers.items():
        require(DIGEST.fullmatch(digest) and evidence.active[name] and set(evidence.active[name]) == {digest})
    target = _positive_epoch(approval.owner)
    require(len(approval.allowed) == 65 and len({uid for uid, _ in approval.allowed}) == 65)
    for pair in approval.allowed:
        require(
            pair[0] not in (protected, evidence.personal_owner) and member(groups, pair[0]) == _positive_epoch(pair)
        )
    require(evidence.approved_roster == roster(approval.snapshot, approval.allowed))
    excluded = _positive_epoch(approval.excluded)
    require(excluded == _positive_epoch(evidence.excluded) and excluded in approval.allowed[:31])
    require(excluded != target and excluded not in evidence.confirmed)
    require(
        approval.counts_pin
        == evidence.approved_counts_pin
        == receipt_pin(evidence.approved_roster, approval.screened_at, evidence.frozen_counts, excluded)
    )
    require(evidence.frozen_counts[approval.allowed.index(excluded)] is None)
    require(type(approval.selected_at) is int and approval.screened_at < approval.selected_at <= evidence.observed)
    require(approval.count == evidence.frozen_counts[approval.allowed.index(target)])
    confirmed = evidence.confirmed
    require(evidence.blocked is False and confirmed <= set(approval.allowed) and target not in confirmed)
    require(all(_positive_epoch(item) for item in confirmed))
    first = set(approval.allowed[:31])
    require(all(uid in groups['previous'] for uid, _ in first))
    require(sum(uid in groups['new'] for uid, _ in approval.allowed[31:]) == 5)
    first.remove(excluded)
    require(type(approval.count) is int and 0 <= approval.count <= 4002)
    require(approval.count >= 110 if target in first else approval.count <= 100)
    if approval.wave == 'canary':
        require(not confirmed and target in first and approval.canary is None)
    else:
        require(approval.canary in confirmed and approval.canary in first)
        if approval.wave == 'five':
            require(confirmed <= first and len(confirmed) in range(1, 6) and target in first)
        elif approval.wave == 'remaining':
            require(confirmed <= first and len(confirmed) in range(6, len(first)) and target in first)
        else:
            require(approval.wave == 'unstarted' and first <= confirmed and target in approval.allowed[31:])
    require(member(groups, target[0]) == target)
    require(approval.canary == evidence.canary_verified)
    if approval.canary is not None:
        canary = _positive_epoch(approval.canary)
        require(canary[0] in groups['previous'] and canary[0] != target[0])
        require(member(groups, canary[0]) == canary)
    if approval.prior is None:
        require(approval.reclaim_after is None)
    else:
        require(valid_cursor(approval.prior) and approval.attempt != approval.prior)
        require(approval.reclaim_after == '' or valid_cursor(approval.reclaim_after))
