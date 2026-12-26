"""Where the reservations of ``utils.sync.cap_hold_reservations`` are kept, and the one read that needs nothing else."""

from typing import Any

COLLECTION = 'stt_cap_hold_reservations'
DOCUMENT = 'current'


def ref(uid: str, client: Any) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def entries(data: Any) -> dict[str, dict[str, Any]]:
    kept = (data or {}).get('entries') if isinstance(data, dict) else None
    return dict(kept) if isinstance(kept, dict) else {}


def open_in_go(uid: str, client: Any) -> bool:
    """Whether Go has a hold that is not debited yet. Only ``settle_go`` debits it, so no other count shows it."""
    kept = entries(ref(uid, client).get().to_dict())
    return any(str(entry.get('batch_job_id') or '').startswith('bp_go_') for entry in kept.values())
