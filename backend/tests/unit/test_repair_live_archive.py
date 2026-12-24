import asyncio
import hashlib
import json
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from database import audio_timeline
from database.batch_pipeline_privacy import privacy_owner_key
from scripts import repair_live_archive as tool
from scripts import repair_go_late_audio_dead_letters as quiet
from utils.conversations.finalizer import _record_registration_required

START = datetime.now(timezone.utc) - timedelta(days=6)
USER = 'users/secret'
ROW = USER + '/conversations/rec'
CARD = USER + '/conversations/card'
JOB = tool.JOBS + '/job'
COMMON = dict(
    data_protection_level='standard',
    private_cloud_sync_enabled=True,
    status='completed',
    started_at=START,
    finished_at=START + timedelta(seconds=20),
)
SPEECH = (
    'We decided to meet at the station tomorrow morning to discuss the new budget and finalize our plans for next week.'
)


def word(text=SPEECH, start=1, end=8):
    return dict(text=text, start=start, end=end, speaker='SPEAKER_00', is_user=False)


def blob(start, end, sync=False):
    return Obj(
        name=f'chunks/secret/rec/{start}.batch.enc',
        generation=123,
        metadata=dict(
            v2_start=START.timestamp() + start,
            v2_samples=(end - start) * 16000,
            v2_sample_rate=16000,
            **({'rendition': 'sync-pcm-reencode'} if sync else {}),
        ),
    )


PICK = START.strftime('%Y-%m-%dT%H:%MZ:') + hashlib.sha256(b'job').hexdigest()[:16]
LEDGER = ROW + '/pipeline_ledger/live_archive_repair'


class Ref:
    def where(self, filter):
        docs = getattr(self, 'docs', [Ref(self.db, k).get() for k in self.db.rows if k.startswith(tool.JOBS + '/')])
        self.docs = [
            d
            for d in docs
            if (value := d.to_dict().get(filter.field_path)) and (value >= filter.value) == (filter.op_string == '>=')
        ]
        return self

    def stream(self, **kwargs):
        return iter(self.docs)

    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path.split('/')[-1]

    def collection(self, k):
        return Ref(self.db, self.path + '/' + k)

    document = collection

    def get(self, transaction=None, **kwargs):
        if transaction:
            assert not transaction.write_results
        data = deepcopy(self.db.rows.get(self.path))
        return Obj(
            reference=self,
            id=self.id,
            exists=data is not None,
            to_dict=lambda: deepcopy(data),
            update_time=self.db.times.get(self.path, START),
        )


class DB:
    def __init__(self):
        self.times = {}
        self.rows = {
            USER: dict(private_cloud_sync_enabled=True, data_protection_level='standard'),
            JOB: dict(
                terminal_at=START,
                uid='secret',
                conversation_id='rec',
                status='dead_letter',
                requires_byok=False,
                finalization_revision=1,
            ),
            ROW: dict(
                **COMMON,
                record_lane_owner='batch_live_v1',
                finalization_job_id='job',
                finalization_revision=1,
                finalization_status='dead_letter',
                server_batch_audio_received=True,
                transcript_segments=[],
            ),
        }

    def collection(self, k):
        return Ref(self, k)

    def transaction(self, max_attempts):
        now = datetime.now(timezone.utc)

        def write(ref, data):
            self.rows[ref.path] = deepcopy(data)
            self.times[ref.path] = now
            tx.write_results.append(Obj(update_time=self.times[ref.path]))

        tx = Obj(set=write, delete=lambda ref: self.rows.pop(ref.path), write_results=[])
        return tx


@pytest.fixture
def setup(monkeypatch):
    db = DB()
    db.rows[ROW]['claims'] = [dict(conversation_id='card', start=START, end=COMMON['finished_at'])]
    db.rows[CARD] = failed_card('card')
    monkeypatch.setattr(tool.core.firestore, 'transactional', lambda f: f)
    monkeypatch.setattr(tool, 'prepare', lambda *a: None)

    def recognize(*args):
        assert db.rows[ROW][tool.MARK]['state'] == 'claimed'
        return [word()]

    paid = Mock(side_effect=recognize)
    real_recognize = tool.recognize
    monkeypatch.setattr(tool, 'recognize', paid)
    bucket = Obj(list_blobs=lambda **kw: [blob(0, 20)])
    storage = Obj(bucket=lambda name: bucket)
    mod = Obj(timeline=audio_timeline)

    def item():
        return tool.Recording(db, 'job', Counter(), Counter())

    yield Obj(
        db=db,
        mod=mod,
        storage=storage,
        paid=paid,
        real_recognize=real_recognize,
        item=item,
        run=lambda apply=True: item().repair(mod, storage, apply),
        bucket=bucket,
    )


@pytest.mark.parametrize('group', ['A', 'B'])
def test_undo_restores_exactly_what_was_there(setup, group):
    row = setup.db.rows[ROW]
    row.update(discarded=False, structured={'title': 'unchanged'}, notes='original')
    if group == 'B':
        row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert setup.run(False) == 'append_if_speech'
    assert setup.run() == 'words'
    now = setup.db.rows[ROW]
    assert tool.segments('secret', now) == [word()] + before['transcript_segments']
    assert not now['discarded'] and not _record_registration_required(now)
    assert now['notes'] == 'original' and now['structured'] == before['structured'] and now['started_at'] == START
    assert setup.item().finish(False, True) == 'waiting'
    assert setup.item().finish(True, False) == 'would_undo'
    assert setup.item().finish(True, True) == 'undone'
    assert {k: v for k, v in setup.db.rows[ROW].items() if k != tool.MARK} == before
    with pytest.raises(tool.Refused):
        setup.run()
    assert setup.paid.call_count == 1


def test_subtraction():
    report = {}
    parts = tool.layout(
        COMMON, [word('old', 3, 7)], [blob(0, 12), blob(4, 8, True), blob(10, 18)], Obj(timeline=audio_timeline), report
    )
    assert [(a / 16000, b / 16000) for a, b, *_ in parts] == [(0, 3), (8, 12), (12, 18)]
    assert all(ref['generation'] == 123 for *_, ref in parts)
    assert report == {'audio_seconds': 13, 'uncovered_seconds': 2, 'missing_bounds': 1}


def test_uncertain(setup):
    setup.paid.side_effect = RuntimeError('lost response')
    with pytest.raises(RuntimeError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1


def test_resume(setup, monkeypatch):
    original = tool.Recording.commit

    def crash(self, step, *a):
        if step == 'write':
            raise OSError()
        original(self, step, *a)

    with monkeypatch.context() as m:
        m.setattr(tool.Recording, 'commit', crash)
        with pytest.raises(OSError):
            setup.run()
    assert setup.run() == 'words'
    assert setup.paid.call_count == 1


@pytest.mark.parametrize('phase', ['claim', 'staged', 'write', 'settled', 'undo', 'purge'])
@pytest.mark.parametrize(
    'path,change',
    [
        ('account_deletions/secret', {'wipe_status': 'pending'}),
        (USER + '/deleted_conversations/rec', {}),
        ('batch_pipeline_privacy/' + privacy_owner_key('secret'), {'blocked': True}),
        ('legal_holds/secret', {'active': True}),
        (USER, {'private_cloud_sync_enabled': False}),
        (ROW, {'private_cloud_sync_enabled': False}),
        (ROW, {'is_locked': True}),
        (ROW, {'uses_custom_stt': True}),
        (CARD, {'uses_custom_stt': True}),
        (CARD, {'private_cloud_sync_enabled': False}),
        (CARD, {'requires_byok': True}),
        (CARD, {'listen_finalization_requires_byok': True}),
        (CARD, {'data_protection_level': 'private'}),
        (ROW, {'listen_finalization_requires_byok': True}),
        (ROW, {'deleted': True}),
        (ROW, {'discarded': True}),
        (ROW, {'user_title': 'edit'}),
        (JOB, {'requires_byok': True}),
    ],
)
def test_refusal_inside_transaction(setup, phase, path, change, monkeypatch):
    item = setup.item()
    item.read(None)
    monkeypatch.setattr(quiet.legal_holds, 'validate_legal_hold_snapshot', lambda s: s.to_dict())
    setup.db.rows.setdefault(path, {}).update(change)
    item.history['result'] = []
    with pytest.raises(tool.Refused):
        item.commit(phase, {'rec': {'touched': True}})
    assert 'touched' not in setup.db.rows[ROW]


@pytest.mark.parametrize('written', [True, False])
def test_card(setup, written):
    setup.db.rows[ROW]['claims'] = [dict(conversation_id='card', start=START, end=COMMON['finished_at'])]
    setup.db.rows[CARD] = dict(
        **COMMON,
        v3_derived=True,
        v3_recording_ids=['rec'],
        v3_process_failed=True,
        v3_process_failure_reason='transcription',
        transcript_segments=[],
    )
    setup.run()
    card = setup.db.rows[CARD]
    assert card['v3_quiet_repair'] and card['v3_process_pending'] and not quiet.policy.created_eligible(card)
    assert tool.segments('secret', card) == [word()]
    assert setup.item().finish(False, True) == 'waiting'

    item = setup.item()
    item.read(None)
    card['v3_process_fingerprint'] = item.history['write_intent']['inputs']['card']
    card.update(
        v3_notes_written=written,
        v3_process_pending=False,
        tile_state='done',
        summary_covers_through=card['finished_at'],
    )
    setup.db.times[CARD] = datetime.now(timezone.utc)
    card['user_title'] = 'edited'
    with pytest.raises(tool.Refused):
        setup.item().finish(False, True)
    del card['user_title']
    assert setup.item().finish(False, True) == ('notes_landed' if written else 'settled_without_full_notes')
    if not written:
        assert setup.item().finish(True, True) == 'undone'
        assert setup.db.rows[CARD]['v3_process_failed'] and not setup.db.rows[CARD]['transcript_segments']
        return
    card['unrelated'] = 'edit'
    with pytest.raises(tool.Refused):
        setup.item().finish(True, True)
    assert setup.db.rows[ROW]['has_content']


def test_redacted_bad_arguments(capsys):
    assert tool.main(['--unexpected', 'secret']) == 1
    assert 'secret' not in capsys.readouterr().out


@pytest.mark.parametrize('cap,expected', [(1, []), (3, ['job']), (20, ['job', 'expired'])])
def test_finder(setup, monkeypatch, cap, expected):
    db = setup.db
    db.rows[JOB]['terminal_at'] = START
    db.rows[tool.JOBS + '/expired'] = dict(
        db.rows[JOB],
        status='completed',
        conversation_id='late',
        live_archive_wait_started_at=START,
        completed_at=START + timedelta(minutes=11),
    )
    db.rows[USER + '/conversations/late'] = dict(
        db.rows[ROW], finalization_job_id='expired', finalization_status='completed'
    )

    class Query:
        def __init__(self, field):
            self.field = field

        def order_by(self, field):
            assert field == self.field
            self.docs = [Ref(db, k).get() for k, v in db.rows.items() if k.startswith(tool.JOBS + '/') and field in v]
            return self

        def limit(self, n):
            self.n = n
            return self

        def stream(self, **kw):
            return iter(self.docs[: self.n])

        def start_after(self, last):
            self.docs = self.docs[self.docs.index(last) + 1 :]
            return self

    monkeypatch.setattr(Ref, 'where', lambda self, filter: Query(filter.field_path), raising=False)
    totals = Counter()
    tool.find(db, setup.bucket, START, cap, totals)
    assert totals['dead_letter'] + totals['completed'] == len(expected)
    assert totals['reads'] <= cap
    if cap == 20:
        db.rows[ROW].update(claims=[], structured={'title': 'Original'})
        db.rows[USER + '/conversations/late'].update(claims=[], recording=True)
        totals = Counter()
        tool.find(db, setup.bucket, START, cap, totals)
        assert totals['plain'] == totals['dead_letter'] == totals['would_add_item'] == 1
        assert not totals['completed']


def test_enhanced_reuses_codec(setup):
    from utils import encryption

    mod = Obj(encryption=encryption)
    row = {'data_protection_level': 'enhanced'}
    row.update(tool.transcript(mod, 'secret', row, [word()]))
    assert SPEECH not in row['transcript_segments']
    assert tool.segments('secret', row) == [word()]


def test_edit_during_payment(setup):
    def paid(*_):
        setup.db.times[ROW] = datetime.now(timezone.utc)
        setup.db.rows[ROW]['notes'] = 'edited'
        return [word()]

    setup.paid.side_effect = paid
    with pytest.raises(tool.Refused, match='changed'):
        setup.run()
    assert setup.db.rows[ROW]['notes'] == 'edited'
    assert not setup.db.rows[ROW]['transcript_segments']


@pytest.fixture
def cli(setup, monkeypatch, capsys):
    monkeypatch.setenv('CLOUD_RUN_JOB', 'backend-sync-live-archive')
    monkeypatch.setenv('MODULATE_API_KEY', 'dummy')
    monkeypatch.setattr(tool.core.firestore, 'Client', lambda **kw: setup.db)
    monkeypatch.setattr(tool.core.storage, 'Client', lambda **kw: setup.storage)
    monkeypatch.setattr(tool.core, 'runtime', lambda: setup.mod)

    def invoke(action, *args, code=0, pick=PICK):
        result = tool.main([action, '--pick', pick, *args])
        captured = capsys.readouterr()
        assert not captured.err and len(captured.out.splitlines()) == 1
        assert all(value not in captured.out for value in ('secret', SPEECH, PICK, '"rec"', '"job"'))
        assert result == code, captured.out
        return json.loads(captured.out)

    return invoke


def test_approval(setup, cli):
    approval = cli('apply')['approval']
    cli('apply', '--execute', '--approve', 'wrong', code=1)
    setup.db.times[ROW] = datetime.now(timezone.utc)
    cli('apply', '--execute', '--approve', approval, code=1)
    setup.paid.assert_not_called()
    assert LEDGER not in setup.db.rows


def test_pick(setup, cli, monkeypatch):
    assert cli('plan')['rows'][0]['outcome'] == 'append_if_speech'
    cli('plan', pick=PICK[:-16] + '0' * 16, code=1)
    monkeypatch.setattr(Ref, 'stream', lambda self, **kw: iter(self.docs * 2))
    cli('plan', code=1)
    setup.db.rows[JOB]['terminal_at'] += timedelta(minutes=1)
    cli('plan', code=1)


def test_one_dispatch_and_time_mapping(monkeypatch):
    from utils.stt import pre_recorded

    call = Mock(
        return_value=([dict(text='across', timestamp=[0.5, 1.1]), dict(text='after', timestamp=[1.2, 1.8])], 'en')
    )
    monkeypatch.setattr(pre_recorded, 'modulate_prerecorded_from_bytes', call)
    counts = Counter()
    result = tool.recognize((b'wav', 2, [{'start': 0, 'end': 2}], [[0, 16000, 0], [64000, 80000, 16000]]), counts)
    assert call.call_count == 1
    assert len(result) == 1 and result[0]['start'] == 4.2 and result[0]['end'] == 4.8
    assert counts == {'sent_seconds': 2, 'boundary_words_held': 1}


def test_recent_requires_completed_quiet_card():
    now = datetime.now(timezone.utc)
    card = dict(finished_at=now - timedelta(hours=2), v3_quiet_repair=True)
    assert 'too_recent' in quiet.outside({'c': card}, now, True)
    for state in ('claimed', 'held', 'undone'):
        assert 'too_recent' in quiet.outside({'c': {**card, tool.MARK: {'state': state}}}, now, True)
    assert not quiet.outside({'c': {**card, **tool.quiet_patch(card)}}, now, True)
    card['v3_unopened'] = True
    assert 'first_open' in quiet.outside({'c': {**card, **tool.quiet_patch(card)}}, now, True)


def test_hard_cap(cli):
    assert cli('apply', '--execute', *[v for i in range(6) for v in ('--pick', str(i))], code=1)['totals']['cap']


def test_source_window_and_pcm_join(monkeypatch):
    from utils import encryption
    from utils.batch_pipeline import recovery_recognizers as rec

    audio = bytes(range(200)) * 3200
    source = Mock(return_value=audio)
    mod = Obj(encryption=encryption, timeline=audio_timeline, source=Obj(read_reference=source))
    monkeypatch.setattr(rec, 'inspect_audio', lambda obj, wav: (None, obj.duration_seconds, []))
    start = START.timestamp()
    old = dict(word('known', 7, 8), audio_source=dict(type='sync', start=start + 5, end=start + 10))
    parts = tool.layout(COMMON, [old], [blob(0, 20)], mod, {})
    wav, seconds, spans, mapping = tool.prepare(mod, None, 'secret', 'rec', parts)
    assert seconds == 15 and mapping == [[0, 80000, 0], [160000, 320000, 80000]]
    assert wav[44:] == audio[:160000] + audio[320000:]
    assert source.call_count == 1 and source.call_args.args[1]['generation'] == 123
    assert tool.recognize((wav, seconds, spans, mapping), Counter()) == []


def test_changed_version_alone_blocks_transaction(setup):
    item = setup.item()
    item.read(None)
    setup.db.times[ROW] = datetime.now(timezone.utc)
    with pytest.raises(tool.Refused, match='changed'):
        item.commit('claim', {'rec': {tool.MARK: {'state': 'claimed'}}})
    assert tool.MARK not in setup.db.rows[ROW]


def test_apply_withdrawn_authority_before_undo(setup):
    setup.run()
    setup.db.rows[USER]['private_cloud_sync_enabled'] = False
    with pytest.raises(tool.Refused):
        setup.item().finish(True, True)
    assert setup.db.rows[ROW]['has_content']


@pytest.mark.parametrize('hidden', [False, True])
def test_no_card_before_payment(setup, hidden):
    setup.db.rows[ROW].update(claims=[], recording=True, discarded=hidden)
    with pytest.raises(tool.Refused, match='hidden' if hidden else 'would_add_item'):
        setup.run()
    setup.paid.assert_not_called()


def failed_card(cid, start=START, shared=False):
    return dict(
        COMMON,
        id=cid,
        created_at=start,
        started_at=start,
        finished_at=start + timedelta(seconds=20),
        v3_derived=True,
        v3_recording_ids=['rec', 'other'] if shared else ['rec'],
        v3_process_failed=True,
        v3_process_failure_reason='transcription',
        sync_content_revision=1,
        structured={'title': 'Station budget'},
        language='en',
        transcript_segments=[word(SPEECH * 6, 8, 20)],
    )


@pytest.mark.parametrize(
    'count,finished,shared,silent', [(13, 0, 2, False), (13, 0, 2, True), (8, 4, 5, False), (1, 0, 0, False)]
)
def test_measured_recordings_existing_notes_stay_unchanged(setup, cli, monkeypatch, count, finished, shared, silent):
    rows = setup.db.rows
    rows.pop(CARD, None)
    row = rows[ROW]
    row.update(
        claims=[],
        finished_at=START + timedelta(seconds=20 * count),
        transcript_segments=[word('old', 7, 20 * count)],
        has_content=True,
    )
    setup.bucket.list_blobs = lambda **kw: [blob(0, 20 * count)]
    rows[USER + '/conversations/other'] = dict(COMMON)
    cards = []
    for i in range(count):
        cid = f'c{i}'
        start = START + timedelta(seconds=i * 20)
        key = USER + '/conversations/' + cid
        cards.append(key)
        card = rows[key] = failed_card(cid, start, i in (0, 1, 2, 4, 5) if finished else i < shared)
        if i < finished:
            card.update(
                v3_notes_written=True,
                summary_covers_through=card['finished_at'],
                v3_process_failed=False,
                v3_process_failure_reason=None,
                tile_state='done',
            )
            card['structured'].update(overview='Original notes', sections=[{'title': 'Existing'}])
        elif count == 13 and i == 1:
            card.update(v3_notes_written=True, summary_covers_through=None)
        row['claims'].append(dict(conversation_id=cid, start=start, end=card['finished_at']))
    setup.paid.side_effect = lambda *_: [] if silent else [word(start=0, end=7)]
    before = deepcopy(rows)
    plan = cli('plan')
    report = plan['rows'][0]
    assert report['audio_seconds'] == 7 and report['uncovered_seconds'] == 0
    assert report['cards_finished'] == finished and report['cards_to_release'] == count - finished
    assert report['cards_getting_words'] == 1 and report['reads'] > count
    result = cli('apply', '--execute', '--approve', plan['approval'])['rows'][0]
    assert result['outcome'] == ('no_speech' if silent else 'words')
    assert result.get('words_in_finished_card', 0) == int(bool(finished))
    assert rows[ROW][tool.MARK]['state'] == 'completed'
    assert rows[ROW]['finalization_status'] == 'completed' and not _record_registration_required(rows[ROW])
    assert sum(bool(rows[k].get('v3_process_pending')) for k in cards) == count - finished
    assert setup.item().finish(False, True) == 'waiting'
    for key in cards:
        process_card(setup.db, key, monkeypatch)
    for key in cards[:finished]:
        assert all(rows[key][k] == v for k, v in before[key].items() if k != 'transcript_segments')
        assert not any(rows[key].get(k) for k in ('v3_process_pending', 'v3_created_pending', 'v3_pending'))
        assert (
            tool.segments('secret', rows[key])
            == ([word(start=0, end=7)] if key == cards[0] else []) + before[key]['transcript_segments']
        )
    for key in cards[finished:]:
        assert rows[key]['v3_notes_written'] and rows[key]['structured']['overview']
        assert rows[key]['structured']['title'] == 'Station budget'
    for action, outcome in [('settle', 'notes_landed'), ('undo', 'undone'), ('purge', 'purged')]:
        approval = cli(action)['approval']
        assert LEDGER in rows
        assert cli(action, '--execute', '--approve', approval)['rows'][0]['outcome'] == outcome
    assert LEDGER not in rows
    assert 'approval' not in cli('apply')
    assert all(rows[k] == before[k] for k in cards)
    assert {k: v for k, v in rows[ROW].items() if k != tool.MARK} == before[ROW]
    assert setup.paid.call_count == 1


def process_card(db, key, monkeypatch):
    from database import conversations, conversations_v3 as store, conversations_v3_leases as leases
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
    from utils.conversations import process_conversation as processor
    from utils.conversations.v3 import service
    from models.structured import Structured

    client = StrictFirestore()
    client.rows.update({tuple(k.split('/')): deepcopy(v) for k, v in db.rows.items()})
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', db.times.get(key, START), raising=False)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'id', property(lambda snap: snap.to_dict()['id']))
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(processor, '_enrich_meeting_context', lambda *_: None)
    monkeypatch.setattr(processor, 'resolve_speakers_for_processing', lambda *a, **kw: False)
    monkeypatch.setattr(processor, '_conversation_people', lambda *_: [])
    monkeypatch.setattr(processor, 'save_structured_vector', Mock())
    model = Structured(
        title='New title',
        action_items=[dict(description='Send the budget')],
        overview='The team agreed to meet tomorrow.',
        sections=[dict(heading='Plan', body_markdown='Meet tomorrow.')],
    )
    generate = Mock(return_value=(model, False))
    monkeypatch.setattr(processor, '_get_structured', generate)
    effects = Mock()
    for name in (
        'trigger_conversation_apps',
        '_save_action_items',
        '_extract_memories',
        'submit_with_context',
        'conversation_created_webhook',
        'dispatch_primary_notes_refresh',
    ):
        monkeypatch.setattr(processor, name, effects)
    cid = db.rows[key]['id']
    assert asyncio.run(service.summarise('secret', cid)) == 'done'
    assert generate.call_count == int(bool(db.rows[key].get('v3_process_pending')))
    assert not any('action_items' in path for path in client.rows)
    effects.assert_not_called()
    db.rows[key] = client.rows[tuple(key.split('/'))]
    if generate.called:
        db.times[key] = datetime.now(timezone.utc)
    assert not db.rows[key].get('v3_created_pending') and not db.rows[key].get('v3_memory_pending')


@pytest.mark.parametrize('status', [307, 400, 401, 429, 500, 503, 200, None])
def test_http_single_attempt(setup, monkeypatch, status):
    import httpx
    from utils.stt import pre_recorded

    monkeypatch.setenv('MODULATE_API_KEY', 'dummy')
    monkeypatch.setattr(pre_recorded, 'vendor_fail_fast_enabled', lambda: False)

    def send(self, request):
        calls.append(request.method)
        if status is None:
            raise httpx.ReadTimeout('lost')
        return httpx.Response(
            status, request=request, headers={'location': 'https://example.invalid'}, content=b'invalid'
        )

    calls = []
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', send)
    monkeypatch.setattr(tool, 'recognize', setup.real_recognize)
    monkeypatch.setattr(tool, 'prepare', lambda *_: (b'wav', 2, [{'start': 0, 'end': 2}], [[0, 32000, 0]]))
    with pytest.raises(RuntimeError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert calls == ['POST']


@pytest.mark.parametrize(
    'failure', [dict(status='failed'), dict(record_upload_failed=True), dict(finalization_status='dead_letter')]
)
def test_waits_for_other_recording(setup, failure):
    rows = setup.db.rows
    rows[CARD]['v3_recording_ids'].append('other')
    rows[USER + '/conversations/other'] = dict(COMMON, **failure)
    for apply in (False, True):
        item = setup.item()
        item.repair(setup.mod, setup.storage, apply)
        assert item.report['card_waits_for_other_recording'] == 1
        assert item.report['cards_getting_words'] == 1 and not item.report['cards_to_release']
    assert rows[CARD]['v3_process_failed'] and not rows[CARD].get('v3_process_pending')
    assert tool.segments('secret', rows[CARD])[0] == word()
    assert setup.item().finish(False, True) == 'settled_without_full_notes'
    assert setup.item().finish(True, True) == 'undone'


def test_skip_per_card(setup):
    rows = setup.db.rows
    for cid, fields in [
        ('busy', dict(v3_process_pending=True)),
        ('locked', dict(is_locked=True)),
        ('edited', dict(user_title='mine')),
        ('discarded', dict(discarded=True)),
        ('deleted', dict(deleted=True)),
        ('gone', {}),
        ('tomb', {}),
    ]:
        rows[ROW]['claims'].append(dict(rows[ROW]['claims'][0], conversation_id=cid))
        if cid != 'gone':
            rows[USER + '/conversations/' + cid] = dict(failed_card(cid), **fields)
    rows[USER + '/deleted_conversations/tomb'] = {}
    before = deepcopy(rows)
    item = setup.item()
    item.repair(setup.mod, setup.storage, True)
    assert item.report['cards_left_deleted'] == 3
    assert all(item.report['cards_left_' + r] == 1 for r in ('busy', 'edited', 'locked', 'discarded'))
    assert rows[CARD]['v3_process_pending']
    assert all(rows[k] == v for k, v in before.items() if k not in (ROW, CARD))


def test_blocker_race_before_write(setup, monkeypatch):
    rows = setup.db.rows
    rows[CARD]['v3_recording_ids'].append('other')
    original = tool.Recording.commit

    def race(self, step, patches):
        if step == 'write':
            rows[USER + '/conversations/other'] = dict(status='failed')
        original(self, step, patches)

    monkeypatch.setattr(tool.Recording, 'commit', race)
    with pytest.raises(tool.Refused, match='changed'):
        setup.run()
    assert not rows[CARD].get('v3_process_pending')
    assert setup.run() == 'words' and setup.paid.call_count == 1
    assert rows[CARD]['v3_process_failed']


def test_plan_intersection_and_apply_containment(setup):
    setup.db.rows[ROW]['claims'][0]['end'] = START + timedelta(seconds=3)
    plan = setup.item()
    plan.repair(setup.mod, setup.storage, False)
    assert plan.report['cards_getting_words'] == 1
    setup.run()
    assert setup.db.rows[CARD]['transcript_segments'] == failed_card('card')['transcript_segments']
    assert setup.db.rows[CARD]['v3_process_pending']


def test_enhanced_settle(setup, monkeypatch):
    from utils import encryption

    setup.mod.encryption = encryption
    for key in (USER, ROW, CARD):
        setup.db.rows[key]['data_protection_level'] = 'enhanced'
    card = setup.db.rows[CARD]
    card.update(tool.transcript(setup.mod, 'secret', card, []))
    assert setup.run() == 'words'
    process_card(setup.db, CARD, monkeypatch)
    assert setup.item().finish(False, True) == 'notes_landed'
    assert setup.item().finish(True, True) == 'undone'
    assert setup.db.rows[CARD] == card


def test_hidden_recordings_are_refused(setup):
    setup.db.rows[ROW]['discarded'] = True
    setup.bucket.list_blobs = Mock(side_effect=AssertionError('read hidden audio'))
    with pytest.raises(tool.Refused, match='hidden'):
        setup.run(False)
    setup.paid.assert_not_called()


@pytest.mark.parametrize('fixture', ['setup', 'plain'])
def test_second_run_does_not_pay_twice(request, fixture):
    setup = request.getfixturevalue(fixture)
    setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1
    if fixture == 'plain':
        setup.model.assert_called_once()


def test_expiry_and_encryption(setup):
    setup.db.rows[ROW]['transcript_segments'] = [word('existing private text', 14, 16)]
    setup.run()
    ledger = setup.db.rows[LEDGER]
    assert b'existing private text' not in ledger['payload']
    assert timedelta(days=29) < ledger['expires_at'] - datetime.now(timezone.utc) <= timedelta(days=30)
    ledger['expires_at'] = START
    with pytest.raises(tool.Refused, match='expired'):
        setup.item().finish(True, True)


def test_oversize_before_payment(setup):
    setup.db.rows[CARD]['notes'] = 'x' * 1_040_000
    with pytest.raises(tool.Refused, match='ledger_size'):
        setup.run()
    setup.paid.assert_not_called()


def test_lost_stage_never_retries(setup, monkeypatch):
    original = tool.Recording.commit

    def crash(self, step, patches):
        if step == 'staged':
            raise OSError()
        original(self, step, patches)

    monkeypatch.setattr(tool.Recording, 'commit', crash)
    with pytest.raises(OSError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1


def test_job_renderer_uses_serving_digest_and_only_validated_args(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    import subprocess

    app = dict(
        image='gcr.io/based-hardware/backend@sha256:' + 'a' * 64,
        env=[dict(name='OMI_ENV_STAGE', value='prod'), dict(name='FIRESTORE_DATABASE_ID', value='omi-uc1')]
        + [
            dict(name=k, valueFrom=dict(secretKeyRef=dict(name=k, key='1')))
            for k in ('MODULATE_API_KEY', 'ENCRYPTION_SECRET')
        ],
    )
    revision = dict(
        metadata=dict(
            annotations={
                'run.googleapis.com/network-interfaces': '[{}]',
                'run.googleapis.com/vpc-access-egress': 'private-ranges-only',
            }
        ),
        spec=dict(
            serviceAccountName='backend-runtime@based-hardware.iam.gserviceaccount.com',
            containers=[dict(image='sidecar'), app],
        ),
    )
    fake = tmp_path / 'gcloud'
    fake.write_text("""#!/bin/bash
case "$2 $3" in
  'services describe') echo '{"status":{"traffic":[{"percent":100,"revisionName":"backend-sync-test"}]}}' ;;
  'revisions describe') echo "$REVISION" ;;
  'jobs replace') cat ;;
  'jobs execute') echo "$*" ;;
  *) exit 1 ;;
esac
""")
    fake.chmod(0o700)
    monkeypatch.setenv('PATH', str(tmp_path) + ':' + os.environ['PATH'])
    monkeypatch.setenv('REVISION', json.dumps(revision))
    cmd = ['bash', str(Path(tool.__file__).with_name('run_live_archive_repair.sh')), 'plan', '--pick']
    assert subprocess.run(cmd + ['secret'], capture_output=True).returncode
    result = subprocess.run(cmd + [PICK], capture_output=True, text=True, check=True)
    spec, args = result.stdout.strip().rsplit('\n', 1)
    execution = json.loads(spec)['spec']['template']['spec']
    task = execution['template']['spec']
    assert execution['taskCount'] == execution['parallelism'] == 1 and task['maxRetries'] == 0
    assert task['serviceAccountName'] == revision['spec']['serviceAccountName']
    assert task['containers'][0]['image'] == app['image'] and task['containers'][0]['env'] == app['env']
    assert PICK not in spec and args.endswith('scripts.repair_live_archive,plan,--pick,' + PICK)


def test_errors_do_not_log_or_print_private_data(setup, cli, caplog):
    import logging
    import sys

    def fail(*args):
        print(SPEECH)
        print('secret', file=sys.stderr)
        logging.critical(SPEECH)
        raise RuntimeError('secret')

    setup.paid.side_effect = fail
    cli('apply', '--execute', '--approve', cli('plan')['approval'], code=1)
    assert SPEECH not in caplog.text


def test_hidden_plan_and_claim_race(setup, cli, monkeypatch):
    setup.db.rows[ROW]['discarded'] = True
    assert cli('plan', code=1)['rows'][0]['outcome'] == 'hidden'
    setup.db.rows[ROW]['discarded'] = False
    approval = cli('plan')['approval']
    monkeypatch.setattr(tool, 'prepare', lambda *_: setup.db.rows[ROW].update(discarded=True))
    assert cli('apply', '--execute', '--approve', approval)['rows'][0]['outcome'] == 'hidden'
    assert LEDGER not in setup.db.rows
    setup.paid.assert_not_called()


def test_timed_out_pick_uses_wait_start(setup, cli):
    setup.db.rows[JOB].update(
        status='completed',
        terminal_at=START + timedelta(minutes=11),
        live_archive_wait_started_at=START,
        completed_at=START + timedelta(minutes=11),
    )
    assert cli('plan')['rows'][0]['outcome'] == 'append_if_speech'


def test_changed_audio_generation_invalidates_approval(setup, cli):
    approval = cli('plan')['approval']
    changed = blob(0, 20)
    changed.generation += 1
    setup.bucket.list_blobs = lambda **_: [changed]
    assert cli('apply', '--execute', '--approve', approval, code=1)['totals']['approval']
    setup.paid.assert_not_called()


@pytest.fixture
def plain(setup, monkeypatch):
    from models.structured import Structured
    from utils.conversations import process_conversation as processor

    row = setup.db.rows[ROW]
    row.update(id='rec', created_at=START, structured={'title': 'Original', 'action_items': [{'description': 'Old'}]})
    plain_job = setup.db.rows[JOB]
    plain_job.update(status='completed', live_archive_wait_started_at=START, completed_at=START + timedelta(minutes=11))
    row['finalization_status'] = 'completed'
    del row['claims']
    setup.db.rows.pop(CARD)
    monkeypatch.setattr(processor.notification_db, 'get_user_time_zone', lambda *_: 'UTC')
    monkeypatch.setattr(processor, 'resolve_output_language', lambda *_: 'en')
    monkeypatch.setattr(processor, 'conversation_known_spellings', lambda *_: [])
    setup.model = Mock(
        return_value=Structured(title='New', overview='Meeting notes', action_items=[dict(description='New')])
    )
    monkeypatch.setattr(processor, 'get_conversation_notes', setup.model)
    setup.effects = Mock()
    for name in (
        'trigger_conversation_apps',
        '_save_action_items',
        '_extract_memories',
        'submit_with_context',
        'conversation_created_webhook',
        'dispatch_primary_notes_refresh',
        'save_structured_vector',
    ):
        monkeypatch.setattr(processor, name, setup.effects)
    return setup


@pytest.mark.parametrize('prior', [True, False])
def test_plain_quiet_finish(plain, prior):
    from utils.home_feed import projection

    row = plain.db.rows[ROW]
    if prior:
        row.update(projection.stamp('secret', row, 'conversation'))
        row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert plain.run(False).startswith('append')
    plain.paid.assert_not_called()
    plain.model.assert_not_called()
    assert plain.run() == 'words'
    now = plain.db.rows[ROW]
    assert now['structured'] == {**before['structured'], 'overview': 'Meeting notes'}
    assert tool.segments('secret', now) == [word()] + before['transcript_segments']
    assert not now.get('discarded') and now['v3_quiet_repair']
    assert now['created_at'] == now['started_at'] == START
    if prior:
        assert now['home_sort_at'] == before['home_sort_at']
        assert projection.reveal_display('secret', now['home_display'])['preview'] == 'Meeting notes'
    else:
        assert 'home_sort_at' not in now
    assert not any(now.get(k) for k in ('v3_pending', 'recording', 'v3_derived', 'v3_memory_pending'))
    assert plain.item().finish(False, False) == 'notes_landed'
    assert plain.item().finish(True, True) == 'undone'
    assert {k: v for k, v in plain.db.rows[ROW].items() if k != tool.MARK} == before
    with pytest.raises(tool.Refused):
        plain.run()
    plain.paid.assert_called_once()
    plain.model.assert_called_once()
    plain.effects.assert_not_called()


@pytest.mark.parametrize(
    'change',
    [
        dict(discarded=True),
        dict(home_hidden=True),
        dict(home_list_visible=False),
        dict(recording=True, claims=[]),
        dict(v3_derived=True),
        dict(structured={}, transcript_segments=[word('existing', 12, 18)]),
        dict(structured={'title': '', 'overview': ''}, transcript_segments=[word('existing', 12, 18)]),
    ],
)
def test_unlisted_before_payment(plain, change):
    plain.db.rows[ROW].update(change)
    before = deepcopy(plain.db.rows)
    for apply in (False, True):
        with pytest.raises(tool.Refused, match='hidden' if change.get('discarded') else 'would_add_item'):
            plain.run(apply)
    assert plain.db.rows == before
    plain.model.assert_not_called()
    plain.paid.assert_not_called()


@pytest.mark.parametrize('structured', [{'title': 'Original', 'overview': 'Original notes'}, {'title': 'Original'}, {}])
def test_failed_plain_row_stays_out_of_home(plain, structured):
    # Home hides a failed plain row, but the conversation list shows it. A repair fills it in and keeps both.
    row = plain.db.rows[ROW]
    row.update(finalization_status='dead_letter', structured=structured)
    row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert tool.shown(row) == (True, False)
    assert plain.run() == 'words'
    now = plain.db.rows[ROW]
    assert tool.shown(now) == (True, False)
    assert now['finalization_status'] == 'dead_letter'
    assert now['structured'].get('overview') == structured.get('overview', 'Meeting notes')
    assert plain.item().finish(False, False) == 'notes_landed'
    assert plain.item().finish(True, True) == 'undone'
    assert {k: v for k, v in plain.db.rows[ROW].items() if k != tool.MARK} == before


def test_recording_is_not_a_list_item(plain):
    from database import conversations, conversations_v3_rederive, home_feed
    from utils.home_feed import projection

    row = plain.db.rows[ROW]
    row.update(recording=True, claims=[], v3_pending=False)
    row.update(projection.stamp('secret', row, 'conversation'))
    assert not home_feed.is_home_visible(row)
    assert not conversations.is_visible_conversation(row, presentation=True)
    assert not conversations.is_visible_conversation(row)
    row.update(transcript_segments=[word()], v3_quiet_repair=True, has_content=True)
    assert quiet.policy.builder_eligible(row)
    assert conversations_v3_rederive.live_source_block(row) is None


def test_existing_notes_stay_unchanged(plain):
    row = plain.db.rows[ROW]
    row['structured']['overview'] = 'Old notes'
    assert plain.run() == 'words'
    assert plain.db.rows[ROW]['structured'] == row['structured']
    plain.model.assert_not_called()
    assert plain.item().finish(False, False) == 'notes_landed'


def test_plain_uncertain_notes(plain):
    from fastapi import HTTPException

    plain.model.side_effect = RuntimeError('lost response')
    with pytest.raises(HTTPException):
        plain.run()
    with pytest.raises(tool.Refused, match='notes_uncertain'):
        plain.run()
    plain.paid.assert_called_once()
    plain.model.assert_called_once()


def test_plain_resume_after_account_change(plain):
    def revoke(*args, **kwargs):
        plain.db.rows[USER]['private_cloud_sync_enabled'] = False
        return plain.model.return_value

    plain.model.side_effect = revoke
    with pytest.raises(tool.Refused):
        plain.run()
    assert not plain.db.rows[ROW]['transcript_segments']
    plain.db.rows[USER]['private_cloud_sync_enabled'] = True
    with pytest.raises(tool.Refused, match='notes_uncertain'):
        plain.run()
    plain.paid.assert_called_once()
    plain.model.assert_called_once()


def test_plain_edit_after_settle(plain):
    assert plain.run() == 'words'
    assert plain.item().finish(False, True) == 'notes_landed'
    plain.db.rows[ROW]['structured']['overview'] = 'Edited after settle'
    with pytest.raises(tool.Refused, match='changed'):
        plain.item().finish(True, True)


@pytest.mark.parametrize('prior', [True, False])
def test_plain_silence(plain, prior):
    if prior:
        plain.db.rows[ROW]['transcript_segments'] = [word('existing', 12, 18)]
    plain.paid.side_effect = lambda *_: []
    assert plain.run() == 'no_speech'
    assert plain.model.call_count == int(prior)
    assert plain.item().finish(False, False) == ('notes_landed' if prior else 'settled_without_full_notes')
    assert plain.item().finish(True, True) == 'undone'


def test_plain_enhanced(plain):
    from utils import encryption

    plain.mod.encryption = encryption
    plain.db.rows[USER]['data_protection_level'] = 'enhanced'
    plain.db.rows[ROW]['data_protection_level'] = 'enhanced'
    assert plain.run() == 'words'
    row = plain.db.rows[ROW]
    assert SPEECH not in row['transcript_segments']
    assert tool.segments('secret', row) == [word()]
    assert plain.item().finish(False, False) == 'notes_landed'
    assert plain.item().finish(True, True) == 'undone'


@pytest.mark.parametrize('step', ['notes_intent', 'notes_result'])
def test_crash_after_notes_commit(plain, monkeypatch, step):
    commit = tool.Recording.commit

    def crash(self, phase, patches):
        commit(self, phase, patches)
        if phase == step:
            raise OSError()

    with monkeypatch.context() as m:
        m.setattr(tool.Recording, 'commit', crash)
        with pytest.raises(OSError):
            plain.run()
    item = plain.item()
    item.read(None)
    assert item.history[step]
    assert b'Meeting notes' not in plain.db.rows[item.ledger.path]['payload']
    if step == 'notes_intent':
        with pytest.raises(tool.Refused, match='notes_uncertain'):
            plain.run()
        plain.model.assert_not_called()
    else:
        assert plain.run() == 'words'
        assert plain.db.rows[ROW]['structured']['overview'] == 'Meeting notes'
        plain.model.assert_called_once()
    plain.paid.assert_called_once()


@pytest.mark.parametrize('existing', [False, True])
def test_plain_numbered_plan_settle_and_undo(plain, cli, existing):
    row = plain.db.rows[ROW]
    if existing:
        row['notes'] = 'Original'
    before = deepcopy(row)
    plan = cli('plan')
    (detail,) = plan['rows']
    assert detail['number'] == 1 and detail['notes_to_write'] == int(not existing)
    plain.model.assert_not_called()
    plain.paid.assert_not_called()
    for action, outcome in [('apply', 'words'), ('settle', 'notes_landed'), ('undo', 'undone')]:
        approval = plan['approval'] if action == 'apply' else cli(action)['approval']
        assert cli(action, '--execute', '--approve', approval)['totals'][outcome] == 1
    assert {k: v for k, v in plain.db.rows[ROW].items() if k != tool.MARK} == before
    assert plain.model.call_count == int(not existing)


def test_plain_notes_bound_to_approval(plain, cli):
    approval = cli('plan')['approval']
    plain.db.rows[ROW]['notes'] = 'Existing'
    assert cli('apply', '--execute', '--approve', approval, code=1)['totals']['approval']
    plain.paid.assert_not_called()
    plain.model.assert_not_called()


def test_plain_notes_budget_before_payment(plain):
    plain.db.rows[ROW]['padding'] = 'x' * 980_000
    with pytest.raises(tool.Refused, match='ledger_size'):
        plain.run()
    plain.paid.assert_not_called()
    plain.model.assert_not_called()
