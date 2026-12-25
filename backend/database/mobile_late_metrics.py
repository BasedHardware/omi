"""Aggregate observations only. No counter is an admission, a receipt or authority to charge."""

from datetime import datetime
import math

from prometheus_client import Counter

from config import mobile_late_upload
from config.record_wal_identity import valid_digest
from database.sync_content_documents import sync_content_document

EVENTS = Counter('omi_batch_pipeline_mobile_late_events_total', 'Committed late mobile upload stages', ['stage'])


def observe(stage: str) -> None:
    try:
        if mobile_late_upload.enabled():
            EVENTS.labels(stage=stage).inc()
    except Exception:
        pass  # The transaction already committed.


def usage_evidence(ledger: dict) -> str:
    """Reconcile one completed page. Excess is not proof of a second debit."""
    billed = ledger.get('allowance_billed_seconds')
    seconds = ledger.get('usage_committed_seconds')
    if not (
        isinstance(ledger.get('usage_committed_at'), datetime)
        and type(billed) is int
        and billed >= 0
        and isinstance(seconds, (int, float))
        and not isinstance(seconds, bool)
        and math.isfinite(seconds)
        and seconds >= 0
    ):
        return 'page_usage_unknown'
    if billed > int(seconds):
        return 'page_usage_excess'
    return 'page_usage_billed' if billed else 'page_usage_unbilled'


_FIELDS = [
    'mobile_late_claim',
    'mobile_late_upload',
    'conversation_id',
    'lifecycle_phase',
    'listen_producer_token',
    'job_id',
    'status',
    'usage_committed_at',
    'usage_committed_seconds',
    'allowance_billed_seconds',
]


def observe_page(client, pending, current, ledger, content) -> None:
    """One bounded read after page CAS. Never read transcript, audio or payment data."""
    if not mobile_late_upload.enabled():
        return
    try:
        uid, cid = pending['owner_id'], pending['conversation_id']
        sid = (current.get('external_data') or {}).get('recording_session_id')
        source = current['record_retry_partial'].get('content_id')
        if not sid or not cid:
            return
        first = pending['partial_run']['generation'] == 1 and pending['partial_run']['page'] == 0
        usage = usage_evidence(ledger)
        session_ref = client.collection('users').document(uid).collection('recording_sessions').document(sid)
        refs = [session_ref]
        # Only the initial page is compared with the original upload. Two paid
        # receipts flag a reconciliation risk, not proof of identical charged seconds.
        if first and usage == 'page_usage_billed' and valid_digest(source) and source != content:
            refs.append(sync_content_document(client, uid, source))
        rows = {
            s.reference.path: s.to_dict() or {}
            for s in client.get_all(refs, field_paths=_FIELDS, retry=None, timeout=2)
        }
        session = rows.get(session_ref.path, {})
        # Only late registration clears both fields explicitly in the coordinator transaction.
        if not (
            session.get('mobile_late_claim', False) is None
            and session.get('mobile_late_upload', False) is None
            and session.get('conversation_id') == cid
            and session.get('lifecycle_phase') == 'completed'
            and session.get('listen_producer_token')
            and session['listen_producer_token'] == (current.get('listen_batch_producer') or {}).get('token')
        ):
            return
        if ledger.get('status') != 'completed' or ledger.get('job_id') != 'bp_' + content:
            observe('page_receipt_unknown')
            return
        observe(usage)
        if first and usage == 'page_usage_billed':
            original = rows.get(refs[1].path, {}) if len(refs) == 2 else {}
            both = (
                original.get('status') == 'completed'
                and original.get('job_id') == 'bp_' + source
                and usage_evidence(original) == 'page_usage_billed'
            )
            observe('source_also_billed_risk' if both else 'source_debit_unconfirmed')
        result = ledger.get('result') or {}
        # Registration itself sets has_content. Only a committed live projection
        # increments record_projection_revision and derives has_content from segments.
        revision = current.get('record_projection_revision')
        if (
            type(revision) is int
            and revision > 0
            and current.get('has_content') is True
            and not current.get('deleted')
            and not current.get('discarded')
            and not current.get('sync_merged_into')
            and not result.get('reason_code')
            and result.get('outcome') == 'success'
            and cid in (result.get('updated_memories') or [])
        ):
            observe('first_page_text' if first else 'later_page_text')
        elif first:
            observe(
                'first_page_silence' if result.get('outcome') == 'expected_silence' else 'first_page_text_unconfirmed'
            )
    except Exception:
        observe('page_observation_failed')
