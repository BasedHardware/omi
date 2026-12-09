#!/usr/bin/env python3
"""Single-tenant drill for the Go queue-erase barrier (SCA-3551 / SCA-3883).

This is an operator harness, not a serving path. Every action is scoped to one
approved ``erase-drill-*`` uid and to the process that runs this command.

    preflight   read-only proof that the target has no account data or billing
    drill       create one synthetic generation and run one barrier phase
    verify      re-read the marker and assert that phase's expected fence
    cleanup     remove the drill marker, gate and drill-created account data

Four phases, run in this order (see ``docs/runbooks/erase-barrier-drill.md``):

    route       real worker route: receipt, then wipe start
    fenced      worker unavailable before erase: armed, no receipt, no wipe start
    inverse     same generation, fresh claim, route restored: receipt then wipe
    recovery    acknowledgement lost after commit: Postgres receipt with the pin
    wrong-pin   acknowledgement lost with a wrong pin: rejected, still fenced

Fault injection is a local override of the barrier's worker call in this process
only. It is never selected by a production flag, cannot reach another tenant, and
the serving executor keeps ``GO_QUEUE_ERASE_REQUIRED=false`` for the whole drill.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import firebase_admin
from firebase_admin import auth as firebase_auth
from google.cloud.firestore_v1 import transactional

from database import go_queue_erase as go_erase_db
from database import legal_holds
from database import users as users_db
from database._client import get_firestore_client
from database.batch_account_authority import write_account_authority
from database.account_deletion_marker import (
    account_deletion_firestore_client,
    account_deletion_document,
    read_account_deletion_marker,
)
from services.users import go_queue_erase as barrier
from utils import play_publisher, stripe as stripe_utils

# One marker per uid, so a drill evidence trail must be captured between phases.
DRILL_TENANT = re.compile(r'^erase-drill-[a-z0-9][a-z0-9-]{3,63}$')
APPROVAL_ENV = 'ERASE_DRILL_APPROVED'
GATE_KIND = 'account_deletion'
MARKER_COLLECTION = 'account_deletions'
# Literal so the Firestore collection-budget guard can resolve the site;
# legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION owns the same id.
GATE_COLLECTION = 'legal_hold_deletion_gates'
USER_DATA_SUBCOLLECTIONS = ('conversations', 'action_items', 'screen_activity')
PIN_PATTERN = re.compile(r'^[a-f0-9]{64}$')
# A drill marker is only mutable by this harness when it carries both fields.
# Any other marker belongs to a real deletion and must never be reused.
DRILL_OWNER_FIELD = 'erase_drill_owner'
DRILL_OWNER = 'erase-barrier-drill-v1'
# The recovery route rejects a pin mismatch with this message. The wrong-pin
# phase passes only on this evidence, never on a generic rejection.
PIN_MISMATCH = 'does not match the intended queue'

PHASES = ('route', 'fenced', 'inverse', 'recovery', 'wrong-pin')
# Phase -> fault applied inside this process. ``route``/``inverse`` exercise the
# real path; the other three fail the worker call at a chosen point.
PHASE_FAULT = {
    'route': 'none',
    'fenced': 'worker-unavailable',
    'inverse': 'none',
    'recovery': 'ack-loss',
    'wrong-pin': 'ack-loss',
}
PHASES_WITH_RECOVERY = ('recovery', 'wrong-pin')
PHASES_THAT_COMPLETE = ('route', 'inverse', 'recovery')
QUEUE_CHECK_SQL = """\
SELECT
  (SELECT count(*) FROM %(schema)s.queue_tenants WHERE uid = %(tenant_literal)s) AS tenants,
  (SELECT count(*) FROM %(schema)s.queue_jobs WHERE uid = %(tenant_literal)s) AS jobs,
  (SELECT count(*) FROM %(schema)s.queue_erasure
    WHERE tenant_hash = (SELECT sha256(erasure_salt || convert_to(%(tenant_literal)s, 'UTF8'))
                           FROM %(schema)s.queue_settings)) AS erasure"""
QUEUE_CLEANUP_SQL = """\
DELETE FROM %(schema)s.queue_tenants WHERE uid = %(tenant_literal)s;  -- cascades lanes and jobs
DELETE FROM %(schema)s.queue_erasure
 WHERE tenant_hash = (SELECT sha256(erasure_salt || convert_to(%(tenant_literal)s, 'UTF8'))
                        FROM %(schema)s.queue_settings);"""


class DrillRefused(RuntimeError):
    """The request is outside the approved drill scope."""


def approved_tenant(value: str | None) -> str:
    tenant = (value or '').strip()
    if not DRILL_TENANT.fullmatch(tenant):
        raise DrillRefused('tenant must match erase-drill-[a-z0-9-]{4,64}')
    if os.getenv(APPROVAL_ENV) != '1':
        raise DrillRefused(f'{APPROVAL_ENV}=1 is required')
    if barrier.go_queue_erase_required():
        # The drill proves the barrier before arming; it never runs on an armed executor.
        raise DrillRefused('refusing to drill while GO_QUEUE_ERASE_REQUIRED=true')
    return tenant


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _emit(event: str, **fields: Any) -> None:
    print(json.dumps({'event': event, **_jsonable(fields)}, sort_keys=True, default=str))


# --------------------------------------------------------------------------- preflight


def _firebase_user(uid: str):
    if not firebase_admin._apps:
        firebase_admin.initialize_app()
    try:
        return firebase_auth.get_user(uid)
    except firebase_auth.UserNotFoundError:
        return None


def _user_document(uid: str):
    return get_firestore_client().collection('users').document(uid)


def _first_document(uid: str, collection: str) -> str | None:
    snapshot = next(_user_document(uid).collection(collection).limit(1).stream(), None)
    return snapshot.id if snapshot is not None else None


def _presence(read: Callable[[], Any], *, counted: bool = False) -> dict[str, Any]:
    """Presence-only evidence: never emit the stored value (payer email, URL or id)."""
    try:
        value = read()
    except Exception as error:  # unreadable authority is never "clean"
        return {'ok': False, 'detail': f'unreadable: {type(error).__name__}'}
    present = bool(value) if counted else value is not None
    if not present:
        return {'ok': True, 'detail': None}
    return {'ok': False, 'detail': f'{len(value)} present' if counted else 'present'}


def _billing_checks(uid: str) -> dict[str, dict[str, Any]]:
    try:
        stripe_ready = bool(stripe_utils.stripe.api_key)
    except Exception:
        stripe_ready = False
    return {
        # The app-subscription search needs Stripe. Without a key it returns []
        # and that must not be read as proof of no billing.
        'stripe_credentials': {
            'ok': stripe_ready,
            'detail': None if stripe_ready else 'unreadable: stripe credentials missing',
        },
        'stripe_customer': _presence(lambda: users_db.get_stripe_customer_id(uid)),
        'stored_subscription': _presence(lambda: users_db.get_existing_user_subscription(uid)),
        'app_subscriptions': _presence(lambda: stripe_utils.find_billable_app_subscription_ids(uid), counted=True),
        'paypal': _presence(lambda: users_db.get_paypal_payment_details(uid)),
        'play_purchase': _presence(lambda: play_publisher.recoverable_play_purchase(uid)),
    }


def preflight(uid: str) -> dict[str, Any]:
    """Read-only proof that the target has never held an account, data or billing."""
    uid = approved_tenant(uid)
    checks: dict[str, dict[str, Any]] = {
        'deletion_marker': _presence(lambda: read_account_deletion_marker(uid)),
        'auth_user': _presence(lambda: _firebase_user(uid)),
        'user_document': _presence(lambda: True if _user_document(uid).get().exists else None),
    }
    for collection in USER_DATA_SUBCOLLECTIONS:
        checks[f'{collection}_documents'] = _presence(lambda collection=collection: _first_document(uid, collection))
    checks.update(_billing_checks(uid))

    return {
        'tenant': uid,
        'clean': all(item['ok'] for item in checks.values()),
        'checks': checks,
        # Queue rows are owned by the workerd writer, not this runtime. W1/Platform
        # attach the read-only count receipt; this harness cannot read that schema.
        'queue_rows': 'unverified',
        'queue_check_sql': QUEUE_CHECK_SQL % {'schema': '<workerd schema>', 'tenant_literal': ':' + 'tenant'},
    }


# --------------------------------------------------------------------------- fault injection


def install_fault(phase: str, module: Any = None, on_commit: Callable[[], None] | None = None) -> None:
    """Apply the phase's fault to the barrier module in this process only."""
    module = module or barrier
    fault = PHASE_FAULT.get(phase)
    if fault is None:
        raise DrillRefused(f'unknown phase {phase!r}')
    if fault == 'none':
        return
    if fault == 'worker-unavailable':

        def unavailable(uid: str, job_id: str, claim: str) -> None:
            raise module.EraseUnavailable('drill: worker route unavailable before erase')

        module._erase_at_worker = unavailable
        return
    if fault == 'ack-loss':
        real = module._erase_at_worker

        def ack_loss(uid: str, job_id: str, claim: str) -> None:
            real(uid, job_id, claim)  # the listener commits the erase
            if on_commit is not None:
                on_commit()
            raise module.EraseUnavailable('drill: acknowledgement lost after commit')

        module._erase_at_worker = ack_loss
        return
    raise DrillRefused(f'unknown fault {fault!r}')


def configure_recovery(phase: str, pin: str | None) -> str | None:
    """Set the recovery pin for this process; return the pin actually used."""
    if phase == 'fenced':
        # Recovery must be inert or the fence could be satisfied by the other route.
        os.environ.pop('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID', None)
        return None
    if phase not in PHASES_WITH_RECOVERY:
        return os.getenv('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID') or None
    verified = (pin or os.getenv('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID') or '').strip()
    if not PIN_PATTERN.fullmatch(verified):
        raise DrillRefused('recovery phase needs the verified 64-hex writer pin')
    applied = wrong_pin(verified) if phase == 'wrong-pin' else verified
    os.environ['GO_QUEUE_ERASE_RECOVERY_QUEUE_ID'] = applied
    return applied


def wrong_pin(verified: str) -> str:
    """A syntactically valid pin that is not the writer's, to prove fail-closed."""
    return ('0' if verified[0] != '0' else '1') + verified[1:]


# --------------------------------------------------------------------------- marker generation


def _claim(token: str) -> str:
    return go_erase_db.claim_fingerprint(token)


def drill_owned(marker: dict[str, Any] | None, uid: str) -> bool:
    """Only a marker written by this harness may be mutated or removed."""
    return bool(marker) and marker.get(DRILL_OWNER_FIELD) == DRILL_OWNER and marker.get('wipe_drill_tenant') == uid


def generation_fields(now: datetime, token: str, job_id: str, *, reuse: bool) -> dict[str, Any]:
    """The synthetic generation. Never touch a field the harness cannot own.

    ``wipe_running_at`` is deliberately absent: the serving reconciler only
    reclaims a running marker whose timestamp is stale, so an unset timestamp
    keeps this generation out of automatic reconciliation.
    """
    fields: dict[str, Any] = {
        'wipe_status': 'running',
        'wipe_due_at': now - timedelta(seconds=1),
        go_erase_db.CLAIM: _claim(token),
        go_erase_db.CLAIM_EXPIRES_AT: None,
        DRILL_OWNER_FIELD: DRILL_OWNER,
    }
    if not reuse:
        fields['wipe_job_id'] = job_id
    return fields


@transactional
def _seed_transaction(transaction: Any, ref: Any, token: str, uid: str, reuse: bool, operation_id: str) -> str:
    snapshot = ref.get(transaction=transaction)
    marker = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if snapshot.exists and not drill_owned(marker, uid):
        raise DrillRefused('target has a deletion marker this harness does not own')
    now = datetime.now(timezone.utc)
    if reuse:
        job_id = marker.get('wipe_job_id')
        if not isinstance(job_id, str) or not job_id:
            raise DrillRefused('inverse needs a seeded generation to replay')
        if marker.get(go_erase_db.RECEIPT_AT) is not None or marker.get(go_erase_db.WIPE_AT) is not None:
            raise DrillRefused('inverse must replay the fenced generation, which already has a receipt or wipe')
    else:
        job_id = f'drill-{now.strftime("%Y%m%dT%H%M%S")}-{uuid4().hex[:8]}'
    fields = generation_fields(now, token, job_id, reuse=reuse)
    fields['wipe_drill_tenant'] = uid
    write_account_authority(
        transaction, ref, fields, operation_id=operation_id, preimage=snapshot if snapshot.exists else None, merge=True
    )
    return job_id


def seed_generation(uid: str, token: str, *, reuse: bool) -> str:
    client = account_deletion_firestore_client()
    ref = account_deletion_document(uid, firestore_client=client)
    existing = ref.get()
    if existing.exists:
        marker = existing.to_dict() or {}
        if not drill_owned(marker, uid):
            raise DrillRefused('target has a deletion marker this harness does not own')
        if not reuse:
            # A prior drill generation leaves its receipt in place. Start the new
            # phase from an empty drill-owned marker so the barrier actually arms.
            ref.delete()
    operation_id = f'erase-drill:{uuid4().hex}'
    return _seed_transaction(client.transaction(), ref, token, uid, reuse, operation_id)


# --------------------------------------------------------------------------- assertions


def fenced_failures(marker: dict[str, Any] | None) -> list[str]:
    if not marker:
        return ['marker missing']
    problems = []
    if not isinstance(marker.get(go_erase_db.ARMED_AT), datetime):
        problems.append('go_queue_erase_armed_at missing')
    if marker.get(go_erase_db.RECEIPT_AT) is not None:
        problems.append('go_queue_erase_receipt_at present')
    if marker.get(go_erase_db.WIPE_AT) is not None:
        problems.append('go_queue_erase_wipe_started_at present')
    if marker.get('wipe_status') != 'running':
        problems.append(f'wipe_status is {marker.get("wipe_status")!r}, not running')
    return problems


def completed_failures(marker: dict[str, Any] | None, expect_path: str, pin: str | None = None) -> list[str]:
    if not marker:
        return ['marker missing']
    problems = []
    receipt = marker.get(go_erase_db.RECEIPT_AT)
    wipe = marker.get(go_erase_db.WIPE_AT)
    if not isinstance(receipt, datetime):
        problems.append('go_queue_erase_receipt_at missing')
    if not isinstance(wipe, datetime):
        problems.append('go_queue_erase_wipe_started_at missing')
    if isinstance(receipt, datetime) and isinstance(wipe, datetime) and wipe < receipt:
        problems.append('wipe start precedes the committed receipt')
    if marker.get(go_erase_db.PATH) != expect_path:
        problems.append(f'path is {marker.get(go_erase_db.PATH)!r}, expected {expect_path!r}')
    if expect_path == 'postgres' and marker.get(go_erase_db.RECOVERY_QUEUE_ID) != pin:
        problems.append('recovery receipt is not bound to the verified queue pin')
    return problems


def fenced_problems(marker: dict[str, Any] | None, failure: BaseException | None, worker_committed: bool) -> list[str]:
    problems = fenced_failures(marker)
    if worker_committed:
        problems.append('worker erased during the fence')
    if not isinstance(failure, barrier.EraseUnavailable):
        problems.append('fenced phase did not fail on worker availability')
    return problems


def wrong_pin_problems(
    marker: dict[str, Any] | None, failure: BaseException | None, worker_committed: bool
) -> list[str]:
    """A pass needs the committed worker erase and the specific pin-mismatch rejection."""
    problems = fenced_failures(marker)
    if not worker_committed:
        problems.append('worker route did not commit before the pin check')
    if not isinstance(failure, barrier.EraseRejected):
        problems.append('wrong-pin phase did not reach the recovery target check')
    elif PIN_MISMATCH not in str(failure):
        problems.append(f'wrong-pin rejection was not a pin mismatch: {failure}')
    return problems


def assert_wipe_refused(uid: str, job_id: str, token: str) -> list[str]:
    """The fence itself: the wipe step must refuse while the generation has no receipt."""
    try:
        go_erase_db.record(uid, job_id, _claim(token), 'wipe')
    except RuntimeError as error:
        if 'receipt missing' in str(error):
            return []
        return [f'wipe start refused for the wrong reason: {error}']
    return ['wipe start was accepted without a committed receipt']


# --------------------------------------------------------------------------- phases


def _owns_claim(uid: str, gate_token: str) -> Callable[[], datetime]:
    def owns() -> datetime:
        legal_holds.assert_destructive_gate_still_ours(uid, GATE_KIND, token=gate_token)
        return datetime.now(timezone.utc) + go_erase_db.ERASE_GRANT_DURATION

    return owns


def _remote_inflight(uid: str, gate_token: str, client: Any) -> Callable[[bool], None]:
    def mark(inflight: bool) -> None:
        legal_holds.mark_remote_erasure(
            uid, kind=GATE_KIND, token=gate_token, inflight=inflight, firestore_client=client, target='go_queue_erase'
        )

    return mark


def drill(uid: str, phase: str, pin: str | None) -> dict[str, Any]:
    uid = approved_tenant(uid)
    if phase not in PHASES:
        raise DrillRefused(f'unknown phase {phase!r}')
    client = account_deletion_firestore_client()
    existing = read_account_deletion_marker(uid, firestore_client=client)
    if existing is None:
        first = preflight(uid)
        _emit('drill_preflight', **first)
        if not first['clean']:
            raise DrillRefused('preflight found prior account data or billing on the target')
    elif not drill_owned(existing, uid):
        # Never adopt a real deletion marker: it can carry a real wipe claim.
        raise DrillRefused('target has a deletion marker this harness does not own')

    # Validate the pin and install the fault before writing anything, so a
    # misconfigured run leaves no half-seeded generation behind.
    applied_pin = configure_recovery(phase, pin)
    worker_committed = {'value': False}
    install_fault(phase, on_commit=lambda: worker_committed.update(value=True))

    token = uuid4().hex
    gate_token = f'account-deletion:{uid}'
    legal_holds.acquire_destructive_operation(uid, kind=GATE_KIND, token=gate_token)
    job_id = seed_generation(uid, token, reuse=(phase == 'inverse'))
    expected: dict[str, Any] = {
        'phase': phase,
        'tenant': uid,
        'job_id': job_id,
        'worker_committed': worker_committed['value'],
    }

    failure: BaseException | None = None
    try:
        barrier.require_committed_erase(
            uid, job_id, token, _owns_claim(uid, gate_token), _remote_inflight(uid, gate_token, client)
        )
    except (barrier.EraseRejected, barrier.EraseUnavailable) as error:
        failure = error
        expected.update({'raised': type(error).__name__, 'reason': str(error)})
        if phase not in ('fenced', 'wrong-pin'):
            raise
    marker = read_account_deletion_marker(uid, firestore_client=client)
    if phase == 'fenced':
        problems = fenced_problems(marker, failure, worker_committed['value'])
        if not problems:
            problems = assert_wipe_refused(uid, job_id, token)
    elif phase == 'wrong-pin':
        problems = wrong_pin_problems(marker, failure, worker_committed['value'])
    else:
        problems = completed_failures(marker, 'postgres' if phase == 'recovery' else 'workerd', applied_pin)
        if phase == 'recovery' and not worker_committed['value']:
            problems.append('recovery phase did not commit the worker erase first')

    expected.update(
        {
            'recovery_pin': applied_pin,
            'worker_committed': worker_committed['value'],
            'marker': marker,
            'problems': problems,
            'ok': not problems,
        }
    )
    if phase in PHASES_THAT_COMPLETE and not problems:
        legal_holds.finish_destructive_operation(uid, kind=GATE_KIND, token=gate_token, outcome='completed')
        expected['gate'] = 'completed'
    else:
        # Preserved on purpose: the unresolved remote outcome is what keeps the
        # account fenced until the inverse phase clears it.
        expected['gate'] = 'running (preserved)'
    return expected


# --------------------------------------------------------------------------- cleanup


def cleanup(uid: str, confirm: bool) -> dict[str, Any]:
    uid = approved_tenant(uid)
    if not confirm:
        raise DrillRefused('cleanup mutates the target; pass --confirm')
    client = account_deletion_firestore_client()
    gate_token = f'account-deletion:{uid}'
    report: dict[str, Any] = {'tenant': uid, 'steps': []}

    marker_ref = client.collection(MARKER_COLLECTION).document(uid)
    marker_snapshot = marker_ref.get()
    if marker_snapshot.exists and not drill_owned(marker_snapshot.to_dict() or {}, uid):
        # Never touch a real deletion marker, and never lift its fence.
        report['refused'] = 'deletion marker is not owned by this harness'
        return report

    # Refuse BEFORE removing either fence: an unexplained document means the
    # account is not the clean drill target the preflight promised.
    leftovers = {name: _first_document(uid, name) for name in USER_DATA_SUBCOLLECTIONS}
    occupied = {name: doc_id for name, doc_id in leftovers.items() if doc_id}
    if occupied:
        report['refused'] = f'user subcollections are not empty: {occupied}'
        report['queue_cleanup_sql'] = QUEUE_CLEANUP_SQL % {
            'schema': '<workerd schema>',
            'tenant_literal': ':' + 'tenant',
        }
        return report

    gate_ref = client.collection(GATE_COLLECTION).document(uid)
    gate = gate_ref.get()
    if gate.exists:
        payload = gate.to_dict() or {}
        if payload.get('state') == 'running':
            try:
                legal_holds.mark_remote_erasure(
                    uid,
                    kind=GATE_KIND,
                    token=gate_token,
                    inflight=False,
                    firestore_client=client,
                    target='go_queue_erase',
                )
                legal_holds.finish_destructive_operation(uid, kind=GATE_KIND, token=gate_token, outcome='failed')
            except Exception as error:  # another owner: never delete its gate
                report['refused'] = f'gate is held by another operation: {type(error).__name__}'
                return report
            report['steps'].append('gate settled as failed')
        gate_ref.delete()
        report['steps'].append('gate removed')

    if marker_snapshot.exists:
        marker_ref.delete()
        report['steps'].append('deletion marker removed')

    user_ref = _user_document(uid)
    if user_ref.get().exists:
        user_ref.delete()
        report['steps'].append('user document removed')

    user = _firebase_user(uid)
    if user is not None:
        firebase_auth.delete_user(uid)
        report['steps'].append('auth user removed')

    report['queue_cleanup_sql'] = QUEUE_CLEANUP_SQL % {'schema': '<workerd schema>', 'tenant_literal': ':' + 'tenant'}
    report['queue_rows'] = 'owner step: W1/Platform runs the SQL above and attaches the count readback'
    return report


# --------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('preflight', 'drill', 'verify', 'cleanup'))
    parser.add_argument('--tenant', default=os.getenv('ERASE_DRILL_TENANT'))
    parser.add_argument('--phase', choices=PHASES)
    parser.add_argument('--pin', default=os.getenv('GO_QUEUE_ERASE_RECOVERY_QUEUE_ID'))
    parser.add_argument('--confirm', action='store_true')
    args = parser.parse_args(argv)

    try:
        if args.command == 'preflight':
            result = preflight(args.tenant)
            _emit('drill_preflight', **result)
            return 0 if result['clean'] else 1
        if args.command == 'drill':
            if not args.phase:
                parser.error('drill requires --phase')
            result = drill(args.tenant, args.phase, args.pin)
            _emit('drill_result', **result)
            return 0 if result['ok'] else 1
        if args.command == 'verify':
            if not args.phase:
                parser.error('verify requires --phase')
            uid = approved_tenant(args.tenant)
            marker = read_account_deletion_marker(uid, firestore_client=account_deletion_firestore_client())
            if marker is not None and not drill_owned(marker, uid):
                raise DrillRefused('deletion marker is not owned by this harness')
            if args.phase == 'fenced':
                problems = fenced_failures(marker)
            elif args.phase == 'wrong-pin':
                problems = fenced_failures(marker)
            else:
                problems = completed_failures(marker, 'postgres' if args.phase == 'recovery' else 'workerd', args.pin)
            _emit('drill_verify', tenant=uid, phase=args.phase, marker=marker, problems=problems, ok=not problems)
            return 0 if not problems else 1
        result = cleanup(args.tenant, args.confirm)
        _emit('drill_cleanup', **result)
        return 1 if result.get('refused') else 0
    except DrillRefused as error:
        _emit('drill_refused', reason=str(error))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
