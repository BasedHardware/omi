"""Server-owned Waiting Room state. A later visit can never undo an ownership signal."""

from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud.firestore import transactional

from database._client import get_firestore_client, run_transactional
from database.conversation_effect_fence import require_active_account

DELAY = timedelta(hours=24)
WINDOW = timedelta(hours=1)


def record_visit(uid: str, action: str, *, enroll: bool, firestore_client: Any = None) -> None:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid)
    now = datetime.now(timezone.utc)

    @transactional
    def record(transaction):
        require_active_account(transaction, client, uid)
        user = ref.get(transaction=transaction).to_dict() or {}
        if user.get('waiting_room_owner'):
            return
        fields: dict[str, Any]
        if action != 'entered':
            fields = {'waiting_room_owner': action}
        elif 'waiting_room_entered_at' not in user:
            fields = {'waiting_room_entered_at': now}
            if enroll:
                fields['waiting_room_due_at'] = now + DELAY
        else:
            return
        transaction.set(ref, fields, merge=True)

    run_transactional(client, record)


def take_due(uid: str, now: datetime, *, firestore_client: Any) -> dict | None:
    """Consume the single dispatch opportunity before any external call, even for a holdout."""
    ref = firestore_client.collection('users').document(uid)

    @transactional
    def take(transaction):
        require_active_account(transaction, firestore_client, uid)
        user = ref.get(transaction=transaction).to_dict() or {}
        due = user.get('waiting_room_due_at')
        if not due or not now - WINDOW < due <= now or user.get('waiting_room_entered_at') != due - DELAY:
            return None
        transaction.update(ref, {'waiting_room_due_at': None})
        return user

    return run_transactional(firestore_client, take)
