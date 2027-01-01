"""First-writer-wins storage for the onboarding paywall position experiment."""

from typing import Optional

from google.cloud.firestore_v1 import transactional

from database._client import get_firestore_client, run_transactional


def claim_hard_position(uid: str, record: dict, *, firestore_client=None) -> Optional[str]:
    """Return the winning arm if already assigned, or None when this write commits."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid)

    @transactional
    def claim(transaction):
        snapshot = ref.get(transaction=transaction, field_paths=['paywall_tests'])
        tests = (snapshot.to_dict() or {}).get('paywall_tests')
        existing = tests.get('hard_position') if isinstance(tests, dict) else None
        if isinstance(existing, dict) and existing.get('arm'):
            return existing['arm']
        transaction.update(ref, {'paywall_tests.hard_position': record})
        return None

    return run_transactional(client, claim)
