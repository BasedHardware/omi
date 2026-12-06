#!/usr/bin/env python3
"""Prepare the SCA-6348 reconciliation for the December 5 Firestore cutover.

Dry-run is the default. With no plan it discovers the bounded cohort and outputs
counts, causes and hashed row IDs only. --write-plan creates a private file of
explicit candidate IDs and version fingerprints. Keep it off Git and issue
trackers. --apply requires that reviewed file, re-proves each row and only
updates metadata. Terminal dispositions require separate row-level review.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.firestore_read_levers import lever_enabled
from database import batch_privacy_late_sweeps as sweeps
from database import legal_holds, rpc_deadline
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import NAMESPACES
from database.batch_pipeline_staging import artifact_id as staging_artifact_id
from database.batch_privacy_late_intents import COLLECTION, SCOPE_HISTORY_REQUIRED
from scripts.redrive_batch_privacy_migration_epoch import Report

EPOCH = datetime(2026, 12, 5, 23, 37, tzinfo=timezone.utc)
PROJECT, TARGET, SOURCE = 'based-hardware', 'omi-uc1', '(default)'
MAX_ROWS = 1000
LANE_CAUSE = 'recording_lane_unproven'
SCOPE_CAUSES = {'scope_history_ambiguous', 'scope_history_unavailable'}
LANES = {'batch_live_v1', 'batch_sync_v1', 'legacy_final_pass_v1'}
RECEIPT_IDENTITY = (
    'owner_id',
    'owner_key',
    'segment_id',
    'kind',
    'privacy_generation',
    'conversation_ids',
    'write_pending_until',
    'late_erasure_pending_until',
)
RECEIPT_FIELDS = (
    *RECEIPT_IDENTITY,
    'uri',
    'record_lane_owner',
    'record_origin',
    'expires_at',
    'cleanup_after',
    'cleanup_hold',
    'shadow',
)
INTENT_IDENTITY = ('uid', 'reason', 'changed_at', 'conversation_id', SCOPE_HISTORY_REQUIRED)
INTENT_FIELDS = (
    *INTENT_IDENTITY,
    'namespace_index',
    'artifact_id',
    'after',
    'scope_verified',
    'dead_letter_error',
    'due_at',
    'execute_at',
    'needs_postgres',
)
JOB_FIELDS = (
    'owner_id',
    'owner_key',
    'segment_id',
    'record_lane_owner',
    'record_origin',
    'privacy_generation',
    'projection_binding.native_record',
    'projection_binding.partial_record',
    'shadow',
)
HEADER = {'schema': 1, 'project': PROJECT, 'target': TARGET, 'source': SOURCE, 'epoch': EPOCH.isoformat()}


def stamp(time: datetime) -> str:
    """Keep the full Firestore timestamp in the reviewed proof fingerprint."""
    if isinstance(time, DatetimeWithNanoseconds):
        return time.rfc3339()
    return time.isoformat()


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def data(snapshot: Any) -> dict:
    return snapshot.to_dict() or {}


def time_key(value: datetime) -> tuple[datetime, int]:
    return value, getattr(value, 'nanosecond', value.microsecond * 1000)


def same_fields(left: dict, right: dict, fields: tuple[str, ...]) -> bool:
    for key in fields:
        a, b = left.get(key), right.get(key)
        if isinstance(a, datetime) and isinstance(b, datetime):
            if time_key(a) != time_key(b):
                return False
        elif a != b or type(a) is not type(b):
            return False
    return True


@dataclass
class Proof:
    action: str
    cause: str
    cohort: str
    basis: str
    versions: tuple[str, ...] = ()
    receipt: Any = None
    patch: dict = field(default_factory=dict)

    def entry(self, row: Any) -> dict:
        return {
            'id': row.id,
            'version': stamp(row.update_time),
            'cause': self.cause,
            'proof': digest((self.cohort, self.basis, self.versions, self.patch)),
        }


class Reconciler:
    def __init__(self, target: Any, source: Any, now: datetime):
        self.target, self.source, self.now = target, source, now
        self.report = Report()

    def get(self, ref: Any, kind: str, fields: tuple[str, ...], transaction: Any = None) -> Any:
        self.report.read(kind)
        return ref.get(field_paths=fields, transaction=transaction, retry=None, timeout=5)

    def at_epoch(self, path: str, kind: str, fields: tuple[str, ...]) -> Any:
        self.report.read(kind)
        # EPOCH is a whole minute after the frozen source write boundary.
        return sweeps._historical_scope(  # pyright: ignore[reportPrivateUsage]
            self.source, self.source.document(path), fields, EPOCH
        )

    def authority(self, uid: str, transaction: Any = None) -> None:
        self.report.read('hold')
        ref = self.target.document(f'{legal_holds.LEGAL_HOLDS_COLLECTION}/{uid}')
        hold = legal_holds.validate_legal_hold_snapshot(ref.get(transaction=transaction, retry=None, timeout=5))
        if hold and hold['active']:
            raise legal_holds.LegalHoldActive()
        self.report.read('gate')
        legal_holds.assert_no_destructive_operation_transaction(transaction, self.target, uid=uid)

    def proof(self, row: Any) -> Proof:
        intent = data(row)
        cause = intent.get('dead_letter_error')
        lane_retry = cause == LANE_CAUSE
        cohort = 'receipt_retry' if lane_retry else 'scope'
        if not row.exists or cause not in {LANE_CAUSE, *SCOPE_CAUSES}:
            return Proof('retained', 'other', 'other', 'unexpected_cause')
        uid, reason, cid = (intent.get(k) for k in ('uid', 'reason', 'conversation_id'))
        changed, index = intent.get('changed_at'), intent.get('namespace_index', 0)
        doc_id = sweeps._document_id  # pyright: ignore[reportPrivateUsage]
        if (
            not doc_id(uid, 256)
            or reason not in {'recording_policy', 'data_protection'}
            or not isinstance(changed, datetime)
            or changed.utcoffset() is None
            or not changed < EPOCH
            or (cid != '' and not doc_id(cid, 256))
            or (reason != 'recording_policy' and cid)
            or type(index) is not int
            or not 0 <= index <= len(NAMESPACES)
            or (intent.get('after') is not None and not doc_id(intent['after']))
            or any(k in intent for k in ('due_at', 'execute_at'))
        ):
            return Proof('retained', cause, cohort, 'invalid_intent')
        if lane_retry:
            if (
                reason != 'recording_policy'
                or cid
                or intent.get('scope_verified') is not True
                or not doc_id(intent.get('artifact_id'))
                or index >= len(NAMESPACES)
            ):
                return Proof('retained', cause, cohort, 'invalid_retry')
            if intent.get(SCOPE_HISTORY_REQUIRED) is True:
                return Proof('retained', cause, 'history_required', 'explicit_history_required')
        elif 'artifact_id' in intent or intent.get('scope_verified') is True:
            return Proof('retained', cause, cohort, 'invalid_scope_intent')

        try:
            self.authority(uid)
        except legal_holds.LegalHoldActive:
            return Proof('retained', cause, cohort, 'legal_hold')
        except legal_holds.DestructiveOperationInProgress:
            return Proof('retained', cause, cohort, 'destructive_gate')
        if lane_retry:
            return self.receipt_proof(intent, uid, NAMESPACES[index])
        return self.scope_proof(row, intent, uid, reason, cid)

    def scope_proof(self, row: Any, intent: dict, uid: str, reason: str, cid: str) -> Proof:
        cause = intent['dead_letter_error']
        original = self.get(self.source.collection(COLLECTION).document(row.id), 'source_intent', INTENT_IDENTITY)
        if (
            not original.exists
            or not original.create_time < EPOCH
            or not same_fields(data(original), intent, INTENT_IDENTITY)
        ):
            return Proof('retained', cause, 'scope', 'source_intent_mismatch')
        if intent.get(SCOPE_HISTORY_REQUIRED) is True:
            return Proof('retained', cause, 'history_required', 'explicit_history_required')
        commit = original.create_time
        versions = (stamp(commit),)
        if commit + sweeps.LEGACY_HISTORY_RETENTION <= self.now:
            # The redrive independently revalidates the legacy fallback.
            return Proof('reenter', cause, 'expired_legacy', 'existing_legacy_fallback', versions)
        # Count the upper bound for the shared proof helper: current scope,
        # historical scope, and the historical user for the lane exception.
        self.report.read('scope_upper_bound', 3)
        try:
            owes = sweeps.scope_denies(self.source, uid, reason, cid, commit)
        except sweeps.PermanentSweepError as error:
            return Proof('retained', cause, 'within_7d', str(error))
        if owes:
            return Proof('reenter', cause, 'within_7d', 'commit_scope_denies', versions)
        return Proof('terminal_review', cause, 'within_7d', 'commit_scope_allows', versions)

    def receipt_proof(self, intent: dict, uid: str, namespace: str) -> Proof:
        def result(action, basis, versions=(), receipt=None, patch=None):
            return Proof(action, LANE_CAUSE, 'receipt_retry', basis, versions, receipt, patch or {})

        artifact_id = intent['artifact_id']
        path = f'{namespace}_artifacts/{artifact_id}'
        target = self.get(self.target.document(path), 'target_receipt', RECEIPT_FIELDS)
        if not target.exists:
            return result('retained', 'target_receipt_missing')
        source = self.at_epoch(path, 'source_receipt', RECEIPT_FIELDS)
        if not source.exists:
            return result('retained', 'source_receipt_missing')
        live, original = data(target), data(source)
        segment, uri = original.get('segment_id'), original.get('uri')
        pending = original.get('write_pending_until') or original.get('late_erasure_pending_until')
        key = privacy_owner_key(uid)
        if (
            original.get('owner_id') != uid
            or original.get('owner_key') != key
            or not sweeps._document_id(segment)  # pyright: ignore[reportPrivateUsage]
            or not isinstance(uri, str)
            or not uri
            or not same_fields(live, original, RECEIPT_IDENTITY)
            or original.get('shadow')
            or live.get('shadow')
            or not isinstance(pending, datetime)
            or pending.utcoffset() is None
            or not time_key(source.create_time) <= time_key(intent['changed_at']) <= time_key(pending)
        ):
            return result('retained', 'receipt_identity_or_window_unproven')
        if live.get('cleanup_hold'):
            return result('retained', 'receipt_cleanup_hold')
        versions = (stamp(target.update_time), stamp(source.create_time), stamp(source.update_time))
        cleaned = sweeps._already_cleaned(live, key)  # pyright: ignore[reportPrivateUsage]
        if live.get('uri') != uri and not cleaned:
            return result('retained', 'receipt_object_conflict')

        lane = original.get('record_lane_owner')
        basis = 'source_receipt_lane'
        # The frozen source snapshot is already the server's receipt for this
        # exact document key. Coalescing can keep the original audio key while
        # reattaching its receipt to a different segment's retention lifecycle.
        # That segment's job does not prove the original recording's lane.
        direct_key = artifact_id in (
            staging_artifact_id(segment, uri),
            hashlib.sha256(f'{segment}\0{uri}'.encode()).hexdigest(),  # retention registration
        )
        if lane is None and direct_key:
            job = self.at_epoch(f'{namespace}_jobs/{segment}', 'source_job', JOB_FIELDS)
            if job.exists:
                lane = job_lane(data(job), original)
                versions += (stamp(job.update_time),)
                basis = 'source_job_lane'
        if lane is not None and (not isinstance(lane, str) or lane not in LANES):
            return result('retained', 'receipt_lane_conflict')
        if (lane is not None and live.get('record_lane_owner') not in (None, lane)) or (
            original.get('record_origin') is not None
            and live.get('record_origin') not in (None, original['record_origin'])
        ):
            return result('retained', 'receipt_provenance_conflict')
        if cleaned:
            if intent.get('needs_postgres'):
                return result('retained', 'residual_owner_purge')
            return result('terminal_review', 'receipt_cleanup_proven', versions)
        if lane is None:
            return result('retained', 'receipt_lane_unknown')
        if lane != 'batch_live_v1':
            if intent.get('needs_postgres'):
                return result('retained', 'residual_owner_purge')
            return result('terminal_review', basis, versions)
        if live.get('record_origin') is False or original.get('record_origin') is False:
            return result('retained', 'receipt_provenance_conflict')
        patch = {}
        if live.get('record_lane_owner') is None:
            patch['record_lane_owner'] = lane
        if live.get('record_origin') is None:
            patch['record_origin'] = True
        return result('reenter', basis, versions, target, patch)

    def apply(self, row: Any, proof: Proof) -> str:
        @firestore.transactional
        def cas(transaction):
            current = self.get(row.reference, 'cas_intent', INTENT_FIELDS, transaction)
            if (
                not current.exists
                or stamp(current.update_time) != stamp(row.update_time)
                or data(current).get('dead_letter_error') != proof.cause
            ):
                return 'cas_mismatch'
            self.authority(data(current)['uid'], transaction)
            if proof.receipt is not None:
                latest = self.get(proof.receipt.reference, 'cas_receipt', RECEIPT_FIELDS, transaction)
                if not latest.exists or stamp(latest.update_time) != stamp(proof.receipt.update_time):
                    return 'cas_mismatch'
                if proof.patch:
                    transaction.update(latest.reference, proof.patch)
            transaction.update(
                current.reference,
                {
                    'dead_letter_error': sweeps.MIGRATION_EPOCH_CAUSE,
                    'permanent_attempts': firestore.DELETE_FIELD,
                },
            )
            return 'applied'

        if proof.action != 'reenter':
            return 'retained'
        try:
            outcome = cas(self.target.transaction(max_attempts=1))
            if outcome == 'applied':
                self.report.wrote(1 + bool(proof.patch))
            return outcome
        except (NotFound, FailedPrecondition):
            return 'cas_mismatch'
        except (legal_holds.LegalHoldActive, legal_holds.DestructiveOperationInProgress):
            return 'authority_changed'


def job_lane(job: dict, receipt: dict) -> str | None:
    """Use the immutable native binding rule used when retention stamps a receipt."""
    if (
        not job
        or job.get('shadow')
        or not same_fields(job, receipt, ('owner_id', 'owner_key', 'segment_id', 'privacy_generation'))
    ):
        return None
    binding = job.get('projection_binding') or {}
    if not isinstance(binding, dict):
        return None
    native = binding.get('native_record') is True and not binding.get('partial_record')
    if native and job.get('record_lane_owner') in (None, 'batch_live_v1') and job.get('record_origin') is not False:
        return 'batch_live_v1'
    if not native and job.get('record_lane_owner') in ('batch_sync_v1', 'legacy_final_pass_v1'):
        return job['record_lane_owner']
    return None


def read_plan(path: Path) -> list[dict]:
    with path.open() as file:
        manifest = json.load(file)
    if not isinstance(manifest, dict) or any(manifest.get(k) != v for k, v in HEADER.items()):
        raise ValueError('manifest migration binding mismatch')
    rows = manifest.get('rows')
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ROWS:
        raise ValueError('invalid manifest size')
    ids = set()
    for item in rows:
        if (
            not isinstance(item, dict)
            or set(item) != {'id', 'cause', 'version', 'proof'}
            or not sweeps._document_id(item['id'])  # pyright: ignore[reportPrivateUsage]
            or item['id'] in ids
            or item['cause'] not in {LANE_CAUSE, *SCOPE_CAUSES}
            or not isinstance(item['version'], str)
            or not isinstance(item['proof'], str)
            or not re.fullmatch('[0-9a-f]{64}', item['proof'])
        ):
            raise ValueError('invalid manifest entry')
        ids.add(item['id'])
    return rows


def write_plan(path: Path, rows: list[dict]) -> None:
    # Exclusive creation, mode 0600 before the first byte of private IDs.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
        json.dump({**HEADER, 'rows': rows}, file, sort_keys=True)


def run(reconciler: Reconciler, manifest: list[dict] | None, apply: bool) -> tuple[dict, list[dict]]:
    if manifest is None:
        stream = (
            reconciler.target.collection(COLLECTION)
            .where(filter=FieldFilter('changed_at', '<', EPOCH))
            .select(INTENT_FIELDS)
            .limit(MAX_ROWS + 1)
            .stream(retry=None, timeout=20)
        )
        rows = []
        for row in stream:
            reconciler.report.read('target_intent')
            rows.append(row)
        if len(rows) > MAX_ROWS:
            raise ValueError('discovery cap exceeded')
        pairs = [(row.id, row, None) for row in rows if data(row).get('reason') != 'account_deleted']
    else:
        pairs = [(entry['id'], None, entry) for entry in manifest]

    def inspect(pair):
        row_id, row, expected = pair
        if expected is not None:
            row = reconciler.get(
                reconciler.target.collection(COLLECTION).document(row_id), 'target_intent', INTENT_FIELDS
            )
            if not row.exists or stamp(row.update_time) != expected['version']:
                return row_id, None, 'cas_mismatch', None
        proof = reconciler.proof(row)
        entry = proof.entry(row) if proof.action == 'reenter' else None
        if expected is not None and entry != expected:
            return row_id, proof, 'proof_changed', None
        return row_id, proof, proof.action, (row, proof, entry) if entry is not None else None

    # Limit fan-out after an authority failure to the current group. Finish
    # all proof reads before starting any write.
    inspected = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        for offset in range(0, len(pairs), 16):
            inspected.extend(pool.map(inspect, pairs[offset : offset + 16]))
    counts: Counter = Counter()
    projected: Counter = Counter()
    ready, hashes = [], {}
    for row_id, proof, outcome, candidate in inspected:
        if candidate is not None:
            row, checked, entry = candidate
            ready.append(entry)
            if apply:
                outcome = reconciler.apply(row, checked)
        if proof is not None:
            counts[(proof.cohort, proof.cause, proof.basis, outcome)] += 1
        projected[outcome] += 1
        hashes[digest(row_id)] = outcome
    return {
        **HEADER,
        'mode': 'apply' if apply else 'dry_run',
        'as_of': reconciler.now.isoformat(),
        'rows_scanned': reconciler.report.reads['target_intent'],
        'document_reads_by_kind': dict(reconciler.report.reads),
        'committed_document_updates': reconciler.report.writes,
        'outcomes': dict(projected),
        'cohorts': [
            {'cohort': cohort, 'cause': cause, 'basis': basis, 'outcome': outcome, 'rows': count}
            for (cohort, cause, basis, outcome), count in sorted(counts.items())
        ],
        'row_hashes': hashes,
    }, ready


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--migration-epoch', required=True, choices=('2026-12-05T23:37:00Z',))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--dry-run', action='store_true', help='explicitly select the default read-only mode')
    modes.add_argument('--apply', action='store_true')
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--write-plan', type=Path)
    args = parser.parse_args(argv)
    if args.apply and (args.manifest is None or args.write_plan is not None):
        parser.error('--apply requires --manifest and forbids --write-plan')
    if args.apply and (
        os.getenv('GCP_AGENT_TIER') != 'prod-operator'
        or sweeps.migration_epoch() != EPOCH
        or not lever_enabled('bpp_late_erasure_execute')
    ):
        parser.error('apply requires the operator tier, exact runtime epoch and execution gate')
    # Error text from an SDK can include a document path. Emit only fixed
    # labels and exception classes to stdout/stderr.
    logging.disable(logging.CRITICAL)
    reconciler = None
    try:
        manifest = read_plan(args.manifest) if args.manifest else None
        target, source = (
            rpc_deadline.bind_firestore_client(firestore.Client(project=PROJECT, database=database))
            for database in (TARGET, SOURCE)
        )
        reconciler = Reconciler(target, source, datetime.now(timezone.utc))
        summary, ready = run(reconciler, manifest, args.apply)
        if args.write_plan and ready:
            write_plan(args.write_plan, ready)
    except Exception as error:  # noqa: BLE001 - sanitize errors before leaving the operator boundary
        print(
            json.dumps(
                {
                    **HEADER,
                    'status': 'failed',
                    'error_type': type(error).__name__,
                    'rows_scanned': reconciler.report.reads['target_intent'] if reconciler else 0,
                    'document_reads_by_kind': dict(reconciler.report.reads) if reconciler else {},
                    'committed_document_updates': reconciler.report.writes if reconciler else 0,
                }
            )
        )
        return 1
    print(json.dumps(summary, sort_keys=True))
    failures = {'cas_mismatch', 'proof_changed', 'authority_changed'}
    return int(bool(failures & summary['outcomes'].keys()))


if __name__ == '__main__':
    sys.exit(main())
