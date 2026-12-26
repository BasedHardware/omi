"""Per-socket, allow-only privacy lease for live listen and pusher writes (SCA-3508 L1).

A live operation is one listen archive pack, one pusher PCM window or one pusher upload
batch. Today each operation repeats the non-transactional owner checks (``external_write_fence``:
deletion marker + destructive gate; ``conversation_tombstones.is_deleted``) on every storage
write. With the lease, each operation reads the owner's batch privacy token once:

- **Entry.** In memory, on the socket, allow-only. It holds the token version, the privacy
  generation and the global epoch, all read **before** the live reads that filled it, the
  monotonic time of that token read, and the keys it covers: ``external`` (marker allows and the
  gate is absent or a timeless clear) and ``tombstone:<conversation_id>`` (no tombstone).
- **Use.** A check inside an operation is answered from the entry only if this operation's token
  read matches the entry's version and generation, the global epoch matches, the token document
  is not blocked, purging or memo_blocked, the entry is at most ``MAX_AGE_SECONDS`` old and the
  key is covered. Anything else reads live, exactly as today, and an allow refills the entry.
- **Deny is never cached.** A live deny raises or returns as today and adds nothing.
- **Unavailable token or epoch.** No accept and no mint: the check reads live.
- **Invalidation.** Every fenced write to ``account_deletions``, ``legal_hold_deletion_gates``,
  ``legal_holds`` or ``users/{uid}/deleted_conversations`` rotates the token in the same commit
  (``batch_privacy_write_fence``), so the next operation's token read misses. Writers that bypass
  the fence (console, gcloud, restores, and Go before SCA-6041) are bounded by the global epoch
  freeze and by ``MAX_AGE_SECONDS``.
- **Bound at the side effect.** The checked storage write starts inside the fence's ``with``
  block, right after the check. A lease-served check starts at most ``CERTIFICATE_REUSE_SECONDS``
  after a token read that showed no fenced revocation; a later check, including any retry, reads
  the token again. So a fenced revocation committed more than that before a write's check always
  stops the write. One committed inside that window can let one write start, as a revocation
  landing just after a live check can today. That write is then caught, not prevented: the
  tombstone re-check after the upload is always live and deletes the generation it wrote, and
  account erasure verifies its purge left nothing behind. Nothing is disclosed: the write only
  stores the owner's own audio in the owner's prefix.

Transactional fences, ``fresh=True`` reads, the connect-time marker check, the 30 s listen
deletion watcher, and the tombstone re-check after an upload never consult the lease.

Modes (``LIVE_PRIVACY_LEASE``): ``off`` (unknown values too), ``shadow`` (live decides; the lease
decision is computed alongside and counted), ``on`` (owners in the
``LIVE_PRIVACY_LEASE_SERVE_PERCENT`` cohort are served from the lease; everyone else is shadow).
Tombstone serving also needs ``LIVE_PRIVACY_LEASE_TOMBSTONES`` (default off until SCA-6041, the
Go token-rotation fix, serves); without it tombstone checks stay in shadow.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from prometheus_client import Counter

from utils.other import live_privacy_socket as _socket
from utils.other.live_privacy_socket import (
    CERTIFICATE_REUSE_SECONDS,
    KILL_SWITCH_ENV,
    MAX_AGE_SECONDS,
    OPERATIONS,
    SocketLease,
    before_write,
    before_write_active,
    lease_mode,
    tombstones_serve,
)

logger = logging.getLogger(__name__)

__all__ = [
    'CERTIFICATE_REUSE_SECONDS',
    'CERTIFY',
    'DECISIONS',
    'KILL_SWITCH_ENV',
    'MAX_AGE_SECONDS',
    'OPERATIONS',
    'SocketLease',
    'before_write',
    'before_write_active',
    'certify',
    'consult',
    'lease_mode',
    'tombstones_serve',
]

SITES = frozenset({'external_write_fence', 'tombstone'})
OUTCOMES = frozenset(
    {
        'lease_allow',  # the lease would allow (shadow) or did allow (on); in shadow live agreed
        'lease_allow_live_deny',  # shadow only: the lease would allow, live denied. Gate: zero.
        'lease_allow_live_error',  # shadow only: the lease would allow, live authority unavailable
        'miss_empty',
        'miss_scope',
        'miss_expired',
        'miss_token',
        'miss_unavailable',
    }
)

DECISIONS = Counter(
    'live_lease_decision_total',
    'Live privacy lease decisions by check site (SCA-3508 L1)',
    ['site', 'outcome'],
)
CERTIFY = Counter(
    'live_lease_certify_total',
    'Owner token reads that certify one live operation (SCA-3508 L1)',
    ['operation', 'result'],
)
for _site in SITES:
    for _outcome in OUTCOMES:
        DECISIONS.labels(_site, _outcome)
for _operation in OPERATIONS:
    for _result in ('ok', 'token_unavailable', 'epoch_unavailable', 'error'):
        CERTIFY.labels(_operation, _result)


def certify(uid: str, client: Any, plane: str, operation: str) -> tuple[tuple | None, float]:
    """The operation's one owner-token read, plus the cached global epoch.

    Returns (certificate or None, monotonic time taken before the token read).
    """
    from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
    from database.batch_privacy_attempt import token_version
    from database import privacy_global_epoch

    started = _socket.clock()
    try:
        # Epoch first: a missing, frozen or unreadable epoch can never certify, so it costs no
        # per-operation token read (it is cached per process).
        epoch = privacy_global_epoch.current(client, plane)
        if epoch is None:
            CERTIFY.labels(operation, 'epoch_unavailable').inc()
            return None, started
        snapshot = client.collection(PRIVACY_COLLECTION).document(privacy_owner_key(uid)).get()
        # token_version is None for a missing, malformed, blocked, purging or memo_blocked doc.
        version = token_version(snapshot)
        generation = (snapshot.to_dict() or {}).get('generation', 0)
    except Exception:
        CERTIFY.labels(operation, 'error').inc()
        return None, started
    if version is None or type(generation) is not int:
        CERTIFY.labels(operation, 'token_unavailable').inc()
        return None, started
    CERTIFY.labels(operation, 'ok').inc()
    return (version, generation, epoch), started


def _plane(client: Any) -> str:
    from database.fsr_read_cache import plane_id

    return plane_id(client)


def consult(
    site: str,
    uid: str,
    client: Any,
    key: str,
    live: Callable[[], bool],
    *,
    reusable: Callable[[], bool] = lambda: True,
    deny_errors: tuple[type[BaseException], ...] = (),
    serve_allowed: bool = True,
) -> bool:
    """Answer one non-transactional owner check, from the socket lease or live.

    ``live`` performs today's reads and returns True to allow; a deny either returns False or
    raises one of ``deny_errors``. Outside a live operation, or for another owner, this is
    exactly ``live()``.
    """
    operation = _socket.active_operation()
    if operation is None or operation.lease.uid != uid:
        return live()
    try:
        plane = _plane(client)
        certificate, started = operation.certificate(client, plane)
        outcome = operation.lease.lookup(plane, certificate, key, _socket.clock())
    except Exception:
        logger.warning('live privacy lease lookup failed site=%s', site, exc_info=True)
        return live()
    if outcome == 'lease_allow' and operation.serve and serve_allowed:
        DECISIONS.labels(site, 'lease_allow').inc()
        return True
    try:
        allowed = live()
    except deny_errors:
        if outcome == 'lease_allow':
            DECISIONS.labels(site, 'lease_allow_live_deny').inc()
        else:
            DECISIONS.labels(site, outcome).inc()
        raise
    except Exception:
        DECISIONS.labels(site, 'lease_allow_live_error' if outcome == 'lease_allow' else outcome).inc()
        raise
    if outcome == 'lease_allow':
        # Shadow (or a site not yet allowed to serve): count, never refresh. A hit never extends the entry.
        DECISIONS.labels(site, 'lease_allow' if allowed else 'lease_allow_live_deny').inc()
        return allowed
    DECISIONS.labels(site, outcome).inc()
    if allowed and certificate is not None:
        try:
            if reusable():
                operation.lease.mint(plane, certificate, started, key, _socket.clock())
        except Exception:
            logger.warning('live privacy lease mint failed site=%s', site, exc_info=True)
    return allowed
