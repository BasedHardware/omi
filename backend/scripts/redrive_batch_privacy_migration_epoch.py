#!/usr/bin/env python3
"""Re-drive batch privacy late sweeps that predate a Firestore copy (FIRESTORE_MIGRATION_EPOCH, SCA-6184).

A copy (export/import) resets every document's create/update time and keeps no
point-in-time history from before it. The live reconciler therefore dead-letters
every non-account intent whose ``changed_at`` is before the epoch with cause
``migration_epoch``. This operator finishes those intents with the normal sweep
(``database.batch_privacy_late_sweeps._run``): every write and erasure lands on
the target database through the existing path. Only the policy commit time, the
scope at that commit and receipt create times are read from the source database,
which still holds them.

Dry-run (default) writes nothing. It certifies each intent's scope from the
source and counts the target receipts the sweep would erase. ``--apply`` first
claims every still-queued pre-epoch intent (dead letter ``migration_epoch``, off
the live queues), then drives each to completion: oldest ``changed_at`` first
within an owner, owners in parallel. Re-running is safe: completed intents are
gone and a claimed intent keeps its scan cursor.

Every run reports the cutover cohort that is still unresolved (pre-epoch,
non-account intents and receipt retries still stored on the target) by cause.
Exit 0 means custody is complete: nothing eligible and nothing unresolved.
Exit 2 means rerun; exit 3 means the drive is done but unresolved rows remain
for reconciliation (an intent relabelled with another cause is never done).

Run with the backend runtime env (``JOBSTORE_PG_*``, ``BUCKET_*``,
``FIRESTORE_READ_LEVERS`` with ``bpp_late_erasure_execute``) and an identity
that can write the target and read the source. Output is counts only.

  python scripts/redrive_batch_privacy_migration_epoch.py --project based-hardware \\
      --target-database omi-uc1 --epoch 2026-12-05T08:20:00Z [--apply] [--workers 32]
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sys
import threading
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import legal_holds, rpc_deadline
from database import batch_privacy_late_sweeps as sweeps
from database.batch_pipeline_conversation_purge import purge_cursor
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_privacy_queries import owner_documents
from database.batch_pipeline_purge import NAMESPACES
from database.batch_privacy_late_intents import COLLECTION
from database.privacy_check_metrics import POST_WINDOW_DEAD_LETTERS
from scripts.batch_privacy_custody_manifest import (
    CUSTODY_COLLECTION as CUSTODY_COLLECTION,
    CUSTODY_LEDGER_SCHEMA as CUSTODY_LEDGER_SCHEMA,
    DISPOSITION_DEAD_LETTERS as DISPOSITION_DEAD_LETTERS,
    DISPOSITION_ERRORS as DISPOSITION_ERRORS,
    canonical_epoch_str as canonical_epoch_str,
    canonical_json_sha256 as canonical_json_sha256,
    compute_evidence_digest as compute_evidence_digest,
    custody_disposition_id as custody_disposition_id,
    read_custody_manifest as read_custody_manifest,
    verify_authorized_reenter_ledger as verify_authorized_reenter_ledger,
    verify_ledger_record as verify_ledger_record,
)

logger = logging.getLogger('redrive_batch_privacy_migration_epoch')
PAGE = 500
EARLIEST = datetime.min.replace(tzinfo=timezone.utc)
TERMINAL = {'completed', 'superseded', 'gone'}
STOP_FOR_NOW = {'early', 'waiting_for_upload', 'held'}

# David's SCA-6348 ruling (2026-12-12): these intents dead-lettered receipt_history_unavailable
# after nam5 PITR was disabled (2026-12-07), so no read at the epoch can date their copied
# receipts. Erase every candidate: a copied receipt the source no longer has counts as created
# before the policy change. The set holds sha256(intent id) of exactly those 36 recording_policy
# intents; nothing else is admitted.
HISTORY_LOST_CAUSE = 'receipt_history_unavailable'
HISTORY_LOST_ERASE = frozenset(
    {
        '02627d30fd4a5e5ae08cc7e7f7e59b18a5e3f588fd05581a864a48ddeb620635',
        '0b241068447890a97ad543f11ac01abdd8d1d4648b2d4e346abfebe0bff6b8b9',
        '21a3551dac7a15efddf759f1c24e1dfe4ce518722d9e3011d39a6bd8668955f8',
        '3c157857437127974dd84653faca5d3923aad31e69ac1af1cf51a9f516d98fd3',
        '4f19cf7cca63873640994956869a9d1989473bb0375d27b4fd4bbedabc2dd27e',
        '4f2b56eaf2fcb6b0b9751d781a8b8aeb7d0e7d750a05881d5ceda39c637ad5b4',
        '53570aa43790be5470a208425fe18647fa28125e54658c2579ce3092966c568e',
        '5eaf74aac5825e8bfeaaac748b570da173ff2fbb4f6ec5feb7b98c21b6675dc8',
        '71c9943bb017d670b70d48194b93e462733c5d213788330e94b2a39af25ee901',
        '72d725f2feeaa0b8a826602905f3518ba64eb56e0b2bc52c430bef1e117ff34c',
        '7e17fc324d4158022b4fec25e9083ca7c4e13012d8f210835da0f20a266b00f3',
        '7f95dda706b6c79d66af925d5c16dfee9ef0ab3cff9aef232fcb3e750aa4f002',
        '89e7aeae8ee5ae5427c3e71a31c797f3b25eee05a9fed77c3360ce5b56795729',
        '8cb9e2bdfd50c37590271bfca54943189cab1fec322f169c14e1bed1c5aec008',
        '93125f1c011f9378a0aa59dd31978c344c737eca6aa216d444b44be486a6b5fb',
        '934fcb3632e179e3f70ec3e4ea7c2174bafdcfabcf7b7db34d63ffc0acd79a05',
        '9be1a92d5badc4a04d808af04db2ba45b01604a544bfda60957c77d751541bcb',
        '9d7c6b187dafe0742e866d0c9f9cc4daf1554d8f3866ca823968b5b3f9e964cc',
        '9d8290e003b1b7f7096c67c735b662ac8d22bb3813f4a795484b3911dcdc0131',
        '9e099ee37a02130306b0ce90af8215aaaaed6740db3c5bb8f9b5c0603ec5f435',
        '9e1b2ad27b057c6f952eaed4cbbff29f69d008e9a5ac74f2c13ea4b62f4b88ba',
        'a77e86a7554ffaf025ce2e1eeafb56c64cc6be883f97237bf1ba68a6d43e66c4',
        'ae97c3b568f2f8eda6238f5769a57ae25f4528089c4bbc1244bcbe971c53cdd2',
        'b333d0b663e6bef0826d519b7a1a79a0d93b808947eff114750b4481cc9242c8',
        'b9db57073718f47521a06acba5829b6aa367a6ba0c5e08616c575ee16b9dc2c3',
        'bbba21a2a1c08bf4a427186476fc66b02ea22a1afa99275709a0b666cafe3350',
        'c2ec66b8b141ea6979c5310150358737c3c427a7778d18bcd363755e28b9a1ce',
        'c461689862c30d5d90e3aeb8df63569dd1a8bf7f5fd6158b203a3ee081db3151',
        'ce4e57cfd261b1676152f10da1d5c3d508f02dece081ec0211f4ddb4b630f278',
        'd2bf2f6d78600f76438fb77391ccbbe1909d89213d3da6e261686df393a528e4',
        'd2f78f41af677e494adc18757e1903cbefc5d9eaf2e1fbdddab4bc6b854c00de',
        'd669b668e49faaaff6452a68504cb57d56526936d034ff0c55f2d63bc2e96c6d',
        'dac1a82240fcffde81e386d90f84cb7cb558369d76cf0a08133686102dba9f92',
        'e8e3e0178b2ceaec6148fe1293245092e38bd7843f9fa38002ec0820fa15e20e',
        'eb33221e1075cee881328f970b09ea09c9636c9c0a485a7ac5579e7e470e71cb',
        'f5664599db23356b559a8195ae39172151b6454fd06f29843f5217a7a4cf2ed4',
    }
)


def history_lost_approved(intent_id: str, data: dict) -> bool:
    return (
        data.get('reason') == 'recording_policy'
        and 'artifact_id' not in data
        and hashlib.sha256(intent_id.encode()).hexdigest() in HISTORY_LOST_ERASE
    )


class HistoryLostOrigin(sweeps.MigrationOrigin):
    """An approved intent whose receipt history at the epoch is gone (HISTORY_LOST_ERASE).

    The ruling erases every uncertain candidate, including a receipt whose recording lane is unproven.
    """

    erase_unproven_lane = True

    def receipt_create_times(self, page: list) -> dict[str, datetime]:
        try:
            return super().receipt_create_times(page)
        except sweeps.PermanentSweepError as error:
            if str(error) != HISTORY_LOST_CAUSE:
                raise
        times: dict[str, datetime] = {}
        references = [self.client.document(snapshot.reference.path) for snapshot in page]
        for snapshot in self.client.get_all(references, field_paths=['owner_id']):
            self.reads += 1
            if snapshot.exists and self.epoch is not None and snapshot.create_time < self.epoch:
                times[snapshot.reference.path] = snapshot.create_time
        for snapshot in page:
            # A receipt written on the target after the epoch keeps its genuine create time.
            if snapshot.reference.path not in times and self.epoch is not None and snapshot.create_time < self.epoch:
                times[snapshot.reference.path] = EARLIEST
        return times


class Paused(Exception):
    """The bpp_late_erasure_execute kill switch is off."""


class BudgetExceededError(RuntimeError):
    """A configured read or write budget cap was exceeded."""


class Report:
    def __init__(
        self,
        *,
        max_reads: int | None = None,
        max_writes: int | None = None,
        max_execution_writes: int | None = None,
    ):
        self._lock = threading.Lock()
        self.outcomes: Counter = Counter()
        self.reads: Counter = Counter()
        self.writes = 0
        self.execution_writes = 0
        self.execution_ops: Counter = Counter()
        self.max_reads = max_reads
        self.max_writes = max_writes
        self.max_execution_writes = max_execution_writes

    def outcome(self, name: str) -> None:
        with self._lock:
            self.outcomes[name] += 1

    def read(self, kind: str, count: int = 1) -> None:
        if count <= 0:
            return
        with self._lock:
            projected = sum(self.reads.values()) + count
            if self.max_reads is not None and projected > self.max_reads:
                raise BudgetExceededError(f'read budget exceeded: {projected} > {self.max_reads}')
            self.reads[kind] += count

    def wrote(self, count: int = 1) -> None:
        if count <= 0:
            return
        with self._lock:
            projected = self.writes + count
            if self.max_writes is not None and projected > self.max_writes:
                raise BudgetExceededError(f'write budget exceeded: {projected} > {self.max_writes}')
            self.writes = projected

    def wrote_execution(self, kind: str = 'execution', count: int = 1) -> None:
        if count <= 0:
            return
        with self._lock:
            projected = self.execution_writes + count
            if self.max_execution_writes is not None and projected > self.max_execution_writes:
                raise BudgetExceededError(f'execution write budget exceeded: {projected} > {self.max_execution_writes}')
            self.execution_writes = projected
            self.execution_ops[kind] += count

    def total_reads(self) -> int:
        with self._lock:
            return sum(self.reads.values())

    def snapshot_reads(self) -> dict[str, int]:
        with self._lock:
            return dict(self.reads)

    def snapshot_execution_ops(self) -> dict[str, int]:
        with self._lock:
            return dict(self.execution_ops)


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError('epoch needs a UTC offset')
    return parsed


@dataclass
class CustodyVerification:
    verified_by_intent: dict[str, dict[str, Any]] = field(default_factory=dict)
    verified_counts: Counter = field(default_factory=Counter)
    verified_authorized_reenters: dict[str, dict[str, Any]] = field(default_factory=dict)
    unverified_by_intent: dict[str, str] = field(default_factory=dict)
    orphan_ledger_entries: list[dict[str, str]] = field(default_factory=list)
    conflicting_ledger_entries: list[dict[str, str]] = field(default_factory=list)


def verify_custody_dispositions(
    client: Any,
    rows: list,
    epoch: datetime,
    report: Report,
) -> CustodyVerification:
    """Verify live custody dispositions against CUSTODY_COLLECTION and surface orphan/conflicting ledger entries."""
    result = CustodyVerification()
    epoch_str = canonical_epoch_str(epoch)
    live_by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        payload = row.to_dict() or {}
        if payload.get('reason') == 'account_deleted':
            continue
        live_by_id[row.id] = payload

    # Scan all ledger entries in CUSTODY_COLLECTION for this epoch.
    query = client.collection(CUSTODY_COLLECTION).where(filter=FieldFilter('epoch', '==', epoch_str))
    ledger_docs, last = [], None
    while True:
        page = list((query.start_after(last) if last is not None else query).limit(PAGE).stream())
        report.read('custody_ledger_scan', max(1, len(page)))
        ledger_docs.extend(page)
        if len(page) < PAGE:
            break
        last = page[-1]
    scanned_by_id = {doc.id: (doc.to_dict() or {}) for doc in ledger_docs}

    # Verify every live intent claiming a custody disposition via an explicit point read.
    for intent_id, payload in live_by_id.items():
        cause = payload.get('dead_letter_error')
        if cause not in DISPOSITION_DEAD_LETTERS:
            continue
        expected_id = custody_disposition_id(epoch, intent_id)
        if 'due_at' in payload or 'execute_at' in payload:
            result.unverified_by_intent[intent_id] = 'live_queue_fence_violated'
            result.conflicting_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(expected_id), 'reason': 'live_queue_fence_violated'}
            )
            continue
        disp_id = payload.get('custody_disposition_id')
        approval_digest = payload.get('custody_approval_digest')
        disp_at = payload.get('custody_disposition_at')
        if disp_id != expected_id:
            result.unverified_by_intent[intent_id] = 'disposition_id_mismatch'
            result.conflicting_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(expected_id), 'reason': 'disposition_id_mismatch'}
            )
            continue
        if not isinstance(disp_at, datetime) or disp_at.utcoffset() is None:
            result.unverified_by_intent[intent_id] = 'disposition_timestamp_invalid'
            result.conflicting_ledger_entries.append(
                {
                    'disposition_id_sha256': canonical_json_sha256(expected_id),
                    'reason': 'disposition_timestamp_invalid',
                }
            )
            continue
        report.read('custody_ledger')
        ledger_snap = client.collection(CUSTODY_COLLECTION).document(expected_id).get()
        if not getattr(ledger_snap, 'exists', False):
            result.unverified_by_intent[intent_id] = 'ledger_missing'
            result.conflicting_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(expected_id), 'reason': 'ledger_missing'}
            )
            continue
        ledger_data = ledger_snap.to_dict() or {}
        ok, reason = verify_ledger_record(
            ledger_data,
            intent_id=intent_id,
            epoch=epoch,
            expected_error=cause,
            expected_disposition_id=disp_id,
            expected_approval_digest=approval_digest,
        )
        if ok:
            result.verified_by_intent[intent_id] = {
                'cause': cause,
                'action': ledger_data['action'],
                'disposition_id': disp_id,
                'approval_digest': approval_digest,
                'manifest_sha256': ledger_data['manifest_sha256'],
                'ledger': ledger_data,
            }
            result.verified_counts[cause] += 1
        else:
            result.unverified_by_intent[intent_id] = reason
            result.conflicting_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(expected_id), 'reason': reason}
            )

    # Surface any orphan or conflicting ledger entries in the epoch scan.
    for doc_id, ledger_data in sorted(scanned_by_id.items()):
        l_intent_id = ledger_data.get('intent_id')
        l_action = ledger_data.get('action')
        if (
            isinstance(l_intent_id, str)
            and l_intent_id in result.verified_by_intent
            and doc_id == result.verified_by_intent[l_intent_id]['disposition_id']
        ):
            continue
        if l_action == 'authorized_reenter':
            ok, reason = verify_authorized_reenter_ledger(ledger_data, doc_id=doc_id, epoch=epoch)
            if ok and isinstance(l_intent_id, str) and l_intent_id not in live_by_id:
                result.verified_authorized_reenters[l_intent_id] = {
                    'disposition_id': doc_id,
                    'approval_digest': ledger_data['approval_digest'],
                    'manifest_sha256': ledger_data['manifest_sha256'],
                    'ledger': ledger_data,
                }
            elif isinstance(l_intent_id, str) and l_intent_id in live_by_id:
                result.orphan_ledger_entries.append(
                    {
                        'disposition_id_sha256': canonical_json_sha256(doc_id),
                        'reason': 'authorized_reenter_intent_still_live',
                    }
                )
            else:
                result.conflicting_ledger_entries.append(
                    {'disposition_id_sha256': canonical_json_sha256(doc_id), 'reason': reason}
                )
            continue
        if (
            isinstance(l_intent_id, str)
            and l_intent_id in result.unverified_by_intent
            and doc_id == custody_disposition_id(epoch, l_intent_id)
        ):
            continue
        if not isinstance(l_intent_id, str) or not l_intent_id or doc_id != custody_disposition_id(epoch, l_intent_id):
            result.conflicting_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(doc_id), 'reason': 'ledger_doc_id_mismatch'}
            )
        elif l_intent_id not in live_by_id:
            result.orphan_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(doc_id), 'reason': 'orphan_live_intent_missing'}
            )
        else:
            result.orphan_ledger_entries.append(
                {'disposition_id_sha256': canonical_json_sha256(doc_id), 'reason': 'orphan_live_intent_not_disposed'}
            )
    return result


def reconcile_verified_dispositions(
    verification: CustodyVerification,
    manifest_path: Path,
    epoch: datetime,
) -> dict[str, Any]:
    """Reconcile historical ledger receipts against the custody manifest without rereading live approval."""
    manifest, manifest_digest = read_custody_manifest(manifest_path)
    if canonical_epoch_str(manifest.get('epoch', '')) != canonical_epoch_str(epoch):
        raise ValueError('custody manifest epoch mismatch')
    rows = manifest.get('rows')
    if not isinstance(rows, list):
        raise ValueError('invalid custody manifest rows')
    expected_dispositions: dict[str, str] = {}
    manifest_rows: dict[str, dict[str, Any]] = {}
    expected_reenters: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('intent_id'), str):
            raise ValueError('invalid custody manifest row')
        intent_id = row['intent_id']
        manifest_rows[intent_id] = row
        action = row.get('action')
        if action in DISPOSITION_ERRORS:
            expected_dispositions[intent_id] = DISPOSITION_ERRORS[action]
        elif action == 'authorized_reenter':
            expected_reenters.add(intent_id)

    missing_dispositions = 0
    action_or_digest_mismatches = 0
    for intent_id, expected_cause in expected_dispositions.items():
        verified = verification.verified_by_intent.get(intent_id)
        if verified is None:
            missing_dispositions += 1
            continue
        if verified['cause'] != expected_cause or verified['manifest_sha256'] != manifest_digest:
            action_or_digest_mismatches += 1
            continue
        row_spec = manifest_rows[intent_id]
        ledger = verified['ledger']
        expected_ledger_fields = {
            'intent_id': intent_id,
            'epoch': canonical_epoch_str(epoch),
            'row_version': row_spec['expected_update_time'],
            'expected_cause': row_spec['expected_cause'],
            'cohort': row_spec['cohort'],
            'explicit_history_required': row_spec['explicit_history_required'],
            'proof_action': row_spec['proof_action'],
            'proof_basis': row_spec['proof_basis'],
            'action': row_spec['action'],
            'dead_letter_error': expected_cause,
            'manifest_sha256': manifest_digest,
            'inventory_digest': manifest['inventory_digest'],
            'custodian': row_spec['custodian'],
            'retention_policy': row_spec['retention_policy'],
            'obligations': row_spec['obligations'],
            'reason': row_spec['reason'],
            'source_proof_refs': row_spec['source_binding'],
            'evidence_digest': compute_evidence_digest(row_spec, row_spec['source_binding']),
        }
        if any(ledger.get(key) != value for key, value in expected_ledger_fields.items()):
            action_or_digest_mismatches += 1

    unexpected_live = sum(1 for intent_id in verification.verified_by_intent if intent_id not in expected_dispositions)
    missing_reenters = 0
    for intent_id in expected_reenters:
        verified = verification.verified_authorized_reenters.get(intent_id)
        if verified is None or verified['manifest_sha256'] != manifest_digest:
            missing_reenters += 1
        else:
            row_spec = manifest_rows[intent_id]
            ledger = verified['ledger']
            expected_ledger_fields = {
                'intent_id': intent_id,
                'epoch': canonical_epoch_str(epoch),
                'row_version': row_spec['expected_update_time'],
                'expected_cause': row_spec['expected_cause'],
                'cohort': row_spec['cohort'],
                'explicit_history_required': row_spec['explicit_history_required'],
                'proof_action': row_spec['proof_action'],
                'proof_basis': row_spec['proof_basis'],
                'action': 'authorized_reenter',
                'status': 'completed',
                'manifest_sha256': manifest_digest,
                'inventory_digest': manifest['inventory_digest'],
                'custodian': row_spec['custodian'],
                'retention_policy': row_spec['retention_policy'],
                'obligations': row_spec['obligations'],
                'reason': row_spec['reason'],
                'source_proof_refs': row_spec['source_binding'],
                'evidence_digest': compute_evidence_digest(row_spec, row_spec['source_binding']),
            }
            if any(ledger.get(key) != value for key, value in expected_ledger_fields.items()):
                action_or_digest_mismatches += 1
    unexpected_reenters = sum(
        1 for intent_id in verification.verified_authorized_reenters if intent_id not in expected_reenters
    )
    matched = (
        missing_dispositions == 0
        and action_or_digest_mismatches == 0
        and unexpected_live == 0
        and missing_reenters == 0
        and unexpected_reenters == 0
        and not verification.orphan_ledger_entries
        and not verification.conflicting_ledger_entries
    )
    return {
        'manifest_sha256': manifest_digest,
        'expected_dispositions': dict(sorted(Counter(expected_dispositions.values()).items())),
        'verified_dispositions': dict(sorted(verification.verified_counts.items())),
        'expected_authorized_reenters': len(expected_reenters),
        'verified_authorized_reenters': len(verification.verified_authorized_reenters),
        'missing_dispositions': missing_dispositions,
        'missing_authorized_reenters': missing_reenters,
        'action_or_digest_mismatches': action_or_digest_mismatches,
        'unexpected_live_dispositions': unexpected_live,
        'unexpected_authorized_reenters': unexpected_reenters,
        'matched': matched,
    }


def pre_epoch_intents(client: Any, epoch: datetime, report: Report) -> list:
    """Every intent whose change predates the epoch, by the built-in changed_at index."""
    query = client.collection(COLLECTION).where(filter=FieldFilter('changed_at', '<', epoch)).order_by('changed_at')
    rows, last = [], None
    while True:
        page = list((query.start_after(last) if last is not None else query).limit(PAGE).stream())
        report.read('intents', max(1, len(page)))
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        last = page[-1]


def classify(snapshot: Any, verification: CustodyVerification | None = None) -> str:
    data = snapshot.to_dict() or {}
    if data.get('reason') == 'account_deleted':
        # Decided without receipt or scope metadata; the live sweep owns it.
        return 'skip_account_deleted'
    cause = data.get('dead_letter_error')
    if cause in DISPOSITION_DEAD_LETTERS:
        if (
            verification is not None
            and snapshot.id in verification.verified_by_intent
            and verification.verified_by_intent[snapshot.id]['cause'] == cause
        ):
            return f'resolved:{cause}'
        return f'skip_dead_letter:{cause}:unverified'
    if cause == HISTORY_LOST_CAUSE and history_lost_approved(snapshot.id, data):
        return 'eligible'
    if cause is not None and cause != sweeps.MIGRATION_EPOCH_CAUSE:
        return f'skip_dead_letter:{cause}'
    return 'eligible'


def unresolved(rows: list, verification: CustodyVerification | None = None) -> tuple[Counter, Counter]:
    """The cutover cohort still stored on the target, by cause (all, and receipt retries)."""
    causes, retries = Counter(), Counter()
    for row in rows:
        data = row.to_dict() or {}
        if data.get('reason') == 'account_deleted':
            continue
        cause = data.get('dead_letter_error') or 'queued'
        if cause in DISPOSITION_DEAD_LETTERS:
            if (
                verification is not None
                and row.id in verification.verified_by_intent
                and verification.verified_by_intent[row.id]['cause'] == cause
            ):
                continue
            cause = f'{cause}:unverified'
        causes[cause] += 1
        if 'artifact_id' in data:
            retries[cause] += 1
    return causes, retries


def claim_row(snapshot: Any, now: datetime, report: Report) -> str:
    try:
        return 'claimed' if claim(snapshot, now, report) else 'claim_changed'
    except Exception as error:  # noqa: BLE001 - a later run claims it; the drive re-reads it
        logger.warning('batch privacy migration claim failed error_type=%s', type(error).__name__)
        return 'claim_failed'


def claim(snapshot: Any, now: datetime, report: Report) -> bool:
    """Take a still-queued pre-epoch intent off the live queues, as the live guard would."""
    data = snapshot.to_dict() or {}
    if data.get('dead_letter_error') == HISTORY_LOST_CAUSE and history_lost_approved(snapshot.id, data):
        try:
            snapshot.reference.update(
                {
                    'dead_letter_error': sweeps.MIGRATION_EPOCH_CAUSE,
                    'dead_lettered_at': now,
                    'due_at': firestore.DELETE_FIELD,
                    'execute_at': firestore.DELETE_FIELD,
                },
                option=firestore.LastUpdateOption(snapshot.update_time),
            )
        except (FailedPrecondition, NotFound):
            return False
        report.wrote()
        return True
    if 'due_at' not in data and 'execute_at' not in data:
        return True
    try:
        snapshot.reference.update(
            {
                'dead_letter_error': sweeps.MIGRATION_EPOCH_CAUSE,
                'dead_lettered_at': now,
                'due_at': firestore.DELETE_FIELD,
                'execute_at': firestore.DELETE_FIELD,
            },
            option=firestore.LastUpdateOption(snapshot.update_time),
        )
    except (FailedPrecondition, NotFound):
        return False  # The live reconciler moved it first; the drive re-reads it.
    report.wrote()
    POST_WINDOW_DEAD_LETTERS.labels(sweeps.MIGRATION_EPOCH_CAUSE).inc()
    return True


def origin_for(source: Any, event: Any, epoch: datetime, report: Report) -> sweeps.MigrationOrigin | str:
    data = event.to_dict() or {}
    if 'artifact_id' in data:
        # A receipt retry carries the policy commit at full precision.
        return sweeps.MigrationOrigin(source, data['changed_at'], epoch)
    original = source.collection(COLLECTION).document(event.id).get(field_paths=['uid', 'reason', 'changed_at'])
    report.read('source')
    if not original.exists:
        return 'origin_missing'
    kept = original.to_dict() or {}
    if any(kept.get(name) != data.get(name) for name in ('uid', 'reason', 'changed_at')):
        return 'origin_mismatch'
    origin = HistoryLostOrigin if history_lost_approved(event.id, data) else sweeps.MigrationOrigin
    return origin(source, original.create_time, epoch)


def dead_letter(event: Any, error: Exception, now: datetime, report: Report) -> str:
    """A re-drive refusal is final for this pass: keep it visible under its own cause."""
    data = event.to_dict() or {}
    attempts = sweeps._attempts(data.get('permanent_attempts'))  # pyright: ignore[reportPrivateUsage]
    try:
        event.reference.update(
            {
                'permanent_attempts': attempts,
                'dead_lettered_at': now,
                'dead_letter_error': str(error),
                'due_at': firestore.DELETE_FIELD,
                'execute_at': firestore.DELETE_FIELD,
            },
            option=firestore.LastUpdateOption(event.update_time),
        )
    except (FailedPrecondition, NotFound):
        return 'changed'
    report.wrote()
    POST_WINDOW_DEAD_LETTERS.labels(str(error)).inc()
    logger.error('batch privacy migration re-drive dead-lettered cause=%s', error)
    return f'dead_lettered:{error}'


def drive(target: Any, source: Any, reference: Any, epoch: datetime, report: Report, max_steps: int) -> str:
    origin, transient, last = None, 0, 'not_started'
    for _ in range(max_steps):
        event = reference.get()
        report.read('intents')
        if not event.exists:
            return last if last in TERMINAL else 'gone'
        data = event.to_dict() or {}
        cause = data.get('dead_letter_error')
        if cause is not None and cause != sweeps.MIGRATION_EPOCH_CAUSE:
            return f'dead_lettered:{cause}'
        now = sweeps._now()  # pyright: ignore[reportPrivateUsage]
        if 'due_at' in data or 'execute_at' in data:
            claim(event, now, report)
            continue
        if origin is None:
            resolved = origin_for(source, event, epoch, report)
            if isinstance(resolved, str):
                return resolved
            origin = resolved
        before, receipts = origin.reads, origin.receipts
        try:
            last = sweeps._run(target, event, now, origin=origin)  # pyright: ignore[reportPrivateUsage]
        except legal_holds.LegalHoldActive:
            return 'held'
        except sweeps.PermanentSweepError as error:
            return dead_letter(event, error, now, report)
        except Exception as error:  # noqa: BLE001 - transient; the intent keeps its cursor
            transient += 1
            logger.warning('batch privacy migration re-drive retry error_type=%s', type(error).__name__)
            if transient >= 3:
                return f'error:{type(error).__name__}'
            time.sleep(transient)
            continue
        finally:
            report.read('source', origin.reads - before)
            report.read('receipts', origin.receipts - receipts)
        if last == 'paused':
            raise Paused()
        if last in TERMINAL or last in STOP_FOR_NOW:
            return last
    return 'step_limit'


def plan(target: Any, source: Any, event: Any, epoch: datetime, report: Report) -> str:
    """Read-only twin of the drive: the scope decision and the receipts it would erase."""
    data = event.to_dict() or {}
    resolved = origin_for(source, event, epoch, report)
    if isinstance(resolved, str):
        return resolved
    uid, reason, cid = data.get('uid'), data.get('reason'), data.get('conversation_id') or ''
    if not isinstance(uid, str) or not uid:
        return 'malformed'
    if data.get('scope_verified') is not True:
        try:
            owed = sweeps.scope_denies(source, uid, reason, cid, resolved.commit_time)
        except sweeps.PermanentSweepError as error:
            return f'would_dead_letter:{error}'
        report.read('source')
        if not owed:
            return 'would_supersede'
    changed_at = resolved.commit_time if 'artifact_id' not in data else data['changed_at']
    matches = sweeps._matches  # pyright: ignore[reportPrivateUsage]
    key, matched, index = privacy_owner_key(uid), 0, data.get('namespace_index', 0)
    if not isinstance(index, int) or not 0 <= index <= len(NAMESPACES):
        return 'malformed'
    for position, namespace in enumerate(NAMESPACES[index:]):
        after = data.get('after') if position == 0 else None
        while True:
            if 'artifact_id' in data:
                page = [target.document(f"{namespace}_artifacts/{data['artifact_id']}").get()]
            else:
                cursor = purge_cursor(target, namespace, 'artifacts', after)
                page = owner_documents(target, namespace, 'artifacts', key, after=cursor)
            report.read('receipts', max(1, len(page)))
            candidates = [
                snapshot
                for snapshot in page
                if snapshot.exists
                and matches(snapshot, snapshot.to_dict() or {}, uid, reason, cid, changed_at, EARLIEST)
            ]
            before = resolved.reads
            try:
                created = resolved.receipt_create_times(candidates)
            except sweeps.PermanentSweepError as error:
                return f'would_dead_letter:{error}'
            finally:
                report.read('source', resolved.reads - before)
            for snapshot in candidates:
                created_at = created.get(snapshot.reference.path, snapshot.create_time)
                matched += matches(snapshot, snapshot.to_dict() or {}, uid, reason, cid, changed_at, created_at)
            if 'artifact_id' in data or len(page) < 100:
                break
            after = page[-1].id
        if 'artifact_id' in data:
            break
    return 'would_erase' if matched else 'would_complete_no_match'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True)
    parser.add_argument('--target-database', required=True)
    parser.add_argument('--source-database', default='(default)')
    parser.add_argument('--epoch', required=True, type=parse_time, help='FIRESTORE_MIGRATION_EPOCH, RFC3339')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--claim-only', action='store_true', help='with --apply: only take intents off the queues')
    parser.add_argument('--workers', type=int, default=32)
    parser.add_argument('--max-intents', type=int, default=0, help='0 = all')
    parser.add_argument('--max-steps', type=int, default=2000, help='sweep steps per intent before moving on')
    parser.add_argument('--source-impersonate', default='', help='service account that reads the source database')
    parser.add_argument(
        '--custody-manifest', type=Path, help='optional custody manifest to reconcile verified dispositions'
    )
    args = parser.parse_args(argv)
    if args.claim_only and not args.apply:
        parser.error('--claim-only needs --apply')
    if not 1 <= args.workers <= 128:
        parser.error('--workers must be 1-128')
    if args.target_database == args.source_database:
        parser.error('target and source must be different databases')

    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(message)s')
    target = rpc_deadline.bind_firestore_client(firestore.Client(project=args.project, database=args.target_database))
    source_kwargs: dict[str, Any] = {'project': args.project, 'database': args.source_database}
    if args.source_impersonate:
        import google.auth
        from google.auth import impersonated_credentials

        base, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        source_kwargs['credentials'] = impersonated_credentials.Credentials(
            source_credentials=base,
            target_principal=args.source_impersonate,
            target_scopes=['https://www.googleapis.com/auth/datastore'],
        )
    source = rpc_deadline.bind_firestore_client(firestore.Client(**source_kwargs))

    report = Report()
    started = time.monotonic()
    rows = pre_epoch_intents(target, args.epoch, report)
    initial_verification = verify_custody_dispositions(target, rows, args.epoch, report)
    classes = Counter()
    by_uid: dict[str, list] = defaultdict(list)
    for row in rows:
        kind = classify(row, initial_verification)
        classes[kind] += 1
        if kind == 'eligible':
            by_uid[(row.to_dict() or {}).get('uid') or ''].append(row)
    eligible = list(by_uid.values())
    if args.max_intents:
        budget, kept = args.max_intents, []
        for group in eligible:
            if budget <= 0:
                break
            kept.append(group[:budget])
            budget -= len(kept[-1])
        eligible = kept

    status = 'complete'
    now = sweeps._now()  # pyright: ignore[reportPrivateUsage]
    claim_started = time.monotonic()
    if args.apply:
        with ThreadPoolExecutor(args.workers) as pool:
            claims = Counter(pool.map(lambda row: claim_row(row, now, report), [r for g in eligible for r in g]))
        classes.update(claims)
    claim_seconds = time.monotonic() - claim_started

    def run_uid(group: list) -> None:
        for row in group:
            try:
                if args.apply:
                    outcome = drive(target, source, row.reference, args.epoch, report, args.max_steps)
                else:
                    outcome = plan(target, source, row, args.epoch, report)
            except Paused:
                raise
            except Exception as error:  # noqa: BLE001 - count, keep going with other owners
                outcome = f'error:{type(error).__name__}'
            report.outcome(outcome)

    drive_started = time.monotonic()
    if not args.claim_only:
        with ThreadPoolExecutor(args.workers) as pool:
            futures = [pool.submit(run_uid, group) for group in eligible]
            for done, future in enumerate(as_completed(futures), 1):
                try:
                    future.result()
                except Paused:
                    status = 'paused_bpp_late_erasure_execute_off'
                    for pending in futures:
                        pending.cancel()
                    break
                if done % 500 == 0:
                    progress = {'progress_owners': done, 'of': len(futures), 'rows_scanned': sum(report.reads.values())}
                    print(json.dumps(progress), file=sys.stderr, flush=True)
    drive_seconds = time.monotonic() - drive_started
    driven = sum(report.outcomes.values())
    remaining, left = None, rows
    verification = initial_verification
    if args.apply and not args.claim_only:
        # Receipt retries created by this pass are parked as new migration_epoch rows.
        left = pre_epoch_intents(target, args.epoch, report)
        verification = verify_custody_dispositions(target, left, args.epoch, report)
        remaining = sum(classify(row, verification) == 'eligible' for row in left)
    causes, retries = unresolved(left, verification)
    reconciliation = (
        reconcile_verified_dispositions(verification, args.custody_manifest, args.epoch)
        if args.custody_manifest is not None
        else None
    )
    print(
        json.dumps(
            {
                'mode': 'apply' if args.apply else 'dry_run',
                'status': status,
                'epoch': args.epoch.isoformat(),
                'target_database': args.target_database,
                'source_database': args.source_database,
                'pre_epoch_intents': len(rows),
                'remaining_eligible': remaining,
                # Custody is complete only when both this and remaining_eligible are 0.
                'unresolved': sum(causes.values()),
                'unresolved_by_cause': dict(causes),
                'unresolved_receipt_retries_by_cause': dict(retries),
                'verified_dispositions': dict(sorted(verification.verified_counts.items())),
                'verified_dispositions_total': sum(verification.verified_counts.values()),
                'verified_authorized_reenters': len(verification.verified_authorized_reenters),
                'orphan_ledger_entries': len(verification.orphan_ledger_entries),
                'orphan_ledger_details': verification.orphan_ledger_entries,
                'conflicting_ledger_entries': len(verification.conflicting_ledger_entries),
                'conflicting_ledger_details': verification.conflicting_ledger_entries,
                'custody_reconciliation': reconciliation,
                'classes': dict(classes),
                'owners': len(eligible),
                # Each owner runs serially under its account gate: the long pole.
                'max_intents_per_owner': max(map(len, eligible), default=0),
                'outcomes': dict(report.outcomes),
                'rows_scanned': report.total_reads(),
                'rows_scanned_by_kind': report.snapshot_reads(),
                'writes_outside_sweep': report.writes,
                'execution_writes': report.execution_writes,
                'claim_seconds': round(claim_seconds, 2),
                'drive_seconds': round(drive_seconds, 2),
                'intents_per_second': round(driven / drive_seconds, 2) if drive_seconds and driven else 0,
                'elapsed_seconds': round(time.monotonic() - started, 2),
            },
            sort_keys=True,
        )
    )
    pending = report.outcomes.keys() - TERMINAL - {'would_erase', 'would_complete_no_match', 'would_supersede'}
    failed_claims = classes['claim_failed']
    if status != 'complete' or pending or remaining or failed_claims:
        return 2
    if verification.conflicting_ledger_entries or verification.orphan_ledger_entries:
        return 3
    reconcile_failed = reconciliation is not None and not reconciliation['matched']
    if (
        args.apply
        and not args.claim_only
        and (
            causes or verification.conflicting_ledger_entries or verification.orphan_ledger_entries or reconcile_failed
        )
    ):
        return 3
    if not args.apply and reconcile_failed:
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
