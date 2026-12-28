"""The recording cut fields have no effect on projection without an active date."""

from database import conversations_v3 as store, conversations_v3_leases as leases
from tests.unit.test_conversations_v3_transactions import R, strict  # noqa: F401


def test_unset_projection(strict, monkeypatch):
    monkeypatch.delenv('RECORDING_RELEASE_FROM', raising=False)
    strict.rows[R] = dict(
        id='r', recording=True, status='completed', claims=[], recording_cut_ids=['a'], v3_pending=True
    )
    source = {**strict.rows[R], '_v3_revision': 1}
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    store.commit_projection('synthetic', token, {'r': source}, {}, [], [], firestore_client=strict)
    assert strict.rows[R]['v3_audio_purge_pending'] is False
