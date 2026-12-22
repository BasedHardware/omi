"""Non-destructively regenerate mixed daily summaries after pre-pairing quarantine.

Archives each original mixed ``users/{uid}/daily_summaries/{summary_id}`` document
into ``users/{uid}/pre_pairing_quarantine_archives/{summary_id}`` (held under
``pre_pairing_quarantine_hold=true``, auto-swept on account deletion) before
silently regenerating from remaining non-quarantined buyer conversations with zero
pushes and zero user quota debit. If zero eligible buyer conversations remain,
non-destructively hides the summary with quarantine hold flags instead of deleting.

Dry-run by default; pass ``--apply`` to write. Prints only aggregate counts and
hashed non-PII prefixes (never raw UIDs or summary content).

    python scripts/regenerate_quarantined_mixed_daily_summaries.py --manifest-path /path/to/manifest.json
    python scripts/regenerate_quarantined_mixed_daily_summaries.py --manifest-gcs gs://bucket/path.json --apply
    python scripts/regenerate_quarantined_mixed_daily_summaries.py --manifest-env REGEN_MANIFEST_JSON --apply
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, time, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import pytz

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database import conversations as conversations_db  # noqa: E402
from database import daily_summaries as daily_summaries_db  # noqa: E402
from database import notifications as notification_db  # noqa: E402
from database._client import get_firestore_client  # noqa: E402
from models.pre_pairing_quarantine import (  # noqa: E402
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
    is_pre_pairing_quarantined,
)
from utils.conversations.factory import deserialize_conversations  # noqa: E402
from utils.conversations.relevance_content import exclude_from_derived  # noqa: E402
from utils.daily_summary_validation import require_daily_summary  # noqa: E402
from utils.llm import external_integrations as ext_llm  # noqa: E402
from utils.memory.learned_today import memories_learned_payload  # noqa: E402
from utils.other import notifications as notifications_util  # noqa: E402
from utils.other import recap_window  # noqa: E402

ARCHIVE_SUBCOLLECTION = 'pre_pairing_quarantine_archives'
ARCHIVE_REASON = 'pre_account_untrusted_capture_mixed_recap_regen'
PRESERVED_METADATA_FIELDS = ('id', 'date', 'created_at', 'visibility', 'notification_delivery_completed')


def _hash_prefix(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:12]


def _has_active_legal_hold(client: Any, uid: str) -> bool:
    hold_snap = client.collection('legal_holds').document(uid).get()
    if getattr(hold_snap, 'exists', False):
        data = hold_snap.to_dict() or {}
        if bool(data.get('active', True)):
            return True
    user_snap = client.collection('users').document(uid).get(field_paths=['legal_hold', 'legal_hold_active'])
    if getattr(user_snap, 'exists', False):
        udata = user_snap.to_dict() or {}
        if bool(udata.get('legal_hold')) or bool(udata.get('legal_hold_active')):
            return True
    return False


def _day_window_utc(uid: str, date_str: str) -> Tuple[datetime, datetime]:
    target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    tz_name = notification_db.get_user_time_zone(uid)
    if tz_name:
        try:
            user_tz = pytz.timezone(tz_name)
            start_local = user_tz.localize(datetime.combine(target_date, time.min))
            end_local = user_tz.localize(datetime.combine(target_date, time.max))
            return start_local.astimezone(pytz.utc), end_local.astimezone(pytz.utc)
        except Exception:
            pass
    return (
        datetime.combine(target_date, time.min).replace(tzinfo=pytz.utc),
        datetime.combine(target_date, time.max).replace(tzinfo=pytz.utc),
    )


def _archive_original_summary(
    client: Any, uid: str, summary_id: str, original: Mapping[str, Any], now: datetime
) -> str:
    archive_ref = client.collection('users').document(uid).collection(ARCHIVE_SUBCOLLECTION).document(summary_id)
    existing = archive_ref.get()
    if not getattr(existing, 'exists', False):
        archive_ref.set(
            {
                'archived_from': daily_summaries_db.DAILY_SUMMARIES_COLLECTION,
                'archived_at': now,
                'original_summary_id': summary_id,
                'date': original.get('date'),
                QUARANTINE_FIELD: True,
                QUARANTINE_HOLD_FIELD: True,
                'home_hidden_reason': QUARANTINE_REASON,
                'archive_reason': ARCHIVE_REASON,
                'original_document': dict(original),
            }
        )
        verify = archive_ref.get()
        if not getattr(verify, 'exists', False):
            raise RuntimeError(f'archive_write_unverified summary={summary_id[:12]}')
    return f'users/<uid>/{ARCHIVE_SUBCOLLECTION}/{summary_id[:12]}'


def _hide_summary_non_destructively(client: Any, uid: str, summary_id: str) -> None:
    ref = (
        client.collection('users')
        .document(uid)
        .collection(daily_summaries_db.DAILY_SUMMARIES_COLLECTION)
        .document(summary_id)
    )
    ref.update(
        {
            QUARANTINE_FIELD: True,
            QUARANTINE_HOLD_FIELD: True,
            'hidden': True,
            'home_hidden_reason': QUARANTINE_REASON,
        }
    )


def _clean_window_kept(uid: str, window_kept: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not window_kept:
        return None
    cleaned = dict(window_kept)
    carry = list(cleaned.get('carry_conversation_ids') or [])
    if carry:
        fetched = conversations_db.get_conversations_by_id(uid, carry) or []
        quarantined_ids = {str(row.get('id')) for row in fetched if is_pre_pairing_quarantined(row)}
        cleaned['carry_conversation_ids'] = [cid for cid in carry if cid not in quarantined_ids]
    return cleaned


@contextmanager
def _bypass_user_llm_quota():
    original = ext_llm.require_generated_compute
    ext_llm.require_generated_compute = lambda *_args, **_kwargs: None
    try:
        yield
    finally:
        ext_llm.require_generated_compute = original


def _eligible_buyer_conversations(
    uid: str,
    summary: Mapping[str, Any],
    date_str: str,
) -> Tuple[datetime, datetime, Optional[Dict[str, Any]], List[Any]]:
    window_kept = recap_window.stored_window(dict(summary))
    if window_kept:
        start_utc, end_utc, raw_rows = recap_window.regenerate_inputs(uid, dict(summary))
    else:
        start_utc, end_utc = _day_window_utc(uid, date_str)
        raw_rows, _carry = recap_window.read_window_conversations(uid, start_utc, end_utc, [])

    filtered_raw = [
        row
        for row in raw_rows
        if isinstance(row, Mapping)
        and not is_pre_pairing_quarantined(row)
        and not row.get('deleted', False)
        and not row.get('is_locked', False)
    ]
    conversations = deserialize_conversations(filtered_raw)
    conversations = [c for c in conversations if not exclude_from_derived(uid, c, consumer='daily_summary')]
    if not any(c.transcript_segments for c in conversations if not c.discarded):
        return start_utc, end_utc, window_kept, []
    conversations = notifications_util.bound_daily_summary_conversations(uid, date_str, conversations)
    if not any(notifications_util.conversation_has_summary_content(c) for c in conversations if not c.discarded):
        return start_utc, end_utc, window_kept, []
    return start_utc, end_utc, window_kept, conversations


def regenerate_mixed_daily_summaries(
    targets: Sequence[Mapping[str, Any]],
    *,
    client: Any = None,
    apply: bool = False,
    now: Optional[datetime] = None,
    generator: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Archive and silently regenerate mixed daily summaries without deleting any user data."""
    fs = client if client is not None else get_firestore_client()
    now_utc = now or datetime.now(timezone.utc)
    generate_fn = generator if generator is not None else ext_llm.generate_comprehensive_daily_summary

    receipt: Dict[str, Any] = {
        'mode': 'apply' if apply else 'dry_run',
        'timestamp': now_utc.isoformat(),
        'archive_collection': f'users/<uid>/{ARCHIVE_SUBCOLLECTION}/<summary_id>',
        'targets_total': len(targets),
        'legal_hold_skipped': 0,
        'missing_skipped': 0,
        'already_hidden_skipped': 0,
        'visibility_shared_count': 0,
        'archived_count': 0,
        'regenerated_count': 0,
        'hidden_fallback_count': 0,
        'errors_count': 0,
        'items': [],
    }

    for target in targets:
        uid = str(target.get('uid') or '').strip()
        summary_id = str(target.get('summary_id') or target.get('ds_id') or '').strip()
        if not uid or not summary_id:
            receipt['errors_count'] += 1
            continue

        acct_hash = _hash_prefix(uid)
        summary_prefix = summary_id[:12]

        if _has_active_legal_hold(fs, uid):
            receipt['legal_hold_skipped'] += 1
            receipt['items'].append({'acct': acct_hash, 'summary': summary_prefix, 'outcome': 'skipped_legal_hold'})
            continue

        ref = (
            fs.collection('users')
            .document(uid)
            .collection(daily_summaries_db.DAILY_SUMMARIES_COLLECTION)
            .document(summary_id)
        )
        snap = ref.get()
        if not getattr(snap, 'exists', False):
            receipt['missing_skipped'] += 1
            receipt['items'].append({'acct': acct_hash, 'summary': summary_prefix, 'outcome': 'skipped_missing'})
            continue

        original = snap.to_dict() or {}
        if is_pre_pairing_quarantined(original) or original.get('hidden') is True:
            receipt['already_hidden_skipped'] += 1
            receipt['items'].append({'acct': acct_hash, 'summary': summary_prefix, 'outcome': 'skipped_already_hidden'})
            continue

        date_str = str(original.get('date') or target.get('date') or '').strip()
        is_shared = original.get('visibility') == 'shared'
        if is_shared:
            receipt['visibility_shared_count'] += 1
            receipt['items'].append(
                {
                    'acct': acct_hash,
                    'summary': summary_prefix,
                    'date': date_str,
                    'visibility_shared': True,
                    'outcome': 'skipped_shared',
                }
            )
            continue

        try:
            start_utc, end_utc, window_kept, eligible = _eligible_buyer_conversations(uid, original, date_str)
            cleaned_window = _clean_window_kept(uid, window_kept)

            if not eligible:
                if apply:
                    _archive_original_summary(fs, uid, summary_id, original, now_utc)
                    receipt['archived_count'] += 1
                    _hide_summary_non_destructively(fs, uid, summary_id)
                receipt['hidden_fallback_count'] += 1
                receipt['items'].append(
                    {
                        'acct': acct_hash,
                        'summary': summary_prefix,
                        'date': date_str,
                        'visibility_shared': is_shared,
                        'eligible_convs': 0,
                        'outcome': 'hidden_fallback' if apply else 'would_hide_fallback',
                    }
                )
                continue

            if not apply:
                receipt['regenerated_count'] += 1
                receipt['items'].append(
                    {
                        'acct': acct_hash,
                        'summary': summary_prefix,
                        'date': date_str,
                        'visibility_shared': is_shared,
                        'eligible_convs': len(eligible),
                        'outcome': 'would_regenerate',
                    }
                )
                continue

            # Guardrail #1: Archive original verbatim BEFORE any overwrite.
            _archive_original_summary(fs, uid, summary_id, original, now_utc)
            receipt['archived_count'] += 1

            # Guardrail #3 & #4: Regenerate silently with zero quota debit and quarantined rows excluded.
            with _bypass_user_llm_quota():
                learned = memories_learned_payload(uid, eligible, start_utc, end_utc)
                new_data = generate_fn(
                    uid,
                    eligible,
                    date_str,
                    start_utc,
                    end_utc,
                    memories_learned=learned,
                )

            if not new_data:
                _hide_summary_non_destructively(fs, uid, summary_id)
                receipt['hidden_fallback_count'] += 1
                receipt['items'].append(
                    {
                        'acct': acct_hash,
                        'summary': summary_prefix,
                        'date': date_str,
                        'visibility_shared': is_shared,
                        'eligible_convs': len(eligible),
                        'outcome': 'hidden_fallback_empty_gen',
                    }
                )
                continue

            # Guardrail #4: Preserve metadata fields & cleaned window fields; zero pushes.
            for field in PRESERVED_METADATA_FIELDS:
                if field in original:
                    new_data[field] = original[field]
            new_data['id'] = summary_id
            new_data['date'] = date_str
            new_data['regenerated_at'] = now_utc.isoformat()
            if cleaned_window:
                new_data.update(cleaned_window)

            require_daily_summary({**new_data, 'id': summary_id}, uid=uid, operation='quarantine_mixed_regenerate')
            daily_summaries_db.update_daily_summary(uid, summary_id, new_data)
            receipt['regenerated_count'] += 1
            receipt['items'].append(
                {
                    'acct': acct_hash,
                    'summary': summary_prefix,
                    'date': date_str,
                    'visibility_shared': is_shared,
                    'eligible_convs': len(eligible),
                    'new_total_convs': (new_data.get('stats') or {}).get('total_conversations'),
                    'outcome': 'regenerated',
                }
            )
        except Exception as exc:
            receipt['errors_count'] += 1
            receipt['items'].append(
                {
                    'acct': acct_hash,
                    'summary': summary_prefix,
                    'date': date_str,
                    'outcome': 'error',
                    'error_type': type(exc).__name__,
                }
            )

    return receipt


def _read_gcs_text(gcs_uri: str) -> str:
    if not gcs_uri.startswith('gs://'):
        raise ValueError(f'Expected gs:// URI, got {gcs_uri!r}')
    bucket_name, sep, blob_name = gcs_uri[len('gs://') :].partition('/')
    if not sep or not bucket_name or not blob_name:
        raise ValueError(f'Invalid GCS URI: {gcs_uri!r}')
    from google.cloud import storage

    client = storage.Client()
    return client.bucket(bucket_name).blob(blob_name).download_as_text(encoding='utf-8')


def _load_targets(
    manifest_path: Optional[str],
    manifest_env: Optional[str],
    manifest_gcs: Optional[str] = None,
) -> List[Dict[str, Any]]:
    raw_text: Optional[str] = None
    if manifest_path:
        raw_text = Path(manifest_path).read_text(encoding='utf-8')
    elif manifest_gcs:
        raw_text = _read_gcs_text(manifest_gcs)
    elif manifest_env:
        raw_text = os.getenv(manifest_env)
    if not raw_text:
        raise ValueError(
            'Provide --manifest-path, --manifest-gcs, or --manifest-env pointing to a JSON target manifest'
        )
    parsed = json.loads(raw_text)
    if isinstance(parsed, dict) and isinstance(parsed.get('items'), list):
        return list(parsed['items'])
    if isinstance(parsed, list):
        return list(parsed)
    raise ValueError('Manifest must be a JSON list or an object with an "items" list')


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Archive and silently regenerate mixed daily summaries.')
    parser.add_argument('--manifest-path', help='Path to JSON manifest of {uid, summary_id, date} targets.')
    parser.add_argument('--manifest-gcs', help='gs://bucket/path URI to JSON manifest of targets.')
    parser.add_argument('--manifest-env', help='Env var containing JSON manifest of targets.')
    parser.add_argument('--apply', action='store_true', help='Apply archive + regeneration writes (default dry-run).')
    args = parser.parse_args(list(argv) if argv is not None else None)

    targets = _load_targets(args.manifest_path, args.manifest_env, args.manifest_gcs)
    receipt = regenerate_mixed_daily_summaries(targets, apply=args.apply)
    print(json.dumps(receipt, indent=2))
    return 1 if receipt['errors_count'] > 0 else 0


if __name__ == '__main__':
    raise SystemExit(main())
