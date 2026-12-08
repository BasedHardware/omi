"""Shared custody-manifest, approval, budget, and disposition-ledger contracts for SCA-6348.

Used by both ``reconcile_batch_privacy_migration_epoch.py`` (custody plan generation and
approval-bound disposition apply) and ``redrive_batch_privacy_migration_epoch.py`` (A4
verification of durable custody dispositions and orphan/conflicting ledger detection).
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

from google.api_core.datetime_helpers import DatetimeWithNanoseconds

from database import batch_privacy_late_sweeps as sweeps
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import NAMESPACES
from database.batch_privacy_late_intents import SCOPE_HISTORY_REQUIRED

EPOCH = datetime(2026, 12, 5, 23, 37, tzinfo=timezone.utc)
PROJECT, TARGET, SOURCE = 'based-hardware', 'omi-uc1', '(default)'
MAX_ROWS = 1000
LANE_CAUSE = 'recording_lane_unproven'
SCOPE_CAUSES = {'scope_history_ambiguous', 'scope_history_unavailable'}

CUSTODY_COLLECTION = 'batch_pipeline_privacy_custody_transfers'
CUSTODY_LEDGER_SCHEMA = 'batch_privacy_custody_ledger.v2'
CUSTODY_MANIFEST_SCHEMA = 'batch_privacy_custody_manifest.v2'
DISPOSITION_ERRORS = {
    'transfer_custody': 'custody_transferred',
    'terminal_close': 'terminal_closed',
}
DISPOSITION_ACTION_BY_ERROR = {
    'custody_transferred': 'transfer_custody',
    'terminal_closed': 'terminal_close',
}
DISPOSITION_DEAD_LETTERS = frozenset(DISPOSITION_ACTION_BY_ERROR)
CUSTODY_ACTIONS = frozenset({'hold', 'transfer_custody', 'terminal_close', 'authorized_reenter'})
MUTATING_CUSTODY_ACTIONS = frozenset({'transfer_custody', 'terminal_close', 'authorized_reenter'})
OPTION_B_SCHEMA = 'batch_privacy_authorized_reenter.v1'
OPTION_B_OBLIGATIONS = frozenset({'delete_storage_object', 'delete_receipt', 'purge_postgres', 'retire_audio_job'})
CUSTODY_INTENT_FIELDS = ('custody_disposition_id', 'custody_approval_digest', 'custody_disposition_at')
APPROVAL_SCHEMA = 'batch_privacy_custody_approval.v1'
APPROVAL_WORKSPACE_ID = 'f895fd35-edb9-44e2-8e5a-7f78bd93f47e'
APPROVAL_ISSUE_ID = '01a238b7-2668-7325-bf56-4cff539a8450'
APPROVER_EMAIL = 'david@scalingforever.com'
APPROVER_USER_ID = '64f5cbcf-2434-45c0-a41b-242942f8ff62'
CUSTODY_HEADER = {
    'schema_version': CUSTODY_MANIFEST_SCHEMA,
    'epoch': EPOCH.isoformat(),
    'project': PROJECT,
    'source_project': PROJECT,
    'source_database': SOURCE,
    'target_project': PROJECT,
    'target_database': TARGET,
}
# Per-row read/write caps enforced before fan-out and during apply.
# Disposition actions make <= 2 Firestore writes per row (1 ledger create + 1 live-intent update).
# Option B execution writes (storage delete, receipt delete, postgres purge, audio retire) are tracked separately.
CUSTODY_ACTION_BUDGETS: dict[str, dict[str, int]] = {
    'hold': {'max_reads': 12, 'max_writes': 0, 'max_execution_writes': 0},
    'transfer_custody': {'max_reads': 18, 'max_writes': 2, 'max_execution_writes': 0},
    'terminal_close': {'max_reads': 18, 'max_writes': 2, 'max_execution_writes': 0},
    'authorized_reenter': {'max_reads': 24, 'max_writes': 2, 'max_execution_writes': 4},
}
HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
REVISION_RE = re.compile(r'^[0-9a-f]{40}$')
UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class ApprovalExpiredError(ValueError):
    """The authoritative approval window is not active at the current UTC time."""


def parse_utc_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError('timestamp must use UTC')
    return parsed


def canonical_epoch_str(epoch: datetime | str) -> str:
    parsed = parse_utc_time(epoch) if isinstance(epoch, str) else epoch
    if parsed.utcoffset() is None:
        raise ValueError('epoch needs a UTC offset')
    return parsed.astimezone(timezone.utc).isoformat()


def canonical_json_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def custody_disposition_id(epoch: datetime | str, intent_id: str) -> str:
    return hashlib.sha256(f'{canonical_epoch_str(epoch)}:{intent_id}'.encode('utf-8')).hexdigest()


def canonical_ledger_binding(payload: dict[str, Any]) -> dict[str, Any]:
    """Return all immutable binding fields of a disposition ledger record (excluding created_at)."""
    return {key: value for key, value in payload.items() if key != 'created_at'}


def parse_pinned_generation(uri: str | None) -> int | None:
    if not isinstance(uri, str) or '#' not in uri:
        return None
    _, _, tail = uri.rpartition('#')
    if not tail.isdigit():
        return None
    generation = int(tail)
    return generation if generation > 0 else None


def verify_ledger_record(
    ledger_data: dict[str, Any] | None,
    *,
    intent_id: str,
    epoch: datetime | str,
    expected_error: str,
    expected_disposition_id: Any,
    expected_approval_digest: Any,
) -> tuple[bool, str]:
    if not isinstance(ledger_data, dict):
        return False, 'ledger_malformed'
    if expected_error not in DISPOSITION_ACTION_BY_ERROR:
        return False, 'unexpected_disposition_error'
    canonical_id = custody_disposition_id(epoch, intent_id)
    if expected_disposition_id != canonical_id:
        return False, 'disposition_id_mismatch'
    if not isinstance(expected_approval_digest, str) or not HEX64_RE.fullmatch(expected_approval_digest):
        return False, 'approval_digest_invalid'
    if ledger_data.get('schema_version') != CUSTODY_LEDGER_SCHEMA:
        return False, 'ledger_schema_mismatch'
    if ledger_data.get('disposition_id') != canonical_id:
        return False, 'ledger_disposition_id_mismatch'
    if ledger_data.get('intent_id') != intent_id:
        return False, 'ledger_intent_id_mismatch'
    if ledger_data.get('epoch') != canonical_epoch_str(epoch):
        return False, 'ledger_epoch_mismatch'
    expected_action = DISPOSITION_ACTION_BY_ERROR[expected_error]
    if ledger_data.get('action') != expected_action:
        return False, 'ledger_action_mismatch'
    if ledger_data.get('dead_letter_error') != expected_error:
        return False, 'ledger_error_mismatch'
    if ledger_data.get('approval_digest') != expected_approval_digest:
        return False, 'ledger_approval_digest_mismatch'
    for digest_field in ('manifest_sha256', 'evidence_digest'):
        val = ledger_data.get(digest_field)
        if not isinstance(val, str) or not HEX64_RE.fullmatch(val):
            return False, f'ledger_{digest_field}_invalid'
    for text_field in ('row_version', 'proof_action', 'proof_basis', 'custodian', 'approval_comment_id'):
        val = ledger_data.get(text_field)
        if not isinstance(val, str) or not val.strip():
            return False, f'ledger_{text_field}_missing'
    if not UUID_RE.fullmatch(ledger_data['approval_comment_id']):
        return False, 'ledger_approval_comment_id_invalid'
    if type(ledger_data.get('approval_revision')) is not int or ledger_data['approval_revision'] < 1:
        return False, 'ledger_approval_revision_invalid'
    if not isinstance(ledger_data.get('operator'), dict) or set(ledger_data['operator']) != {'user_id', 'email'}:
        return False, 'ledger_operator_invalid'
    if any(not isinstance(value, str) or not value.strip() for value in ledger_data['operator'].values()):
        return False, 'ledger_operator_invalid'
    if not isinstance(ledger_data.get('reviewed_revision'), str) or not REVISION_RE.fullmatch(
        ledger_data['reviewed_revision']
    ):
        return False, 'ledger_reviewed_revision_invalid'
    if expected_action == 'terminal_close' and ledger_data['proof_action'] != 'terminal_review':
        return False, 'ledger_terminal_proof_not_positive'
    retention = ledger_data.get('retention_policy')
    if (
        not isinstance(retention, dict)
        or not retention
        or not isinstance(retention.get('policy'), str)
        or not retention['policy'].strip()
    ):
        return False, 'ledger_retention_policy_invalid'
    obligations = ledger_data.get('obligations')
    if not isinstance(obligations, list) or not all(isinstance(item, str) and item.strip() for item in obligations):
        return False, 'ledger_obligations_invalid'
    proof_refs = ledger_data.get('source_proof_refs')
    if not isinstance(proof_refs, dict) or not proof_refs:
        return False, 'ledger_source_proof_refs_missing'
    return True, 'ok'


def verify_authorized_reenter_ledger(
    ledger_data: dict[str, Any] | None,
    *,
    doc_id: str,
    epoch: datetime | str,
) -> tuple[bool, str]:
    if not isinstance(ledger_data, dict):
        return False, 'ledger_malformed'
    intent_id = ledger_data.get('intent_id')
    if not isinstance(intent_id, str) or not intent_id.strip():
        return False, 'ledger_intent_id_missing'
    canonical_id = custody_disposition_id(epoch, intent_id)
    if doc_id != canonical_id or ledger_data.get('disposition_id') != canonical_id:
        return False, 'ledger_disposition_id_mismatch'
    if ledger_data.get('schema_version') != CUSTODY_LEDGER_SCHEMA:
        return False, 'ledger_schema_mismatch'
    if ledger_data.get('epoch') != canonical_epoch_str(epoch):
        return False, 'ledger_epoch_mismatch'
    if ledger_data.get('action') != 'authorized_reenter' or ledger_data.get('status') != 'completed':
        return False, 'ledger_status_invalid'
    if ledger_data.get('preserve_original_provenance') is not True:
        return False, 'ledger_provenance_flag_invalid'
    for digest_field in ('approval_digest', 'manifest_sha256', 'evidence_digest'):
        val = ledger_data.get(digest_field)
        if not isinstance(val, str) or not HEX64_RE.fullmatch(val):
            return False, f'ledger_{digest_field}_invalid'
    comment_id = ledger_data.get('approval_comment_id')
    if not isinstance(comment_id, str) or not UUID_RE.fullmatch(comment_id):
        return False, 'ledger_approval_comment_id_invalid'
    if type(ledger_data.get('approval_revision')) is not int or ledger_data['approval_revision'] < 1:
        return False, 'ledger_approval_revision_invalid'
    operator = ledger_data.get('operator')
    if (
        not isinstance(operator, dict)
        or set(operator) != {'user_id', 'email'}
        or any(not isinstance(value, str) or not value.strip() for value in operator.values())
    ):
        return False, 'ledger_operator_invalid'
    if not isinstance(ledger_data.get('reviewed_revision'), str) or not REVISION_RE.fullmatch(
        ledger_data['reviewed_revision']
    ):
        return False, 'ledger_reviewed_revision_invalid'
    if not isinstance(ledger_data.get('policy_override'), dict) or not ledger_data['policy_override']:
        return False, 'ledger_policy_override_invalid'
    if not isinstance(ledger_data.get('approved_generations'), list) or not ledger_data['approved_generations']:
        return False, 'ledger_approved_generations_invalid'
    if not isinstance(ledger_data.get('executed_obligations'), list):
        return False, 'ledger_executed_obligations_invalid'
    if ledger_data.get('proof_action') not in {'retained', 'terminal_review'}:
        return False, 'ledger_proof_action_invalid'
    if not isinstance(ledger_data.get('proof_basis'), str) or not ledger_data['proof_basis'].strip():
        return False, 'ledger_proof_basis_invalid'
    if not isinstance(ledger_data.get('source_proof_refs'), dict) or not ledger_data['source_proof_refs']:
        return False, 'ledger_source_proof_refs_missing'
    return True, 'ok'


def compute_evidence_digest(row_spec: dict[str, Any], source_proof_refs: dict[str, Any]) -> str:
    return canonical_json_sha256(
        {
            'intent_id': row_spec['intent_id'],
            'row_version': row_spec['expected_update_time'],
            'expected_cause': row_spec['expected_cause'],
            'cohort': row_spec['cohort'],
            'explicit_history_required': row_spec['explicit_history_required'],
            'proof_action': row_spec['proof_action'],
            'proof_basis': row_spec['proof_basis'],
            'source_proof_refs': source_proof_refs,
        }
    )


def compute_inventory_digest(rows: list[dict[str, Any]]) -> str:
    ordered = sorted(rows, key=lambda item: item['intent_id'])
    return canonical_json_sha256(
        {
            **CUSTODY_HEADER,
            'rows': [
                {
                    'intent_id': item['intent_id'],
                    'expected_cause': item['expected_cause'],
                    'cohort': item['cohort'],
                    'explicit_history_required': item['explicit_history_required'],
                    'proof_action': item['proof_action'],
                    'proof_basis': item['proof_basis'],
                }
                for item in ordered
            ],
        }
    )


def compute_inventory_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        'total': len(rows),
        'by_cohort': dict(sorted(Counter(item['cohort'] for item in rows).items())),
        'by_cause': dict(sorted(Counter(item['expected_cause'] for item in rows).items())),
    }


def build_custody_plan(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(rows, key=lambda item: item['intent_id'])
    return {
        **CUSTODY_HEADER,
        'inventory_digest': compute_inventory_digest(ordered),
        'inventory_counts': compute_inventory_counts(ordered),
        'rows': ordered,
    }


def write_custody_plan(path: Path, plan: dict[str, Any]) -> str:
    # Exclusive creation, mode 0600 before the first byte of private IDs.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
        json.dump(plan, file, sort_keys=True, separators=(',', ':'))
    return canonical_json_sha256(plan)


def _validate_option_b_authority(row: dict[str, Any]) -> None:
    authority = row.get('reenter_authority')
    if not isinstance(authority, dict):
        raise ValueError('authorized_reenter requires reenter_authority')
    if authority.get('schema_version') != OPTION_B_SCHEMA:
        raise ValueError('invalid reenter_authority schema_version')
    if authority.get('intent_id') != row['intent_id']:
        raise ValueError('reenter_authority intent_id mismatch')
    if authority.get('preserve_original_provenance') is not True:
        raise ValueError('reenter_authority must preserve original provenance')
    override = authority.get('policy_override')
    if (
        not isinstance(override, dict)
        or not isinstance(override.get('reason'), str)
        or not override['reason'].strip()
        or override.get('override_type') not in {'recording_lane_unproven', 'explicit_history_required'}
    ):
        raise ValueError('invalid reenter_authority policy_override')
    doc_id = sweeps._document_id  # pyright: ignore[reportPrivateUsage]
    if (
        not isinstance(authority.get('owner_key'), str)
        or not authority['owner_key'].strip()
        or not doc_id(authority.get('segment_id'))
        or authority.get('namespace') not in NAMESPACES
        or not doc_id(authority.get('artifact_id'))
    ):
        raise ValueError('invalid reenter_authority receipt binding')
    generations = authority.get('approved_generations')
    if not isinstance(generations, list) or not generations:
        raise ValueError('reenter_authority requires approved_generations')
    for entry in generations:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get('uri'), str)
            or type(entry.get('generation')) is not int
            or entry['generation'] <= 0
            or parse_pinned_generation(entry['uri']) != entry['generation']
        ):
            raise ValueError('invalid reenter_authority approved_generations entry')
    obligations = authority.get('follow_on_obligations')
    if (
        not isinstance(obligations, list)
        or not obligations
        or len(set(obligations)) != len(obligations)
        or any(item not in OPTION_B_OBLIGATIONS for item in obligations)
        or obligations != row['obligations']
    ):
        raise ValueError('invalid reenter_authority follow_on_obligations')


def read_custody_manifest(path: Path) -> tuple[dict[str, Any], str]:
    with path.open() as file:
        manifest = json.load(file)
    if not isinstance(manifest, dict):
        raise ValueError('custody manifest must be a JSON object')
    if manifest.get('schema_version') != CUSTODY_MANIFEST_SCHEMA:
        raise ValueError('invalid custody manifest schema')
    if 'approval' in manifest:
        raise ValueError('approval must be supplied independently, not embedded in manifest')
    for key, expected in CUSTODY_HEADER.items():
        if key == 'epoch':
            if not isinstance(manifest.get('epoch'), str) or canonical_epoch_str(manifest['epoch']) != expected:
                raise ValueError('custody manifest epoch mismatch')
        elif manifest.get(key) != expected:
            raise ValueError(f'custody manifest header mismatch: {key}')
    rows = manifest.get('rows')
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ROWS:
        raise ValueError('invalid custody manifest size')
    seen_ids: set[str] = set()
    doc_id = sweeps._document_id  # pyright: ignore[reportPrivateUsage]
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError('invalid custody manifest row')
        intent_id = item.get('intent_id')
        if not doc_id(intent_id):
            raise ValueError('invalid custody manifest intent_id')
        if intent_id in seen_ids:
            raise ValueError('duplicate intent_id in custody manifest')
        seen_ids.add(intent_id)
        if item.get('expected_state') != 'dead_lettered':
            raise ValueError('invalid expected_state in custody manifest')
        if item.get('expected_cause') not in {LANE_CAUSE, *SCOPE_CAUSES}:
            raise ValueError('invalid expected_cause in custody manifest')
        if not isinstance(item.get('expected_update_time'), str) or not item['expected_update_time'].strip():
            raise ValueError('invalid expected_update_time in custody manifest')
        if not isinstance(item.get('cohort'), str) or not item['cohort'].strip():
            raise ValueError('invalid cohort in custody manifest')
        action = item.get('action')
        if action not in CUSTODY_ACTIONS:
            raise ValueError('invalid action in custody manifest')
        if not isinstance(item.get('reason'), str) or not item['reason'].strip():
            raise ValueError('invalid reason in custody manifest')
        if type(item.get('explicit_history_required')) is not bool:
            raise ValueError('explicit_history_required must be bool')
        if item.get('proof_action') not in {'retained', 'terminal_review'}:
            raise ValueError('invalid proof_action in custody manifest')
        if not isinstance(item.get('proof_basis'), str) or not item['proof_basis'].strip():
            raise ValueError('invalid proof_basis in custody manifest')
        if action == 'terminal_close' and item['proof_action'] != 'terminal_review':
            raise ValueError('terminal_close requires positive terminal_review proof')
        if not isinstance(item.get('source_binding'), dict):
            raise ValueError('source_binding must be dict')
        obligations = item.get('obligations')
        if not isinstance(obligations, list) or not all(isinstance(x, str) and x.strip() for x in obligations):
            raise ValueError('obligations must be list of non-empty strings')
        custodian = item.get('custodian')
        if not isinstance(custodian, str) or not custodian.strip():
            raise ValueError('custodian must be non-empty string')
        if action in DISPOSITION_ERRORS and custodian == 'unassigned':
            raise ValueError('mutating disposition requires a named custodian')
        retention = item.get('retention_policy')
        if (
            not isinstance(retention, dict)
            or not isinstance(retention.get('policy'), str)
            or not retention['policy'].strip()
        ):
            raise ValueError('retention_policy requires a non-empty policy')
        if action == 'authorized_reenter':
            _validate_option_b_authority(item)
    expected_digest = compute_inventory_digest(rows)
    if manifest.get('inventory_digest') != expected_digest:
        raise ValueError('custody manifest inventory_digest mismatch')
    expected_counts = compute_inventory_counts(rows)
    if manifest.get('inventory_counts') != expected_counts:
        raise ValueError('custody manifest inventory_counts mismatch')
    return manifest, canonical_json_sha256(manifest)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('approval contains duplicate JSON keys')
        result[key] = value
    return result


def parse_approval_content(content: str) -> dict[str, Any]:
    """Parse the exact top-level JSON approval body; prose, fences and duplicate keys are rejected."""
    try:
        approval = json.loads(content, object_pairs_hook=_unique_json_object)
    except (json.JSONDecodeError, TypeError) as error:
        raise ValueError('approval comment must contain one top-level JSON object') from error
    if not isinstance(approval, dict):
        raise ValueError('approval comment must contain one top-level JSON object')
    return approval


def validate_approval_payload(
    approval: dict[str, Any],
    *,
    expected_manifest_sha256: str,
    manifest: dict[str, Any],
    now: datetime,
    operator_principal: dict[str, str],
    running_revision: str,
) -> tuple[dict[str, Any], str]:
    if not isinstance(approval, dict):
        raise ValueError('approval record must be a JSON object')
    expected_fields = {
        'schema_version',
        'manifest_sha256',
        'epoch',
        'source_database',
        'target_database',
        'permitted_actions',
        'reviewed_revision',
        'operator',
        'valid_from',
        'valid_until',
    }
    if set(approval) != expected_fields:
        raise ValueError('approval fields do not match the custody approval schema')
    if approval.get('schema_version') != APPROVAL_SCHEMA:
        raise ValueError('approval schema_version mismatch')
    m_sha = approval.get('manifest_sha256')
    if not isinstance(m_sha, str) or not HEX64_RE.fullmatch(m_sha) or m_sha != expected_manifest_sha256:
        raise ValueError('approval manifest_sha256 mismatch')
    epoch_raw = approval.get('epoch')
    if not isinstance(epoch_raw, str) or canonical_epoch_str(epoch_raw) != canonical_epoch_str(EPOCH):
        raise ValueError('approval epoch mismatch')
    if approval.get('source_database') != SOURCE or approval.get('source_database') != manifest['source_database']:
        raise ValueError('approval source_database mismatch')
    if approval.get('target_database') != TARGET or approval.get('target_database') != manifest['target_database']:
        raise ValueError('approval target_database mismatch')
    revision = approval.get('reviewed_revision')
    if (
        not isinstance(running_revision, str)
        or not re.fullmatch(r'[0-9a-f]{40}', running_revision)
        or not isinstance(revision, str)
        or revision != running_revision
    ):
        raise ValueError('approval reviewed_revision mismatch')
    if (
        not isinstance(operator_principal, dict)
        or set(operator_principal) != {'user_id', 'email'}
        or any(not isinstance(value, str) or not value.strip() for value in operator_principal.values())
    ):
        raise ValueError('authenticated operator principal unavailable')
    claimed_operator = approval.get('operator')
    if (
        not isinstance(claimed_operator, dict)
        or set(claimed_operator) != {'user_id', 'email'}
        or claimed_operator != operator_principal
    ):
        raise ValueError('approval operator mismatch')
    permitted = approval.get('permitted_actions')
    if (
        not isinstance(permitted, list)
        or not permitted
        or any(not isinstance(action, str) for action in permitted)
        or len(set(permitted)) != len(permitted)
        or any(action not in CUSTODY_ACTIONS for action in permitted)
    ):
        raise ValueError('approval permitted_actions invalid')
    permitted_set = set(permitted)
    for row in manifest['rows']:
        action = row['action']
        if action in MUTATING_CUSTODY_ACTIONS and action not in permitted_set:
            raise ValueError(f'action not permitted by approval: {action}')
    valid_from_raw, valid_until_raw = approval.get('valid_from'), approval.get('valid_until')
    if not isinstance(valid_from_raw, str) or not isinstance(valid_until_raw, str):
        raise ValueError('approval valid_from and valid_until must be UTC ISO-8601 strings')
    valid_from = parse_utc_time(valid_from_raw)
    valid_until = parse_utc_time(valid_until_raw)
    if valid_until <= valid_from:
        raise ValueError('approval valid_until must be after valid_from')
    if not (valid_from <= now < valid_until):
        raise ApprovalExpiredError('approval window is not active')
    return approval, canonical_json_sha256(approval)


def plan_custody_budget(manifest: dict[str, Any], *, apply: bool) -> dict[str, int]:
    rows = manifest['rows']
    action_reads = sum(CUSTODY_ACTION_BUDGETS[item['action']]['max_reads'] for item in rows)
    min_discovery_reads = len(rows) + 1
    return {
        'planned_max_reads': min_discovery_reads + action_reads,
        'runtime_max_reads': MAX_ROWS + 1 + action_reads,
        'planned_max_writes': (
            0 if not apply else sum(CUSTODY_ACTION_BUDGETS[item['action']]['max_writes'] for item in rows)
        ),
        'planned_max_execution_writes': (
            0 if not apply else sum(CUSTODY_ACTION_BUDGETS[item['action']]['max_execution_writes'] for item in rows)
        ),
    }


def _stamp(value: datetime) -> str:
    if isinstance(value, DatetimeWithNanoseconds):
        return value.rfc3339()
    return value.isoformat()


def _data(snapshot: Any) -> dict[str, Any]:
    return snapshot.to_dict() or {}


def build_source_binding(row: Any, proof: Any) -> dict[str, Any]:
    intent = _data(row)
    uid = intent.get('uid')
    cid = intent.get('conversation_id')
    changed = intent.get('changed_at')
    index = intent.get('namespace_index', 0)
    namespace = NAMESPACES[index] if isinstance(index, int) and 0 <= index < len(NAMESPACES) else None
    base = {
        'intent_reason': intent.get('reason'),
        'changed_at': _stamp(changed) if isinstance(changed, datetime) else None,
        'owner_key': privacy_owner_key(uid) if isinstance(uid, str) and uid else None,
        'owner_id_sha256': canonical_json_sha256(uid) if isinstance(uid, str) and uid else None,
        'conversation_id_sha256': canonical_json_sha256(cid) if isinstance(cid, str) and cid else None,
        'namespace': namespace,
        'artifact_id': intent.get('artifact_id'),
        'source_intent_exists': False,
        'source_commit_time': None,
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
        'proof_basis': proof.basis,
        'proof_versions': list(proof.versions),
    }
    base.update(proof.binding)
    return base


def custody_cohort_name(row: Any, proof: Any) -> str:
    intent = _data(row)
    if intent.get(SCOPE_HISTORY_REQUIRED) is True or proof.cohort == 'history_required':
        return 'explicit_history_required'
    if intent.get('dead_letter_error') == LANE_CAUSE:
        return 'recording_lane_unproven'
    return proof.cohort


def is_custody_cohort_row(row: Any, proof: Any) -> bool:
    intent = _data(row)
    if intent.get('reason') == 'account_deleted':
        return False
    cause = intent.get('dead_letter_error')
    if cause in DISPOSITION_DEAD_LETTERS or cause == sweeps.MIGRATION_EPOCH_CAUSE:
        return False
    if proof.action == 'reenter':
        return False
    if intent.get(SCOPE_HISTORY_REQUIRED) is True or proof.cohort == 'history_required':
        return True
    if cause == LANE_CAUSE:
        return True
    if proof.action == 'terminal_review':
        return True
    return False


def build_custody_row(row: Any, proof: Any) -> dict[str, Any]:
    intent = _data(row)
    return {
        'intent_id': row.id,
        'expected_update_time': _stamp(row.update_time),
        'expected_state': 'dead_lettered',
        'expected_cause': intent.get('dead_letter_error'),
        'cohort': custody_cohort_name(row, proof),
        'action': 'hold',
        'reason': proof.basis,
        'proof_action': proof.action,
        'proof_basis': proof.basis,
        'explicit_history_required': intent.get(SCOPE_HISTORY_REQUIRED) is True,
        'source_binding': build_source_binding(row, proof),
        'obligations': [],
        'custodian': 'unassigned',
        'retention_policy': {'policy': 'hold_pending_review', 'review_after': None},
    }


def execute_custody_plan(
    reconciler: Any,
    *,
    discover_fn: Callable[[Any], list[Any]],
    max_reads: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read-only discovery generating the private 0600 custody plan (0 writes enforced)."""
    reconciler.report.max_writes = 0
    reconciler.report.max_execution_writes = 0
    if max_reads is not None:
        reconciler.report.max_reads = max_reads
    rows = discover_fn(reconciler)
    pairs = [row for row in rows if _data(row).get('reason') != 'account_deleted']

    def inspect_row(row):
        return row, reconciler.proof(row)

    inspected = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        for offset in range(0, len(pairs), 16):
            inspected.extend(pool.map(inspect_row, pairs[offset : offset + 16]))

    custody_rows: list[dict[str, Any]] = []
    counts: Counter = Counter()
    projected: Counter = Counter()
    hashes: dict[str, str] = {}
    for row, proof in inspected:
        if is_custody_cohort_row(row, proof):
            plan_row = build_custody_row(row, proof)
            custody_rows.append(plan_row)
            outcome = 'custody_hold'
            counts[(plan_row['cohort'], plan_row['expected_cause'], proof.basis, outcome)] += 1
        else:
            outcome = proof.action
            counts[(proof.cohort, proof.cause, proof.basis, outcome)] += 1
        projected[outcome] += 1
        hashes[canonical_json_sha256(row.id)] = outcome

    plan = build_custody_plan(custody_rows)
    plan_sha256 = canonical_json_sha256(plan)
    summary = {
        **CUSTODY_HEADER,
        'mode': 'custody_plan',
        'as_of': reconciler.current_time().isoformat(),
        'manifest_sha256': plan_sha256,
        'inventory_digest': plan['inventory_digest'],
        'inventory_counts': plan['inventory_counts'],
        'rows_scanned': reconciler.report.reads['target_intent'],
        'document_reads_by_kind': reconciler.report.snapshot_reads(),
        'total_document_reads': reconciler.report.total_reads(),
        'committed_document_updates': reconciler.report.writes,
        'execution_writes': reconciler.report.execution_writes,
        'outcomes': dict(projected),
        'cohorts': [
            {'cohort': cohort, 'cause': cause, 'basis': basis, 'outcome': outcome, 'rows': count}
            for (cohort, cause, basis, outcome), count in sorted(counts.items())
        ],
        'row_hashes': hashes,
    }
    return summary, plan


def execute_custody_manifest(
    reconciler: Any,
    manifest: dict[str, Any],
    manifest_sha256: str,
    approval: dict[str, Any] | None,
    approval_digest: str | None,
    *,
    apply: bool,
    discover_fn: Callable[[Any], list[Any]],
    budget_error_cls: type[Exception],
    max_reads: int | None = None,
    max_writes: int | None = None,
) -> dict[str, Any]:
    """Validate cohort reconciliation + budget caps before fan-out, then dry-run or apply custody manifest."""
    budget = plan_custody_budget(manifest, apply=apply)
    if max_reads is not None and budget['planned_max_reads'] > max_reads:
        raise budget_error_cls(f"planned read budget {budget['planned_max_reads']} exceeds cap {max_reads}")
    if max_writes is not None and budget['planned_max_writes'] > max_writes:
        raise budget_error_cls(f"planned write budget {budget['planned_max_writes']} exceeds cap {max_writes}")

    reconciler.report.max_reads = max_reads if max_reads is not None else budget['runtime_max_reads']
    reconciler.report.max_writes = budget['planned_max_writes']
    reconciler.report.max_execution_writes = budget['planned_max_execution_writes']

    if apply:
        if approval is None or approval_digest is None:
            raise ValueError('custody apply requires an independent approval record')
        boundary = reconciler.check_write_boundary(approval)
        if boundary == 'approval_expired':
            raise ApprovalExpiredError('approval window expired before apply')
        if boundary is not None:
            raise ValueError(f'write boundary closed: {boundary}')

    discovered = discover_fn(reconciler)
    live_rows = [row for row in discovered if _data(row).get('reason') != 'account_deleted']
    live_by_id = {row.id: row for row in live_rows}
    manifest_by_id = {item['intent_id']: item for item in manifest['rows']}

    def inspect_live(row):
        payload = _data(row)
        cause = payload.get('dead_letter_error')
        if cause in DISPOSITION_DEAD_LETTERS:
            return row, None
        return row, reconciler.proof(row)

    inspected_live = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        for offset in range(0, len(live_rows), 16):
            inspected_live.extend(pool.map(inspect_live, live_rows[offset : offset + 16]))

    proof_by_id: dict[str, Any] = {}
    already_applied_ids: set[str] = set()
    omitted_ids: list[str] = []
    out_of_cohort_ids: list[str] = []
    version_drift_ids: list[str] = []

    for row, proof in inspected_live:
        payload = _data(row)
        cause = payload.get('dead_letter_error')
        row_spec = manifest_by_id.get(row.id)
        if row_spec is not None:
            if cause in DISPOSITION_DEAD_LETTERS:
                expected_error = DISPOSITION_ERRORS.get(row_spec['action'])
                disp_id = custody_disposition_id(EPOCH, row.id)
                ledger_snap = reconciler.get(
                    reconciler.target.collection(CUSTODY_COLLECTION).document(disp_id), 'preflight_ledger', None
                )
                ledger_data = _data(ledger_snap) if ledger_snap.exists else None
                ok, _ = verify_ledger_record(
                    ledger_data,
                    intent_id=row.id,
                    epoch=EPOCH,
                    expected_error=cause,
                    expected_disposition_id=payload.get('custody_disposition_id', ''),
                    expected_approval_digest=payload.get('custody_approval_digest', ''),
                )
                same_manifest = (
                    ok
                    and expected_error == cause
                    and ledger_data is not None
                    and ledger_data.get('manifest_sha256') == manifest_sha256
                    and ledger_data.get('row_version') == row_spec['expected_update_time']
                    and (approval_digest is None or ledger_data.get('approval_digest') == approval_digest)
                )
                if same_manifest:
                    already_applied_ids.add(row.id)
                else:
                    out_of_cohort_ids.append(row.id)
                continue
            assert proof is not None
            if (
                not is_custody_cohort_row(row, proof)
                or cause != row_spec['expected_cause']
                or custody_cohort_name(row, proof) != row_spec['cohort']
                or (payload.get(SCOPE_HISTORY_REQUIRED) is True) != row_spec['explicit_history_required']
                or proof.action != row_spec['proof_action']
                or proof.basis != row_spec['proof_basis']
            ):
                out_of_cohort_ids.append(row.id)
                continue
            if _stamp(row.update_time) != row_spec['expected_update_time']:
                version_drift_ids.append(row.id)
                continue
            proof_by_id[row.id] = proof
        else:
            if cause in DISPOSITION_DEAD_LETTERS:
                disp_id = custody_disposition_id(EPOCH, row.id)
                ledger_snap = reconciler.get(
                    reconciler.target.collection(CUSTODY_COLLECTION).document(disp_id), 'preflight_ledger', None
                )
                ok, _ = verify_ledger_record(
                    _data(ledger_snap) if ledger_snap.exists else None,
                    intent_id=row.id,
                    epoch=EPOCH,
                    expected_error=cause,
                    expected_disposition_id=payload.get('custody_disposition_id', ''),
                    expected_approval_digest=payload.get('custody_approval_digest', ''),
                )
                if not ok:
                    omitted_ids.append(row.id)
            elif proof is not None and is_custody_cohort_row(row, proof):
                omitted_ids.append(row.id)

    for intent_id, row_spec in manifest_by_id.items():
        if intent_id in live_by_id:
            continue
        if row_spec['action'] == 'authorized_reenter':
            disp_id = custody_disposition_id(EPOCH, intent_id)
            ledger_snap = reconciler.get(
                reconciler.target.collection(CUSTODY_COLLECTION).document(disp_id), 'preflight_ledger', None
            )
            ledger_data = _data(ledger_snap) if ledger_snap.exists else None
            ok, _ = verify_authorized_reenter_ledger(ledger_data, doc_id=disp_id, epoch=EPOCH)
            if (
                ok
                and ledger_data is not None
                and ledger_data.get('manifest_sha256') == manifest_sha256
                and ledger_data.get('row_version') == row_spec['expected_update_time']
                and (approval_digest is None or ledger_data.get('approval_digest') == approval_digest)
            ):
                already_applied_ids.add(intent_id)
                continue
        out_of_cohort_ids.append(intent_id)

    if omitted_ids:
        raise ValueError(f'custody manifest omitted {len(omitted_ids)} live cohort row(s)')
    if out_of_cohort_ids:
        raise ValueError(f'custody manifest contains {len(out_of_cohort_ids)} out-of-cohort row(s)')
    if version_drift_ids:
        raise ValueError(f'custody manifest target version drift on {len(version_drift_ids)} row(s)')

    counts: Counter = Counter()
    projected: Counter = Counter()
    hashes: dict[str, str] = {}
    for row_spec in manifest['rows']:
        intent_id = row_spec['intent_id']
        action = row_spec['action']
        if intent_id in already_applied_ids:
            outcome = 'already_applied'
        elif not apply:
            outcome = f'would_{action}'
        elif action == 'hold':
            outcome = 'held'
        elif action in DISPOSITION_ERRORS:
            assert approval is not None and approval_digest is not None
            outcome = reconciler.apply_custody_disposition(
                live_by_id[intent_id],
                proof_by_id[intent_id],
                row_spec,
                manifest,
                manifest_sha256,
                approval,
                approval_digest,
            )
        elif action == 'authorized_reenter':
            assert approval is not None and approval_digest is not None
            outcome = reconciler.apply_authorized_reenter(
                live_by_id[intent_id],
                proof_by_id[intent_id],
                row_spec,
                manifest,
                manifest_sha256,
                approval,
                approval_digest,
            )
        else:
            outcome = 'held'
        counts[(row_spec['cohort'], row_spec['expected_cause'], action, outcome)] += 1
        projected[outcome] += 1
        hashes[canonical_json_sha256(intent_id)] = outcome

    return {
        **CUSTODY_HEADER,
        'mode': 'custody_apply' if apply else 'custody_dry_run',
        'as_of': reconciler.current_time().isoformat(),
        'manifest_sha256': manifest_sha256,
        'approval_digest': approval_digest,
        'approval_comment_id': approval.get('_approval_comment_id') if approval is not None else None,
        'approval_revision': approval.get('_approval_revision') if approval is not None else None,
        'inventory_digest': manifest['inventory_digest'],
        'inventory_counts': manifest['inventory_counts'],
        'rows_scanned': reconciler.report.reads['target_intent'],
        'document_reads_by_kind': reconciler.report.snapshot_reads(),
        'total_document_reads': reconciler.report.total_reads(),
        'committed_document_updates': reconciler.report.writes,
        'execution_writes': reconciler.report.execution_writes,
        'execution_ops': reconciler.report.snapshot_execution_ops(),
        'budget': {
            'planned_max_reads': budget['planned_max_reads'],
            'planned_max_writes': budget['planned_max_writes'],
            'planned_max_execution_writes': budget['planned_max_execution_writes'],
            'actual_reads': reconciler.report.total_reads(),
            'actual_writes': reconciler.report.writes,
            'actual_execution_writes': reconciler.report.execution_writes,
        },
        'outcomes': dict(projected),
        'cohorts': [
            {'cohort': cohort, 'cause': cause, 'action': action, 'outcome': outcome, 'rows': count}
            for (cohort, cause, action, outcome), count in sorted(counts.items())
        ],
        'row_hashes': hashes,
    }
