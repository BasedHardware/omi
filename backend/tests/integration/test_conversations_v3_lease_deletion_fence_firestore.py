"""Firestore emulator proof for the account-deletion fence on conversations_v3_leases.

Owns integration coverage verifying against a real Firestore transaction that ``leases.acquire``
and ``leases.acquire_observed`` never create ``users/{uid}/conversation_v3_leases/{key}`` when
``account_deletions/{uid}`` blocks access, and allow claims once restored or absent.
"""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import conversations_v3_leases as leases
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from utils.conversations.v3 import Conflict

pytestmark = pytest.mark.integration


@pytest.fixture
def client():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    return firestore.Client(project=f'demo-v3-lease-fence-{uuid4().hex[:12]}', credentials=AnonymousCredentials())


def test_emulator_lease_acquire_refuses_completed_and_pending_deletion_without_creating_doc(client):
    uid = f'u-{uuid4().hex[:12]}'
    marker_ref = client.collection(ACCOUNT_DELETION_COLLECTION).document(uid)
    lease_ref = leases.lease_ref(client, uid, 'builder')
    now = datetime(2026, 12, 14, 13, 15, tzinfo=timezone.utc)

    # Absent deletion marker permits normal lease claims.
    initial_token = leases.acquire(uid, 'builder', now=now, firestore_client=client)
    assert initial_token is not None
    assert (lease_ref.get().to_dict() or {}).get('token') == initial_token
    lease_ref.delete()
    assert not lease_ref.get().exists

    for payload in ({'wipe_status': 'completed'}, {'wipe_status': 'pending_deletion'}, {'wipe_status': 'running'}, {}):
        marker_ref.set(payload)
        promote_called = []
        gate_called = []
        with pytest.raises(Conflict, match='^account_deletion$'):
            leases.acquire(
                uid,
                'builder',
                promote_llm=True,
                on_promote=lambda _c, _tx: promote_called.append(True),
                now=now,
                firestore_client=client,
            )
        with pytest.raises(Conflict, match='^account_deletion$'):
            leases.acquire_observed(
                uid,
                'builder',
                gate=lambda _row: gate_called.append(True) or 'backoff',
                now=now,
                firestore_client=client,
            )
        assert not lease_ref.get().exists
        assert promote_called == []
        assert gate_called == []

    for offset, allowed_status in enumerate(('billing_failed', 'cancelled')):
        marker_ref.set({'wipe_status': allowed_status})
        at = now + timedelta(seconds=600 * offset)
        token = leases.acquire(uid, 'builder', now=at, firestore_client=client)
        assert token is not None
        assert lease_ref.get().exists
        assert (lease_ref.get().to_dict() or {}).get('token') == token

        token2, row2, refused = leases.acquire_observed(
            uid, 'builder', now=at + timedelta(seconds=300), firestore_client=client
        )
        assert token2 is not None and token2 != token
        assert refused is None
        assert row2.get('token') == token2
