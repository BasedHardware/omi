#!/usr/bin/env python3
"""Synthetic hold/erasure drill for the regional canonical audio bucket (SCA-6559).

Operator harness, not a serving path. Release approves the tenant and the run
window and runs it under prod-operator; nothing here runs without
``ERASE_DRILL_APPROVED=1`` and two ``erase-drill-*`` owners.

    preflight   read-only: neither owner has a user document, any object under
                any account-wipe target, a route record or an active hold
    run         seed, hold, erase (pending), release, erase, verify, receipt

``run`` writes through the serving writers: per conversation a regional WAL
original (``archive_record_wal_bytes`` with ``new_record_wal_route``) and a
regional raw-live pack (``audio_outbox.commit_pcm``, which reserves and
publishes the route record), plus one private-bucket WAL original. The tenant
gets two conversations: one the conversation erasure targets, and an
account-only one that only the account sweep can remove, so each eraser is
proven on its own. The control owner gets one conversation. The cohort
percentages are forced to 100 in this process only.

Erasure uses the serving erasers: ``delete_privacy_conversation_audio`` for the
conversation, and for the account the storage step of the account wipe
(``delete_all_user_storage_objects`` plus the WAL owner sweep) under the
``account_deletion`` gate. Pass means:

1. under the hold both erasures are refused and every seeded version survives;
2. after release the conversation erasure leaves no version of its
   conversation and no route record for it, and does not touch the
   account-only conversation;
3. the account sweep then leaves zero versions (``versions=True``) under the
   owner in both buckets, and receipt playback returns gone;
4. the control owner's versions are exactly the seeded set.

The account-only conversation's route record is removed in the serving wipe by
the recursive ``users/{uid}`` delete, which this drill does not run; cleanup
removes it with the conversation eraser and verifies that.

The control owner is erased at the end (and both owners on any failure), so the
drill leaves no synthetic audio behind. The JSON receipt carries synthetic ids,
bucket names and counts only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.erase_barrier_drill import APPROVAL_ENV, DRILL_TENANT, DrillRefused  # noqa: E402

OWNER_PREFIXES = ('record-wal', 'raw-live', 'audio-outbox')
FORCED_ROUTE_ENV = {
    'AUDIO_CANONICAL_REGIONAL_WAL_PERCENT': '100',
    'AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED': 'true',
    'AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT': '100',
}
TICKET = 'SCA-6559'
SAMPLE_RATE = 16000

Version = tuple[str, str, int]  # (bucket, object name, generation)


def approved_owners(tenant: str | None, control: str | None) -> tuple[str, str]:
    """Both owners must be distinct drill tenants, and the run must be approved."""
    owners = tuple((value or '').strip() for value in (tenant, control))
    if not all(DRILL_TENANT.fullmatch(owner) for owner in owners):
        raise DrillRefused('tenant and control must match erase-drill-[a-z0-9-]{4,64}')
    if owners[0] == owners[1]:
        raise DrillRefused('control must be a different owner than the tenant')
    if os.getenv(APPROVAL_ENV) != '1':
        raise DrillRefused(f'{APPROVAL_ENV}=1 is required')
    return owners[0], owners[1]


def owner_versions(client: Any, bucket_names: Iterable[str], uid: str) -> set[Version]:
    """Every stored generation, live or noncurrent, under the owner's archive prefixes."""
    found: set[Version] = set()
    for name in bucket_names:
        bucket = client.bucket(name)
        for prefix in OWNER_PREFIXES:
            for blob in bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True):
                found.add((name, blob.name, int(blob.generation)))
    return found


def hold_survivor_failures(seeded: set[Version], observed: set[Version]) -> list[str]:
    return [f'held version erased: gs://{b}/{n}#{g}' for b, n, g in sorted(seeded - observed)]


def zero_versions_failures(observed: set[Version]) -> list[str]:
    return [f'version survived erasure: gs://{b}/{n}#{g}' for b, n, g in sorted(observed)]


def control_intact_failures(seeded: set[Version], observed: set[Version]) -> list[str]:
    problems = [f'control version lost: gs://{b}/{n}#{g}' for b, n, g in sorted(seeded - observed)]
    problems += [f'control version unexpected: gs://{b}/{n}#{g}' for b, n, g in sorted(observed - seeded)]
    return problems


def target_versions(client: Any, targets: Iterable[tuple[str, str]]) -> set[Version]:
    """Every stored generation under each (bucket, prefix) the account wipe deletes."""
    found: set[Version] = set()
    for name, prefix in targets:
        for blob in client.bucket(name).list_blobs(prefix=prefix, versions=True):
            found.add((name, blob.name, int(blob.generation)))
    return found


def in_conversation(versions: set[Version], cid: str) -> set[Version]:
    """Versions under ``<prefix>/<uid>/<cid>/``."""
    return {version for version in versions if version[1].split('/')[2:3] == [cid]}


def coverage_failures(versions: set[Version], wanted: Iterable[tuple[str, str]], label: str) -> list[str]:
    """The drill proves nothing unless the writers really reached each bucket and prefix."""
    written = {(bucket, name.split('/', 1)[0]) for bucket, name, _ in versions}
    return [
        f'no {prefix} object in {bucket} for the {label}'
        for bucket, prefix in wanted
        if (bucket, prefix) not in written
    ]


def conversation_scope_failures(seeded: set[Version], observed: set[Version], cid: str, other: str) -> list[str]:
    problems = [
        f'version survived conversation erasure: gs://{b}/{n}#{g}' for b, n, g in sorted(in_conversation(observed, cid))
    ]
    if in_conversation(observed, other) != in_conversation(seeded, other):
        problems.append('conversation erasure reached the account-only conversation')
    return problems


@dataclass
class Seeded:
    conversation_ids: list[str]
    versions: set[Version] = field(default_factory=set)
    playback: list[Callable[[], Any]] = field(default_factory=list)


class Ops:
    """Serving-path operations against the configured buckets and Firestore."""

    def __init__(self) -> None:
        from config.record_wal_storage import canonical_regional_bucket, private_archive_bucket

        self.private = private_archive_bucket()
        self.regional = canonical_regional_bucket()
        self._client: Any = None
        if not self.regional:
            raise DrillRefused('BUCKET_AUDIO_CANONICAL_REGIONAL must name the regional bucket')

    @property
    def buckets(self) -> tuple[str, str]:
        return (self.private, self.regional)

    def client(self) -> Any:
        from utils.other.local_storage import create_storage_client

        if self._client is None:
            self._client = create_storage_client()
        return self._client

    def routes(self, uid: str) -> list[str]:
        """The conversation id of each raw-live route record the owner still has."""
        from database._client import get_firestore_client
        from database.raw_live_routes import route_collection

        rows = route_collection(get_firestore_client(), uid).limit(50).stream()
        return [str((row.to_dict() or {}).get('conversation_id')) for row in rows]

    def user_exists(self, uid: str) -> bool:
        from database._client import get_firestore_client

        return get_firestore_client().collection('users').document(uid).get().exists

    def account_targets(self, uid: str) -> list[tuple[str, str]]:
        from utils.other.storage import owner_storage_targets

        return [(bucket, prefix) for bucket, prefixes in owner_storage_targets(uid) if bucket for prefix in prefixes]

    def hold_active(self, uid: str) -> bool:
        from database import legal_holds

        return bool((legal_holds.read_legal_hold(uid) or {}).get('active'))

    def seed(self, uid: str, seeded: Seeded, *, private_original: bool) -> None:
        from config.record_wal_storage import new_record_wal_route
        from utils.other import audio_outbox, storage

        regional_route = new_record_wal_route(uid)
        if regional_route != self.regional:
            raise DrillRefused('regional WAL route was not selected for the drill owner')
        for position, cid in enumerate(seeded.conversation_ids):
            routes = [regional_route] + ([None] if private_original and position == 0 else [])
            for index, route in enumerate(routes):
                raw = f'{uid}:{cid}:wal:{index}'.encode()
                entry = {
                    'file_id': f'f{index}-{uuid4().hex[:8]}',
                    'name': f'drill-{index}.bin',
                    'size': len(raw),
                    'sha256': hashlib.sha256(raw).hexdigest(),
                    'codec': 'pcm16',
                    **({'archive_bucket': route} if route else {}),
                }
                receipt = storage.archive_record_wal_bytes(uid, cid, raw, entry, 'standard')
                uri = str(receipt['uri'])
                seeded.playback.append(lambda uri=uri: _read_receipt_generation(self.client(), uri))
            live = audio_outbox.commit_pcm(
                uid,
                b'\x00\x00' * SAMPLE_RATE,
                cid,
                datetime.now(timezone.utc).timestamp(),
                SAMPLE_RATE,
                f'drill-{uuid4().hex[:8]}',
                0,
                data_protection_level='standard',
            )
            if live.bucket != self.regional:
                raise DrillRefused('regional raw-live route was not selected for the drill owner')
            seeded.playback.append(lambda live=live: audio_outbox.read_pcm(uid, live))
        seeded.versions = owner_versions(self.client(), self.buckets, uid)

    def place_hold(self, uid: str, active: bool) -> None:
        from database import legal_holds

        audit: dict[str, Any] = {
            'ticket': TICKET,
            'reason': 'regional erasure drill',
            'actor': 'release',
            'agent': 'erase-drill',
        }
        if active:
            audit['review_by'] = datetime.now(timezone.utc) + timedelta(days=1)
        legal_holds.place_legal_hold(uid, issuer='admin', active=active, audit=audit)

    def erase_conversation(self, uid: str, cid: str) -> None:
        from utils.other.storage import delete_privacy_conversation_audio

        delete_privacy_conversation_audio(uid, cid)

    def erase_account(self, uid: str) -> None:
        from database.legal_holds import assert_account_deletion_permitted, destructive_operation_gate
        from utils.batch_pipeline.record_wal_erasure import purge_record_wal_owner
        from utils.other.storage import delete_all_user_storage_objects

        with destructive_operation_gate(uid, kind='account_deletion'):
            delete_all_user_storage_objects(uid, before_page=lambda: assert_account_deletion_permitted(uid))
            purge_record_wal_owner(uid)

    def is_hold_refusal(self, error: BaseException) -> bool:
        from database.legal_holds import LegalHoldActive

        return isinstance(error, LegalHoldActive)

    def is_gone(self, error: BaseException) -> bool:
        from google.api_core.exceptions import NotFound

        return isinstance(error, NotFound)


def _read_receipt_generation(client: Any, uri: str) -> bytes:
    bucket_name, _, address = uri.removeprefix('gs://').partition('/')
    path, _, generation = address.partition('#')
    blob = client.bucket(bucket_name).blob(path, generation=int(generation))
    return blob.download_as_bytes(if_generation_match=int(generation), timeout=10, retry=None)


def _describe(error: BaseException) -> str:
    # Drill owners and buckets are synthetic; bound the text all the same.
    return f'{type(error).__name__}: {error}'[:300]


def _refused_by_hold(ops: Any, action: Callable[[], None]) -> str | None:
    """None when the hold refused the erasure; otherwise what happened instead."""
    try:
        action()
    except Exception as error:  # noqa: BLE001 - classified below
        return None if ops.is_hold_refusal(error) else f'raised {_describe(error)}'
    return 'completed under an active hold'


def _playback_failures(ops: Any, seeded: Seeded, *, expect_gone: bool) -> list[str]:
    problems = []
    for index, read in enumerate(seeded.playback):
        try:
            read()
        except Exception as error:  # noqa: BLE001 - classified below
            if not (expect_gone and ops.is_gone(error)):
                problems.append(f'playback {index} raised {_describe(error)}')
            continue
        if expect_gone:
            problems.append(f'playback {index} still returns audio')
    return problems


def preflight(ops: Any, owners: Iterable[str]) -> dict[str, Any]:
    """Fail closed unless each owner is provably empty everywhere the account sweep deletes."""
    client = ops.client()
    checks = {}
    for uid in owners:
        checks[uid] = {
            'user_document': ops.user_exists(uid),
            'account_target_versions': len(target_versions(client, ops.account_targets(uid))),
            'routes': len(ops.routes(uid)),
            'hold_active': ops.hold_active(uid),
        }
    clean = all(not any(check.values()) for check in checks.values())
    return {'clean': clean, 'buckets': list(ops.buckets), 'owners': checks}


def _erase_owner(ops: Any, uid: str, conversation_ids: Iterable[str]) -> None:
    for cid in conversation_ids:
        ops.erase_conversation(uid, cid)
    ops.erase_account(uid)


def _new_conversation() -> str:
    return f'drill-{uuid4().hex[:12]}'


def run(ops: Any, tenant: str, control: str) -> dict[str, Any]:
    receipt: dict[str, Any] = {'tenant': tenant, 'control': control, 'buckets': list(ops.buckets), 'steps': {}}
    steps = receipt['steps']
    problems: list[str] = []
    first = preflight(ops, (tenant, control))
    steps['preflight'] = first
    if not first['clean']:
        raise DrillRefused('preflight found a user document, objects, routes or an active hold on a drill owner')

    held = False
    # Named before any write, so cleanup reaches a partially seeded owner.
    drill = Seeded([_new_conversation(), _new_conversation()])
    ctl = Seeded([_new_conversation()])
    seeded = {tenant: drill, control: ctl}
    conversation, account_only = drill.conversation_ids
    receipt.update(
        conversation_id=conversation,
        account_only_conversation_id=account_only,
        control_conversation_id=ctl.conversation_ids[0],
    )
    regional = [(ops.regional, prefix) for prefix in OWNER_PREFIXES]
    try:
        ops.seed(tenant, drill, private_original=True)
        ops.seed(control, ctl, private_original=False)
        coverage = coverage_failures(
            in_conversation(drill.versions, conversation), regional + [(ops.private, 'record-wal')], 'conversation'
        )
        coverage += coverage_failures(in_conversation(drill.versions, account_only), regional, 'account-only set')
        coverage += coverage_failures(ctl.versions, regional, 'control')
        steps['seed'] = {
            'tenant_versions': len(drill.versions),
            'control_versions': len(ctl.versions),
            'problems': coverage,
        }
        problems += coverage
        problems += _playback_failures(ops, drill, expect_gone=False)

        held = True  # before the write: cleanup releases even a hold whose placement errored late
        ops.place_hold(tenant, True)
        refusals = {
            'conversation': _refused_by_hold(ops, lambda: ops.erase_conversation(tenant, conversation)),
            'account': _refused_by_hold(ops, lambda: ops.erase_account(tenant)),
        }
        held_failures = [f'{kind} erasure {outcome}' for kind, outcome in refusals.items() if outcome]
        held_failures += hold_survivor_failures(drill.versions, owner_versions(ops.client(), ops.buckets, tenant))
        steps['held'] = {'erasure': 'pending' if not held_failures else 'not pending', 'problems': held_failures}
        problems += held_failures

        ops.place_hold(tenant, False)
        held = False
        ops.erase_conversation(tenant, conversation)
        scoped = conversation_scope_failures(
            drill.versions, owner_versions(ops.client(), ops.buckets, tenant), conversation, account_only
        )
        scoped += [f'route record survived for {cid}' for cid in ops.routes(tenant) if cid == conversation]
        steps['conversation_erased'] = {'problems': scoped}
        problems += scoped

        ops.erase_account(tenant)
        erased = zero_versions_failures(owner_versions(ops.client(), ops.buckets, tenant))
        erased += _playback_failures(ops, drill, expect_gone=True)
        steps['account_erased'] = {'problems': erased}
        problems += erased

        intact = control_intact_failures(ctl.versions, owner_versions(ops.client(), ops.buckets, control))
        intact += _playback_failures(ops, ctl, expect_gone=False)
        steps['control'] = {'problems': intact}
        problems += intact
    except Exception as error:  # noqa: BLE001 - recorded as a failed drill, then cleaned up
        problems.append(f'drill aborted: {_describe(error)}')
    finally:
        steps['cleanup'] = _cleanup(ops, tenant, held, seeded)

    problems += steps['cleanup']['problems']
    receipt.update(problems=problems, verdict='PASS' if not problems else 'FAIL')
    return receipt


def _cleanup(ops: Any, tenant: str, held: bool, seeded: dict[str, Seeded]) -> dict[str, Any]:
    """Leave no synthetic audio or route record behind; the released hold and its events stay as audit."""
    problems = []
    if held:
        try:
            ops.place_hold(tenant, False)
        except Exception as error:  # noqa: BLE001 - reported, never masks the drill result
            problems.append(f'hold release failed: {_describe(error)}')
    for uid, owned in seeded.items():
        try:
            _erase_owner(ops, uid, owned.conversation_ids)
        except Exception as error:  # noqa: BLE001
            problems.append(f'cleanup erase of {uid} failed: {_describe(error)}')
        left = owner_versions(ops.client(), ops.buckets, uid)
        problems += [f'cleanup left {uid}: gs://{b}/{n}#{g}' for b, n, g in sorted(left)]
        problems += [f'cleanup left a route record of {uid}' for _ in ops.routes(uid)]
    return {'problems': problems}


def _emit(event: str, **fields: Any) -> None:
    print(json.dumps({'event': event, **fields}, sort_keys=True, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('preflight', 'run'))
    parser.add_argument('--tenant', default=os.getenv('ERASE_DRILL_TENANT'))
    parser.add_argument('--control', default=os.getenv('ERASE_DRILL_CONTROL'))
    args = parser.parse_args(argv)
    try:
        tenant, control = approved_owners(args.tenant, args.control)
        os.environ.update(FORCED_ROUTE_ENV)
        ops = Ops()
        if args.command == 'preflight':
            result = preflight(ops, (tenant, control))
            _emit('regional_drill_preflight', **result)
            return 0 if result['clean'] else 1
        result = run(ops, tenant, control)
        _emit('regional_drill_receipt', **result)
        return 0 if result['verdict'] == 'PASS' else 1
    except DrillRefused as error:
        _emit('regional_drill_refused', reason=str(error))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
