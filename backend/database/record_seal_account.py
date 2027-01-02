"""Mark a new recording for the Go sealer, unless its account is one workerd refuses."""

from config import record_seal_owner
from database._client import get_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from utils.observability.fallback import record_fallback

# pushdrecord.recoveryBlocked: any of these stops a seal until the builder runs again.
_BUILDER_STOPS = (
    'paused',
    'guarded',
    'v3_blocked_head',
    'v3_size_quarantine',
    'v3_set_aside_reason',
    'v3_blocked_count',
    'v3_blocked_reason',
    'v3_blocked_since',
    'v3_backoff_until',
)


def blocked(uid: str, *, firestore_client=None) -> bool:
    """The account states pushdrecord.guard and recoveryGeneration refuse."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)

    def read(ref):
        snapshot = ref.get(timeout=3)
        return (snapshot.to_dict() or {}) if snapshot.exists else None

    profile = read(user)
    hold = read(client.collection('legal_holds').document(uid))
    privacy = read(client.collection('batch_pipeline_privacy').document(privacy_owner_key(uid))) or {}
    builder = read(user.collection('conversation_v3_leases').document('builder')) or {}
    return bool(
        profile is None
        or profile.get('data_protection_level', 'standard') not in {'standard', 'enhanced'}
        or not profile.get('private_cloud_sync_enabled', True)
        or profile.get('migration_status') is not None
        or (hold is not None and hold.get('active') is not False)
        or privacy.get('blocked')
        or privacy.get('purging')
        or any(builder.get(key) for key in _BUILDER_STOPS)
    )


def choose(uid: str, row: dict, *, firestore_client=None) -> None:
    """Call once, on a row about to be created. An unread account stays with Python."""
    if not (record_seal_owner.sealable(row) and record_seal_owner.selected(uid)):
        return
    try:
        if blocked(uid, firestore_client=firestore_client):
            return
    except Exception:
        record_fallback(
            component='firestore_read',
            from_mode='go_seal',
            to_mode='python_seal',
            reason='other',
            outcome='recovered',
        )
        return
    row[record_seal_owner.FIELD] = 'go'
