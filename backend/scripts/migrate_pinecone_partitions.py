#!/usr/bin/env python3
"""Bounded operator inventory, pilot, migration and fresh-copy rollback."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from pinecone import Pinecone

from database import pinecone_partition_index as new_owner
from database import pinecone_partition_state as state
from database._client import get_data_plane_firestore_client
from database.pinecone_partition_migration import MigrationNotReady, OwnerMigration, PartitionTransport

# The new-owner probe (7c79023) first served on prod pusher on 2026-12-17; rows
# it placed before registration_source stamping are found by create time.
AUTO_PARTITIONED_SINCE = '2026-12-17T08:30:00Z'
CORE_WRITERS = {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration', 'backend-listen', 'pusher'}
DEV_INDEX = 'memories-backend-dev'


class OperatorGateError(ValueError):
    pass


class BudgetExceeded(RuntimeError):
    pass


def positive(value: str) -> int:
    result = int(value)
    if result <= 0:
        raise argparse.ArgumentTypeError('must be positive')
    return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index', default=os.getenv('PINECONE_INDEX_NAME'))
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--uid', action='append', help='Repeat for explicit owners; never accepts a wildcard.')
    selection.add_argument('--uids-file', type=Path, help='Private UTF-8 file with one UID per line.')
    selection.add_argument('--sweep', action='store_true', help='Discover bounded registered legacy routes.')
    selection.add_argument(
        '--audit-auto-partitioned',
        action='store_true',
        help='Audit routes the new-owner probe placed in their partition; --apply resets never-written ones to legacy.',
    )
    parser.add_argument(
        '--since',
        default=AUTO_PARTITIONED_SINCE,
        help='Audit: also check unstamped partitioned routes created at or after this ISO-8601 UTC time.',
    )
    parser.add_argument('--family', action='append', choices=sorted(state.FAMILIES))
    parser.add_argument('--apply', action='store_true', help='Actually copy and switch qualified routes.')
    parser.add_argument(
        '--rollback', action='store_true', help='Reconcile current primary into the old namespace first.'
    )
    parser.add_argument('--resume', action='store_true', help='Resume only migrations owned by this output journal.')
    parser.add_argument('--pilot', action='store_true', help='Production test users explicitly listed in the proof.')
    parser.add_argument('--output-dir', type=Path, required=True, help='Private durable journal and receipt directory.')
    parser.add_argument('--fleet-receipt', type=Path)
    parser.add_argument('--test-user-proof', type=Path)
    parser.add_argument('--max-owners', type=positive, default=10)
    parser.add_argument('--max-route-docs', type=positive, default=10000)
    parser.add_argument('--max-attempts', type=positive, default=2)
    parser.add_argument('--max-provider-requests', type=positive, default=1000)
    parser.add_argument('--max-read-units', type=positive, default=10000)
    parser.add_argument('--max-write-units', type=positive, default=10000)
    parser.add_argument('--max-upload-bytes', type=positive, default=100_000_000)
    parser.add_argument(
        '--stop-file',
        type=Path,
        help='Stop at the next safe point once this file exists; the owned journal resumes with --resume.',
    )
    parser.add_argument('--emulator-project', help='Only demo-* projects with FIRESTORE_EMULATOR_HOST set.')
    args = parser.parse_args(argv)
    if not args.index or args.max_owners > 10000 or args.max_route_docs > 100000 or args.max_attempts > 3:
        parser.error('index required; bounds: owners<=10000, route-docs<=100000, attempts<=3')
    if args.sweep and (args.rollback or args.pilot):
        parser.error('rollback/pilot require explicit owners')
    if args.audit_auto_partitioned:
        if args.rollback or args.pilot or args.resume:
            parser.error('--audit-auto-partitioned never migrates; use --uid with --rollback for written routes')
        args.since_at = new_owner.aware_utc(args.since)
        if args.since_at is None:
            parser.error('--since must be an ISO-8601 time with an offset, e.g. 2026-12-17T08:30:00Z')
    if args.emulator_project and (
        not os.getenv('FIRESTORE_EMULATOR_HOST') or not args.emulator_project.startswith('demo-')
    ):
        parser.error('--emulator-project requires a demo-* project and FIRESTORE_EMULATOR_HOST')
    if args.index != DEV_INDEX and (args.emulator_project or os.getenv('FIRESTORE_EMULATOR_HOST')):
        parser.error('production index must use the real serving route authority, never an emulator')
    return args


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise OperatorGateError('receipt must be an object')
    return data


def artifact(entry: dict, base: Path) -> dict:
    path = (base / entry['path']).resolve()
    data = path.read_bytes()
    if sha256(data).hexdigest() != entry.get('sha256'):
        raise OperatorGateError('evidence artifact hash does not match')
    return json.loads(data)


def _running_operator_commit(cwd: Path = Path(__file__).parent) -> str:
    """HEAD of the operator checkout, or '' when unresolvable or the tree has local changes."""

    def git(*argv: str) -> str:
        return subprocess.run(['git', *argv], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()

    try:
        return '' if git('status', '--porcelain') else git('rev-parse', 'HEAD')
    except (OSError, subprocess.CalledProcessError):
        return ''


def production_gate(args: argparse.Namespace, owners: list[str]) -> dict:
    if not args.apply or args.index == DEV_INDEX:
        return {}
    if not args.fleet_receipt or not args.test_user_proof:
        raise OperatorGateError('production apply requires reviewed fleet and test-user evidence')
    fleet, proof = read_json(args.fleet_receipt), read_json(args.test_user_proof)
    commit = fleet.get('implementation_commit', '')
    # A reviewed fleet may name the earlier commit its GO pilot ran on; the
    # reviewer vouches that every commit since preserves the migration contract.
    pilot_commit = fleet.get('pilot_proof_commit', commit)
    if (
        fleet.get('schema_version') != 1
        or fleet.get('index_name') != args.index
        or not re.fullmatch('[0-9a-f]{40}', commit)
        or not isinstance(pilot_commit, str)
        or not re.fullmatch('[0-9a-f]{40}', pilot_commit)
        or not fleet.get('reviewed_by')
        or fleet.get('writer_inventory_complete') is not True
    ):
        raise OperatorGateError('fleet review, index or implementation identity is missing')
    if _running_operator_commit() != commit:
        raise OperatorGateError('running operator must be a clean checkout of the reviewed implementation_commit')
    try:
        reviewed = datetime.fromisoformat(fleet['reviewed_at'].replace('Z', '+00:00'))
        age = (datetime.now(timezone.utc) - reviewed).total_seconds()
    except (KeyError, TypeError, ValueError) as error:
        raise OperatorGateError('fleet review timestamp is invalid') from error
    if not 0 <= age <= 86400:
        raise OperatorGateError('fleet evidence must be reviewed within 24 hours of this run')
    inventory = artifact(fleet['writer_inventory_artifact'], args.fleet_receipt.parent)
    writers = fleet.get('writers', [])
    names = {writer.get('name') for writer in writers}
    if names != set(inventory.get('writer_names', [])) or not CORE_WRITERS <= names or len(names) != len(writers):
        raise OperatorGateError('complete reviewed writer inventory must include every core surface')
    for writer in writers:
        if (
            not re.fullmatch('[0-9a-f]{40}', writer.get('source_sha', ''))
            or not re.search(r'@sha256:[0-9a-f]{64}$', writer.get('image', ''))
            or writer.get('implementation_present') is not True
            or writer.get('runtime_verified') is not True
        ):
            raise OperatorGateError('every writer needs immutable image, source and verified implementation')
        artifact(writer['evidence'], args.fleet_receipt.parent)
    if (
        proof.get('schema_version') != 1
        or proof.get('status') != 'GO'
        or proof.get('implementation_commit') != pilot_commit
        or set(proof.get('families_verified', [])) != state.FAMILIES
        or proof.get('real_user_path_verified') is not True
        or proof.get('cleanup_verified') is not True
        or type(proof.get('repeats')) is not int
        or proof['repeats'] < 3
        or not proof.get('artifacts')
    ):
        raise OperatorGateError('GO proof must verify all families, repeated real user paths and cleanup')
    for entry in proof['artifacts']:
        artifact(entry, args.test_user_proof.parent)
    if proof.get('index_name') != args.index:
        raise OperatorGateError('GO proof must name the target index')
    if args.pilot:
        allowed = set(proof.get('allowed_production_test_uids', []))
        if not owners or not set(owners) <= allowed:
            raise OperatorGateError('pilot owners must be explicitly identified test accounts in the reviewed proof')
    elif proof.get('stage') != 'production_pilot':
        raise OperatorGateError('general rollout requires a successful production test-user pilot')
    return {
        'implementation_commit': commit,
        'pilot_proof_commit': pilot_commit,
        'fleet_receipt_sha256': sha256(args.fleet_receipt.read_bytes()).hexdigest(),
        'test_user_proof_sha256': sha256(args.test_user_proof.read_bytes()).hexdigest(),
    }


def select_keys(args: argparse.Namespace, db: Any) -> tuple[list[state.PartitionKey], dict]:
    families = set(args.family or state.FAMILIES)
    if not args.sweep:
        raw = args.uid or args.uids_file.read_text().splitlines()
        owners = list(dict.fromkeys(uid.strip() for uid in raw if uid.strip()))
        if not owners or len(owners) > args.max_owners:
            raise OperatorGateError('explicit owner list must be nonempty and within --max-owners')
        return [state.PartitionKey(args.index, family, uid) for uid in owners for family in sorted(families)], {
            'owners': len(owners),
            'route_documents_scanned': 0,
            'scan_complete': True,
        }
    owners: dict[str, None] = {}
    scanned = 0
    deferred_owners: set[str] = set()
    # One indexed field per query; spend a shared document budget across modes.
    # Resume copying first so failed attempts cannot starve behind fresh owners.
    modes = ['copying', 'legacy'] if args.resume else ['legacy']
    scan_complete = True
    for mode in modes:
        remaining = args.max_route_docs - scanned
        if not remaining:
            scan_complete = False
            break
        query = db.collection(state.COLLECTION).where(filter=FieldFilter('mode', '==', mode)).limit(remaining)
        mode_scanned = 0
        for snapshot in query.stream():
            scanned += 1
            mode_scanned += 1
            row = snapshot.to_dict()
            if row.get('index_name') != args.index or row.get('family') not in state.FAMILIES:
                continue
            uid = row.get('uid')
            if not isinstance(uid, str) or not uid:
                raise OperatorGateError('route owner identity is invalid')
            if uid not in owners and len(owners) >= args.max_owners:
                deferred_owners.add(uid)
                continue
            key = state.PartitionKey(args.index, row['family'], uid)
            if snapshot.id != key.document_id:
                raise OperatorGateError('route document identity does not match its contents')
            owners[uid] = None
        if mode_scanned == remaining:
            scan_complete = False
    # One registered family discovers an owner whose other families may still
    # have legacy vectors without route documents. The family option limits work,
    # not owner discovery.
    return [state.PartitionKey(args.index, family, uid) for uid in owners for family in sorted(families)], {
        'owners': len(owners),
        'route_documents_scanned': scanned,
        'queried_modes': modes,
        'scan_complete': scan_complete and not deferred_owners,
        'deferred_owners_in_scan': len(deferred_owners),
    }


def select_auto_partitioned(args: argparse.Namespace, db: Any) -> tuple[list[tuple[state.PartitionKey, Any]], dict]:
    """Partitioned routes the new-owner probe placed, never ones an operator cutover verified."""
    families = set(args.family or state.FAMILIES)
    candidates: list[tuple[state.PartitionKey, Any]] = []
    scanned = 0
    query = (
        db.collection(state.COLLECTION)
        .where(filter=FieldFilter('mode', '==', 'partitioned'))
        .limit(args.max_route_docs)
    )
    for snapshot in query.stream():
        scanned += 1
        row = snapshot.to_dict() or {}
        if row.get('index_name') != args.index or row.get('family') not in families:
            continue
        # A verified operator cutover stamps last_receipt_id; the probe never does.
        if row.get('last_receipt_id') is not None:
            continue
        created = new_owner.aware_utc(getattr(snapshot, 'create_time', None))
        stamped = row.get('registration_source') == state.NEW_OWNER_PROBE_SOURCE
        if not stamped and (created is None or created < args.since_at):
            continue
        uid = row.get('uid')
        if not isinstance(uid, str) or not uid:
            raise OperatorGateError('route owner identity is invalid')
        key = state.PartitionKey(args.index, row['family'], uid)
        if snapshot.id != key.document_id:
            raise OperatorGateError('route document identity does not match its contents')
        if len(candidates) >= args.max_owners:
            return candidates, {'route_documents_scanned': scanned, 'scan_complete': False}
        candidates.append((key, created))
    return candidates, {'route_documents_scanned': scanned, 'scan_complete': scanned < args.max_route_docs}


class SharedNamespaceProbe:
    """Read-only, budgeted filtered top-1 search of one owner's shared family namespace."""

    def __init__(self, index: Any, dimension: int, max_requests: int):
        self.index, self.dimension, self.max_requests, self.requests = index, dimension, max_requests, 0

    def holds_vectors(self, key: state.PartitionKey) -> bool | None:
        """True or False when the provider answered, None when it did not (treated as unproven)."""
        if self.requests >= self.max_requests:
            raise BudgetExceeded('provider budget exhausted before the audit finished')
        self.requests += 1
        try:
            response = self.index.query(
                namespace=key.family,
                vector=[1.0] + [0.0] * (self.dimension - 1),
                filter={'uid': {'$eq': key.uid}},
                top_k=1,
                include_values=False,
                include_metadata=False,
            )
            matches = response['matches'] if isinstance(response, dict) else response.matches
            return len(list(matches)) > 0
        except Exception:
            return None


def audit_auto_partitioned_key(
    args: argparse.Namespace, key: state.PartitionKey, created: datetime | None, db: Any, shared: SharedNamespaceProbe
) -> dict:
    route = state.peek_route(key, firestore_client=db)
    after_cutoff = new_owner.created_after_cutoff(db, key.uid)
    holds = shared.holds_vectors(key)
    result = {
        'key_id': key.document_id,
        'uid': key.uid,
        'family': key.family,
        'route_created_at': created.isoformat() if created else None,
        'before': asdict(route),
        'account_created_after_cutoff': after_cutoff,
        'shared_namespace_holds_vectors': holds,
    }
    if route.mode != 'partitioned':
        return {**result, 'status': 'no_longer_partitioned'}
    # Partitioned stays only for a post-cutoff account with a proven-empty shared copy.
    if after_cutoff and holds is False:
        return {**result, 'status': 'keep'}
    if route.revision != 0 or route.pending_count or route.uncertain_count:
        # Written to the partition: only the verified copy-back may move it.
        return {**result, 'status': 'rollback_required'}
    if not args.apply:
        return {**result, 'status': 'reset_eligible'}
    try:
        after = state.reset_unwritten_partitioned_route(key, firestore_client=db)
    except state.PartitionConflict:
        return {**result, 'status': 'rollback_required'}
    return {**result, 'after': asdict(after), 'status': 'reset'}


def audit_auto_partitioned(args: argparse.Namespace, db: Any, report: dict) -> None:
    candidates, inventory = select_auto_partitioned(args, db)
    report['inventory'] = {**inventory, 'owners': len({key.uid for key, _ in candidates}), 'since': args.since}
    api_key = os.environ.get('PINECONE_API_KEY')
    if not api_key:
        raise OperatorGateError('PINECONE_API_KEY must be provided through the existing secret environment')
    control = Pinecone(api_key=api_key)
    info = control.describe_index(args.index)
    if info.name != args.index or not info.status.ready:
        raise OperatorGateError('configured Pinecone index is not ready')
    shared = SharedNamespaceProbe(control.Index(host=info.host), info.dimension, args.max_provider_requests)
    try:
        for key, created in candidates:
            report['results'].append(audit_auto_partitioned_key(args, key, created, db, shared))
    finally:
        report['provider_usage'] = {'requests': shared.requests}
    done = {'keep', 'reset', 'no_longer_partitioned'} | (set() if args.apply else {'reset_eligible'})
    report['status'] = (
        'GO' if inventory['scan_complete'] and all(row['status'] in done for row in report['results']) else 'PARTIAL'
    )


WRITE_PATHS = frozenset({'vectors/upsert', 'vectors/update', 'vectors/delete'})


class BudgetTransport(PartitionTransport):
    def __init__(self, host: str, api_key: str, args: argparse.Namespace):
        super().__init__(host, api_key)
        self.args = args
        self.requests = 0
        self.upload_bytes = 0

    def check_budget(self, path: str, payload: dict) -> None:
        upload = len(json.dumps(payload).encode()) if path in {'vectors/upsert', 'vectors/update'} else 0
        if (
            self.requests >= self.args.max_provider_requests
            or self.read_units >= self.args.max_read_units
            or self.write_units >= self.args.max_write_units
            or self.upload_bytes + upload > self.args.max_upload_bytes
        ):
            raise BudgetExceeded('provider budget exhausted; rerun from the owned journal after review')

    def check_stop(self) -> None:
        stop_file = getattr(self.args, 'stop_file', None)
        if stop_file is not None and stop_file.exists():
            raise BudgetExceeded('operator stop requested; rerun from the owned journal with --resume')

    def call(self, path: str, payload: dict) -> tuple[dict, dict]:
        # A write's own request runs inside its durable admission, so a stop
        # there would mark it uncertain; writes stop in BoundedMigration._write.
        if path not in WRITE_PATHS:
            self.check_stop()
        self.check_budget(path, payload)
        self.requests += 1
        if path in {'vectors/upsert', 'vectors/update'}:
            self.upload_bytes += len(json.dumps(payload).encode())
        body, headers = super().call(path, payload)
        usage = body.get('usage') or {}
        # Provider endpoints use both spellings. Parent transport counts camelCase.
        if 'readUnits' not in usage:
            self.read_units += usage.get('read_units', 0)
        if 'writeUnits' not in usage:
            self.write_units += usage.get('write_units', 0)
        return body, headers


class BoundedMigration(OwnerMigration):
    def _write(self, token: str, path: str, namespace: str, scoped_ids: list[str], **payload: Any) -> int:
        # Refuse before durable write admission: a budget or requested stop is
        # not an uncertain provider request and must not poison the route.
        self.transport.check_stop()
        self.transport.check_budget(path, {'namespace': namespace, **payload})
        return super()._write(token, path, namespace, scoped_ids, **payload)


def process_key(args: argparse.Namespace, key: state.PartitionKey, db: Any, transport: BudgetTransport) -> dict:
    journal_path = args.output_dir / 'owners' / f'{key.document_id}.json'
    if not args.apply:
        snapshot = db.collection(state.COLLECTION).document(key.document_id).get()
        # Serving get_route registers missing rows. Operator inventory must not.
        route = state._route(state._snapshot_row(snapshot, key))
        return {
            'key_id': key.document_id,
            'family': key.family,
            'before': asdict(route),
            'registered': snapshot.exists,
            'status': 'inventory',
        }
    route = state.get_route(key, firestore_client=db)
    result = {'key_id': key.document_id, 'family': key.family, 'before': asdict(route)}
    desired = 'legacy' if args.rollback else 'partitioned'
    if route.mode == desired:
        return {**result, 'status': 'already_complete'}
    if route.pending_count or route.uncertain_count:
        return {**result, 'status': 'blocked_unsettled_operations'}
    journal = read_json(journal_path) if journal_path.exists() else None
    if route.mode == 'copying':
        if (
            not args.resume
            or not journal
            or (
                journal.get('key') != asdict(key)
                or journal.get('rollback') is not args.rollback
                or journal.get('migration_token') != route.migration_token
            )
        ):
            return {**result, 'status': 'blocked_foreign_or_unowned_migration'}
        token = journal['migration_token']
    else:
        token = uuid4().hex
        journal = {'schema_version': 1, 'key': asdict(key), 'rollback': args.rollback, 'migration_token': token}
    atomic_json(journal_path, {**journal, 'status': 'reserved_locally'})
    migration = BoundedMigration(key, transport, firestore_client=db)
    for attempt in range(1, args.max_attempts + 1):
        try:
            route = state.get_route(key, firestore_client=db)
            if route.pending_count or route.uncertain_count:
                return {**result, 'status': 'blocked_unsettled_operations'}
            receipt = migration.qualify(token, dimension=args.dimension, rollback=args.rollback)
            atomic_json(journal_path, {**journal, 'status': 'qualified', 'attempt': attempt, 'receipt': receipt})
            after = state.cutover(key, token, receipt['revision'], receipt, firestore_client=db)
            atomic_json(journal_path, {**journal, 'status': 'complete', 'receipt': receipt, 'after': asdict(after)})
            return {**result, 'status': 'complete', 'records': receipt['records'], 'after': asdict(after)}
        except (MigrationNotReady, state.PartitionConflict) as error:
            route = state.get_route(key, firestore_client=db)
            if route.pending_count or route.uncertain_count:
                status = 'blocked_unsettled_operations'
            elif attempt < args.max_attempts:
                continue
            else:
                status = 'qualification_failed'
            # These exceptions carry only fixed messages written in our own code,
            # never provider text, so the reason is safe to keep for diagnosis.
            failure = {
                'error_type': type(error).__name__,
                'reason': str(error)[:200],
                # A write can apply and still fail here (e.g. no LSN header): keep its id for reconciliation.
                'last_write_request_id': transport.last_write_request_id,
            }
            atomic_json(journal_path, {**journal, 'status': status, **failure, 'attempt': attempt})
            return {**result, 'status': status, **failure}
        except Exception as error:
            stopped = {'status': 'stopped', 'error_type': type(error).__name__, 'attempt': attempt}
            if not isinstance(error, BudgetExceeded):
                # Correlates a possibly uncertain mutation with the request we sent.
                stopped['last_write_request_id'] = transport.last_write_request_id
            atomic_json(journal_path, {**journal, **stopped})
            if isinstance(error, BudgetExceeded):
                raise
            return {**result, 'status': 'stopped', 'error_type': type(error).__name__}
    raise AssertionError('bounded attempt loop did not terminate')


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(args.output_dir, 0o700)
    run_path = args.output_dir / f'run-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}.json'
    report: dict = {
        'schema_version': 1,
        'index_name': args.index,
        'apply': args.apply,
        'rollback': args.rollback,
        'results': [],
    }
    transport = None
    try:
        if args.emulator_project:
            db = firestore.Client(project=args.emulator_project, credentials=AnonymousCredentials())
        else:
            db = get_data_plane_firestore_client()
        if args.audit_auto_partitioned:
            report['mode'] = 'audit_auto_partitioned'
            audit_auto_partitioned(args, db, report)
        else:
            keys, inventory = select_keys(args, db)
            report['inventory'] = inventory
            report['gates'] = production_gate(args, list({key.uid for key in keys}))
            if args.apply:
                api_key = os.environ.get('PINECONE_API_KEY')
                if not api_key:
                    raise OperatorGateError('PINECONE_API_KEY must be provided through the existing secret environment')
                control = Pinecone(api_key=api_key)
                info = control.describe_index(args.index)
                if info.name != args.index or not info.status.ready:
                    raise OperatorGateError('configured Pinecone index is not ready')
                args.dimension = info.dimension
                transport = BudgetTransport(info.host, api_key, args)
            for key in keys:
                report['results'].append(process_key(args, key, db, transport))
                atomic_json(run_path, report)
            report['status'] = (
                'GO'
                if all(row['status'] in {'inventory', 'complete', 'already_complete'} for row in report['results'])
                else 'PARTIAL'
            )
            if inventory['scan_complete'] is False:
                report['status'] = 'PARTIAL'
    except Exception as error:
        report['status'] = 'STOPPED'
        report['error_type'] = type(error).__name__
        if isinstance(error, (OperatorGateError, BudgetExceeded)):
            report['reason'] = str(error)
    finally:
        if transport:
            report['provider_usage'] = {
                'requests': transport.requests,
                'read_units': transport.read_units,
                'write_units': transport.write_units,
                'upload_bytes': transport.upload_bytes,
            }
            transport.close()
        report['completed_at'] = datetime.now(timezone.utc).isoformat()
        atomic_json(run_path, report)
    print(json.dumps({'status': report['status'], 'processed': len(report['results']), 'receipt': str(run_path)}))
    return 0 if report['status'] == 'GO' else 2


if __name__ == '__main__':
    raise SystemExit(main())
