from unittest.mock import Mock
from fastapi.responses import JSONResponse


from utils.batch_pipeline import live_upload


def test_early_skip_never_labels_unlisted_values(monkeypatch):
    from utils.sync import upload_response_attribution as attribution

    counter = Mock()
    monkeypatch.setattr(attribution, 'EARLY_MISSES', counter)
    attribution.begin('/v2/sync-local-files').finish(JSONResponse({}, status_code=409), early_skip='synthetic_uid')
    counter.labels.assert_not_called()


def test_legacy_pacing_does_not_change_privacy_refusal():
    refusal = JSONResponse(status_code=409, content={'code': 'record_capture_privacy_blocked'})
    assert live_upload.pace_legacy_conflict(refusal, 'ios', '1874', enabled=True) is refusal
    assert refusal.status_code == 409
