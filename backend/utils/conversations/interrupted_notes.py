"""Resume a parked Go notes completion under its durable Python custody binding."""

from contextlib import contextmanager

from google.cloud import firestore
import httpx

from database._client import get_data_plane_firestore_client
from database.conversation_effect_fence import require_active_account
from models.finalization_owner import CUSTODY_FIELD
from utils.llm.finalization_notes_operation import (
    HandedBackNotes,
    NotesHandbackUnavailable,
    handed_back_notes,
    notes_v2_operation_id,
)
from utils.llm.gateway_client import get_llm_gateway_base_url, llm_gateway_headers
from utils.llm.idempotency_request import NOTES_V2_ROUTE


def _lookup(uid: str, operation_id: str, *, allow_absent: bool = False) -> str | None:
    headers = llm_gateway_headers()
    if not headers.get('Authorization'):
        raise NotesHandbackUnavailable('notes receipt client unavailable')
    headers['X-Omi-User-Uid'] = uid
    headers['X-Omi-Request-Id'] = operation_id
    try:
        response = httpx.get(
            get_llm_gateway_base_url() + NOTES_V2_ROUTE + '/' + operation_id,
            headers=headers,
            timeout=10,
            follow_redirects=False,
        )
        if allow_absent and response.status_code == 404 and response.json()['error']['code'] == 'idempotency_not_found':
            return None
        if response.status_code != 200 or response.headers.get('X-Omi-Idempotency-Key') != operation_id:
            raise NotesHandbackUnavailable('notes receipt is not committed')
        choice = response.json()['choices'][0]
        message = choice['message']
        text = message.get('content')
        if (
            not isinstance(text, str)
            or not text.strip()
            or message.get('refusal')
            or choice.get('finish_reason') in ('length', 'content_filter')
        ):
            raise NotesHandbackUnavailable('notes receipt is unusable')
        return text
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        raise NotesHandbackUnavailable('notes receipt lookup failed') from error


@contextmanager
def resume_interrupted_notes(uid: str, conversation_id: str, source: dict):
    custody = source.get(CUSTODY_FIELD)
    if not isinstance(custody, dict) or 'interrupted_notes_receipt' not in custody:
        yield
        return

    snapshot = HandedBackNotes.from_row(uid, conversation_id, source)
    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    ref = user.collection('conversations').document(conversation_id)

    @firestore.transactional
    def read_binding(tx):
        require_active_account(tx, client, uid)
        if user.collection('deleted_conversations').document(conversation_id).get(transaction=tx).exists:
            raise NotesHandbackUnavailable('notes source deleted')
        current = HandedBackNotes.from_row(uid, conversation_id, ref.get(transaction=tx).to_dict() or {})
        if current != snapshot:
            raise NotesHandbackUnavailable('notes handback source changed')
        return current

    def validate():
        return read_binding(client.transaction())

    binding = validate()
    same_revision = binding.source_revision == binding.submitted_revision
    prior = _lookup(uid, binding.operation_id) if same_revision or not binding.reconciled else None
    if same_revision:
        text = prior
    else:
        key = notes_v2_operation_id(binding.job_id, binding.source_revision)
        text = _lookup(uid, key, allow_absent=True)
    with handed_back_notes(binding, text, validate):
        yield
