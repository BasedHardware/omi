"""Customer-plane usage for server-held Go receipts."""

from google.cloud import firestore


def publish(client, uid, write):
    """Keep the original work marker and both usage totals behind the same deletion fence."""
    from database.fsr_read_cache import writing
    from database.monthly_usage_totals import publication_fence

    owner = client.collection('users').document(uid)

    @firestore.transactional
    def commit(tx):
        with publication_fence(owner, tx, firestore_client=client):
            return write(tx)

    with writing('usage_month_cache', uid):
        return commit(client.transaction())


def usage_updates(hour, seconds, plan, *, source='sync_v2'):
    from database.hourly_usage_updates import prepare_hourly_usage_updates

    return prepare_hourly_usage_updates(
        hour,
        {'transcription_seconds': seconds, 'speech_seconds': seconds},
        plan,
        usage_metadata={'funding': 'omi', 'provider': 'parakeet', 'source': source},
    )
