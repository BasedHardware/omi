#!/usr/bin/env python3
"""Read a bounded private support watchlist and publish aggregate stuck-sync coverage.

Production mode is deliberately gated by a fresh, private SCA-4936 custody receipt.
The producer never writes to Firestore and never prints account identifiers.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.operator_firestore import operator_firestore_database

PROJECT = 'based-hardware'
PRODUCER = 'PYTHONPATH=backend backend/.venv/bin/python -m scripts.stuck_sync_watchlist'
BASIS_PATH = Path(__file__).resolve().parents[1] / 'docs/metrics/stuck-sync/basis.json'
SIGNATURES = {
    'whole_lane_stopped': 'Uploads arrived in the last 48 hours, with no completion in that window.',
    'orphaned_accepted_backlog': 'New work completes, while an older accepted merge remains pending.',
    'uploaded_unfinalized': 'A same-work upload receipt is at least 48 hours old and finalization is not complete.',
}
WINDOW = timedelta(hours=48)
MAX_ATTEMPTS = 160
MAX_READS = 960
MAX_SECONDS = 15 * 60
MAX_COUNT = 500
VALID_UNFINALIZED_STATES = {'pending', 'failed', 'missing'}
HEX_SCOPE = re.compile(r'^[0-9a-f]{64}$')


class SafeStop(RuntimeError):
    """A sanitized stop condition safe to include in an aggregate receipt."""


def utc(value: Any) -> datetime | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            timestamp = float(value)
        except (OverflowError, TypeError, ValueError):
            return None
        if not math.isfinite(timestamp):
            return None
        try:
            parsed = datetime.fromtimestamp(timestamp, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def scope_for(uid: str, content_id: str) -> str:
    """Return the opaque work token shared by the producer and case consumer."""
    return hashlib.sha256(f'SCA-6004:sync-work:v1\0{uid}\0{content_id}'.encode()).hexdigest()


def valid_completion(row: Any) -> bool:
    if not isinstance(row, dict) or row.get('status') != 'completed':
        return False
    result = row.get('result')
    if not isinstance(result, dict):
        return False
    failed = result.get('failed_segments')
    total = result.get('total_segments')
    if (
        type(failed) is not int
        or failed != 0
        or type(total) is not int
        or total < 0
        or result.get('errors') != []
        or result.get('held_audio') is True
    ):
        return False
    outcome = result.get('outcome')
    return outcome in {'success', 'expected_silence'} or outcome is None and total > 0


def _state(state: str, *, since: datetime | None = None, reason: str | None = None) -> dict[str, Any]:
    return {'state': state, 'since': iso(since) if since else None, **({'reason': reason} if reason else {})}


def _unknown_signatures(reason: str) -> dict[str, dict[str, Any]]:
    return {name: _state('unknown', reason=reason) for name in SIGNATURES}


def _signature_states(candidate: dict[str, Any], probe: dict[str, Any], now: datetime) -> dict[str, dict[str, Any]]:
    states = _unknown_signatures('evidence_incomplete')
    if not all(probe.get(key) is True for key in ('acceptance_query_complete', 'completion_query_complete')):
        return states

    cutoff = now - WINDOW
    upload_at = utc(candidate.get('latest_upload_at'))
    upload_checked_at = utc(candidate.get('upload_checked_at'))
    upload_evidence_valid = (
        upload_at is not None
        and upload_at <= now
        and upload_checked_at is not None
        and now - timedelta(hours=24) <= upload_checked_at <= now
        and isinstance(candidate.get('latest_upload_evidence_ref'), str)
        and bool(candidate['latest_upload_evidence_ref'].strip())
    )
    oldest_acceptance = probe.get('oldest_acceptance')
    acceptance_at = utc(oldest_acceptance.get('enqueued_at')) if isinstance(oldest_acceptance, dict) else None
    acceptance_exists = acceptance_at is not None and acceptance_at <= now
    completion = probe.get('latest_completion')
    completion_at = utc(completion.get('completed_at')) if isinstance(completion, dict) else None
    completion_valid = completion is None or (
        valid_completion(completion) and completion_at is not None and completion_at <= now
    )

    if not upload_evidence_valid:
        states['whole_lane_stopped'] = _state('unknown', reason='upload_clock_unverified')
    elif not acceptance_exists:
        states['whole_lane_stopped'] = _state('unknown', reason='batch_acceptance_missing')
    elif upload_at < cutoff:
        states['whole_lane_stopped'] = _state('clear')
    elif completion_valid:
        states['whole_lane_stopped'] = (
            _state('stuck', since=cutoff) if completion_at is None or completion_at < cutoff else _state('clear')
        )
    else:
        states['whole_lane_stopped'] = _state('unknown', reason='completion_unverified')

    if probe.get('pending_query_complete') is True:
        pending = probe.get('oldest_pending')
        if pending is None:
            states['orphaned_accepted_backlog'] = _state('clear')
        else:
            pending_at = utc(pending.get('capture_at') or pending.get('enqueued_at'))
            lease_until = pending.get('lease_until')
            lease_at = utc(lease_until)
            has_recent_completion = completion_valid and completion_at is not None and completion_at >= cutoff
            if pending_at is None or pending_at > now or lease_at is None:
                states['orphaned_accepted_backlog'] = _state('unknown', reason='pending_clock_unverified')
            elif lease_at > now:
                states['orphaned_accepted_backlog'] = _state('clear')
            elif pending_at >= cutoff:
                states['orphaned_accepted_backlog'] = _state('clear')
            elif not acceptance_exists:
                states['orphaned_accepted_backlog'] = _state('unknown', reason='batch_acceptance_missing')
            elif not upload_evidence_valid:
                states['orphaned_accepted_backlog'] = _state('unknown', reason='upload_clock_unverified')
            elif upload_at <= pending_at or upload_at < cutoff:
                states['orphaned_accepted_backlog'] = _state('clear')
            elif completion is None or completion_valid and (completion_at is None or completion_at < cutoff):
                states['orphaned_accepted_backlog'] = _state('clear')
            elif not completion_valid:
                states['orphaned_accepted_backlog'] = _state('unknown', reason='completion_unverified')
            elif has_recent_completion and completion_at >= upload_at:
                states['orphaned_accepted_backlog'] = _state('stuck', since=pending_at)
            elif completion_at < upload_at:
                states['orphaned_accepted_backlog'] = _state('clear')
            else:
                states['orphaned_accepted_backlog'] = _state('unknown', reason='completion_unverified')

    custody = candidate.get('custody')
    affected_scope = candidate.get('affected_work_scope')
    if not isinstance(custody, dict) or not isinstance(affected_scope, str):
        states['uploaded_unfinalized'] = _state('unknown', reason='custody_join_missing')
    elif not (
        custody.get('receipt_scope') == affected_scope
        and custody.get('finalization_scope') == affected_scope
        and utc(custody.get('checked_at')) is not None
        and now - timedelta(hours=24) <= utc(custody.get('checked_at'))
        and utc(custody.get('checked_at')) <= now
        and utc(custody.get('receipt_at')) is not None
        and utc(custody.get('receipt_at')) <= now
    ):
        states['uploaded_unfinalized'] = _state('unknown', reason='custody_join_incomplete')
    else:
        receipt_at = utc(custody['receipt_at'])
        final_state = custody.get('finalization_state')
        finalized_at = utc(custody.get('finalized_at'))
        checked_at = utc(custody['checked_at'])
        if final_state == 'completed' and finalized_at is not None and receipt_at <= finalized_at <= checked_at:
            states['uploaded_unfinalized'] = _state('clear')
        elif final_state in VALID_UNFINALIZED_STATES:
            states['uploaded_unfinalized'] = (
                _state('stuck', since=receipt_at) if receipt_at <= cutoff else _state('clear')
            )
        else:
            states['uploaded_unfinalized'] = _state('unknown', reason='finalization_state_unverified')
    return states


def classify_account(candidate: dict[str, Any], probe: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Classify one private candidate; incomplete evidence always stays unknown."""
    mapped = candidate.get('mapping_status') == 'confirmed' and isinstance(candidate.get('uid'), str)
    if not mapped:
        signatures = _unknown_signatures('account_mapping_unknown')
    elif candidate.get('pipeline_scope') != 'batch_v1':
        signatures = _unknown_signatures('pipeline_scope_unknown')
    elif probe is None or probe.get('account_exists') is not True:
        signatures = _unknown_signatures('account_or_query_unavailable')
    else:
        signatures = _signature_states(candidate, probe, now)

    oldest = [utc(value['since']) for value in signatures.values() if value['state'] == 'stuck' and value['since']]
    recovery = None
    if mapped and probe and probe.get('account_exists') is True:
        custody = candidate.get('custody')
        completion = probe.get('latest_completion')
        affected = candidate.get('affected_work_scope')
        signature = candidate.get('affected_signature')
        served_at = utc(candidate.get('case_served_at'))
        finalized_at = utc(custody.get('finalized_at')) if isinstance(custody, dict) else None
        completed_at = utc(completion.get('completed_at')) if isinstance(completion, dict) else None
        checked_at = utc(custody.get('checked_at')) if isinstance(custody, dict) else None
        if (
            isinstance(custody, dict)
            and isinstance(completion, dict)
            and signature in SIGNATURES
            and served_at is not None
            and served_at <= now
            and affected == custody.get('receipt_scope') == custody.get('finalization_scope')
            and completion.get('work_scope') == affected
            and valid_completion(completion)
            and completed_at is not None
            and served_at < completed_at <= now
            and custody.get('finalization_state') == 'completed'
            and finalized_at is not None
            and served_at < finalized_at <= now
            and checked_at is not None
            and now - timedelta(hours=24) <= checked_at
            and finalized_at <= checked_at <= now
            and isinstance(custody.get('evidence_ref'), str)
            and custody['evidence_ref'].strip()
        ):
            recovery = {
                'account': candidate['uid'],
                'signature': signature,
                'affected_work_scope': affected,
                'recovered_at': iso(finalized_at),
                'evidence_ref': custody['evidence_ref'],
            }
    return {
        'account': candidate['account_ref'],
        'mapping': 'confirmed' if mapped else 'unknown',
        'signatures': signatures,
        'oldest_stuck_at': iso(min(oldest)) if oldest else None,
        'recovery': recovery,
    }


def summarize(accounts: list[dict[str, Any]], *, now: datetime, attempts: int, read_ops: int, stop_reason: str | None):
    signatures: dict[str, dict[str, Any]] = {}
    for name in SIGNATURES:
        rows = [account['signatures'][name] for account in accounts]
        stuck = [utc(row['since']) for row in rows if row['state'] == 'stuck' and row.get('since')]
        signatures[name] = {
            'affected_accounts': sum(row['state'] == 'stuck' for row in rows),
            'assessed_accounts': sum(row['state'] in {'clear', 'stuck'} for row in rows),
            'unknown_accounts': sum(row['state'] == 'unknown' for row in rows),
            'oldest_stuck_age_seconds': int(max((now - at).total_seconds() for at in stuck)) if stuck else 0,
        }
    return {
        'schema_version': 1,
        'producer': 'SCA-6004',
        'observed_at': iso(now),
        'valid_until': iso(now + timedelta(hours=24)),
        'window': '48h',
        'attempts': attempts,
        'read_ops': read_ops,
        'stop_reason': stop_reason,
        'complete': stop_reason is None and all(metric['unknown_accounts'] == 0 for metric in signatures.values()),
        'signatures': signatures,
        'accounts': accounts,
    }


def run_pass(
    candidates: list[dict[str, Any]],
    *,
    now: datetime,
    collect: Callable[[str, datetime, float], dict[str, Any]],
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Run at most 160 six-read account probes; stop globally on the first query failure."""
    deadline = monotonic() + MAX_SECONDS
    accounts: list[dict[str, Any]] = []
    attempts = 0
    read_ops = 0
    stop_reason = None
    for candidate in candidates[:MAX_ATTEMPTS]:
        attempts += 1
        probe = None
        if (
            candidate.get('mapping_status') == 'confirmed'
            and candidate.get('pipeline_scope') == 'batch_v1'
            and isinstance(candidate.get('uid'), str)
        ):
            if read_ops + 6 > MAX_READS:
                stop_reason = 'read_budget'
            elif monotonic() >= deadline:
                stop_reason = 'deadline'
            elif stop_reason is None:
                try:
                    probe = collect(candidate['uid'], now, deadline)
                    used = probe.get('read_ops', 6)
                    if type(used) is not int or not 0 <= used <= 6:
                        raise SafeStop('read_budget_deviation')
                    read_ops += used
                except SafeStop as exc:
                    read_ops = min(MAX_READS, read_ops + 6)
                    stop_reason = str(exc)
                except Exception:
                    read_ops = min(MAX_READS, read_ops + 6)
                    stop_reason = 'query_failed'
        result = classify_account(candidate, probe, now)
        accounts.append(result)
        if stop_reason:
            break

    if len(candidates) > MAX_ATTEMPTS:
        stop_reason = stop_reason or 'attempt_cap'
    if len(accounts) < len(candidates):
        for candidate in candidates[len(accounts) :]:
            accounts.append(classify_account(candidate, None, now))
    return summarize(accounts, now=now, attempts=attempts, read_ops=read_ops, stop_reason=stop_reason)


def private_read(path: Path) -> Any:
    try:
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise SafeStop('private_file_required')
        if path.stat().st_size > 1024 * 1024:
            raise SafeStop('private_file_too_large')
        return json.loads(path.read_text(encoding='utf-8'))
    except SafeStop:
        raise
    except Exception:
        raise SafeStop('private_file_unreadable') from None


def validate_watchlist(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, dict) or value.get('schema_version') != 1 or not isinstance(value.get('accounts'), list):
        raise SafeStop('watchlist_schema_invalid')
    accounts = value['accounts']
    if not 1 <= len(accounts) <= MAX_ATTEMPTS:
        raise SafeStop('watchlist_size_out_of_bounds')
    seen = set()
    normalized = []
    for row in accounts:
        if not isinstance(row, dict):
            raise SafeStop('watchlist_schema_invalid')
        ref = row.get('account_ref')
        mapping = row.get('mapping_status')
        if (
            not isinstance(ref, str)
            or not ref.strip()
            or len(ref) > 160
            or ref in seen
            or mapping not in {'confirmed', 'unknown'}
        ):
            raise SafeStop('watchlist_schema_invalid')
        seen.add(ref)
        item = {'account_ref': ref, 'mapping_status': mapping}
        pipeline_scope = row.get('pipeline_scope', 'unknown')
        if pipeline_scope not in {'batch_v1', 'unknown'}:
            raise SafeStop('watchlist_scope_invalid')
        item['pipeline_scope'] = pipeline_scope
        uid = row.get('uid')
        if mapping == 'confirmed':
            if not isinstance(uid, str) or not uid or '/' in uid or len(uid) > 256:
                raise SafeStop('watchlist_mapping_invalid')
            item['uid'] = uid
        elif uid is not None:
            raise SafeStop('watchlist_mapping_invalid')
        scope = row.get('affected_work_scope')
        signature = row.get('affected_signature')
        if scope is not None and (not isinstance(scope, str) or not HEX_SCOPE.fullmatch(scope)):
            raise SafeStop('watchlist_scope_invalid')
        if signature is not None and signature not in SIGNATURES:
            raise SafeStop('watchlist_signature_invalid')
        if bool(scope) != bool(signature):
            raise SafeStop('watchlist_scope_invalid')
        upload_at = utc(row.get('latest_upload_at'))
        upload_checked_at = utc(row.get('upload_checked_at'))
        upload_evidence_ref = row.get('latest_upload_evidence_ref')
        if upload_at is not None:
            item['latest_upload_at'] = iso(upload_at)
        if upload_checked_at is not None:
            item['upload_checked_at'] = iso(upload_checked_at)
        if isinstance(upload_evidence_ref, str) and upload_evidence_ref.strip():
            item['latest_upload_evidence_ref'] = upload_evidence_ref
        if scope:
            served_at = utc(row.get('case_served_at'))
            if served_at is None:
                raise SafeStop('watchlist_scope_invalid')
            item['affected_work_scope'] = scope
            item['case_served_at'] = iso(served_at)
        if signature:
            item['affected_signature'] = signature
        custody = row.get('custody')
        if isinstance(custody, dict):
            receipt_at = utc(custody.get('receipt_at'))
            finalized_at = utc(custody.get('finalized_at'))
            checked_at = utc(custody.get('checked_at'))
            finalization_state = custody.get('finalization_state')
            item['custody'] = {
                'receipt_scope': (
                    custody.get('receipt_scope')
                    if isinstance(custody.get('receipt_scope'), str) and HEX_SCOPE.fullmatch(custody['receipt_scope'])
                    else None
                ),
                'finalization_scope': (
                    custody.get('finalization_scope')
                    if isinstance(custody.get('finalization_scope'), str)
                    and HEX_SCOPE.fullmatch(custody['finalization_scope'])
                    else None
                ),
                'receipt_at': iso(receipt_at) if receipt_at else None,
                'finalization_state': (
                    finalization_state
                    if isinstance(finalization_state, str)
                    and finalization_state in VALID_UNFINALIZED_STATES | {'completed'}
                    else None
                ),
                'finalized_at': iso(finalized_at) if finalized_at else None,
                'checked_at': iso(checked_at) if checked_at else None,
                'evidence_ref': (
                    custody.get('evidence_ref')
                    if isinstance(custody.get('evidence_ref'), str) and custody['evidence_ref'].strip()
                    else None
                ),
            }
        normalized.append(item)
    return normalized


def validate_preflight(value: Any, candidates: list[dict[str, Any]], *, now: datetime) -> dict[str, Any]:
    """Validate the independent run-eligibility receipt; it is not a case observation."""
    if not isinstance(value, dict) or value.get('schema_version') != 1 or value.get('source') != 'SCA-4936':
        raise SafeStop('custody_evidence_invalid')
    checked = utc(value.get('checked_at'))
    receipt_at = utc(value.get('receipt_at'))
    finalized_at = utc(value.get('finalized_at'))
    scope = value.get('affected_work_scope')
    evidence_ref = value.get('evidence_ref')
    candidate = next((row for row in candidates if row.get('account_ref') == value.get('account_ref')), None)
    if (
        checked is None
        or not now - timedelta(hours=24) <= checked <= now
        or receipt_at is None
        or finalized_at is None
        or finalized_at < receipt_at
        or not isinstance(scope, str)
        or not HEX_SCOPE.fullmatch(scope)
        or not isinstance(evidence_ref, str)
        or not evidence_ref.strip()
        or candidate is None
        or candidate.get('mapping_status') != 'confirmed'
        or candidate.get('pipeline_scope') != 'batch_v1'
        or hashlib.sha256(candidate['uid'].encode()).hexdigest() != value.get('uid_sha256')
        or candidate.get('affected_work_scope') != scope
        or candidate.get('affected_signature') not in SIGNATURES
        or value.get('receipt_scope') != scope
        or value.get('finalization_scope') != scope
        or value.get('finalization_state') != 'completed'
        or receipt_at > checked
        or finalized_at > checked
    ):
        raise SafeStop('custody_evidence_mismatch')
    return {
        'account_ref': candidate['account_ref'],
        'receipt_scope': scope,
        'finalization_scope': scope,
        'receipt_at': iso(receipt_at),
        'finalization_state': 'completed',
        'finalized_at': iso(finalized_at),
        'checked_at': iso(checked),
        'evidence_ref': evidence_ref,
    }


def prepare_candidates(watchlist: Any, preflight: Any, *, now: datetime) -> list[dict[str, Any]]:
    """Validate run eligibility while preserving each candidate's own custody observation."""
    candidates = validate_watchlist(watchlist)
    validate_preflight(preflight, candidates, now=now)
    return candidates


class ReadBudget:
    def __init__(self, *, deadline: float, monotonic: Callable[[], float]):
        self.deadline = deadline
        self.monotonic = monotonic
        self.read_ops = 0

    def call(self, operation: Callable[[float], Any]) -> Any:
        remaining = min(20.0, self.deadline - self.monotonic())
        if remaining <= 0:
            raise SafeStop('deadline')
        if self.read_ops >= MAX_READS:
            raise SafeStop('read_budget')
        self.read_ops += 1
        try:
            return operation(remaining)
        except Exception:
            raise SafeStop('query_failed') from None


def collect_account(
    client: Any, uid: str, now: datetime, deadline: float, *, monotonic=time.monotonic
) -> dict[str, Any]:
    """Execute the six bounded, existing-index reads for one confirmed account."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    budget = ReadBudget(deadline=deadline, monotonic=monotonic)
    user_ref = client.collection('users').document(uid)
    user = budget.call(lambda timeout: user_ref.get(timeout=timeout, retry=None, field_paths=['created_at']))
    if not getattr(user, 'exists', False):
        return {'account_exists': False, 'read_ops': budget.read_ops}

    jobs = client.collection('batch_pipeline_prod_jobs')
    owner_key = hashlib.sha256(uid.encode()).hexdigest()
    pending_query = jobs.where(filter=FieldFilter('owner_key', '==', owner_key)).where(
        filter=FieldFilter('merge_pending', '==', True)
    )
    merge_count = budget.call(lambda timeout: pending_query.limit(MAX_COUNT).count().get(timeout=timeout, retry=None))
    processing_query = user_ref.collection('sync_content_ledger').where(
        filter=FieldFilter('status', '==', 'processing')
    )
    processing_count = budget.call(
        lambda timeout: processing_query.limit(MAX_COUNT).count().get(timeout=timeout, retry=None)
    )
    completed_query = (
        user_ref.collection('sync_content_ledger')
        .where(filter=FieldFilter('status', '==', 'completed'))
        .order_by('completed_at', direction='DESCENDING')
        .select(
            [
                'status',
                'job_id',
                'completed_at',
                'result.failed_segments',
                'result.total_segments',
                'result.errors',
                'result.outcome',
                'result.held_audio',
            ]
        )
        .limit(1)
    )
    completed_rows = budget.call(lambda timeout: completed_query.get(timeout=timeout, retry=None))
    oldest_acceptance_query = (
        jobs.where(filter=FieldFilter('owner_id', '==', uid)).order_by('enqueued_at').select(['enqueued_at']).limit(1)
    )
    oldest_acceptance_rows = budget.call(lambda timeout: oldest_acceptance_query.get(timeout=timeout, retry=None))
    oldest_pending_query = (
        pending_query.order_by('capture_at')
        .select(['state', 'capture_at', 'enqueued_at', 'lease_until', 'fresh_capture'])
        .limit(1)
    )
    oldest_rows = budget.call(lambda timeout: oldest_pending_query.get(timeout=timeout, retry=None))

    def row(snapshot: Any) -> dict[str, Any]:
        return snapshot.to_dict() or {}

    pending_count = _count_value(merge_count)
    if (pending_count == 0) != (not oldest_rows):
        raise SafeStop('query_result_inconsistent')

    latest = None
    if completed_rows:
        latest = row(completed_rows[0])
        latest['work_scope'] = scope_for(uid, completed_rows[0].id)
    return {
        'account_exists': True,
        'acceptance_query_complete': True,
        'completion_query_complete': True,
        'pending_query_complete': True,
        'oldest_acceptance': row(oldest_acceptance_rows[0]) if oldest_acceptance_rows else None,
        'latest_completion': latest,
        'oldest_pending': row(oldest_rows[0]) if oldest_rows else None,
        'pending_merge_count_up_to_500': pending_count,
        'processing_count_up_to_500': _count_value(processing_count),
        'read_ops': budget.read_ops,
    }


def _count_value(response: Any) -> int:
    try:
        value = int(response[0][0].value)
    except (IndexError, TypeError, ValueError, AttributeError):
        raise SafeStop('query_result_invalid') from None
    return min(MAX_COUNT, max(0, value))


def ensure_private_dir(path: Path) -> None:
    try:
        if path.is_symlink():
            raise SafeStop('private_output_directory_invalid')
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink() or stat.S_IMODE(path.stat().st_mode) != 0o700:
            raise SafeStop('private_output_directory_permissions')
    except SafeStop:
        raise
    except Exception:
        raise SafeStop('private_output_directory_unavailable') from None


def reserve_daily_pass(output_dir: Path, now: datetime) -> None:
    marker = output_dir / f'.sca-6004-{now.date().isoformat()}.reserved'
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write('reserved\n')
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise SafeStop('daily_pass_already_reserved') from None
    except Exception:
        raise SafeStop('daily_pass_reservation_failed') from None


def _atomic_private_write(path: Path, payload: bytes) -> None:
    temp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except Exception:
        try:
            temp.unlink()
        except OSError:
            pass
        raise SafeStop('private_output_write_failed') from None


def write_outputs(output_dir: Path, report: dict[str, Any], basis_version: int) -> None:
    recovery = {
        'schema_version': 1,
        'producer': 'SCA-6004',
        'observed_at': report['observed_at'],
        'valid_until': report['valid_until'],
        'observations': [row['recovery'] for row in report['accounts'] if row.get('recovery')],
    }
    private_accounts = {
        **report,
        'accounts': [
            {
                **{key: value for key, value in row.items() if key != 'recovery'},
                'recovery_observed': bool(row['recovery']),
            }
            for row in report['accounts']
        ],
    }
    aggregate = [
        f"generated: {report['observed_at']}",
        'window: last 48 hours',
        f'basis_version: {basis_version}',
        f"valid_until: {report['valid_until']}",
        f'producer: {PRODUCER}',
        f"coverage: {'complete' if report['complete'] else 'incomplete'}",
        '',
        '| Signature | Affected | Assessed | Unknown | Oldest stuck age (hours) |',
        '|---|---:|---:|---:|---:|',
    ]
    for name, label in SIGNATURES.items():
        metric = report['signatures'][name]
        hours = metric['oldest_stuck_age_seconds'] / 3600
        aggregate.append(
            f"| {name.replace('_', ' ')} | {metric['affected_accounts']} | {metric['assessed_accounts']} "
            f"| {metric['unknown_accounts']} | {hours:.1f} |"
        )
    aggregate.extend(['', f"Read operations reserved: {report['read_ops']} / {MAX_READS}."])
    if report.get('stop_reason'):
        aggregate.append(f"Pass stopped: {report['stop_reason']}.")
    _atomic_private_write(output_dir / 'current.md', ('\n'.join(aggregate) + '\n').encode())
    _atomic_private_write(output_dir / 'accounts.json', json.dumps(private_accounts, indent=2, sort_keys=True).encode())
    _atomic_private_write(output_dir / 'sca-6004.json', json.dumps(recovery, indent=2, sort_keys=True).encode())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--watchlist', required=True)
    parser.add_argument('--preflight-evidence', required=True)
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    try:
        if args.project != PROJECT:
            raise SafeStop('production_project_required')
        if os.environ.get('GCP_AGENT_TIER') != 'ro-prod' or not os.environ.get('GOOGLE_APPLICATION_CREDENTIALS'):
            raise SafeStop('ro_prod_identity_required')
        basis = json.loads(BASIS_PATH.read_text(encoding='utf-8'))
        if type(basis.get('version')) is not int:
            raise SafeStop('basis_invalid')
        candidates = prepare_candidates(
            private_read(Path(args.watchlist)),
            private_read(Path(args.preflight_evidence)),
            now=now,
        )
        output_dir = Path(args.output_dir)
        ensure_private_dir(output_dir)
        reserve_daily_pass(output_dir, now)

        from google.cloud import firestore

        client = firestore.Client(project=PROJECT, database=operator_firestore_database(PROJECT))
        if getattr(client, 'project', None) != PROJECT:
            raise SafeStop('firestore_project_mismatch')
        start = time.monotonic()

        def collect(uid: str, observed_at: datetime, _deadline: float):
            return collect_account(client, uid, observed_at, start + MAX_SECONDS)

        report = run_pass(candidates, now=now, collect=collect)
        write_outputs(output_dir, report, basis['version'])
        print(
            f"SCA-6004 complete attempts={report['attempts']} reads={report['read_ops']} "
            f"unknown={sum(item['unknown_accounts'] for item in report['signatures'].values())}"
        )
        return 0 if report['complete'] else 1
    except SafeStop as exc:
        print(f'SCA-6004 stopped: {exc}', file=sys.stderr)
        return 2
    except Exception:
        # Provider errors and JSON decoder messages can include private paths or IDs.
        print('SCA-6004 stopped: internal_error', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
