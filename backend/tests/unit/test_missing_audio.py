"""SCA-9435: audio refused only for a changed phone id is accepted when, and only when, nothing holds its time."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_record_wal_device_shadow import NEW_ID, phone  # noqa: F401
from tests.unit.test_record_wal_handoff import CID, UID, world  # noqa: F401
from tests.unit.test_record_wal_rollover import client, rollover, router  # noqa: F401
from utils.sync import missing_audio as rule

NOW = datetime.now(timezone.utc)
START = (NOW - timedelta(days=2)).timestamp() // 1
FILE = dict(capture_start=START, sample_count=16000 * 60, sample_rate=16000)
OLD, NEW = 'android_12345678', 'android_87654321'


def at(seconds):
    return datetime.fromtimestamp(START + seconds, timezone.utc)


def recording(**changes):
    row = dict(
        record_lane_owner='batch_live_v1',
        source='omi',
        client_device_id=OLD,
        started_at=at(61),
        finished_at=at(600),
        record_audio_closed=True,
        private_cloud_sync_enabled=True,
    )
    return {**row, **changes}


@pytest.fixture
def case(monkeypatch):
    state = SimpleNamespace(
        row=recording(), user={'private_cloud_sync_enabled': True}, files=[FILE], recordings=[], deletions=[],
        blobs={}, seconds=0, receipt=None, blocked=False,
    )  # fmt: skip
    state.recordings = [('original', state.row)]

    def allowed(client, tx, uid, *, conversation_ids, snapshots, live):
        assert live, 'a remembered privacy answer may not accept audio'
        if state.blocked:
            raise BatchPrivacyBlocked('conversation_deleted')
        snapshots.update(user=state.user, conversations={conversation_ids[0]: state.row})

    def list_blobs(bucket, *, prefix, match_glob, **_):
        assert prefix.split('/')[1] == UID and match_glob.startswith(prefix)
        return [SimpleNamespace(name=n, metadata=m) for n, m in state.blobs.items() if n.startswith(prefix)]

    def take(seconds, limit):
        state.seconds += seconds
        return state.seconds <= limit

    storage = SimpleNamespace(client=SimpleNamespace(list_blobs=list_blobs))
    monkeypatch.setattr(rule.firestore, 'transactional', lambda fn: fn)
    fake = SimpleNamespace(
        transaction=lambda: None, collection=lambda _: SimpleNamespace(document=lambda _: SimpleNamespace())
    )
    monkeypatch.setattr(rule._client, 'get_firestore_client', lambda: fake)
    monkeypatch.setattr(rule, 'assert_batch_write_allowed', allowed)
    monkeypatch.setattr(rule, 'inspect_files', lambda paths: state.files)
    monkeypatch.setattr(rule.db, 'overlapping_recordings', lambda tx, ref, start, end: state.recordings)
    monkeypatch.setattr(rule.db, 'deletions_since', lambda tx, ref, since: state.deletions)
    monkeypatch.setattr(rule.db, 'take_daily_seconds', take)
    monkeypatch.setattr(rule.storage, 'get_private_cloud_sync_bucket', lambda: storage)
    monkeypatch.setattr(rule.legacy_dark, 'read_ledger_row', lambda uid, content: state.receipt)
    return state


def outcome(device=NEW, source='omi'):
    before = {r: rule.RESULTS.labels(r)._value.get() for r in rule.REASONS}
    accepted = rule.accept(UID, 'original', source, device, ['file'], content_id='content')
    added = [r for r in rule.REASONS if rule.RESULTS.labels(r)._value.get() != before[r]]
    assert len(added) == 1 and accepted is (added[0] in ('accepted', 'repeat'))
    return added[0]


def test_audio_nobody_holds_is_accepted_before_and_after_its_recording(case):
    assert outcome() == 'accepted' and case.seconds == 60
    case.row.update(started_at=at(-600), finished_at=at(0))
    assert outcome() == 'accepted'


@pytest.mark.parametrize('start, end', [(-600, 600), (59, 600), (-600, 1)])
def test_audio_reaching_into_its_recording_is_refused(case, start, end):
    # Go would write those words into the recording itself.
    case.row.update(started_at=at(start), finished_at=at(end))
    assert outcome() == 'inside'


@pytest.mark.parametrize(
    'change, expected',
    [
        (dict(source='phone'), 'recording'),
        (dict(client_device_id=NEW), 'recording'),
        (dict(client_device_id='ios_12345678'), 'recording'),
        (dict(client_device_id=None), 'recording'),
        (dict(record_lane_owner='batch_sync_v1'), 'recording'),
        (dict(deleted=True), 'recording'),
        (dict(sync_merged_into='survivor'), 'recording'),
        (dict(deleted_spans=[dict(start=at(100), end=at(200))]), 'recording'),
        (dict(uses_custom_stt=True), 'recording'),
        (dict(record_audio_closed=False), 'open'),
        (dict(finished_at=NOW - timedelta(hours=5)), 'open'),
        (dict(finished_at=None), 'open'),
        (dict(started_at=None), 'inside'),
        (dict(private_cloud_sync_enabled=False), 'privacy'),
        (dict(private_cloud_sync_enabled=None), 'privacy'),
    ],
)
def test_the_changed_phone_id_must_be_the_only_problem(case, change, expected):
    case.row.update(change)
    assert outcome() == expected and not case.seconds


def test_storage_must_be_on_now_and_shown_to_have_been_on_then(case):
    case.user = {'private_cloud_sync_enabled': False}
    assert outcome() == 'privacy'
    # The account never made a choice, so a wrong "off" on the recording says nothing.
    case.user = {}
    case.row.update(private_cloud_sync_enabled=False)
    assert outcome() == 'accepted'


def test_a_deleted_recording_or_an_account_being_erased_refuses(case):
    case.blocked = True
    assert outcome() == 'privacy'


@pytest.mark.parametrize(
    'start, end, extra, expected',
    [
        (-30, 30, {}, 'other_recording'),
        (30, 90, {'deleted': True}, 'other_recording'),
        (30, 90, {'v3_derived': True}, 'accepted'),
        (60, 120, {}, 'accepted'),
        (None, 30, {}, 'other_recording'),
    ],
)
def test_time_another_recording_covers_is_never_accepted(case, start, end, extra, expected):
    row = dict(started_at=None if start is None else at(start), finished_at=at(end), **extra)
    case.recordings.append(('another session', row))
    assert outcome() == expected


@pytest.mark.parametrize(
    'deletion, expected',
    [
        (dict(started_at=at(-3000)), 'deleted_recording'),
        (dict(started_at=at(60 + 299)), 'deleted_recording'),
        (dict(started_at=at(60 + 301)), 'accepted'),
        (dict(started_at=at(-86401)), 'accepted'),
        (dict(created_at=at(3600)), 'deleted_recording'),
        (dict(created_at=at(3700)), 'accepted'),
        (dict(started_at=at(-90000), has_merged_sources=True), 'deleted_recording'),
        (dict(), 'deleted_recording'),
    ],
)
def test_time_a_deleted_recording_may_have_covered_is_never_accepted(case, deletion, expected):
    case.deletions = [deletion]
    assert outcome() == expected


def test_too_many_rows_to_check_refuses(case):
    case.deletions = [dict(started_at=at(-86401))] * (rule.db.MAX_DELETIONS + 1)
    assert outcome() == 'deleted_recording'
    case.deletions = []
    case.recordings *= rule.db.MAX_RECORDINGS + 1
    assert outcome() == 'other_recording'


@pytest.mark.parametrize(
    'name, metadata, expected',
    [
        # A live copy under a neighbor whose conversation row may be gone.
        ('raw-live/{}/gone/1/0/a/0/b.bin.enc', dict(capture_start=str(START + 50), capture_end=str(START + 90)), 'held'),
        ('raw-live/{}/gone/1/0/a/0/b.bin.enc', dict(capture_start=str(START + 60), capture_end=str(START + 90)), 'accepted'),
        ('raw-live/{}/gone/1/0/a/0/b.bin.enc', dict(), 'held'),
        ('chunks/{}/original/%d.000.enc' % (START + 10), dict(v2_samples='16000', v2_sample_rate='16000'), 'held'),
        ('chunks/{}/original/%d.000.enc' % (START - 5), dict(v2_samples='16000', v2_sample_rate='16000'), 'accepted'),
        ('chunks/{}/original/%d.000.enc' % (START - 5), dict(), 'held'),
        ('chunks/{}/original/%d.000-%d.000.batch' % (START - 90, START - 30), dict(), 'accepted'),
        ('chunks/{}/original/%d.000-%d.000.batch' % (START - 90, START + 30), dict(), 'held'),
    ],
)  # fmt: skip
def test_stored_audio_under_any_recording_counts_as_held(case, name, metadata, expected):
    case.blobs = {name.format(UID): metadata}
    assert outcome() == expected


def test_one_held_file_refuses_the_whole_upload(case):
    case.files = [FILE, dict(FILE, capture_start=START - 60)]
    case.recordings.append(('neighbor', dict(started_at=at(-30), finished_at=at(-5))))
    assert outcome() == 'other_recording' and not case.seconds


def test_a_retry_after_a_lost_answer_reaches_its_receipt(case):
    # By then the accepted audio is stored as a recording of its own, which would refuse it.
    case.recordings.append(('accepted earlier', dict(started_at=at(0), finished_at=at(60))))
    assert outcome() == 'other_recording'
    case.receipt = {'status': 'completed'}
    assert outcome() == 'repeat' and not case.seconds


def test_limit_switch_and_failures_keep_the_refusal(case, monkeypatch):
    monkeypatch.setattr(rule, 'daily_seconds', lambda: 59)
    assert outcome() == 'daily_limit'
    monkeypatch.setattr(rule.db, 'take_daily_seconds', lambda *_: 1 / 0)
    assert outcome() == 'error'
    case.files = None
    assert outcome() == 'unsupported'
    for value in ('0', 'junk'):
        monkeypatch.setenv('MISSING_AUDIO_ACCEPT_PERCENT', value)
        assert outcome() == 'off'


@pytest.mark.parametrize('accepts', [True, False])
def test_the_upload_route_sends_accepted_audio_in_as_its_own(phone, monkeypatch, accepts):  # noqa: F811
    asked, admitted = [], []

    def accept(uid, original, source, device, paths, *, content_id, go_epoch):
        asked.append((uid, original, source, go_epoch))
        return accepts

    async def admit(**kwargs):
        admitted.append(kwargs)
        return JSONResponse(status_code=202, content={'job_id': 'job', 'status': 'queued'})

    monkeypatch.setattr(router.missing_audio, 'accept', accept)
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', lambda *a, **kw: [])
    monkeypatch.setattr(router, 'accept_batch_upload', admit)
    before = dict(phone.rows)
    response = phone.post(headers=NEW_ID)
    assert asked == [(UID, CID, 'omi', None)]
    if not accepts:
        assert response.status_code == 409 and response.json()['code'] == 'record_capture_conflict' and not admitted
        return
    assert response.status_code == 202
    assert admitted[0]['conversation_id'] is None and phone.rows == before
    context = admitted[0]['intake_context']
    assert context['capture_source_conversation_id'] == context['missing_audio_source'] == CID
    assert context['recording_session_id'] is None
