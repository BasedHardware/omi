"""A recording the server itself kept refusing is not given up at the ordinary age limit.

The phone treats 422 ``backfill_lookback_exceeded`` as final and retires every waiting recording that is as old
or older. The ordinary limit here is production's 60 days.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.responses import JSONResponse

from config import rollout_cohorts
from database import waiting_uploads as store
from database.stuck_people import owner_key
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from routers import sync as router
from tests.unit.test_sync_capture_time_skew import _default_skew, _filename, client  # noqa: F401
from utils.batch_pipeline import live_upload
from utils.sync import legacy_dark, stuck_people, waiting_uploads

UID = 'synthetic-uid'  # The client fixture's account.
DAY = waiting_uploads.DAY
KEY = 'waiting_uploads:v1:' + owner_key(UID)
FENCE = legacy_dark.fence_decision  # The client fixture replaces it.


@pytest.fixture(autouse=True)
def sixty_days(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(60 * DAY))
    monkeypatch.setenv('BATCH_CENSUS_EXPORT_ENABLED', 'false')  # Its switch must not stop this record.
    monkeypatch.setattr(stuck_people, 'submit_with_context', lambda _executor, fn, *args: fn(*args))


def _post(client, *names, path='/v2/sync-local-files', headers=None):  # noqa: F811
    client.app.dependency_overrides[router.shared_receipt_http.expand_upload] = lambda: None
    files = [('files', (name, bytes(32), 'application/octet-stream')) for name in names]
    return client.post(path, files=files, headers=headers)


def _refuse_session(monkeypatch):
    conflict = live_upload._custody_conflict(live_upload._ConflictBranch.SESSION_MISMATCH)
    monkeypatch.setattr(router, 'registered_record_response', AsyncMock(return_value=conflict))


@pytest.mark.parametrize('path', ['/v2/sync-local-files', '/v2/capture-receipts/upload'])
def test_a_61_day_file_that_was_refused_before_waits_and_is_then_accepted(client, monkeypatch, path):  # noqa: F811
    name = _filename(-61 * DAY)
    accept = router.registered_record_response
    _refuse_session(monkeypatch)
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(62 * DAY))  # The day before it reaches the limit.
    assert _post(client, name, path=path).status_code == 409

    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(60 * DAY))
    assert _post(client, name, path=path).status_code == 409  # Past it: still the answer the phone retries.
    monkeypatch.setattr(router, 'registered_record_response', accept)
    assert _post(client, name, path=path).status_code == 202


@pytest.mark.parametrize('check_passes, status', [(False, 409), (True, 202)])
def test_a_record_skips_only_the_age_check(client, monkeypatch, check_passes, status):  # noqa: F811
    name = _filename(-61 * DAY)
    waiting_uploads.observe(UID, [name], waiting_uploads.WAITS)
    if not check_passes:
        _refuse_session(monkeypatch)
    assert _post(client, name).status_code == status


def test_a_file_without_a_record_is_refused_by_age(client):  # noqa: F811
    response = _post(client, _filename(-61 * DAY))
    assert (response.status_code, response.json()['code']) == (422, 'backfill_lookback_exceeded')


@pytest.mark.parametrize('status', ['owner_cancelled', 'completed'])
def test_a_recorded_file_with_a_ledger_mark_is_recognised(client, monkeypatch, status):  # noqa: F811
    name = _filename(-61 * DAY)
    waiting_uploads.observe(UID, [name], waiting_uploads.WAITS)
    result = {'failed_segments': 0, 'total_segments': 3, 'errors': []}
    mark = {'status': status, 'job_id': 'job-1', 'result': result}
    monkeypatch.setattr(router.legacy_dark, 'read_ledger_row', lambda _uid, _content_id: mark)
    monkeypatch.setattr(router.legacy_dark, 'current_mode', lambda _uid: legacy_dark.LegacySyncMode.DARK)
    monkeypatch.setattr(router.legacy_dark, 'fence_decision', FENCE)

    response = _post(client, name)

    body = response.json()
    assert (response.status_code, body['job_id']) == (202, 'job-1'), body
    assert body.get('reason_code') == 'owner_cancelled' if status == 'owner_cancelled' else body['total_segments'] == 3
    router.create_sync_job.assert_not_called()


def test_the_new_limit_does_not_outrun_the_ledger():
    assert waiting_uploads.RECORD_FROM + LEDGER_RETENTION_DAYS * DAY >= waiting_uploads.MAXIMUM_AGE


def test_a_recorded_file_past_the_new_limit_is_refused(client):  # noqa: F811
    name = _filename(-waiting_uploads.MAXIMUM_AGE - 3600)
    store.remember(UID, {name: 1.0}, oldest=0, keep_seconds=DAY)
    assert _post(client, name).status_code == 422


def test_a_new_file_does_not_make_the_phone_give_up_the_recorded_ones(client):  # noqa: F811
    older, new = _filename(-62 * DAY), _filename(-61 * DAY)
    waiting_uploads.observe(UID, [older], waiting_uploads.WAITS)
    for names in ([new], [older, new], [new]):  # Our own answer never puts it on record.
        assert _post(client, *names).status_code == 503
    assert _post(client, older, _filename(-3 * DAY)).status_code == 202  # A young sibling needs no record.


@pytest.mark.parametrize(
    'platform, build',
    [('ios', '1874'), ('android', '1877'), ('ios', '1898'), ('android', '1901'), ('ios', '1942'), (None, None)],
)
@pytest.mark.parametrize('unreadable', [False, True])
def test_every_app_holds_only_this_recording(client, monkeypatch, platform, build, unreadable):  # noqa: F811
    """1.0.618 (1874, 1877) pauses the account on any other 5xx whose ``Retry-After`` is an integer."""
    waiting_uploads.observe(UID, [_filename(-62 * DAY)], waiting_uploads.WAITS)
    if unreadable:
        monkeypatch.setattr(store, '_client', SimpleNamespace(pipeline=lambda: 1 / 0))
    headers = {'X-App-Platform': platform, 'X-App-Build': build} if platform else None
    response = _post(client, _filename(-61 * DAY), headers=headers)
    assert (response.status_code, response.json()['code']) == (503, 'record_capture_pending')
    assert response.json()['retry_after_seconds'] == 3600
    assert not response.headers['Retry-After'].isdigit()
    assert response.headers['X-Omi-Record-Retry'] == 'missing-jobs-v1'


@pytest.mark.parametrize('days', [61, 200, 700])
def test_an_owner_without_the_limit_is_accepted_at_any_age(client, monkeypatch, days):  # noqa: F811
    listed = {(UID, 'no-upload-age-limit')}
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda uid, name, **_: (uid, name) in listed)
    assert _post(client, _filename(-days * DAY)).status_code == 202
    listed.clear()
    assert _post(client, _filename(-days * DAY)).status_code == 422


def test_an_unreadable_membership_never_gives_the_final_refusal(client, monkeypatch):  # noqa: F811
    unread = Mock(side_effect=rollout_cohorts.RolloutCohortUnavailable)
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', unread)
    response = _post(client, _filename(-200 * DAY))
    assert (response.status_code, response.json()['code']) == (503, 'record_capture_pending')


def test_a_lost_record_means_the_ordinary_limit(client):  # noqa: F811
    name = _filename(-61 * DAY)
    waiting_uploads.observe(UID, [name], waiting_uploads.WAITS)
    store._client.flushall()
    assert _post(client, name).status_code == 422


def test_a_file_the_server_took_stops_holding_others_but_can_come_back(client):  # noqa: F811
    name, other = _filename(-61 * DAY), _filename(-62 * DAY)
    waiting_uploads.observe(UID, [name], waiting_uploads.WAITS)
    assert _post(client, other).status_code == 503
    assert _post(client, name).status_code == 202
    assert _post(client, other).status_code == 422
    assert _post(client, name).status_code == 202  # Its job can still fail, and then the phone sends it again.
    waiting_uploads.observe(UID, [other], waiting_uploads.ACCEPTED)
    assert store.lookup(UID, [other]) == (False, False)  # Acceptance alone never creates a record.
    waiting_uploads.observe(UID, [name], waiting_uploads.WAITS)
    assert store.lookup(UID, [name]) == (True, True)


REASONS = [*live_upload.RecordUploadWait, *live_upload._ConflictBranch]
RECEIVED = {'content_receipt_conflict', 'alias_conflict'}
# Refused for its age: no reason to lift the age limit.
AGED = {'deleted_time_too_old'}


def test_every_reason_is_decided():
    """A new one fails here: does the phone wait for the server, or does the server have these very bytes?"""
    assert waiting_uploads.KEEPS | RECEIVED | AGED == {reason.value for reason in REASONS}
    assert not waiting_uploads.KEEPS & (RECEIVED | AGED)


@pytest.mark.parametrize('refuse', [live_upload._custody_conflict, live_upload._pending])
@pytest.mark.parametrize('reason', sorted(REASONS))
def test_only_an_old_file_the_phone_was_told_to_keep_is_recorded(reason, refuse):
    if refuse is live_upload._pending and reason not in list(live_upload.RecordUploadWait):
        return
    names = [_filename(-46 * DAY), _filename(-44 * DAY), 'unreadable.bin']
    stuck_people._observe(UID, names, refuse(reason))
    assert store._client.zcard(KEY) == (0 if reason.value in RECEIVED | AGED else 1)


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


def test_a_renamed_same_second_file_is_found_under_the_name_the_handler_uses(client):  # noqa: F811
    sent = _filename(-61 * DAY).replace('.bin', '_u2.bin')
    waiting_uploads.observe(UID, [sent], waiting_uploads.WAITS)
    assert _post(client, sent).status_code == 202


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
