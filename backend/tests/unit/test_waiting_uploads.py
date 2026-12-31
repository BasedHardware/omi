"""A recording the server itself kept refusing is not given up at the ordinary age limit.

The phone treats 422 ``backfill_lookback_exceeded`` as final and retires every waiting recording that is as old
or older. The ordinary limit here is production's 60 days.
"""

import pytest
from fastapi.responses import JSONResponse

from database import waiting_uploads as store
from database.stuck_people import owner_key
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from tests.unit.test_sync_capture_time_skew import _filename
from utils.batch_pipeline import live_upload
from utils.sync import stuck_people, waiting_uploads

UID = 'synthetic-uid'  # The client fixture's account.
DAY = waiting_uploads.DAY
KEY = 'waiting_uploads:v1:' + owner_key(UID)


@pytest.fixture(autouse=True)
def sixty_days(monkeypatch):
    import fakeredis

    monkeypatch.setattr(store, "_client", fakeredis.FakeRedis())
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(60 * DAY))
    monkeypatch.setenv('BATCH_CENSUS_EXPORT_ENABLED', 'false')  # Its switch must not stop this record.
    monkeypatch.setattr(stuck_people, 'submit_with_context', lambda _executor, fn, *args: fn(*args))


def test_the_new_limit_does_not_outrun_the_ledger():
    assert waiting_uploads.RECORD_FROM + LEDGER_RETENTION_DAYS * DAY >= waiting_uploads.MAXIMUM_AGE


REASONS = [*live_upload.RecordUploadWait, *live_upload._ConflictBranch]
RECEIVED = {'content_receipt_conflict', 'alias_conflict'}


def test_every_reason_is_decided():
    """A new one fails here: does the phone wait for the server, or does the server have these very bytes?"""
    assert waiting_uploads.KEEPS | RECEIVED == {reason.value for reason in REASONS}
    assert not waiting_uploads.KEEPS & RECEIVED


@pytest.mark.parametrize('refuse', [live_upload._custody_conflict, live_upload._pending])
@pytest.mark.parametrize('reason', sorted(REASONS))
def test_only_an_old_file_the_phone_was_told_to_keep_is_recorded(reason, refuse):
    if refuse is live_upload._pending and reason not in list(live_upload.RecordUploadWait):
        return
    names = [_filename(-46 * DAY), _filename(-44 * DAY), 'unreadable.bin']
    stuck_people._observe(UID, names, refuse(reason))
    assert store._client.zcard(KEY) == (0 if reason.value in RECEIVED else 1)


NEVER = {
    409: ['sync_batch_privacy_blocked', 'record_capture_privacy_blocked', 'sync_content_in_progress'],
    422: ['backfill_lookback_exceeded'],
    429: ['fair_use_restricted', 'backfill_capacity', 'cloud_admission_refused'],
    503: ['allowance_unavailable', 'cloud_admission_refused', 'backfill_capacity', 'sync_batch_unavailable'],
}


def test_no_other_answer_is_recorded():
    answers = [JSONResponse({'code': code}, status) for status, codes in NEVER.items() for code in codes]
    for answer in [*answers, live_upload._privacy_blocked(), waiting_uploads._keep()]:
        stuck_people._observe(UID, [_filename(-46 * DAY)], answer)
    assert not store._client.exists(KEY)
    assert waiting_uploads.ACCEPTED == stuck_people.ACCEPTED


def test_the_record_is_bounded_expires_and_holds_no_uid_or_file_name(monkeypatch):
    monkeypatch.setattr(store, 'MAX_FILES_PER_OWNER', 2)
    names = [_filename(-days * DAY) for days in (91, 50, 48, 49)]
    waiting_uploads.observe(UID, names, waiting_uploads.WAITS)
    assert store.lookup(UID, [names[1], names[3]]) == (True, True)  # The two oldest that can still be sent.
    assert store.lookup(UID, [names[0]]) == store.lookup(UID, [names[2]]) == (False, True)
    assert 0 < store._client.ttl(KEY) <= 45 * DAY
    stored = b' '.join([*store._client.keys(), *store._client.zrange(KEY, 0, -1)])
    assert UID.encode() not in stored and b'.bin' not in stored


def test_a_large_backlog_is_recorded_completely():
    names = [_filename(-50 * DAY - minute * 60) for minute in range(10_000)]
    waiting_uploads.observe(UID, names, waiting_uploads.WAITS)
    assert store.lookup(UID, names) == (True, True)
