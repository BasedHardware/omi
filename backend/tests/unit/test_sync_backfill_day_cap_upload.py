"""The unlimited_v2 backfill day cap is enforced once, at upload, and never creates a server hold.

An over-cap historical upload is answered with the retryable 503 ``backfill_capacity``
before any audio is archived or a job exists, so the phone keeps the audio and retries
after the UTC day rolls. Sync segments and batch units never consult the cap.
"""

import inspect


from utils.batch_pipeline import admission
from utils.sync import legacy_segment_core as pipeline


def test_sync_segments_never_consult_the_cap():
    # The only sync-plane bound is upload admission: process_segment must not ask the
    # day cap, so it can never park admitted audio in an unrecoverable cap hold.
    source = inspect.getsource(pipeline.process_segment)
    assert 'backfill_hours_cap' not in source
    assert 'backfill=' not in source


def test_batch_units_never_consult_the_cap(monkeypatch):
    seen = {}

    def fake_sync_admission(uid, seconds, provider, *, lane, path, backfill=False):
        seen.update(backfill=backfill)
        return True, 'entitled'

    monkeypatch.setattr(admission, 'sync_admission', fake_sync_admission)
    admission.batch_admission({'owner_id': 'uid', 'policy': {}}, 30, 'parakeet', path=admission.DispatchPath.BATCH_GPU)
    assert seen == {'backfill': False}
    assert 'backfill_hours_cap' not in inspect.getsource(admission)
