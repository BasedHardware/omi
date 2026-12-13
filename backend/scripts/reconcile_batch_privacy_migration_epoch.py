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
import subprocess
import sys
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import AlreadyExists, FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.firestore_read_levers import lever_enabled
from database import batch_privacy_late_sweeps as sweeps
from database import legal_holds, rpc_deadline
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import NAMESPACES, retire_recording_audio_job
from database.batch_pipeline_shadow_hook import purge_owner
from database.batch_pipeline_staging import artifact_id as staging_artifact_id
from database.batch_privacy_late_intents import COLLECTION, SCOPE_HISTORY_REQUIRED
from scripts.batch_privacy_custody_manifest import (
    ApprovalExpiredError as ApprovalExpiredError,
    CUSTODY_ACTION_BUDGETS as CUSTODY_ACTION_BUDGETS,
    CUSTODY_COLLECTION as CUSTODY_COLLECTION,
    CUSTODY_INTENT_FIELDS as CUSTODY_INTENT_FIELDS,
    CUSTODY_LEDGER_SCHEMA as CUSTODY_LEDGER_SCHEMA,
    CUSTODY_MANIFEST_SCHEMA as CUSTODY_MANIFEST_SCHEMA,
    APPROVAL_ISSUE_ID as APPROVAL_ISSUE_ID,
    APPROVAL_SCHEMA as APPROVAL_SCHEMA,
    APPROVAL_WORKSPACE_ID as APPROVAL_WORKSPACE_ID,
    APPROVER_EMAIL as APPROVER_EMAIL,
    APPROVER_USER_ID as APPROVER_USER_ID,
    DISPOSITION_ERRORS as DISPOSITION_ERRORS,
    EPOCH as EPOCH,
    LANE_CAUSE as LANE_CAUSE,
    MAX_ROWS as MAX_ROWS,
    OPTION_B_SCHEMA as OPTION_B_SCHEMA,
    PROJECT as PROJECT,
    SCOPE_CAUSES as SCOPE_CAUSES,
    SOURCE as SOURCE,
    TARGET as TARGET,
    build_source_binding as build_source_binding,
    canonical_epoch_str as canonical_epoch_str,
    canonical_json_sha256 as canonical_json_sha256,
    canonical_ledger_binding as canonical_ledger_binding,
    compute_evidence_digest as compute_evidence_digest,
    custody_disposition_id as custody_disposition_id,
    execute_custody_manifest,
    execute_custody_plan,
    parse_pinned_generation as parse_pinned_generation,
    parse_approval_content as parse_approval_content,
    read_custody_manifest as read_custody_manifest,
    validate_approval_payload as validate_approval_payload,
    write_custody_plan as write_custody_plan,
)
from scripts.redrive_batch_privacy_migration_epoch import BudgetExceededError, Report, parse_time
from utils.batch_pipeline.retention import delete_batch_object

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
UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class ApprovalAuthorityUnavailable(RuntimeError):
    """The authenticated Multica record could not be read authoritatively."""


class ApprovalRecordMismatch(ValueError):
    """The current Multica record no longer matches the pinned approval."""


class FrozenSourceSnapshotUnproven(RuntimeError):
    """A live source document cannot be proven to match its epoch version."""


def multica_json(args: list[str], *, lookup: str) -> Any:
    cli_path = os.getenv('MULTICA_CLI_PATH')
    if not cli_path:
        raise ApprovalAuthorityUnavailable(f'Multica {lookup} failed: MULTICA_CLI_PATH is unavailable')
    command = [cli_path, '--workspace-id', APPROVAL_WORKSPACE_ID, *args]
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ApprovalAuthorityUnavailable(f'Multica {lookup} failed: {type(error).__name__}') from error
    if result.returncode != 0:
        raise ApprovalAuthorityUnavailable(f'Multica {lookup} failed with exit code {result.returncode}')
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ApprovalAuthorityUnavailable(f'Multica {lookup} returned invalid JSON') from error


def authenticated_operator_principal() -> dict[str, str]:
    profile = multica_json(['user', 'profile', 'get', '--output', 'json'], lookup='operator profile lookup')
    if (
        not isinstance(profile, dict)
        or not isinstance(profile.get('id'), str)
        or not profile['id'].strip()
        or not isinstance(profile.get('email'), str)
        or not profile['email'].strip()
    ):
        raise ApprovalAuthorityUnavailable('Multica operator profile lookup returned no user ID and email')
    return {'user_id': profile['id'], 'email': profile['email']}


def resolve_approver_member_id() -> str:
    members = multica_json(
        ['workspace', 'member', 'list', APPROVAL_WORKSPACE_ID, '--output', 'json'],
        lookup='workspace approver membership lookup',
    )
    if not isinstance(members, list):
        raise ApprovalAuthorityUnavailable('Multica workspace approver membership lookup returned invalid data')
    matches = [
        member
        for member in members
        if isinstance(member, dict)
        and member.get('email') == APPROVER_EMAIL
        and member.get('user_id') == APPROVER_USER_ID
    ]
    if len(matches) != 1:
        raise ApprovalAuthorityUnavailable('pinned approver is not uniquely present in workspace configuration')
    return APPROVER_USER_ID


def fetch_approval_comment(comment_id: str) -> dict[str, Any]:
    if not UUID_RE.fullmatch(comment_id):
        raise ApprovalRecordMismatch('approval comment reference must be a UUID')
    comments = multica_json(
        [
            'issue',
            'comment',
            'list',
            APPROVAL_ISSUE_ID,
            '--thread',
            comment_id,
            '--tail',
            '30',
            '--compact',
            '--output',
            'json',
        ],
        lookup=f'issue {APPROVAL_ISSUE_ID} comment {comment_id} lookup',
    )
    if not isinstance(comments, list):
        raise ApprovalAuthorityUnavailable('Multica approval comment lookup returned invalid data')
    matches = [comment for comment in comments if isinstance(comment, dict) and comment.get('id') == comment_id]
    if len(matches) != 1:
        raise ApprovalRecordMismatch('approval comment is missing or ambiguous')
    comment = matches[0]
    if comment.get('parent_id') is not None:
        raise ApprovalRecordMismatch('approval comment must be top-level')
    if comment.get('author_type') != 'member':
        raise ApprovalRecordMismatch('approval author is not a workspace member')
    if type(comment.get('revision')) is not int or comment['revision'] < 1:
        raise ApprovalAuthorityUnavailable('Multica approval comment has no valid revision')
    if not isinstance(comment.get('content'), str):
        raise ApprovalAuthorityUnavailable('Multica approval comment has no content')
    return comment


def load_approval_comment(
    comment_id: str,
    *,
    expected_manifest_sha256: str,
    manifest: dict[str, Any],
    now: datetime,
    running_revision: str,
    operator_principal: dict[str, str],
    approver_member_id: str,
) -> tuple[dict[str, Any], str]:
    comment = fetch_approval_comment(comment_id)
    if comment.get('author_id') != approver_member_id:
        raise ApprovalRecordMismatch('approval author ID does not match the pinned workspace member')
    payload = parse_approval_content(comment['content'])
    approval, approval_digest = validate_approval_payload(
        payload,
        expected_manifest_sha256=expected_manifest_sha256,
        manifest=manifest,
        now=now,
        operator_principal=operator_principal,
        running_revision=running_revision,
    )
    return {
        **approval,
        '_approval_comment_id': comment_id,
        '_approval_revision': comment['revision'],
        '_approver_member_id': approver_member_id,
    }, approval_digest


def verify_running_revision() -> str:
    repo_root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(
            ['git', '-C', str(repo_root), 'rev-parse', '--verify', 'HEAD'],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        status = subprocess.run(
            ['git', '-C', str(repo_root), 'status', '--porcelain', '--untracked-files=normal'],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ApprovalAuthorityUnavailable(f'running revision lookup failed: {type(error).__name__}') from error
    revision = result.stdout.strip()
    if (
        result.returncode != 0
        or status.returncode != 0
        or status.stdout.strip()
        or not re.fullmatch(r'[0-9a-f]{40}', revision)
    ):
        raise ApprovalRecordMismatch('running revision is unavailable or the checkout is dirty')
    return revision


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
    binding: dict = field(default_factory=dict)

    def entry(self, row: Any) -> dict:
        return {
            'id': row.id,
            'version': stamp(row.update_time),
            'cause': self.cause,
            'proof': digest((self.cohort, self.basis, self.versions, self.patch)),
        }


class Reconciler:
    def __init__(
        self,
        target: Any,
        source: Any,
        now: datetime,
        *,
        source_frozen_no_pitr: bool = False,
        now_fn: Callable[[], datetime] | None = None,
        report: Report | None = None,
        delete_object_fn: Callable[[str, str], None] | None = None,
        purge_postgres_fn: Callable[[str, str], int] | None = None,
        retire_audio_fn: Callable[..., None] | None = None,
        approval_readback_fn: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.target, self.source, self.now = target, source, now
        self.source_frozen_no_pitr = source_frozen_no_pitr
        self._now_fn = now_fn or (lambda: self.now)
        self.report = report if report is not None else Report()
        self._delete_object_fn = delete_object_fn or (lambda uid, uri: delete_batch_object(uid, uri, timeout=5))
        self._purge_postgres_fn = purge_postgres_fn or purge_owner
        self._retire_audio_fn = retire_audio_fn or retire_recording_audio_job
        self._approval_readback_fn = approval_readback_fn
        self._approval_blocker: str | None = None

    def current_time(self) -> datetime:
        return self._now_fn()

    def check_write_boundary(self, approval: dict[str, Any] | None) -> str | None:
        """Re-read the pinned approval and execution kill switch at every write boundary."""
        if self._approval_blocker is not None:
            return self._approval_blocker
        if approval is not None:
            now = self.current_time()
            valid_from = parse_time(approval['valid_from'])
            valid_until = parse_time(approval['valid_until'])
            if not (valid_from <= now < valid_until):
                self._approval_blocker = 'approval_expired'
                return self._approval_blocker
            if self._approval_readback_fn is None:
                self._approval_blocker = 'approval_unavailable'
                return self._approval_blocker
            try:
                self._approval_readback_fn(approval)
            except ApprovalExpiredError:
                self._approval_blocker = 'approval_expired'
                return self._approval_blocker
            except ApprovalAuthorityUnavailable:
                self._approval_blocker = 'approval_unavailable'
                return self._approval_blocker
            except Exception:  # noqa: BLE001 - stop all later writes on any approval mismatch
                self._approval_blocker = 'approval_changed'
                return self._approval_blocker
        if not lever_enabled('bpp_late_erasure_execute'):
            return 'execution_gate_closed'
        return None

    def get(self, ref: Any, kind: str, fields: tuple[str, ...] | None = None, transaction: Any = None) -> Any:
        self.report.read(kind)
        kwargs: dict[str, Any] = {'transaction': transaction, 'retry': None, 'timeout': 5}
        if fields is not None:
            kwargs['field_paths'] = fields
        return ref.get(**kwargs)

    def at_epoch(self, path: str, kind: str, fields: tuple[str, ...]) -> Any:
        if self.source_frozen_no_pitr:
            snapshot = self.get(self.source.document(path), kind, fields)
            if snapshot.exists and (snapshot.update_time is None or time_key(snapshot.update_time) > time_key(EPOCH)):
                raise FrozenSourceSnapshotUnproven('live source document has no update time at or before the epoch')
            return snapshot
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
        binding: dict[str, Any] = {
            'source_intent_exists': bool(original.exists),
            'source_commit_time': stamp(original.create_time) if original.exists and original.create_time else None,
        }
        if (
            not original.exists
            or not original.create_time < EPOCH
            or not same_fields(data(original), intent, INTENT_IDENTITY)
        ):
            return Proof('retained', cause, 'scope', 'source_intent_mismatch', binding=binding)
        commit = original.create_time
        versions = (stamp(commit),)
        if intent.get(SCOPE_HISTORY_REQUIRED) is True:
            return Proof('retained', cause, 'history_required', 'explicit_history_required', versions, binding=binding)
        if commit + sweeps.LEGACY_HISTORY_RETENTION <= self.now:
            # The redrive independently revalidates the legacy fallback.
            return Proof('reenter', cause, 'expired_legacy', 'existing_legacy_fallback', versions, binding=binding)
        # Count the upper bound for the shared proof helper: current scope,
        # historical scope, and the historical user for the lane exception.
        self.report.read('scope_upper_bound', 3)
        try:
            owes = sweeps.scope_denies(self.source, uid, reason, cid, commit)
        except sweeps.PermanentSweepError as error:
            return Proof('retained', cause, 'within_7d', str(error), versions, binding=binding)
        if owes:
            return Proof('reenter', cause, 'within_7d', 'commit_scope_denies', versions, binding=binding)
        return Proof('terminal_review', cause, 'within_7d', 'commit_scope_allows', versions, binding=binding)

    def receipt_proof(self, intent: dict, uid: str, namespace: str) -> Proof:
        binding: dict[str, Any] = {
            'namespace': namespace,
            'artifact_id': intent['artifact_id'],
            'target_receipt_exists': False,
            'target_receipt_update_time': None,
            'source_receipt_exists': False,
            'source_receipt_create_time': None,
            'source_receipt_update_time': None,
            'segment_id': None,
            'storage_uri_sha256': None,
            'storage_generation': None,
            'original_record_lane_owner': None,
            'original_record_origin': None,
        }

        def result(action, basis, versions=(), receipt=None, patch=None):
            return Proof(action, LANE_CAUSE, 'receipt_retry', basis, versions, receipt, patch or {}, dict(binding))

        artifact_id = intent['artifact_id']
        path = f'{namespace}_artifacts/{artifact_id}'
        target = self.get(self.target.document(path), 'target_receipt', RECEIPT_FIELDS)
        # Cleanup deletes the object and then its receipt (SCA-8001), as erasure and the account purge do:
        # every path that removes a receipt removes its object first. A target receipt gone after a valid
        # source receipt is therefore proof of cleanup, like a cleaned receipt (``_already_cleaned``).
        deleted = not target.exists
        live = {} if deleted else data(target)
        if not deleted:
            binding.update(
                {
                    'target_receipt_exists': True,
                    'target_receipt_update_time': stamp(target.update_time) if target.update_time else None,
                    'segment_id': live.get('segment_id'),
                    'storage_uri_sha256': (
                        digest(live['uri']) if isinstance(live.get('uri'), str) and live['uri'] else None
                    ),
                    'storage_generation': parse_pinned_generation(live.get('uri')),
                    'original_record_lane_owner': live.get('record_lane_owner'),
                    'original_record_origin': live.get('record_origin'),
                }
            )
        source = self.at_epoch(path, 'source_receipt', RECEIPT_FIELDS)
        if not source.exists:
            if deleted:
                return result('retained', 'target_receipt_missing')
            return result('retained', 'source_receipt_missing', receipt=target)
        receipt = None if deleted else target
        original = data(source)
        binding.update(
            {
                'source_receipt_exists': True,
                'source_receipt_create_time': stamp(source.create_time) if source.create_time else None,
                'source_receipt_update_time': stamp(source.update_time) if source.update_time else None,
            }
        )
        segment, uri = original.get('segment_id'), original.get('uri')
        if binding['segment_id'] is None:
            binding['segment_id'] = segment
        if binding['storage_uri_sha256'] is None and isinstance(uri, str) and uri:
            binding['storage_uri_sha256'] = digest(uri)
            binding['storage_generation'] = parse_pinned_generation(uri)
        pending = original.get('write_pending_until') or original.get('late_erasure_pending_until')
        key = privacy_owner_key(uid)
        if (
            original.get('owner_id') != uid
            or original.get('owner_key') != key
            or not sweeps._document_id(segment)  # pyright: ignore[reportPrivateUsage]
            or not isinstance(uri, str)
            or not uri
            or (not deleted and not same_fields(live, original, RECEIPT_IDENTITY))
            or original.get('shadow')
            or live.get('shadow')
            or not isinstance(pending, datetime)
            or pending.utcoffset() is None
            or not time_key(source.create_time) <= time_key(intent['changed_at']) <= time_key(pending)
        ):
            return result('retained', 'receipt_identity_or_window_unproven', receipt=receipt)
        if live.get('cleanup_hold'):
            return result('retained', 'receipt_cleanup_hold', receipt=receipt)
        versions = (stamp(source.create_time), stamp(source.update_time))
        if not deleted:
            versions = (stamp(target.update_time), *versions)
        cleaned = deleted or sweeps._already_cleaned(live, key)  # pyright: ignore[reportPrivateUsage]
        if live.get('uri') != uri and not cleaned:
            return result('retained', 'receipt_object_conflict', versions, receipt=receipt)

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
            return result('retained', 'receipt_lane_conflict', versions, receipt=receipt)
        if (lane is not None and live.get('record_lane_owner') not in (None, lane)) or (
            original.get('record_origin') is not None
            and live.get('record_origin') not in (None, original['record_origin'])
        ):
            return result('retained', 'receipt_provenance_conflict', versions, receipt=receipt)
        if cleaned:
            if intent.get('needs_postgres'):
                return result('retained', 'residual_owner_purge', versions, receipt=receipt)
            proven = 'receipt_deleted_after_cleanup' if deleted else 'receipt_cleanup_proven'
            return result('terminal_review', proven, versions, receipt=receipt)
        if lane is None:
            return result('retained', 'receipt_lane_unknown', versions, receipt=receipt)
        if lane != 'batch_live_v1':
            if intent.get('needs_postgres'):
                return result('retained', 'residual_owner_purge', versions, receipt=receipt)
            return result('terminal_review', basis, versions, receipt=receipt)
        if live.get('record_origin') is False or original.get('record_origin') is False:
            return result('retained', 'receipt_provenance_conflict', versions, receipt=receipt)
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

    def apply_custody_disposition(
        self,
        row: Any,
        proof: Proof,
        row_spec: dict[str, Any],
        manifest: dict[str, Any],
        manifest_sha256: str,
        approval: dict[str, Any],
        approval_digest: str,
    ) -> str:
        """Apply Option A (terminal_close) or Option C (transfer_custody) behind an immutable ledger + tx fence."""
        action = row_spec['action']
        if action not in DISPOSITION_ERRORS:
            return 'held'
        if proof.action != row_spec['proof_action'] or proof.basis != row_spec['proof_basis']:
            return 'proof_changed'
        if action == 'terminal_close' and proof.action != 'terminal_review':
            return 'proof_unproven'
        boundary = self.check_write_boundary(approval)
        if boundary is not None:
            return boundary
        source_proof_refs = build_source_binding(row, proof)
        if source_proof_refs != row_spec['source_binding']:
            return 'proof_changed'

        intent_id = row_spec['intent_id']
        disposition_id = custody_disposition_id(EPOCH, intent_id)
        target_error = DISPOSITION_ERRORS[action]
        evidence_digest = compute_evidence_digest(row_spec, source_proof_refs)
        ledger_payload = {
            'schema_version': CUSTODY_LEDGER_SCHEMA,
            'disposition_id': disposition_id,
            'epoch': canonical_epoch_str(EPOCH),
            'intent_id': intent_id,
            'row_version': row_spec['expected_update_time'],
            'expected_cause': row_spec['expected_cause'],
            'cohort': row_spec['cohort'],
            'explicit_history_required': row_spec['explicit_history_required'],
            'proof_action': row_spec['proof_action'],
            'proof_basis': row_spec['proof_basis'],
            'action': action,
            'dead_letter_error': target_error,
            'approval_digest': approval_digest,
            'approval_comment_id': approval['_approval_comment_id'],
            'approval_revision': approval['_approval_revision'],
            'operator': approval['operator'],
            'reviewed_revision': approval['reviewed_revision'],
            'manifest_sha256': manifest_sha256,
            'inventory_digest': manifest['inventory_digest'],
            'evidence_digest': evidence_digest,
            'custodian': row_spec['custodian'],
            'retention_policy': row_spec['retention_policy'],
            'obligations': list(row_spec['obligations']),
            'reason': row_spec['reason'],
            'source_proof_refs': source_proof_refs,
            'created_at': self.current_time(),
        }
        expected_binding = canonical_ledger_binding(ledger_payload)
        ledger_ref = self.target.collection(CUSTODY_COLLECTION).document(disposition_id)
        row_writes = 0
        try:
            ledger_ref.create(ledger_payload, retry=None, timeout=5)
            self.report.wrote(1)
            row_writes += 1
        except AlreadyExists:
            pass
        ledger_snap = self.get(ledger_ref, 'ledger_readback', None)
        if not ledger_snap.exists or canonical_ledger_binding(data(ledger_snap)) != expected_binding:
            return 'ledger_conflict'

        boundary = self.check_write_boundary(approval)
        if boundary is not None:
            return boundary

        intent_ref = self.target.collection(COLLECTION).document(intent_id)
        receipt_ref = proof.receipt.reference if proof.receipt is not None else None
        expected_receipt_version = source_proof_refs.get('target_receipt_update_time')
        if receipt_ref is None and source_proof_refs.get('target_receipt_exists'):
            ns, aid = source_proof_refs.get('namespace'), source_proof_refs.get('artifact_id')
            if ns and aid:
                receipt_ref = self.target.document(f'{ns}_artifacts/{aid}')

        @firestore.transactional
        def commit_disposition(transaction):
            current = self.get(intent_ref, 'cas_intent', INTENT_FIELDS + CUSTODY_INTENT_FIELDS, transaction)
            if not current.exists:
                return 'cas_mismatch'
            cur_data = data(current)
            if (
                cur_data.get('dead_letter_error') == target_error
                and cur_data.get('custody_disposition_id') == disposition_id
                and cur_data.get('custody_approval_digest') == approval_digest
                and 'due_at' not in cur_data
                and 'execute_at' not in cur_data
            ):
                tx_ledger = self.get(ledger_ref, 'cas_ledger', None, transaction)
                if not tx_ledger.exists or canonical_ledger_binding(data(tx_ledger)) != expected_binding:
                    return 'ledger_conflict'
                return 'already_applied'
            if (
                stamp(current.update_time) != row_spec['expected_update_time']
                or cur_data.get('dead_letter_error') != row_spec['expected_cause']
                or 'due_at' in cur_data
                or 'execute_at' in cur_data
            ):
                return 'cas_mismatch'
            self.authority(cur_data['uid'], transaction)
            if receipt_ref is not None and expected_receipt_version is not None:
                latest_receipt = self.get(receipt_ref, 'cas_receipt', RECEIPT_FIELDS, transaction)
                if not latest_receipt.exists or stamp(latest_receipt.update_time) != expected_receipt_version:
                    return 'cas_mismatch'
            tx_ledger = self.get(ledger_ref, 'cas_ledger', None, transaction)
            if not tx_ledger.exists or canonical_ledger_binding(data(tx_ledger)) != expected_binding:
                return 'ledger_conflict'
            transaction.update(
                current.reference,
                {
                    'dead_letter_error': target_error,
                    'custody_disposition_id': disposition_id,
                    'custody_approval_digest': approval_digest,
                    'custody_disposition_at': self.current_time(),
                    'due_at': firestore.DELETE_FIELD,
                    'execute_at': firestore.DELETE_FIELD,
                },
            )
            return target_error

        try:
            outcome = commit_disposition(self.target.transaction(max_attempts=1))
            if outcome == target_error:
                if row_writes + 1 > CUSTODY_ACTION_BUDGETS[action]['max_writes']:
                    raise BudgetExceededError(f'per-row write cap exceeded for {action}')
                self.report.wrote(1)
            return outcome
        except (NotFound, FailedPrecondition):
            return 'cas_mismatch'
        except (legal_holds.LegalHoldActive, legal_holds.DestructiveOperationInProgress):
            return 'authority_changed'

    def apply_authorized_reenter(
        self,
        row: Any,
        proof: Proof,
        row_spec: dict[str, Any],
        manifest: dict[str, Any],
        manifest_sha256: str,
        approval: dict[str, Any],
        approval_digest: str,
    ) -> str:
        """Execute Option B (authorized_reenter) under row-scoped authority while preserving original provenance."""
        boundary = self.check_write_boundary(approval)
        if boundary is not None:
            return boundary
        authority = row_spec.get('reenter_authority')
        if not isinstance(authority, dict):
            return 'binding_unproven'
        policy_override = authority.get('policy_override')
        if not isinstance(policy_override, dict) or authority.get('preserve_original_provenance') is not True:
            return 'binding_unproven'
        expected_override_type = (
            'explicit_history_required' if row_spec['explicit_history_required'] else 'recording_lane_unproven'
        )
        if policy_override.get('override_type') != expected_override_type:
            return 'binding_unproven'

        intent = data(row)
        uid = intent.get('uid')
        index = intent.get('namespace_index', 0)
        artifact_id = intent.get('artifact_id')
        if (
            not isinstance(uid, str)
            or not uid
            or not isinstance(index, int)
            or not 0 <= index < len(NAMESPACES)
            or not isinstance(artifact_id, str)
            or not artifact_id
        ):
            return 'binding_unproven'
        namespace = NAMESPACES[index]
        if (
            authority.get('owner_key') != privacy_owner_key(uid)
            or authority.get('namespace') != namespace
            or authority.get('artifact_id') != artifact_id
        ):
            return 'binding_unproven'
        if 'owner_id_sha256' in authority and authority['owner_id_sha256'] != digest(uid):
            return 'binding_unproven'

        source_proof_refs = build_source_binding(row, proof)
        if source_proof_refs != row_spec['source_binding']:
            return 'proof_changed'

        receipt_path = f'{namespace}_artifacts/{artifact_id}'
        receipt_ref = self.target.document(receipt_path)
        live_receipt_snap = (
            proof.receipt if proof.receipt is not None else self.get(receipt_ref, 'option_b_receipt', RECEIPT_FIELDS)
        )
        if not live_receipt_snap.exists:
            return 'binding_unproven'
        live_receipt = data(live_receipt_snap)
        source_receipt_snap = self.at_epoch(receipt_path, 'option_b_source_receipt', RECEIPT_FIELDS)
        if not source_receipt_snap.exists:
            return 'binding_unproven'
        source_receipt = data(source_receipt_snap)
        if (
            live_receipt.get('owner_id') != uid
            or live_receipt.get('owner_key') != privacy_owner_key(uid)
            or live_receipt.get('segment_id') != authority.get('segment_id')
            or not same_fields(live_receipt, source_receipt, RECEIPT_IDENTITY)
            or live_receipt.get('shadow')
            or source_receipt.get('shadow')
            or live_receipt.get('cleanup_hold')
        ):
            return 'binding_unproven'
        expected_receipt_version = source_proof_refs.get('target_receipt_update_time')
        if expected_receipt_version is None or stamp(live_receipt_snap.update_time) != expected_receipt_version:
            return 'cas_mismatch'

        live_uri = live_receipt.get('uri')
        live_generation = parse_pinned_generation(live_uri)
        if not isinstance(live_uri, str) or live_generation is None:
            return 'binding_unproven'
        approved_generations = authority.get('approved_generations') or []
        matched_approved = [
            entry
            for entry in approved_generations
            if isinstance(entry, dict) and entry.get('uri') == live_uri and entry.get('generation') == live_generation
        ]
        if not matched_approved:
            return 'binding_unproven'

        obligations = list(authority.get('follow_on_obligations') or [])
        intent_id = row_spec['intent_id']
        intent_ref = self.target.collection(COLLECTION).document(intent_id)

        # Pre-execution fence: verify live intent CAS, legal hold, destructive gate, and receipt CAS before side effects.
        @firestore.transactional
        def verify_pre_exec(transaction):
            current = self.get(intent_ref, 'cas_intent', INTENT_FIELDS + CUSTODY_INTENT_FIELDS, transaction)
            if (
                not current.exists
                or stamp(current.update_time) != row_spec['expected_update_time']
                or data(current).get('dead_letter_error') != row_spec['expected_cause']
                or 'due_at' in data(current)
                or 'execute_at' in data(current)
            ):
                return 'cas_mismatch'
            self.authority(uid, transaction)
            latest_receipt = self.get(receipt_ref, 'cas_receipt', RECEIPT_FIELDS, transaction)
            if not latest_receipt.exists or stamp(latest_receipt.update_time) != expected_receipt_version:
                return 'cas_mismatch'
            return 'ready'

        try:
            fence_status = verify_pre_exec(self.target.transaction(max_attempts=1))
        except (NotFound, FailedPrecondition):
            return 'cas_mismatch'
        except (legal_holds.LegalHoldActive, legal_holds.DestructiveOperationInProgress):
            return 'authority_changed'
        if fence_status != 'ready':
            return fence_status

        executed_obligations: list[str] = []
        if 'delete_storage_object' in obligations:
            boundary = self.check_write_boundary(approval)
            if boundary is not None:
                return boundary
            with legal_holds.bounded_destructive_unit(
                uid, kind='batch_privacy_custody', firestore_client=self.target
            ) as unit_authority:
                boundary = self.check_write_boundary(approval)
                if boundary is not None:
                    return boundary
                unit_authority.remote(lambda: self._delete_object_fn(uid, live_uri), target='storage')
            self.report.wrote_execution('delete_storage_object', 1)
            executed_obligations.append('delete_storage_object')
        if 'purge_postgres' in obligations:
            boundary = self.check_write_boundary(approval)
            if boundary is not None:
                return boundary
            with legal_holds.bounded_destructive_unit(
                uid, kind='batch_privacy_custody', firestore_client=self.target
            ) as unit_authority:
                boundary = self.check_write_boundary(approval)
                if boundary is not None:
                    return boundary
                unit_authority.remote(lambda: self._purge_postgres_fn(namespace, uid), target='postgres')
            self.report.wrote_execution('purge_postgres', 1)
            executed_obligations.append('purge_postgres')

        planned_final_obligations = [ob for ob in obligations if ob in {'retire_audio_job', 'delete_receipt'}]
        recorded_obligations = [*executed_obligations, *planned_final_obligations]

        boundary = self.check_write_boundary(approval)
        if boundary is not None:
            return boundary

        disposition_id = custody_disposition_id(EPOCH, intent_id)
        evidence_digest = compute_evidence_digest(row_spec, source_proof_refs)
        ledger_payload = {
            'schema_version': CUSTODY_LEDGER_SCHEMA,
            'disposition_id': disposition_id,
            'epoch': canonical_epoch_str(EPOCH),
            'intent_id': intent_id,
            'row_version': row_spec['expected_update_time'],
            'expected_cause': row_spec['expected_cause'],
            'cohort': row_spec['cohort'],
            'explicit_history_required': row_spec['explicit_history_required'],
            'proof_action': row_spec['proof_action'],
            'proof_basis': row_spec['proof_basis'],
            'action': 'authorized_reenter',
            'status': 'completed',
            'preserve_original_provenance': True,
            'original_provenance': {
                'record_lane_owner': live_receipt.get('record_lane_owner'),
                'record_origin': live_receipt.get('record_origin'),
            },
            'policy_override': policy_override,
            'approved_generations': [
                {'uri_sha256': digest(entry['uri']), 'generation': entry['generation']}
                for entry in approved_generations
            ],
            'executed_obligations': recorded_obligations,
            'approval_digest': approval_digest,
            'approval_comment_id': approval['_approval_comment_id'],
            'approval_revision': approval['_approval_revision'],
            'operator': approval['operator'],
            'reviewed_revision': approval['reviewed_revision'],
            'manifest_sha256': manifest_sha256,
            'inventory_digest': manifest['inventory_digest'],
            'evidence_digest': evidence_digest,
            'custodian': row_spec['custodian'],
            'retention_policy': row_spec['retention_policy'],
            'obligations': list(row_spec['obligations']),
            'reason': row_spec['reason'],
            'source_proof_refs': source_proof_refs,
            'created_at': self.current_time(),
        }
        expected_binding = canonical_ledger_binding(ledger_payload)
        ledger_ref = self.target.collection(CUSTODY_COLLECTION).document(disposition_id)
        row_writes = 0
        try:
            ledger_ref.create(ledger_payload, retry=None, timeout=5)
            self.report.wrote(1)
            row_writes += 1
        except AlreadyExists:
            pass
        ledger_snap = self.get(ledger_ref, 'ledger_readback', None)
        if not ledger_snap.exists or canonical_ledger_binding(data(ledger_snap)) != expected_binding:
            return 'ledger_conflict'

        boundary = self.check_write_boundary(approval)
        if boundary is not None:
            return boundary

        @firestore.transactional
        def resolve_reenter(transaction, unit_authority):
            current = self.get(intent_ref, 'cas_intent', INTENT_FIELDS + CUSTODY_INTENT_FIELDS, transaction)
            if not current.exists:
                return 'cas_mismatch'
            cur_data = data(current)
            if (
                stamp(current.update_time) != row_spec['expected_update_time']
                or cur_data.get('dead_letter_error') != row_spec['expected_cause']
                or 'due_at' in cur_data
                or 'execute_at' in cur_data
            ):
                return 'cas_mismatch'
            unit_authority.fence(transaction)
            latest_receipt = self.get(receipt_ref, 'cas_receipt', RECEIPT_FIELDS, transaction)
            if not latest_receipt.exists or stamp(latest_receipt.update_time) != expected_receipt_version:
                return 'cas_mismatch'
            tx_ledger = self.get(ledger_ref, 'cas_ledger', None, transaction)
            if not tx_ledger.exists or canonical_ledger_binding(data(tx_ledger)) != expected_binding:
                return 'ledger_conflict'
            if 'retire_audio_job' in obligations and live_receipt.get('kind') == 'audio':
                self._retire_audio_fn(
                    self.target,
                    namespace,
                    transaction,
                    latest_receipt,
                    live_receipt['segment_id'],
                    live_uri,
                    self.current_time(),
                )
            if 'delete_receipt' in obligations:
                transaction.delete(latest_receipt.reference)
            transaction.delete(current.reference)
            return 'authorized_reenter_completed'

        try:
            with legal_holds.bounded_destructive_unit(
                uid, kind='batch_privacy_custody', firestore_client=self.target
            ) as unit_authority:
                boundary = self.check_write_boundary(approval)
                if boundary is not None:
                    return boundary
                outcome = resolve_reenter(self.target.transaction(max_attempts=1), unit_authority)
            if outcome == 'authorized_reenter_completed':
                if row_writes + 1 > CUSTODY_ACTION_BUDGETS['authorized_reenter']['max_writes']:
                    raise BudgetExceededError('per-row write cap exceeded for authorized_reenter')
                self.report.wrote(1)
                if 'retire_audio_job' in obligations and live_receipt.get('kind') == 'audio':
                    self.report.wrote_execution('retire_audio_job', 1)
                if 'delete_receipt' in obligations:
                    self.report.wrote_execution('delete_receipt', 1)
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


def discover_pre_epoch(reconciler: Reconciler) -> list[Any]:
    stream = (
        reconciler.target.collection(COLLECTION)
        .where(filter=FieldFilter('changed_at', '<', EPOCH))
        .select(INTENT_FIELDS + CUSTODY_INTENT_FIELDS)
        .limit(MAX_ROWS + 1)
        .stream(retry=None, timeout=20)
    )
    rows = []
    for row in stream:
        if len(rows) < MAX_ROWS:
            reconciler.report.read('target_intent')
        else:
            reconciler.report.read('discovery_cap_sentinel')
        rows.append(row)
    if not rows:
        reconciler.report.read('discovery_empty_sentinel')
    if len(rows) > MAX_ROWS:
        raise ValueError('discovery cap exceeded')
    return rows


def run_custody_plan(
    reconciler: Reconciler,
    *,
    max_reads: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read-only discovery generating the private 0600 custody plan (0 writes enforced)."""
    return execute_custody_plan(reconciler, discover_fn=discover_pre_epoch, max_reads=max_reads)


def run_custody(
    reconciler: Reconciler,
    manifest: dict[str, Any],
    manifest_sha256: str,
    approval: dict[str, Any] | None,
    approval_digest: str | None,
    *,
    apply: bool,
    max_reads: int | None = None,
    max_writes: int | None = None,
) -> dict[str, Any]:
    """Validate cohort reconciliation + budget caps before fan-out, then dry-run or apply custody manifest."""
    return execute_custody_manifest(
        reconciler,
        manifest,
        manifest_sha256,
        approval,
        approval_digest,
        apply=apply,
        discover_fn=discover_pre_epoch,
        budget_error_cls=BudgetExceededError,
        max_reads=max_reads,
        max_writes=max_writes,
    )


def run(reconciler: Reconciler, manifest: list[dict] | None, apply: bool) -> tuple[dict, list[dict]]:
    if manifest is None:
        rows = discover_pre_epoch(reconciler)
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
        'document_reads_by_kind': reconciler.report.snapshot_reads(),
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
    parser.add_argument(
        '--source-frozen-no-pitr',
        action='store_true',
        help='for a frozen source with no PITR, use live epoch point reads and require existing versions at or before the epoch',
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--dry-run', action='store_true', help='explicitly select the default read-only mode')
    modes.add_argument('--apply', action='store_true')
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--write-plan', type=Path)
    parser.add_argument('--write-custody-plan', type=Path)
    parser.add_argument('--custody-manifest', type=Path)
    parser.add_argument(
        '--approval-comment',
        help=f'top-level Multica comment ID containing a {APPROVAL_SCHEMA} JSON approval',
    )
    parser.add_argument('--approval', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--max-reads', type=int)
    parser.add_argument('--max-writes', type=int)
    args = parser.parse_args(argv)
    if args.manifest is not None and args.custody_manifest is not None:
        parser.error('--manifest and --custody-manifest are mutually exclusive')
    if args.approval is not None:
        parser.error('local approval files are not trusted; use --approval-comment')
    if args.write_plan is not None and args.write_custody_plan is not None:
        parser.error('--write-plan and --write-custody-plan are mutually exclusive')
    if args.write_custody_plan is not None and (
        args.apply
        or args.manifest is not None
        or args.custody_manifest is not None
        or args.approval_comment is not None
    ):
        parser.error(
            '--write-custody-plan is read-only discovery and cannot combine with --apply, --manifest, --custody-manifest, or --approval-comment'
        )
    if args.approval_comment is not None and args.custody_manifest is None:
        parser.error('--approval-comment requires --custody-manifest')
    if args.apply and (
        (args.manifest is None and args.custody_manifest is None)
        or args.write_plan is not None
        or args.write_custody_plan is not None
    ):
        parser.error('--apply requires --manifest or --custody-manifest and forbids --write-plan')
    if args.apply and args.custody_manifest is not None:
        if args.approval_comment is None:
            parser.error('--custody-manifest --apply requires --approval-comment')
    if args.approval_comment is not None and not UUID_RE.fullmatch(args.approval_comment):
        parser.error('--approval-comment must be a Multica comment UUID')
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
        now = datetime.now(timezone.utc)
        if args.custody_manifest is not None:
            custody_manifest, manifest_sha = read_custody_manifest(args.custody_manifest)
            approval, approval_sha = None, None
            approval_readback_fn = None
            if args.approval_comment is not None:
                running_revision = verify_running_revision()
                operator_principal = authenticated_operator_principal()
                approver_member_id = resolve_approver_member_id()
                approval, approval_sha = load_approval_comment(
                    args.approval_comment,
                    expected_manifest_sha256=manifest_sha,
                    manifest=custody_manifest,
                    now=now,
                    running_revision=running_revision,
                    operator_principal=operator_principal,
                    approver_member_id=approver_member_id,
                )

                pinned_revision = approval['_approval_revision']

                def approval_readback(candidate: dict[str, Any]) -> None:
                    current_operator = authenticated_operator_principal()
                    if current_operator != operator_principal:
                        raise ApprovalRecordMismatch('authenticated operator changed')
                    current, current_digest = load_approval_comment(
                        args.approval_comment,
                        expected_manifest_sha256=manifest_sha,
                        manifest=custody_manifest,
                        now=datetime.now(timezone.utc),
                        running_revision=running_revision,
                        operator_principal=current_operator,
                        approver_member_id=approver_member_id,
                    )
                    if (
                        current['_approval_revision'] != pinned_revision
                        or current_digest != approval_sha
                        or current.get('_approval_comment_id') != candidate.get('_approval_comment_id')
                    ):
                        raise ApprovalRecordMismatch('approval comment revision or content changed')

                approval_readback_fn = approval_readback
            target, source = (
                rpc_deadline.bind_firestore_client(firestore.Client(project=PROJECT, database=database))
                for database in (TARGET, SOURCE)
            )
            reconciler = Reconciler(
                target,
                source,
                now,
                source_frozen_no_pitr=args.source_frozen_no_pitr,
                now_fn=lambda: datetime.now(timezone.utc),
                approval_readback_fn=approval_readback_fn,
            )
            summary = run_custody(
                reconciler,
                custody_manifest,
                manifest_sha,
                approval,
                approval_sha,
                apply=args.apply,
                max_reads=args.max_reads,
                max_writes=args.max_writes,
            )
        elif args.write_custody_plan is not None:
            target, source = (
                rpc_deadline.bind_firestore_client(firestore.Client(project=PROJECT, database=database))
                for database in (TARGET, SOURCE)
            )
            reconciler = Reconciler(
                target,
                source,
                now,
                source_frozen_no_pitr=args.source_frozen_no_pitr,
                now_fn=lambda: datetime.now(timezone.utc),
            )
            summary, custody_plan = run_custody_plan(reconciler, max_reads=args.max_reads)
            write_custody_plan(args.write_custody_plan, custody_plan)
        else:
            manifest = read_plan(args.manifest) if args.manifest else None
            target, source = (
                rpc_deadline.bind_firestore_client(firestore.Client(project=PROJECT, database=database))
                for database in (TARGET, SOURCE)
            )
            reconciler = Reconciler(
                target,
                source,
                now,
                source_frozen_no_pitr=args.source_frozen_no_pitr,
                now_fn=lambda: datetime.now(timezone.utc),
            )
            summary, ready = run(reconciler, manifest, args.apply)
            if args.write_plan and ready:
                write_plan(args.write_plan, ready)
    except Exception as error:  # noqa: BLE001 - sanitize errors before leaving the operator boundary
        failure = {
            **HEADER,
            'status': 'failed',
            'error_type': type(error).__name__,
            'rows_scanned': reconciler.report.reads['target_intent'] if reconciler else 0,
            'document_reads_by_kind': reconciler.report.snapshot_reads() if reconciler else {},
            'committed_document_updates': reconciler.report.writes if reconciler else 0,
            'execution_writes': reconciler.report.execution_writes if reconciler else 0,
        }
        if isinstance(error, (ApprovalAuthorityUnavailable, ApprovalRecordMismatch, ApprovalExpiredError)):
            failure['approval_error'] = str(error)
        print(json.dumps(failure))
        return 1
    print(json.dumps(summary, sort_keys=True))
    failures = {
        'cas_mismatch',
        'proof_changed',
        'authority_changed',
        'ledger_conflict',
        'approval_expired',
        'approval_changed',
        'approval_unavailable',
        'execution_gate_closed',
        'budget_exceeded',
        'binding_unproven',
    }
    return int(bool(failures & summary['outcomes'].keys()))


if __name__ == '__main__':
    sys.exit(main())
