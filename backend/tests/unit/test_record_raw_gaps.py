"""One unreadable pack no longer refuses the whole recording: real barriers, plans, staging and intake."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from config.capture_retention import RETAINED_AT
from config.record_audio import record_identity
from config.record_drain import RAW_CAPTURE_NO_MANIFEST, RAW_GAP_NOT_SETTLED, TAIL_NOT_DURABLE, UNCOVERED_RAW_INVALID
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_record_dead_letter import requeue_record
from tests.unit.test_record_partial import FLAGS, NOW, ROW, audio, pending, source  # noqa: F401
from utils.batch_pipeline import live, record_language, record_partial, record_raw_gaps
from utils.batch_pipeline.record_registration import registration
from utils.other import raw_audio_read

START, END = 100, 110  # The recording. Two packs are readable, the one between them is not.
SEGMENT = record_identity('synthetic', 'record')[1]
READY = NOW + 2 * 3600


@pytest.fixture
def world(source, audio, monkeypatch):  # noqa: F811
    store, client, _ = source
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setattr(store, 'due_records', lambda *_, **__: [(SEGMENT, 1.0)])
    monkeypatch.setattr(live, 'native_finish_route', Mock(return_value=None))
    clock = [NOW]
    monkeypatch.setattr(live.time, 'time', lambda: clock[0])
    row = client.rows[ROW]
    row.update(record_audio_closed=True, finished_at=datetime.fromtimestamp(END, timezone.utc))
    job = store.run(lambda tx: registration(tx, 'synthetic', 'record', row, FLAGS))
    store.run(lambda tx: tx.put('jobs', SEGMENT, {**job, 'enqueued_at': NOW, 'available_at': 0}))
    audio.add(START, 4 * 16000)
    audio.add(106, 4 * 16000)
    audio.bad = [(104.0, 106.0, UNCOVERED_RAW_INVALID, 'frame_overlap')]

    def listing(*_, raw_gaps=None, strict_raw, **__):
        assert strict_raw
        refusals = [raw_audio_read._refusal(*pack) for pack in audio.bad]
        raw_audio_read.raise_uncovered_refusals(refusals, audio.chunks, raw_gaps)
        return sorted(audio.chunks, key=lambda chunk: chunk['timestamp'])

    monkeypatch.setattr(live, 'list_audio_chunks', listing)
    monkeypatch.setattr(record_partial, 'list_audio_chunks', listing)

    async def drain(now):
        clock[0] = now
        job = pending(source)
        client.rows[('batch_pipeline_dev_jobs', SEGMENT)] = {**job, 'available_at': 0}
        await live.drain_recordings(store, provider_outbox_factory=lambda: None)
        return pending(source)

    audio.pass_ = drain
    audio.store, audio.rows = store, client.rows
    return audio


def admitted(world):
    """Every unit that went to recognition, as (start, end) on the recording."""
    return sorted(
        (job['capture_at'], job['capture_at'] + job['duration_seconds'])
        for path, job in world.rows.items()
        if path[0] == 'batch_pipeline_dev_jobs' and (job.get('projection_binding') or {}).get('partial_record')
    )


def finish_page(world, source):  # noqa: F811
    content = record_partial.page_content(pending(source)['partial_run'])
    world.store.run(lambda tx: tx.put('content', 'synthetic/' + content, {'status': 'completed'}))


async def transcribe(world, source, now=READY):  # noqa: F811
    """From the first refusal to the finished first page."""
    await world.pass_(NOW)
    for _ in range(3):  # Becomes partial, is planned, is admitted.
        await world.pass_(now)
    finish_page(world, source)
    return await world.pass_(now)


async def test_the_readable_audio_is_transcribed_and_the_gap_is_named(world, source):  # noqa: F811
    job = await world.pass_(NOW)
    assert job['state'] == 'record_pending' and job['record_raw_gap']['since'] == NOW
    assert 'record_audio_partial' not in world.rows[ROW]
    job = await world.pass_(READY - 1)
    assert job['record_raw_gap']['since'] == NOW and not job.get('partial_coordinator')
    job = await world.pass_(READY)
    assert job['partial_coordinator'] and 'record_raw_gap' not in job
    mark = world.rows[ROW]['record_audio_partial']
    assert mark['reason'] == 'tail_lost_or_unproven' and mark['applied_generation'] == 0
    await world.pass_(READY)
    job = await world.pass_(READY)
    assert job['partial_run']['raw_gaps'] == [{'start': 104.0, 'end': 106.0, 'code': 'frame_overlap'}]
    assert job['partial_run']['raw_gap_count'] == 1
    plan = world.artifacts.load_record_plan(record_partial.seed_for(job), job['partial_run']['plan_uri'])
    assert [
        (start * 16000 + ref['start_frame'], ref['frames']) for start, _, refs in plan['units'] for ref in refs
    ] == [(START * 16000, 4 * 16000), (106 * 16000, 4 * 16000)]
    assert len(admitted(world)) == 1
    finish_page(world, source)
    job = await world.pass_(READY)
    assert job['partial_run']['complete'] and world.rows[ROW]['record_audio_partial']['applied_generation'] == 1
    # The recording is never called complete, and the hole is not counted as recognized.
    assert world.rows[ROW]['record_audio_closed'] is False and world.rows[ROW]['record_audio_partial']
    assert job['partial_run']['coverage'] == [
        {'start': START * 16000, 'end': 104 * 16000},
        {'start': 106 * 16000, 'end': END * 16000},
    ]


async def test_a_middle_that_becomes_readable_is_added_once(world, source):  # noqa: F811
    await transcribe(world, source)
    world.bad = []
    world.add(104, 2 * 16000)
    await world.pass_(READY + 3600)
    job = await world.pass_(READY + 3600)
    assert job['partial_run']['generation'] == 2 and job['partial_run']['raw_gaps'] == []
    assert (104, 106) in admitted(world) and len(admitted(world)) == 2
    finish_page(world, source)
    await world.pass_(READY + 3600)
    for hour in range(2, 6):
        job = await world.pass_(READY + hour * 3600)
    assert job['partial_run']['generation'] == 2 and len(admitted(world)) == 2
    assert job['partial_run']['coverage'] == [{'start': START * 16000, 'end': END * 16000}]
    bindings = [
        job['projection_binding']
        for path, job in world.rows.items()
        if path[0] == 'batch_pipeline_dev_jobs' and job.get('projection_binding')
    ]
    assert {binding['target_conversation_id'] for binding in bindings} == {'record'}


async def test_new_audio_starts_the_two_hours_again(world):
    await world.pass_(NOW)
    world.add(102, 100)
    assert (await world.pass_(READY))['record_raw_gap']['since'] == READY
    assert not (await world.pass_(READY + 7199)).get('partial_coordinator')
    assert (await world.pass_(READY + 7200))['partial_coordinator']


async def test_another_unreadable_pack_starts_them_again_too(world):
    await world.pass_(NOW)
    world.bad.append((104.5, 105.0, RAW_CAPTURE_NO_MANIFEST, 'missing_manifest'))
    assert (await world.pass_(READY))['record_raw_gap']['since'] == READY


@pytest.mark.parametrize('where', ['snapshot', 'conversation'])
async def test_the_two_hours_also_count_from_the_end(world, source, where):  # noqa: F811
    end = datetime.fromtimestamp(READY, timezone.utc)
    if where == 'conversation':
        world.rows[ROW]['finished_at'] = end
    else:
        job = pending(source)
        job['record_snapshot']['finished_at'] = end
        world.store.run(lambda tx: tx.put('jobs', SEGMENT, job))
    world.bad.append((END, READY, UNCOVERED_RAW_INVALID, 'frame_overlap'))
    await world.pass_(NOW)
    job = await world.pass_(READY + 7199)
    assert not job.get('partial_coordinator') and job['record_raw_gap']['since'] == NOW
    if where == 'conversation':
        assert (await world.pass_(READY + 7200))['partial_coordinator']


async def test_a_day_of_waiting_is_not_a_dead_letter(world):
    """A recording returned from the dead letters is old at once, and still gets its two hours."""
    await world.pass_(NOW + 5 * 86400)
    job = await world.pass_(NOW + 5 * 86400 + 7199)
    assert job['state'] == 'record_pending'
    assert (await world.pass_(NOW + 5 * 86400 + 7200))['partial_coordinator']


async def test_a_recording_with_nothing_readable_is_refused_as_before(world):
    world.chunks.clear()
    job = await world.pass_(NOW)
    assert job['state'] == 'record_pending' and 'record_raw_gap' not in job
    job = await world.pass_(NOW + 86400)
    assert (job['state'], job['dead_letter_reason']) == ('dead', 'record_admission_refused')
    assert job['record_refusal_code'] == 'frame_overlap'
    assert 'record_audio_partial' not in world.rows[ROW] and world.rows[ROW]['record_audio_closed']
    assert requeue_record(world.store, SEGMENT, NOW + 86400)
    assert world.store.run(lambda tx: tx.get('jobs', SEGMENT))['record_refusal_code'] is None


async def test_broken_integrity_refuses_the_recording_even_beside_an_unplaceable_pack(world):
    world.bad.append((104.5, 105.0, UNCOVERED_RAW_INVALID))
    job = await world.pass_(NOW)
    assert 'record_raw_gap' not in job
    job = await world.pass_(NOW + 86400)
    assert job['state'] == 'dead' and job['record_refusal_code'] == UNCOVERED_RAW_INVALID
    assert 'record_audio_partial' not in world.rows[ROW] and not admitted(world)


async def test_audio_that_does_not_match_its_checksum_refuses_the_recording(world, monkeypatch):
    def broken(*_, **__):
        raise ValueError('retained capture checksum mismatch')

    await world.pass_(NOW)
    monkeypatch.setattr(live, 'read_reference', broken)
    job = await world.pass_(READY)
    assert job['state'] == 'dead' and job['record_refusal_code'] == 'retained capture checksum mismatch'
    assert 'record_audio_partial' not in world.rows[ROW]


def admit_through(monkeypatch, answer):
    """Let ``answer`` decide about the admission. It gets the real one and its arguments; the list gets its answers."""
    real, results = live.admit_with_gaps, []

    def admission(*args, **kwargs):
        results.append(answer(real, *args, **kwargs))
        return results[-1]

    monkeypatch.setattr(live, 'admit_with_gaps', admission)
    return results


def just_before_admission(monkeypatch, change):
    """Run ``change`` after the audio was read and before the real admission."""
    return admit_through(monkeypatch, lambda real, *args, **kwargs: (change(), real(*args, **kwargs))[1])


@pytest.mark.parametrize(
    'change',
    [
        {'deleted': True},
        {'discarded': True},
        {'deleted_spans': [{'start': 101, 'end': 102}]},
        {'v3_audio_purge_pending': True},
        {'v3_audio_erased': True},
        {'sync_merged_into': 'another'},
        {'uses_custom_stt': True},
        {'private_cloud_sync_enabled': False},
        {'data_protection_level': 'e2ee'},
        {'finished_at': datetime.fromtimestamp(END + 0.01, timezone.utc)},
        {'record_upload_revision': 7},
        {'record_upload_sessions': {'phone': True}},
    ],
    ids=lambda change: next(iter(change)),
)
async def test_a_recording_that_changed_under_the_attempt_is_not_admitted(world, monkeypatch, change):
    """The last check reads the row again, after the audio was read."""
    await world.pass_(NOW)
    just_before_admission(monkeypatch, lambda: world.rows[ROW].update(change))
    try:
        await world.pass_(READY)
    except BatchPrivacyBlocked:  # The store itself also refuses to write the job of such a recording.
        assert set(change) & {'deleted', 'uses_custom_stt', 'private_cloud_sync_enabled'}
    job = world.rows[('batch_pipeline_dev_jobs', SEGMENT)]
    assert job['state'] == 'record_pending' and not job.get('partial_coordinator')
    assert 'record_audio_partial' not in world.rows[ROW]
    assert not admitted(world)


@pytest.mark.parametrize(
    'change, code',
    [
        ({'state': 'dead'}, None),  # Another worker gave it up meanwhile. It stays as that one left it.
        ({'partial_coordinator': True}, 'state_changed'),
        ({'projection_binding': {'job_id': 'another'}}, 'already_admitted'),
        ({'policy': {'provider_reason': 'byok'}}, 'byok_refused'),
    ],
    ids=['dead', 'partial', 'bound', 'byok'],
)
async def test_a_job_that_changed_under_the_attempt_is_not_admitted(world, monkeypatch, change, code):
    await world.pass_(NOW)
    job = ('batch_pipeline_dev_jobs', SEGMENT)
    results = just_before_admission(monkeypatch, lambda: world.rows[job].update(change))
    await world.pass_(READY)
    assert results == [code or 'state_changed']
    assert 'record_audio_partial' not in world.rows[ROW] and not admitted(world)


async def test_audio_kept_without_transcription_is_not_admitted(world, monkeypatch):
    await world.pass_(NOW)
    results = just_before_admission(monkeypatch, lambda: world.rows[ROW].update({RETAINED_AT: None}))
    await world.pass_(READY)
    assert results == ['state_changed'] and 'record_audio_partial' not in world.rows[ROW]


async def test_an_erased_account_is_not_admitted(world, monkeypatch):
    """The privacy generation is read again in the transaction that turns the recording into a partial one."""
    await world.pass_(NOW)

    def older(real, store, pending, barrier, *, now):
        with pytest.raises(BatchPrivacyBlocked):
            real(store, {**pending, 'privacy_generation': pending['privacy_generation'] + 1}, barrier, now=now)
        return 'privacy_refused'

    results = admit_through(monkeypatch, older)
    await world.pass_(READY)
    assert results == ['privacy_refused'] and 'record_audio_partial' not in world.rows[ROW]


async def test_the_refusal_names_why_the_recording_was_not_admitted(world, monkeypatch):
    await world.pass_(NOW)
    admit_through(monkeypatch, lambda *_, **__: 'recording_gone')
    job = await world.pass_(NOW + 86400)
    assert job['state'] == 'dead' and job['record_refusal_code'] == 'recording_gone'


@pytest.mark.parametrize('outcome', ['handback', 'terminal'])
async def test_a_recording_that_go_took_is_refused_as_before(world, monkeypatch, outcome):
    """Go's own custody of it ends elsewhere. Only an untouched recording becomes a partial one here."""
    taken = {
        'handback': {'outcome': 'go_handback', 'fence': {'engine': 'go'}, 'observed': {}},
        'terminal': {
            'outcome': live.go_native_record.REROUTE,
            'verified_terminal_handle': 'handle',
            'verified_terminal_token': 'token',
        },
    }[outcome]
    monkeypatch.setattr(live.go_native_record, 'resume', AsyncMock(return_value=taken))
    assert 'record_raw_gap' not in await world.pass_(NOW)
    job = await world.pass_(READY)
    assert not job.get('partial_coordinator') and 'record_audio_partial' not in world.rows[ROW]


async def test_an_older_refusal_of_the_end_does_not_outlive_a_new_gap(world, monkeypatch):
    """The end is missing, three walks prove it. Then its pack appears, unreadable: that is a gap, so read again."""
    monkeypatch.setattr(live, 'runtime_revision', lambda: 'revision')
    del world.chunks[1]
    world.chunks[0].update(metageneration=1)
    world.bad = [(104.0, 106.0, UNCOVERED_RAW_INVALID, 'frame_overlap')]
    await world.pass_(NOW)
    for minute in range(4):
        job = await world.pass_(READY + minute * 60)
    assert job['record_tail_refusals'] >= 3 and not job.get('partial_coordinator')
    world.bad.append((106.0, 110.0, UNCOVERED_RAW_INVALID, 'frame_overlap'))
    await world.pass_(READY + 300)
    assert (await world.pass_(READY + 300 + 7200))['partial_coordinator']


async def test_a_missing_end_is_counted_from_the_end_of_the_named_gap(world, monkeypatch):
    ends, labels = [], live.tail_labels
    monkeypatch.setattr(
        live, 'tail_labels', lambda row, end, *finishes: ends.append(end) or labels(row, end, *finishes)
    )
    del world.chunks[1]
    world.bad = [(104.0, 106.0, UNCOVERED_RAW_INVALID, 'frame_overlap')]
    await world.pass_(NOW)
    assert not (await world.pass_(READY)).get('partial_coordinator')
    assert ends == [106.0]


@pytest.mark.parametrize('table', ['content', 'intakes'])
async def test_a_recording_that_was_admitted_before_is_not_admitted_again(world, table):
    content = record_identity('synthetic', 'record')[0]
    key = 'synthetic/' + content if table == 'content' else 'bp_' + content
    world.store.run(lambda tx: tx.put(table, key, {'status': 'completed'}))
    await world.pass_(NOW)
    assert not (await world.pass_(READY)).get('partial_coordinator')


async def test_a_byok_recording_is_not_admitted_on_our_account(world, source):  # noqa: F811
    job = pending(source)
    job['policy']['provider_reason'] = 'byok'
    world.store.run(lambda tx: tx.put('jobs', SEGMENT, job))
    await world.pass_(NOW)
    assert not (await world.pass_(READY)).get('partial_coordinator')


@pytest.mark.parametrize('switch', ['partial', 'serving'])
async def test_without_the_partial_path_the_recording_is_refused_as_before(world, monkeypatch, switch):
    if switch == 'partial':
        monkeypatch.setenv('RECORD_AUDIO_PARTIAL_ENABLED', 'false')
    else:
        monkeypatch.setattr(live, '_native_record_cohort_contains', AsyncMock(return_value=True))
        real = live.admit_recording

        async def serving_off(*args, **kwargs):
            return await real(*args, **{**kwargs, 'python_admission': False})

        monkeypatch.setattr(live, 'admit_recording', serving_off)
    assert 'record_raw_gap' not in await world.pass_(NOW)
    assert (await world.pass_(NOW + 86400))['state'] == ('record_pending' if switch == 'serving' else 'dead')


@pytest.mark.parametrize('measured', [False, True])  # Known sample counts are checked before the download, too.
@pytest.mark.parametrize('end, partial', [(106.0, False), (109.8, False), (109.95, True), (110.0, True)])
async def test_an_unreadable_end_is_a_gap_but_a_missing_end_still_waits(world, end, partial, measured, caplog):
    del world.chunks[1]
    if measured:
        world.chunks[0].update(raw_offset_samples=0, span={'start': START, 'samples': 4 * 16000, 'sample_rate': 16000})
    world.bad = [(104.0, end, UNCOVERED_RAW_INVALID, 'frame_overlap')]
    await world.pass_(NOW)
    job = await world.pass_(READY)
    assert bool(job.get('partial_coordinator')) is partial and job['state'] == 'record_pending'
    assert (TAIL_NOT_DURABLE.replace(' ', '_') in caplog.text) is not partial


@pytest.mark.parametrize('field', ['deleted', 'v3_audio_purge_pending', 'v3_audio_erased'])
async def test_a_deletion_stops_the_partial_recording_before_any_audio_is_read(
    world, source, monkeypatch, field
):  # noqa: F811
    await world.pass_(NOW)
    await world.pass_(READY)
    await world.pass_(READY)
    assert pending(source)['partial_run']['generation'] == 1
    world.rows[ROW][field] = True
    before = deepcopy(admitted(world))
    await world.pass_(READY)
    assert admitted(world) == before == []


async def test_a_partial_recording_also_goes_on_past_an_unreadable_pack(world, source):  # noqa: F811
    await transcribe(world, source)
    world.bad.append((END, END + 5, RAW_CAPTURE_NO_MANIFEST, 'missing_manifest'))
    job = await world.pass_(READY + 3600)
    assert job['partial_run']['complete'] and job['partial_run']['raw_gap_count'] == 2
    assert job['partial_run']['raw_gaps'][1]['code'] == 'missing_manifest' and len(admitted(world)) == 1


@pytest.mark.parametrize('server_batch', [False, True], ids=['live', 'realtime-0'])
@pytest.mark.parametrize('accepted', [False, True], ids=['wake_partial', 'prepare_recovery'])
async def test_a_wake_does_not_recognize_a_page_in_work_again(
    world, source, monkeypatch, accepted, server_batch
):  # noqa: F811
    """Both ways a late upload wakes the recording, while its first page is being recognized."""
    from database import record_custody_append as custody
    from utils.batch_pipeline.record_lease_append import wake_partial

    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'serve')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', '100')
    if server_batch:
        world.rows[ROW].update(
            external_data={'server_batch_only': True},
            has_content=True,
            server_batch_audio_start=START,
            server_batch_audio_end=END,
        )
        job = pending(source)
        job['record_snapshot']['server_batch_only'] = True
        world.store.run(lambda tx: tx.put('jobs', SEGMENT, job))
        proof = {
            'stt_language': 'en',
            'stt_language_evidence': 'audio_lid',
            'stt_language_confidence': 0.99,
        }
        monkeypatch.setattr(record_language, 'classify_wav', AsyncMock(return_value=proof))
        monkeypatch.setattr(record_language, 'ServingLanguageProbeGuard', lambda *_, **__: Mock(raise_if_denied=Mock()))
    await world.pass_(NOW)
    for _ in range(3):
        await world.pass_(READY)
    first = admitted(world)
    content = record_partial.page_content(pending(source)['partial_run'])
    world.store.run(lambda tx: tx.put('content', 'synthetic/' + content, {'status': 'processing'}))
    assert custody.begin('synthetic', 'record', 'custody:late', firestore_client=source[1])
    world.bad = []
    world.add(104, 2 * 16000)
    if not accepted:
        wake_partial(source[0], 'synthetic', 'record', READY)
        wake_partial(source[0], 'synthetic', 'record', READY)
    custody.finish('synthetic', 'record', 'custody:late', accepted=accepted, firestore_client=source[1])
    job = await world.pass_(READY)
    assert record_partial.page_content(job['partial_run']) == content and admitted(world) == first
    finish_page(world, source)
    job = await world.pass_(READY)
    assert job['partial_run']['complete'] and 'rescan_pending' not in job['partial_run']
    for _ in range(2):  # No need to wait for the hourly look.
        job = await world.pass_(READY)
    assert job['partial_run']['generation'] == 2
    assert [unit for unit in admitted(world) if unit not in first] == [(104, 106)]
    assert world.rows[ROW]['record_audio_partial']['applied_generation'] == 1


async def test_a_gap_past_the_bounded_list_also_starts_the_two_hours_again(world):
    world.bad = [
        (104.0 + i / 200, 104.0 + (i + 1) / 200, UNCOVERED_RAW_INVALID, 'frame_overlap')
        for i in range(record_raw_gaps.MAX_RECORDED)
    ]
    await world.pass_(NOW)
    world.bad.append((105.9, 106.0, UNCOVERED_RAW_INVALID, 'frame_overlap'))
    assert (await world.pass_(READY))['record_raw_gap']['since'] == READY


def test_the_job_keeps_a_bounded_list():
    gaps = [
        {'timestamp': i, 'raw_end': i + 1, 'code': 'frame_overlap', 'reason': RAW_GAP_NOT_SETTLED} for i in range(999)
    ]
    assert len(record_raw_gaps.recorded(gaps)) == record_raw_gaps.MAX_RECORDED
